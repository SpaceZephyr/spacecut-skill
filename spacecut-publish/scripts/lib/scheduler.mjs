import crypto from 'node:crypto';
import path from 'node:path';
import {
  ABNORMAL_STATES,
  EXIT,
  GLOBAL_ABORT_KINDS,
  MAX_PARALLEL,
  PLATFORM_STATES,
  STEP_ORDER,
  STEP_SUCCESS_STATE,
  isSuccessState,
} from './constants.mjs';
import { ArgError, LockError, RuntimeError } from './errors.mjs';
import { nowIso } from './fs-utils.mjs';
import {
  assertJobId,
  computeJobStatus,
  computeSelectedExitCode,
  createNewJob,
  findJobsWithPlatformState,
  loadJob,
  loadJobSession,
  newPlatformState,
  openJobSession,
} from './job.mjs';
import { jobLockPath, platformLockPath, releaseLock, tryAcquireLock } from './locks.mjs';
import { getContract } from '../platforms/index.mjs';

export async function mapWithConcurrency(items, limit, worker) {
  const results = new Array(items.length);
  let cursor = 0;
  const runner = async () => {
    while (cursor < items.length) {
      const index = cursor;
      cursor += 1;
      results[index] = await worker(items[index], index);
    }
  };
  const workers = [];
  const count = Math.max(1, Math.min(limit || 1, items.length));
  for (let i = 0; i < count; i += 1) workers.push(runner());
  await Promise.all(workers);
  return results;
}

export function generateJobId() {
  const date = new Date();
  const pad = (value) => String(value).padStart(2, '0');
  const stamp = `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
  return `job-${stamp}-${crypto.randomBytes(2).toString('hex')}`;
}

function pushUnique(list, value) {
  if (!Array.isArray(list)) return;
  if (!list.includes(value)) list.push(value);
}

export function nextStepFor(platformState) {
  const completed = new Set(platformState.completedSteps || []);
  for (const step of ['upload', 'prefill', 'cover', 'verify']) {
    if (!completed.has(step)) return step;
  }
  return null;
}

export function buildDriverContext(job, platform, pkgResult) {
  const platformState = job.platforms[platform];
  const plan = pkgResult.platformPlans[platform];
  const contract = plan.contract || getContract(platform);
  const usedLabels = Object.values(job.platforms || {})
    .filter((state) => state && state.platform !== platform && state.pageLabel)
    .map((state) => state.pageLabel);
  return {
    jobId: job.jobId,
    packageSha256: job.packageSha256,
    platform,
    job: structuredClone(job),
    platformState: structuredClone(platformState),
    plan,
    contract,
    usedLabels,
  };
}

function normalizeDriverResult(result) {
  if (!result || typeof result !== 'object') {
    return {
      ok: false,
      state: 'failed',
      needsAgent: false,
      blocker: {
        kind: 'driver',
        code: 'invalid_driver_result',
        message: '驱动返回结果不是对象',
        global: false,
      },
      evidence: {},
    };
  }
  const ok = result.ok === true;
  const state = PLATFORM_STATES.includes(result.state) ? result.state : 'failed';
  return {
    ok,
    state,
    evidence: result.evidence && typeof result.evidence === 'object' ? result.evidence : {},
    blocker: result.blocker && typeof result.blocker === 'object' ? result.blocker : null,
    needsAgent: result.needsAgent === true,
    session: result.session && typeof result.session === 'object' ? result.session : null,
  };
}

export async function callDriver(driver, method, ctx) {
  let raw;
  try {
    raw = await Promise.resolve(driver[method](ctx));
  } catch (error) {
    if (error instanceof RuntimeError) throw error;
    return normalizeDriverResult({
      ok: false,
      state: 'failed',
      needsAgent: false,
      blocker: {
        kind: 'driver',
        code: 'driver_error',
        message: String(error && error.message ? error.message : error),
        global: false,
      },
      evidence: { step: method, platform: ctx.platform, error: String(error && error.message ? error.message : error) },
    });
  }
  return normalizeDriverResult(raw);
}

function normalizeDraft(draft, draftId, url, fallbackTitle) {
  if (draft && typeof draft === 'object' && draft.id) {
    return {
      id: String(draft.id),
      url: draft.url || url || null,
      title: draft.title || fallbackTitle || '',
    };
  }
  if (draftId) {
    return { id: String(draftId), url: url || null, title: fallbackTitle || '' };
  }
  return null;
}

function mergeSession(job, platformState, session) {
  if (!session || typeof session !== 'object') return;
  if (session.taskSpaceId !== null && session.taskSpaceId !== undefined) {
    if (job.taskSpaceId === null || job.taskSpaceId === undefined) {
      job.taskSpaceId = session.taskSpaceId;
    } else if (String(job.taskSpaceId) !== String(session.taskSpaceId)) {
      platformState.lastError = `驱动返回了不同的任务空间 ID：${session.taskSpaceId}`;
    }
  }
  if (session.pageLabel && session.pageLabel !== platformState.pageLabel) {
    platformState.pageLabel = session.pageLabel;
  }
}

async function applyStepResult(session, platform, step, result, pkgResult) {
  const plan = pkgResult.platformPlans[platform];
  const record = await session.saveEvidence(platform, step, {
    ok: result.ok,
    state: result.state,
    blocker: result.blocker || null,
    needsAgent: Boolean(result.needsAgent),
    evidence: result.evidence || {},
  });
  const evidence = result.evidence || {};
  let globalAbort = null;
  await session.mutate((job) => {
    const ps = job.platforms[platform];
    ps.evidence.push(record);
    ps.updatedAt = nowIso();
    mergeSession(job, ps, result.session);

    const blocker = result.blocker || null;
    const isGlobal = Boolean(blocker && GLOBAL_ABORT_KINDS.includes(blocker.kind));
    if (isGlobal) {
      ps.state = ABNORMAL_STATES.includes(result.state) ? result.state : 'blocked';
      ps.blocker = { ...blocker, global: true };
      ps.needsAgent = true;
      ps.failedStep = step;
      ps.blockedAt = step;
      ps.lastError = blocker.message || '全局中止';
      if (!job.abort) {
        job.abort = {
          kind: blocker.kind,
          code: blocker.code || blocker.kind,
          message: blocker.message || '全局中止',
          platform,
          phase: step,
          at: nowIso(),
        };
      }
      globalAbort = job.abort;
      return;
    }

    if (result.ok) {
      if (step === 'upload') {
        const draft = normalizeDraft(evidence.draft, evidence.draftId, evidence.url, plan.title);
        if (!draft) {
          ps.state = 'failed';
          ps.blocker = {
            kind: 'upload',
            code: 'upload_identity_missing',
            message: '上传结果缺少草稿身份，无法继续',
            global: false,
          };
          ps.needsAgent = true;
          ps.failedStep = step;
          ps.blockedAt = step;
          ps.lastError = ps.blocker.message;
          return;
        }
        ps.draft = draft;
        ps.upload = {
          completed: true,
          videoPath: evidence.videoPath || plan.video?.path || null,
          videoSha256: evidence.videoSha256 || null,
          at: nowIso(),
        };
      } else if (step === 'prefill') {
        ps.prefill = {
          title: evidence.title || plan.title,
          descriptionChars: evidence.descriptionChars ?? plan.descriptionChars,
          topics: Array.isArray(evidence.topics) ? evidence.topics : plan.topics,
          at: nowIso(),
        };
      } else if (step === 'cover') {
        const coverEvidence =
          evidence.cover && typeof evidence.cover === 'object' ? evidence.cover : {};
        ps.cover = {
          ratio: coverEvidence.ratio || plan.coverRatio,
          path: coverEvidence.path || plan.coverPath,
          saved: true,
          receipt:
            coverEvidence.receiptId ||
            evidence.receiptId ||
            coverEvidence.marker ||
            null,
          at: nowIso(),
        };
        const draft = normalizeDraft(
          evidence.draft,
          evidence.draftId,
          evidence.url,
          plan.title,
        );
        if (draft && !ps.draft) ps.draft = draft;
      } else if (step === 'verify') {
        ps.verify = {
          ready: true,
          finalControl: evidence.finalControl || null,
          at: nowIso(),
        };
        const draft = normalizeDraft(
          evidence.draft,
          evidence.draftId,
          evidence.url,
          plan.title,
        );
        if (draft) ps.draft = draft;
      } else if (step === 'check') {
        ps.check = {
          loggedIn: evidence.loggedIn !== false,
          uploadCompleted: evidence.uploadCompleted ?? null,
          draftMatches: evidence.draftMatches ?? null,
          prefillCompleted: evidence.prefillCompleted ?? null,
          draftId: evidence.draftId || null,
          at: nowIso(),
        };
      }
      ps.state = STEP_SUCCESS_STATE[step] || (PLATFORM_STATES.includes(result.state) ? result.state : 'failed');
      ps.blocker = null;
      ps.needsAgent = false;
      ps.failedStep = null;
      ps.blockedAt = null;
      ps.lastError = null;
      pushUnique(ps.completedSteps, step);
      return;
    }

    ps.state = ABNORMAL_STATES.includes(result.state) ? result.state : 'failed';
    ps.blocker =
      blocker || {
        kind: 'driver',
        code: 'unknown_failure',
        message: '驱动返回失败但没有说明原因',
        global: false,
      };
    ps.needsAgent = Boolean(result.needsAgent);
    ps.failedStep = step;
    ps.blockedAt = step;
    ps.lastError = ps.blocker.message || '步骤失败';
  });
  return globalAbort;
}

async function inspectReadyPlatform(session, platform, result, pkgResult) {
  const plan = pkgResult.platformPlans[platform];
  const evidence = result.evidence || {};
  if (result.ok && evidence.ready === true) {
    await session.mutate((job) => {
      const ps = job.platforms[platform];
      ps.attempts.inspect += 1;
      ps.updatedAt = nowIso();
      mergeSession(job, ps, result.session);
    });
    return;
  }
  const blocker = result.blocker || null;
  const isGlobal = Boolean(blocker && GLOBAL_ABORT_KINDS.includes(blocker.kind));
  const record = await session.saveEvidence(platform, 'inspect', {
    ok: result.ok,
    state: result.state,
    blocker,
    needsAgent: Boolean(result.needsAgent),
    evidence,
  });
  await session.mutate((job) => {
    const ps = job.platforms[platform];
    ps.attempts.inspect += 1;
    ps.evidence.push(record);
    ps.updatedAt = nowIso();
    mergeSession(job, ps, result.session);
    if (isGlobal) {
      ps.state = ABNORMAL_STATES.includes(result.state) ? result.state : 'blocked';
      ps.blocker = { ...blocker, global: true };
      ps.needsAgent = true;
      ps.failedStep = 'inspect';
      ps.blockedAt = 'inspect';
      ps.lastError = blocker.message || '全局中止';
      if (!job.abort) {
        job.abort = {
          kind: blocker.kind,
          code: blocker.code || blocker.kind,
          message: blocker.message || '全局中止',
          platform,
          phase: 'inspect',
          at: nowIso(),
        };
      }
      return;
    }
    ps.state = 'blocked';
    ps.blocker =
      blocker || {
        kind: 'draft',
        code: 'existing_draft_unverified',
        message: '就绪草稿复核未通过，不会重新创建草稿',
        global: false,
      };
    ps.needsAgent = true;
    ps.failedStep = 'inspect';
    ps.blockedAt = 'inspect';
    ps.lastError = ps.blocker.message;
  });
}

async function adjustResumeAfterCheck(session, platform, checkResult, pkgResult) {
  const plan = pkgResult.platformPlans[platform];
  const evidence = checkResult.evidence || {};
  await session.mutate((job) => {
    const ps = job.platforms[platform];
    if (ps.state !== 'checking') return;
    const completed = new Set(ps.completedSteps || []);

    let uploadReusable = Boolean(
      ps.draft && ps.draft.id && (ps.upload?.completed === true || completed.has('upload')),
    );
    if (evidence.uploadCompleted === false) {
      uploadReusable = false;
    } else if (evidence.uploadCompleted === true) {
      if (!ps.draft || !ps.draft.id) {
        const draft = normalizeDraft(
          evidence.draft,
          evidence.draftId,
          evidence.url,
          plan.title,
        );
        if (draft) ps.draft = draft;
      }
      uploadReusable = Boolean(ps.draft && ps.draft.id);
    }

    if (!uploadReusable) {
      ps.draft = null;
      ps.upload = null;
      ps.prefill = null;
      ps.cover = null;
      ps.verify = null;
      completed.delete('upload');
      completed.delete('prefill');
      completed.delete('cover');
      completed.delete('verify');
    } else {
      completed.add('upload');
      if (!ps.upload || ps.upload.completed !== true) {
        ps.upload = { completed: true, source: 'check', at: nowIso() };
      }
      let prefillReusable = Boolean(ps.prefill && completed.has('prefill'));
      if (evidence.prefillCompleted === false) prefillReusable = false;
      else if (evidence.prefillCompleted === true) prefillReusable = true;
      if (!prefillReusable) {
        ps.prefill = null;
        ps.cover = null;
        ps.verify = null;
        completed.delete('prefill');
        completed.delete('cover');
        completed.delete('verify');
      } else {
        completed.add('prefill');
        if (!ps.prefill) {
          ps.prefill = { title: plan.title, source: 'check', at: nowIso() };
        }
        const coverReusable = Boolean(ps.cover && ps.cover.saved === true && completed.has('cover'));
        if (!coverReusable) {
          ps.cover = null;
          ps.verify = null;
          completed.delete('cover');
          completed.delete('verify');
        } else {
          completed.add('cover');
          const verifyReusable = Boolean(ps.verify && ps.verify.ready === true && completed.has('verify'));
          if (!verifyReusable) {
            ps.verify = null;
            completed.delete('verify');
          }
        }
      }
    }

    ps.completedSteps = STEP_ORDER.filter((step) => completed.has(step));
    if (completed.has('verify') && ps.verify && ps.verify.ready === true) {
      ps.state = 'ready';
    } else {
      ps.state = 'checking';
    }
    ps.updatedAt = nowIso();
  });
}

async function shouldMarkPackageBlocked(session, platform, pkgResult) {
  const blockers = pkgResult.platformBlockers[platform] || [];
  if (blockers.length === 0) return false;
  const record = await session.saveEvidence(platform, 'package', { blockers });
  await session.mutate((job) => {
    const ps = job.platforms[platform];
    ps.state = 'blocked';
    ps.blocker = blockers[0];
    ps.blockers = blockers;
    ps.needsAgent = true;
    ps.failedStep = ps.failedStep || 'package';
    ps.blockedAt = 'package';
    ps.lastError = blockers[0].message;
    ps.evidence.push(record);
    ps.updatedAt = nowIso();
  });
  return true;
}

async function markPlatformLocked(session, platform, failure) {
  const record = await session.saveEvidence(platform, 'lock', {
    holder: failure.holder || null,
    reason: failure.reason || 'lock_busy',
  });
  await session.mutate((job) => {
    const ps = job.platforms[platform];
    ps.state = 'blocked';
    ps.blocker = {
      kind: 'lock',
      code: 'platform_locked',
      message: '平台正在被其他任务操作，当前平台已冻结',
      global: false,
    };
    ps.needsAgent = true;
    ps.failedStep = 'lock';
    ps.blockedAt = 'lock';
    ps.lastError = ps.blocker.message;
    ps.evidence.push(record);
    ps.updatedAt = nowIso();
  });
}

export async function executeRun(options) {
  const {
    stateDir,
    packagePath,
    pkgResult,
    driverName,
    driver,
    lockTtlMs,
    operation: requestedOperation = null,
  } = options;
  const cliSelection = options.selectedPlatforms ? [...options.selectedPlatforms] : null;

  if (requestedOperation && !['new', 'resume', 'repost'].includes(requestedOperation)) {
    throw new ArgError(`不支持的 operation：${requestedOperation}`, 'invalid_operation');
  }

  let jobId = options.jobId || null;
  if (jobId) assertJobId(jobId);
  let existingJob = null;
  if (jobId) {
    try {
      existingJob = loadJob(stateDir, jobId);
    } catch (error) {
      if (error instanceof ArgError && error.code === 'job_not_found') {
        existingJob = null;
      } else {
        throw error;
      }
    }
  }

  let operation = requestedOperation;
  if (!operation) operation = existingJob ? 'resume' : 'new';

  if ((operation === 'new' || operation === 'repost') && existingJob) {
    throw new ArgError(
      `任务已存在，不会覆盖已有任务状态：${jobId}。恢复请使用 --operation resume，重发请使用新 job`,
      'job_exists',
    );
  }
  if (operation === 'resume' && !existingJob) {
    throw new ArgError(`任务不存在，无法恢复：${jobId || '(未提供)'}`, 'job_not_found');
  }
  if (!jobId) jobId = generateJobId();

  let selectedPlatforms;
  if (operation === 'resume') {
    if (existingJob.packageSha256 !== pkgResult.hash) {
      throw new ArgError(
        '恢复任务时内容包哈希不一致。内容已变化，请使用新 job 重新运行。',
        'package_changed',
      );
    }
    if (existingJob.driver !== driverName) {
      throw new ArgError(
        `任务使用 ${existingJob.driver} 驱动，当前 --driver 为 ${driverName}。恢复时请显式保持相同驱动。`,
        'driver_mismatch',
      );
    }
    selectedPlatforms = cliSelection || [...existingJob.selectedPlatforms];
    for (const platform of selectedPlatforms) {
      if (!existingJob.selectedPlatforms.includes(platform)) {
        throw new ArgError(`平台不在该任务的平台列表中：${platform}`, 'platform_not_in_job');
      }
    }
  } else {
    selectedPlatforms = cliSelection || [...pkgResult.selectedPlatforms];
    if (selectedPlatforms.length === 0) {
      throw new ArgError('至少选择一个平台', 'no_platforms');
    }
    for (const platform of selectedPlatforms) {
      if (!pkgResult.selectedPlatforms.includes(platform)) {
        throw new ArgError(`平台不在内容包 platforms 中：${platform}`, 'platform_not_in_package');
      }
    }
    for (const platform of selectedPlatforms) {
      const published = findJobsWithPlatformState(stateDir, pkgResult.hash, platform, [
        'published',
      ]);
      if (published.length > 0) {
        throw new ArgError(
          `平台 ${platform} 对应当前内容已发布，永不重跑`,
          'published_platform_never_rerun',
        );
      }
      if (operation === 'new') {
        const ready = findJobsWithPlatformState(stateDir, pkgResult.hash, platform, ['ready']);
        if (ready.length > 0) {
          throw new ArgError(
            `平台 ${platform} 已有就绪草稿；如需重发，请使用新 job 并显式 --operation repost`,
            'repost_required',
          );
        }
      }
    }
  }

  const jobLock = tryAcquireLock(jobLockPath(stateDir, jobId), {
    kind: 'job',
    id: jobId,
    ttlMs: lockTtlMs,
  });
  if (!jobLock.acquired) {
    throw new LockError(
      `任务锁被占用，无法同时运行同一任务：${jobId}`,
      'job_locked',
      { holder: jobLock.holder || null, reason: jobLock.reason },
    );
  }
  const heldLocks = [jobLock.handle];

  try {
    const session =
      operation === 'resume'
        ? loadJobSession(stateDir, jobId)
        : createNewJob({
            stateDir,
            jobId,
            driver: driverName,
            packagePath,
            packageSha256: pkgResult.hash,
            selectedPlatforms,
            operation,
          });

    const platformLockFailures = new Map();
    for (const platform of [...selectedPlatforms].sort()) {
      const ps = session.job.platforms[platform];
      if (ps && (ps.state === 'published' || ps.state === 'unconfirmed')) continue;
      const acquired = tryAcquireLock(platformLockPath(stateDir, platform), {
        kind: 'platform',
        id: platform,
        ttlMs: lockTtlMs,
      });
      if (acquired.acquired) heldLocks.push(acquired.handle);
      else platformLockFailures.set(platform, acquired);
    }

    await session.mutate((job) => {
      job.abort = null;
      job.status = 'running';
      for (const platform of job.selectedPlatforms) {
        if (!job.platforms[platform]) job.platforms[platform] = newPlatformState(platform);
      }
    });

    // 包级阻塞与平台锁阻塞先冻结对应平台
    const activeCandidates = [];
    for (const platform of selectedPlatforms) {
      const ps = session.job.platforms[platform];
      if (!ps) continue;
      if (ps.state === 'published' || ps.state === 'unconfirmed' || ps.state === 'ready') {
        continue;
      }
      const blocked = await shouldMarkPackageBlocked(session, platform, pkgResult);
      if (blocked) continue;
      if (platformLockFailures.has(platform)) {
        await markPlatformLocked(session, platform, platformLockFailures.get(platform));
        continue;
      }
      activeCandidates.push(platform);
    }

    // 已 ready 的平台只读复核，拒绝再次创建草稿
    const readyPlatforms = selectedPlatforms.filter((platform) => {
      const ps = session.job.platforms[platform];
      return ps && ps.state === 'ready' && !platformLockFailures.has(platform);
    });
    if (readyPlatforms.length > 0 && !session.job.abort) {
      const results = await mapWithConcurrency(readyPlatforms, MAX_PARALLEL, async (platform) => {
        const ctx = buildDriverContext(session.job, platform, pkgResult);
        const result = await callDriver(driver, 'inspect', ctx);
        return { platform, result };
      });
      for (const { platform, result } of results) {
        await inspectReadyPlatform(session, platform, result, pkgResult);
      }
    }

    let resumedWork = activeCandidates;
    if (resumedWork.length > 0 && !session.job.abort) {
      await session.mutate((job) => {
        for (const platform of resumedWork) {
          const ps = job.platforms[platform];
          ps.state = 'checking';
          ps.attempts.check += 1;
          ps.updatedAt = nowIso();
        }
      });
      const checkResults = await mapWithConcurrency(resumedWork, MAX_PARALLEL, async (platform) => {
        const ctx = buildDriverContext(session.job, platform, pkgResult);
        const result = await callDriver(driver, 'check', ctx);
        return { platform, result };
      });
      for (const { platform, result } of checkResults) {
        await applyStepResult(session, platform, 'check', result, pkgResult);
      }
      if (!session.job.abort) {
        for (const { platform, result } of checkResults) {
          if (!result.ok) continue;
          const ps = session.job.platforms[platform];
          if (ps && ps.state === 'checking') {
            await adjustResumeAfterCheck(session, platform, result, pkgResult);
          }
        }
      }
      resumedWork = resumedWork.filter((platform) => {
        const ps = session.job.platforms[platform];
        return ps && ps.state === 'checking';
      });
    } else {
      resumedWork = [];
    }

    // 阶段 2：并行上传原视频
    if (!session.job.abort) {
      const targets = resumedWork.filter(
        (platform) => nextStepFor(session.job.platforms[platform]) === 'upload',
      );
      if (targets.length > 0) {
        await session.mutate((job) => {
          for (const platform of targets) {
            const ps = job.platforms[platform];
            ps.state = 'uploading';
            ps.attempts.upload += 1;
            ps.updatedAt = nowIso();
          }
        });
        const results = await mapWithConcurrency(targets, MAX_PARALLEL, async (platform) => {
          const ctx = buildDriverContext(session.job, platform, pkgResult);
          const result = await callDriver(driver, 'upload', ctx);
          return { platform, result };
        });
        for (const { platform, result } of results) {
          await applyStepResult(session, platform, 'upload', result, pkgResult);
        }
      }
    }

    // 阶段 3：串行 UI 队列填写标题、描述、话题
    if (!session.job.abort) {
      const targets = resumedWork.filter(
        (platform) => nextStepFor(session.job.platforms[platform]) === 'prefill',
      );
      for (const platform of targets) {
        if (session.job.abort) break;
        const current = session.job.platforms[platform];
        if (!current || nextStepFor(current) !== 'prefill') continue;
        await session.mutate((job) => {
          const ps = job.platforms[platform];
          ps.state = 'prefilling';
          ps.attempts.prefill += 1;
          ps.updatedAt = nowIso();
        });
        const ctx = buildDriverContext(session.job, platform, pkgResult);
        const result = await callDriver(driver, 'prefill', ctx);
        await applyStepResult(session, platform, 'prefill', result, pkgResult);
      }
    }

    // 阶段 4：逐平台提交封面并等待保存结果
    if (!session.job.abort) {
      const targets = resumedWork.filter(
        (platform) => nextStepFor(session.job.platforms[platform]) === 'cover',
      );
      for (const platform of targets) {
        if (session.job.abort) break;
        const current = session.job.platforms[platform];
        if (!current || nextStepFor(current) !== 'cover') continue;
        await session.mutate((job) => {
          const ps = job.platforms[platform];
          ps.state = 'cover';
          ps.attempts.cover += 1;
          ps.updatedAt = nowIso();
        });
        const ctx = buildDriverContext(session.job, platform, pkgResult);
        const result = await callDriver(driver, 'setCover', ctx);
        await applyStepResult(session, platform, 'cover', result, pkgResult);
      }
    }

    // 阶段 5：逐平台独立验收并收集证据
    if (!session.job.abort) {
      const targets = resumedWork.filter(
        (platform) => nextStepFor(session.job.platforms[platform]) === 'verify',
      );
      if (targets.length > 0) {
        await session.mutate((job) => {
          for (const platform of targets) {
            const ps = job.platforms[platform];
            ps.state = 'verifying';
            ps.attempts.verify += 1;
            ps.updatedAt = nowIso();
          }
        });
        const results = await mapWithConcurrency(targets, MAX_PARALLEL, async (platform) => {
          const ctx = buildDriverContext(session.job, platform, pkgResult);
          const result = await callDriver(driver, 'verify', ctx);
          return { platform, result };
        });
        for (const { platform, result } of results) {
          await applyStepResult(session, platform, 'verify', result, pkgResult);
        }
      }
    }

    await session.mutate((job) => {
      job.status = computeJobStatus(job);
      job.updatedAt = nowIso();
    });

    const exitCode = computeSelectedExitCode(session.job, selectedPlatforms);
    return {
      job: session.job,
      exitCode,
      operation,
      selectedPlatforms,
      jobId,
    };
  } finally {
    for (let index = heldLocks.length - 1; index >= 0; index -= 1) {
      releaseLock(heldLocks[index]);
    }
  }
}

export async function inspectJob(options) {
  const {
    stateDir,
    jobId,
    pkgResult,
    driverName,
    driver,
    lockTtlMs,
  } = options;
  assertJobId(jobId);
  const job = loadJob(stateDir, jobId);
  if (job.driver !== driverName) {
    throw new ArgError(
      `任务使用 ${job.driver} 驱动，当前 --driver 为 ${driverName}。复核时请显式保持相同驱动。`,
      'driver_mismatch',
    );
  }
  if (job.packageSha256 !== pkgResult.hash) {
    throw new ArgError('任务绑定的内容包与当前内容包哈希不一致', 'package_changed');
  }
  const selected = options.selectedPlatforms
    ? [...options.selectedPlatforms]
    : [...job.selectedPlatforms];
  if (selected.length === 0) {
    throw new ArgError('至少选择一个平台', 'no_platforms');
  }
  for (const platform of selected) {
    if (!job.selectedPlatforms.includes(platform)) {
      throw new ArgError(`平台不在该任务的平台列表中：${platform}`, 'platform_not_in_job');
    }
  }

  const jobLock = tryAcquireLock(jobLockPath(stateDir, jobId), {
    kind: 'job',
    id: jobId,
    ttlMs: lockTtlMs,
  });
  if (!jobLock.acquired) {
    throw new LockError(`任务锁被占用，无法同时复核同一任务：${jobId}`, 'job_locked', {
      holder: jobLock.holder || null,
      reason: jobLock.reason,
    });
  }
  const heldLocks = [jobLock.handle];
  try {
    const lockFailures = new Map();
    for (const platform of [...selected].sort()) {
      const acquired = tryAcquireLock(platformLockPath(stateDir, platform), {
        kind: 'platform',
        id: platform,
        ttlMs: lockTtlMs,
      });
      if (acquired.acquired) heldLocks.push(acquired.handle);
      else lockFailures.set(platform, acquired);
    }

    const results = await mapWithConcurrency(selected, MAX_PARALLEL, async (platform) => {
      const ps = job.platforms[platform];
      if (lockFailures.has(platform)) {
        const failure = lockFailures.get(platform);
        return {
          platform,
          result: {
            ok: false,
            state: ps?.state || 'pending',
            needsAgent: true,
            blocker: {
              kind: 'lock',
              code: 'platform_locked',
              message: '平台正在被其他任务操作，无法复核',
              global: false,
            },
            evidence: {
              step: 'inspect',
              platform,
              ready: false,
              draftMatches: false,
              finalControlVisible: false,
              holder: failure.holder || null,
            },
          },
        };
      }
      const ctx = buildDriverContext(job, platform, pkgResult);
      const result = await callDriver(driver, 'inspect', ctx);
      return { platform, result };
    });

    let successCount = 0;
    let globalAbort = false;
    for (const item of results) {
      const result = item.result;
      if (result.blocker && GLOBAL_ABORT_KINDS.includes(result.blocker.kind)) {
        globalAbort = true;
      }
      const successful =
        result.ok &&
        (result.state === 'ready' ||
          result.state === 'published' ||
          (result.evidence && result.evidence.published === true && result.ok));
      if (successful) successCount += 1;
    }
    let exitCode;
    if (globalAbort || job.abort) exitCode = EXIT.NOT_READY;
    else if (selected.length > 0 && successCount === selected.length) exitCode = EXIT.OK;
    else if (successCount > 0) exitCode = EXIT.PARTIAL;
    else exitCode = EXIT.NOT_READY;

    return { job, selectedPlatforms: selected, results, exitCode };
  } finally {
    for (let index = heldLocks.length - 1; index >= 0; index -= 1) {
      releaseLock(heldLocks[index]);
    }
  }
}

export function isSelectedPlatformSuccessful(job, selectedPlatforms) {
  return selectedPlatforms.every((platform) => {
    const state = job.platforms?.[platform]?.state;
    return isSuccessState(state);
  });
}
