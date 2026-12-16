import fs from 'node:fs';
import path from 'node:path';
import {
  DEFAULT_SPACE_PREFIX,
  EXIT,
  JOB_ID_RE,
  isSuccessState,
} from './constants.mjs';
import { ArgError, RuntimeError } from './errors.mjs';
import {
  atomicWriteFileSync,
  atomicWriteJsonSync,
  ensureDir,
  existsSync,
  isReadableFile,
  nowIso,
  sanitizeEvidence,
  sha256File,
  sha256Text,
} from './fs-utils.mjs';

export function jobsRoot(stateDir) {
  return path.join(stateDir, 'jobs');
}

export function jobDir(stateDir, jobId) {
  return path.join(jobsRoot(stateDir), jobId);
}

export function jobFilePath(stateDir, jobId) {
  return path.join(jobDir(stateDir, jobId), 'job.json');
}

export function evidenceDir(stateDir, jobId) {
  return path.join(jobDir(stateDir, jobId), 'evidence');
}

export function assertJobId(jobId) {
  if (typeof jobId !== 'string' || !JOB_ID_RE.test(jobId)) {
    throw new ArgError(
      'job-id 必须匹配 [A-Za-z0-9][A-Za-z0-9._-]{0,63}，避免路径穿越',
      'invalid_job_id',
    );
  }
  return jobId;
}

export function newPlatformState(platform) {
  return {
    platform,
    state: 'pending',
    completedSteps: [],
    failedStep: null,
    blockedAt: null,
    blocker: null,
    needsAgent: false,
    draft: null,
    upload: null,
    check: null,
    prefill: null,
    cover: null,
    verify: null,
    publish: null,
    pageLabel: null,
    attempts: { check: 0, upload: 0, prefill: 0, cover: 0, verify: 0, inspect: 0, publish: 0 },
    evidence: [],
    manual: false,
    lastError: null,
    updatedAt: null,
  };
}

export class JobSession {
  constructor(stateDir, job) {
    this.stateDir = stateDir;
    this.jobDir = jobDir(stateDir, job.jobId);
    this.jobPath = jobFilePath(stateDir, job.jobId);
    this.job = job;
    this._chain = Promise.resolve();
  }

  mutate(mutator) {
    const run = this._chain.then(async () => {
      const result = await mutator(this.job);
      this.job.updatedAt = nowIso();
      atomicWriteJsonSync(this.jobPath, this.job);
      return result;
    });
    this._chain = run.then(
      () => undefined,
      () => undefined,
    );
    return run;
  }

  async saveEvidence(platform, step, payload) {
    const dir = evidenceDir(this.stateDir, this.job.jobId);
    ensureDir(dir);
    let index = 1;
    let file = null;
    while (file === null) {
      const name = `${platform}-${step}-${String(index).padStart(2, '0')}.json`;
      const candidate = path.join(dir, name);
      if (!existsSync(candidate)) {
        file = candidate;
      } else {
        index += 1;
      }
    }
    const recordedAt = nowIso();
    const content = sanitizeEvidence({
      ...(payload ?? {}),
      jobId: this.job.jobId,
      platform,
      step,
      recordedAt,
    });
    const text = `${JSON.stringify(content, null, 2)}\n`;
    atomicWriteFileSync(file, text);
    return {
      step,
      file: `evidence/${path.basename(file)}`,
      sha256: sha256Text(text),
      recordedAt,
    };
  }
}

export function openJobSession(stateDir, job) {
  return new JobSession(stateDir, job);
}

export function createNewJob(options) {
  const {
    stateDir,
    jobId,
    driver,
    packagePath,
    packageSha256,
    selectedPlatforms,
    operation,
  } = options;
  assertJobId(jobId);
  const createdDir = jobDir(stateDir, jobId);
  const root = jobsRoot(stateDir);
  ensureDir(root);
  try {
    fs.mkdirSync(createdDir);
  } catch (error) {
    if (error && error.code === 'EEXIST') {
      throw new ArgError(`任务已存在，不会覆盖已有任务状态：${jobId}`, 'job_exists');
    }
    throw error;
  }
  ensureDir(evidenceDir(stateDir, jobId));
  const createdAt = nowIso();
  const job = {
    schema: 1,
    jobId,
    operation,
    driver,
    packagePath,
    packageSha256,
    selectedPlatforms: [...selectedPlatforms],
    createdAt,
    updatedAt: createdAt,
    status: 'pending',
    abort: null,
    taskSpaceId: null,
    spaceName: `${DEFAULT_SPACE_PREFIX}${jobId}`,
    retiredAt: null,
    platforms: Object.fromEntries(
      selectedPlatforms.map((platform) => [platform, newPlatformState(platform)]),
    ),
  };
  atomicWriteJsonSync(jobFilePath(stateDir, jobId), job);
  return new JobSession(stateDir, job);
}

export function loadJob(stateDir, jobId) {
  assertJobId(jobId);
  const file = jobFilePath(stateDir, jobId);
  if (!isReadableFile(file)) {
    throw new ArgError(`任务不存在：${jobId}`, 'job_not_found');
  }
  let job;
  try {
    job = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (error) {
    throw new RuntimeError(`任务状态文件无法解析：${file}，${error.message}`, 'job_corrupt');
  }
  if (!job || typeof job !== 'object' || job.schema !== 1 || !job.platforms) {
    throw new RuntimeError(`任务状态文件格式不受支持：${file}`, 'job_schema_unsupported');
  }
  return job;
}

export function loadJobSession(stateDir, jobId) {
  return openJobSession(stateDir, loadJob(stateDir, jobId));
}

export function listJobs(stateDir) {
  const root = jobsRoot(stateDir);
  if (!existsSync(root)) return [];
  let entries = [];
  try {
    entries = fs.readdirSync(root, { withFileTypes: true });
  } catch {
    return [];
  }
  const jobs = [];
  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    if (!JOB_ID_RE.test(entry.name)) continue;
    try {
      jobs.push(loadJob(stateDir, entry.name));
    } catch {
      // 无法解析的旧任务在列表时跳过，避免影响其他任务
    }
  }
  jobs.sort((a, b) => String(a.createdAt || '').localeCompare(String(b.createdAt || '')));
  return jobs;
}

export function findJobsWithPlatformState(stateDir, packageSha256, platform, states) {
  const wanted = new Set(states);
  return listJobs(stateDir).filter((job) => {
    if (job.packageSha256 !== packageSha256) return false;
    const platformState = job.platforms?.[platform];
    return Boolean(platformState && wanted.has(platformState.state));
  });
}

export function computeSelectedExitCode(job, selectedPlatforms) {
  if (job.abort) return EXIT.NOT_READY;
  const states = selectedPlatforms.map((platform) => job.platforms?.[platform]?.state || 'pending');
  const successCount = states.filter((state) => isSuccessState(state)).length;
  if (states.length > 0 && successCount === states.length) return EXIT.OK;
  if (successCount > 0) return EXIT.PARTIAL;
  return EXIT.NOT_READY;
}

export function computeJobStatus(job) {
  const selected = job.selectedPlatforms || [];
  const states = selected.map((platform) => job.platforms?.[platform]?.state || 'pending');
  if (job.abort) return 'aborted';
  if (states.length > 0 && states.every((state) => state === 'published')) return 'published';
  if (states.length > 0 && states.every((state) => isSuccessState(state))) return 'complete';
  if (states.some((state) => isSuccessState(state))) return 'partial';
  return 'blocked';
}

export async function describeExternalEvidence(filePath) {
  const resolved = path.resolve(filePath);
  if (!isReadableFile(resolved)) {
    throw new ArgError(`证据文件不存在或不可读：${resolved}`, 'evidence_not_found');
  }
  const stat = fs.statSync(resolved);
  const sha256 = await sha256File(resolved);
  return {
    step: 'manual',
    path: resolved,
    sha256,
    bytes: stat.size,
    recordedAt: nowIso(),
  };
}

export function jobSummaryObject(job, selectedPlatforms = null) {
  const selected = selectedPlatforms || job.selectedPlatforms || [];
  return {
    jobId: job.jobId,
    status: job.status,
    driver: job.driver,
    operation: job.operation,
    packagePath: job.packagePath,
    packageSha256: job.packageSha256,
    createdAt: job.createdAt,
    updatedAt: job.updatedAt,
    retiredAt: job.retiredAt || null,
    taskSpaceId: job.taskSpaceId ?? null,
    spaceName: job.spaceName || null,
    abort: job.abort || null,
    selectedPlatforms: selected,
    platforms: Object.fromEntries(
      selected.map((platform) => {
        const state = job.platforms?.[platform] || null;
        if (!state) return [platform, null];
        return [
          platform,
          {
            state: state.state,
            completedSteps: state.completedSteps || [],
            failedStep: state.failedStep || null,
            blocker: state.blocker || null,
            needsAgent: Boolean(state.needsAgent),
            draft: state.draft || null,
            upload: state.upload || null,
            prefill: state.prefill || null,
            cover: state.cover || null,
            verify: state.verify || null,
            publish: state.publish || null,
            check: state.check || null,
            pageLabel: state.pageLabel || null,
            attempts: state.attempts || null,
            evidence: state.evidence || [],
            manual: Boolean(state.manual),
            lastError: state.lastError || null,
            updatedAt: state.updatedAt || null,
          },
        ];
      }),
    ),
  };
}
