import { ArgError } from './errors.mjs';
import { nowIso } from './fs-utils.mjs';
import {
  assertJobId,
  listJobs,
  loadJob,
  loadJobSession,
} from './job.mjs';
import {
  inspectLock,
  jobLockPath,
  releaseLock,
  tryAcquireLock,
} from './locks.mjs';

function allPublished(job) {
  const selected = job.selectedPlatforms || [];
  if (selected.length === 0) return false;
  return selected.every((platform) => job.platforms?.[platform]?.state === 'published');
}

export async function runCleanup(options) {
  const {
    stateDir,
    driverName,
    driver,
    currentJobId = null,
    lockTtlMs,
  } = options;
  if (currentJobId) assertJobId(currentJobId);

  const jobs = listJobs(stateDir);
  const retired = [];
  const skipped = [];

  for (const listed of jobs) {
    const jobId = listed.jobId;
    if (currentJobId && jobId === currentJobId) {
      skipped.push({ jobId, reason: 'current_job' });
      continue;
    }
    if (listed.retiredAt) {
      skipped.push({ jobId, reason: 'already_retired' });
      continue;
    }
    const lockState = inspectLock(jobLockPath(stateDir, jobId), { ttlMs: lockTtlMs });
    if (lockState.exists && lockState.active) {
      skipped.push({ jobId, reason: 'job_running' });
      continue;
    }
    if (!allPublished(listed)) {
      skipped.push({ jobId, reason: 'pending_or_unconfirmed_platforms' });
      continue;
    }
    const acquired = tryAcquireLock(jobLockPath(stateDir, jobId), {
      kind: 'job',
      id: jobId,
      ttlMs: lockTtlMs,
    });
    if (!acquired.acquired) {
      skipped.push({ jobId, reason: 'job_locked' });
      continue;
    }
    try {
      const fresh = loadJob(stateDir, jobId);
      if (fresh.retiredAt) {
        skipped.push({ jobId, reason: 'already_retired' });
        continue;
      }
      if (!allPublished(fresh)) {
        skipped.push({ jobId, reason: 'pending_or_unconfirmed_platforms' });
        continue;
      }
      const session = loadJobSession(stateDir, jobId);
      const retiredAt = nowIso();
      await session.mutate((job) => {
        job.retiredAt = retiredAt;
        job.updatedAt = retiredAt;
      });
      retired.push({ jobId, retiredAt });
    } finally {
      releaseLock(acquired.handle);
    }
  }

  let spaces = null;
  if (driverName === 'ego') {
    if (!driver || typeof driver.cleanupSpaces !== 'function') {
      throw new ArgError('ego 驱动不支持任务空间清理', 'driver_unsupported');
    }
    const currentJobs = listJobs(stateDir);
    const keepJobIds = currentJobs
      .filter((job) => !job.retiredAt)
      .map((job) => job.jobId);
    if (currentJobId && !keepJobIds.includes(currentJobId)) keepJobIds.push(currentJobId);
    const result = await driver.cleanupSpaces({ keepJobIds });
    spaces = result.spaces || [];
  }

  return {
    exitCode: 0,
    retired,
    skipped,
    spaces,
    driver: driverName,
  };
}
