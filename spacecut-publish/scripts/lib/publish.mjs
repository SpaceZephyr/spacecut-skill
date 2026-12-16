import {
  ABNORMAL_STATES,
  EXIT,
  GLOBAL_ABORT_KINDS,
  MAX_PARALLEL,
  PLATFORM_IDS,
} from './constants.mjs';
import { ArgError, LockError } from './errors.mjs';
import { nowIso } from './fs-utils.mjs';
import {
  assertJobId,
  computeJobStatus,
  loadJob,
  loadJobSession,
} from './job.mjs';
import { jobLockPath, platformLockPath, releaseLock, tryAcquireLock } from './locks.mjs';
import {
  buildDriverContext,
  callDriver,
  mapWithConcurrency,
} from './scheduler.mjs';

function normalizePlatforms(platforms) {
  if (!Array.isArray(platforms) || platforms.length === 0) {
    throw new ArgError('confirm-publish 必须通过 --platforms 指定至少一个平台', 'no_platforms');
  }
  const out = [];
  for (const platform of platforms) {
    if (!PLATFORM_IDS.includes(platform)) {
      throw new ArgError(`未知平台：${platform}`, 'invalid_platform');
    }
    if (!out.includes(platform)) out.push(platform);
  }
  return out;
}

export function expectedConfirmPhrase(jobId, platforms) {
  return `发布 ${jobId} ${platforms.join(',')}`;
}

function verifyInspectForTarget(platform, ps, inspectResult) {
  const reasons = [];
  if (!ps || ps.state !== 'ready') {
    reasons.push({
      code: 'not_ready',
      message: `平台当前状态为 ${ps ? ps.state : '未知'}，不是 ready`,
    });
    return { reasons, observed: inspectResult };
  }
  if (ps.publish && ps.publish.state === 'in_progress') {
    reasons.push({
      code: 'publish_in_progress',
      message: '上次发布点击处于未确认状态，不会再次点击',
    });
    return { reasons, observed: inspectResult };
  }
  if (!inspectResult || !inspectResult.ok) {
    reasons.push({
      code: inspectResult?.blocker?.code || 'inspect_failed',
      message: inspectResult?.blocker?.message || '重新 inspect 未通过',
    });
  }
  const evidence = inspectResult?.evidence || {};
  if (inspectResult?.state !== 'ready' && !evidence.published) {
    reasons.push({
      code: 'observed_not_ready',
      message: `inspect 返回状态 ${inspectResult?.state || '未知'}，不是 ready`,
    });
  }
  if (evidence.ready !== true) {
    reasons.push({ code: 'page_not_ready', message: '页面未处于可发布草稿状态' });
  }
  if (evidence.draftMatches !== true) {
    reasons.push({ code: 'draft_identity_mismatch', message: '页面草稿身份与任务记录不一致' });
  }
  if (evidence.finalControlVisible !== true) {
    reasons.push({ code: 'final_control_not_visible', message: '最终发布控件不可见' });
  }
  const observedDraft = evidence.draft || null;
  if (!ps.draft || !ps.draft.id) {
    reasons.push({ code: 'stored_draft_missing', message: '任务记录缺少草稿身份' });
  } else if (!observedDraft || observedDraft.id !== ps.draft.id) {
    reasons.push({ code: 'draft_identity_mismatch', message: '页面草稿 ID 与任务记录不一致' });
  } else if (ps.draft.title && observedDraft.title && observedDraft.title !== ps.draft.title) {
    reasons.push({ code: 'draft_title_mismatch', message: '页面草稿标题与任务记录不一致' });
  }
  return { reasons, observed: inspectResult };
}

async function applyPublishResult(session, platform, result, pkgResult) {
  const plan = pkgResult.platformPlans[platform];
  const evidence = result.evidence || {};
  const record = await session.saveEvidence(platform, 'finalPublish', {
    ok: result.ok,
    state: result.state,
    blocker: result.blocker || null,
    needsAgent: Boolean(result.needsAgent),
    evidence,
  });
  let globalAbort = null;
  await session.mutate((job) => {
    const ps = job.platforms[platform];
    ps.evidence.push(record);
    ps.updatedAt = nowIso();
    if (result.session && typeof result.session === 'object') {
      if (result.session.taskSpaceId !== null && result.session.taskSpaceId !== undefined) {
        if (job.taskSpaceId === null || job.taskSpaceId === undefined) {
          job.taskSpaceId = result.session.taskSpaceId;
        }
      }
      if (result.session.pageLabel) ps.pageLabel = result.session.pageLabel;
    }
    const blocker = result.blocker || null;
    const isGlobal = Boolean(blocker && GLOBAL_ABORT_KINDS.includes(blocker.kind));
    if (isGlobal) {
      ps.state = ABNORMAL_STATES.includes(result.state) ? result.state : 'blocked';
      ps.blocker = { ...blocker, global: true };
      ps.needsAgent = true;
      ps.failedStep = 'finalPublish';
      ps.blockedAt = 'finalPublish';
      ps.lastError = blocker.message || '全局中止';
      ps.publish = {
        state: 'aborted',
        at: nowIso(),
        clicked: Boolean(evidence.clicked),
        message: ps.lastError,
      };
      if (!job.abort) {
        job.abort = {
          kind: blocker.kind,
          code: blocker.code || blocker.kind,
          message: blocker.message || '全局中止',
          platform,
          phase: 'finalPublish',
          at: nowIso(),
        };
      }
      globalAbort = job.abort;
      return;
    }

    const hasVerifiableEvidence = Boolean(
      result.ok &&
        result.state === 'published' &&
        (evidence.url || evidence.workId || evidence.successMarker),
    );
    if (hasVerifiableEvidence) {
      ps.state = 'published';
      ps.blocker = null;
      ps.needsAgent = false;
      ps.failedStep = null;
      ps.blockedAt = null;
      ps.lastError = null;
      ps.publish = {
        state: 'published',
        at: nowIso(),
        url: evidence.url || null,
        workId: evidence.workId || null,
        verified: true,
        successMarker: evidence.successMarker || null,
        finalControlText: evidence.finalControlText || null,
        title: evidence.title || plan.title,
      };
      return;
    }

    if (result.state === 'unconfirmed' || (result.ok && result.state === 'published')) {
      const publishBlocker = blocker || {
        kind: 'unconfirmed',
        code: 'publish_unconfirmed',
        message: '发布结果未确认',
        global: false,
      };
      ps.state = 'unconfirmed';
      ps.blocker = publishBlocker;
      ps.needsAgent = true;
      ps.failedStep = 'finalPublish';
      ps.blockedAt = 'finalPublish';
      ps.lastError = publishBlocker.message || '发布结果未确认';
      ps.publish = {
        state: 'unconfirmed',
        at: nowIso(),
        clicked: Boolean(evidence.clicked),
        url: evidence.url || null,
        message: ps.lastError,
      };
      return;
    }

    ps.state = ABNORMAL_STATES.includes(result.state) ? result.state : 'failed';
    ps.blocker =
      blocker || {
        kind: 'publish',
        code: 'publish_failed',
        message: '最终发布步骤失败',
        global: false,
      };
    ps.needsAgent = Boolean(result.needsAgent);
    ps.failedStep = 'finalPublish';
    ps.blockedAt = 'finalPublish';
    ps.lastError = ps.blocker.message || '最终发布失败';
    ps.publish = {
      state: 'failed',
      at: nowIso(),
      clicked: Boolean(evidence.clicked),
      url: evidence.url || null,
      message: ps.lastError,
    };
  });
  return globalAbort;
}

export async function confirmPublish(options) {
  const {
    stateDir,
    jobId,
    pkgResult,
    driverName,
    driver,
    lockTtlMs,
  } = options;
  assertJobId(jobId);
  const platforms = normalizePlatforms(options.platforms);
  const confirm =
    typeof options.confirm === 'string' ? options.confirm.trim() : '';
  if (!confirm) {
    throw new ArgError(
      `缺少最终确认短语。必须精确提供：${expectedConfirmPhrase(jobId, platforms)}`,
      'confirm_required',
    );
  }
  const expected = expectedConfirmPhrase(jobId, platforms);
  if (confirm !== expected) {
    throw new ArgError(`最终确认短语不匹配。需要精确提供：${expected}`, 'confirm_mismatch');
  }

  const existing = loadJob(stateDir, jobId);
  if (existing.driver !== driverName) {
    throw new ArgError(
      `任务使用 ${existing.driver} 驱动，当前 --driver 为 ${driverName}。最终发布请显式保持相同驱动。`,
      'driver_mismatch',
    );
  }
  if (existing.packageSha256 !== pkgResult.hash) {
    throw new ArgError('任务绑定的内容包与当前内容包哈希不一致', 'package_changed');
  }
  for (const platform of platforms) {
    if (!existing.selectedPlatforms.includes(platform)) {
      throw new ArgError(`平台不在该任务的平台列表中：${platform}`, 'platform_not_in_job');
    }
    if (!existing.platforms[platform]) {
      throw new ArgError(`任务缺少平台状态：${platform}`, 'platform_state_missing');
    }
  }

  const jobLock = tryAcquireLock(jobLockPath(stateDir, jobId), {
    kind: 'job',
    id: jobId,
    ttlMs: lockTtlMs,
  });
  if (!jobLock.acquired) {
    throw new LockError(`任务锁被占用，无法执行最终发布：${jobId}`, 'job_locked', {
      holder: jobLock.holder || null,
      reason: jobLock.reason,
    });
  }
  const heldLocks = [jobLock.handle];

  try {
    const lockFailures = new Map();
    for (const platform of [...platforms].sort()) {
      const acquired = tryAcquireLock(platformLockPath(stateDir, platform), {
        kind: 'platform',
        id: platform,
        ttlMs: lockTtlMs,
      });
      if (acquired.acquired) heldLocks.push(acquired.handle);
      else lockFailures.set(platform, acquired);
    }

    const session = loadJobSession(stateDir, jobId);
    const job = session.job;

    if (lockFailures.size > 0) {
      return {
        refused: true,
        exitCode: EXIT.NOT_READY,
        job,
        selectedPlatforms: platforms,
        reason: 'platform_locked',
        guards: [...lockFailures.entries()].map(([platform, failure]) => ({
          platform,
          reasons: [
            {
              code: 'platform_locked',
              message: `平台正在被其他任务操作，无法执行最终发布`,
            },
          ],
          holder: failure.holder || null,
        })),
        targets: [],
      };
    }

    // 先对全部目标平台重新 inspect，全部通过后才允许点击最终控件
    const inspectResults = await mapWithConcurrency(platforms, MAX_PARALLEL, async (platform) => {
      const ps = job.platforms[platform];
      if (!ps || ps.state !== 'ready') {
        return { platform, result: null };
      }
      const ctx = buildDriverContext(job, platform, pkgResult);
      const result = await callDriver(driver, 'inspect', ctx);
      return { platform, result };
    });

    const guards = [];
    let guardFailed = false;
    for (const item of inspectResults) {
      const ps = job.platforms[item.platform];
      const checked = verifyInspectForTarget(item.platform, ps, item.result);
      if (checked.reasons.length > 0) guardFailed = true;
      guards.push({
        platform: item.platform,
        reasons: checked.reasons,
        inspectResult: item.result,
      });
    }
    if (guardFailed) {
      return {
        refused: true,
        exitCode: EXIT.NOT_READY,
        job,
        selectedPlatforms: platforms,
        reason: 'guard_failed',
        guards,
        targets: [],
      };
    }

    const targets = [];
    for (const platform of platforms) {
      if (job.abort) break;
      await session.mutate((currentJob) => {
        const ps = currentJob.platforms[platform];
        ps.attempts.publish += 1;
        ps.publish = { state: 'in_progress', at: nowIso() };
        ps.updatedAt = nowIso();
      });
      const ctx = buildDriverContext(session.job, platform, pkgResult);
      const result = await callDriver(driver, 'finalPublish', ctx);
      await applyPublishResult(session, platform, result, pkgResult);
      const state = session.job.platforms[platform];
      targets.push({
        platform,
        state: state.state,
        publish: state.publish,
        blocker: state.blocker || null,
      });
    }

    await session.mutate((currentJob) => {
      currentJob.status = computeJobStatus(currentJob);
      currentJob.updatedAt = nowIso();
    });

    let exitCode;
    if (session.job.abort) {
      exitCode = EXIT.NOT_READY;
    } else {
      const publishedCount = platforms.filter(
        (platform) => session.job.platforms[platform]?.state === 'published',
      ).length;
      if (publishedCount === platforms.length) exitCode = EXIT.OK;
      else if (publishedCount > 0) exitCode = EXIT.PARTIAL;
      else exitCode = EXIT.NOT_READY;
    }

    return {
      refused: false,
      exitCode,
      job: session.job,
      selectedPlatforms: platforms,
      guards,
      targets,
    };
  } finally {
    for (let index = heldLocks.length - 1; index >= 0; index -= 1) {
      releaseLock(heldLocks[index]);
    }
  }
}
