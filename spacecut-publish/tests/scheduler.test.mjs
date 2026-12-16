import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { validatePackage } from '../scripts/lib/package.mjs';
import { executeRun } from '../scripts/lib/scheduler.mjs';
import { createMockDriver, normalizeScenario } from '../scripts/lib/mock-driver.mjs';
import { createNewJob, loadJobSession } from '../scripts/lib/job.mjs';
import {
  jobLockPath,
  platformLockPath,
  releaseLock,
  tryAcquireLock,
} from '../scripts/lib/locks.mjs';
import { ArgError, LockError } from '../scripts/lib/errors.mjs';
import { PLATFORM_IDS } from '../scripts/lib/constants.mjs';
import { runCleanup } from '../scripts/lib/cleanup.mjs';
import { makeDraft, makeTempDir } from './helpers.mjs';

const fakeProbe = async () => ({
  mode: 'ffprobe',
  width: 192,
  height: 1080,
  duration: 12.5,
  codec: 'h264',
});

async function makePkg(t, overrides = {}) {
  const dir = makeTempDir(t);
  const draft = makeDraft(dir, overrides);
  const pkgResult = await validatePackage(draft, { probeVideo: fakeProbe });
  return {
    dir,
    draft,
    pkgResult,
    stateDir: path.join(dir, 'state'),
    packagePath: path.join(dir, 'package.json'),
  };
}

function executeMock(pkg, options = {}) {
  return executeRun({
    stateDir: pkg.stateDir,
    packagePath: pkg.packagePath,
    pkgResult: pkg.pkgResult,
    selectedPlatforms: options.selectedPlatforms || null,
    jobId: options.jobId || null,
    operation: options.operation ?? null,
    driverName: 'mock',
    driver: createMockDriver(options.scenario || {}),
  });
}

function readyPlatforms(job) {
  return PLATFORM_IDS.filter((platform) => job.platforms[platform].state === 'ready');
}

test('mock 四平台全部就绪，任务与证据持久化', async (t) => {
  const pkg = await makePkg(t);
  const result = await executeMock(pkg, { jobId: 'job-all', operation: 'new' });
  assert.equal(result.exitCode, 0);
  assert.equal(result.job.status, 'complete');
  assert.deepEqual(readyPlatforms(result.job), PLATFORM_IDS);
  for (const platform of PLATFORM_IDS) {
    const ps = result.job.platforms[platform];
    assert.equal(ps.state, 'ready');
    assert.ok(ps.draft && ps.draft.id);
    assert.equal(ps.upload.completed, true);
    assert.equal(ps.prefill.title, pkg.draft.title);
    assert.equal(ps.cover.saved, true);
    assert.ok(ps.cover.receipt);
    assert.equal(ps.verify.ready, true);
    for (const step of ['check', 'upload', 'prefill', 'cover', 'verify']) {
      assert.ok(ps.completedSteps.includes(step), `${platform} 缺少步骤 ${step}`);
    }
    assert.ok(ps.evidence.length >= 5);
  }
  const jobFile = path.join(pkg.stateDir, 'jobs', 'job-all', 'job.json');
  assert.ok(fs.existsSync(jobFile));
  const disk = JSON.parse(fs.readFileSync(jobFile, 'utf8'));
  assert.equal(disk.status, 'complete');
  assert.equal(disk.platforms.xiaohongshu.state, 'ready');
  const evidenceFile = path.join(
    pkg.stateDir,
    'jobs',
    'job-all',
    result.job.platforms.xiaohongshu.evidence[0].file,
  );
  assert.ok(fs.existsSync(evidenceFile));
  const evidenceContent = JSON.parse(fs.readFileSync(evidenceFile, 'utf8'));
  assert.equal(evidenceContent.jobId, 'job-all');
  assert.equal(evidenceContent.step, 'check');
});

test('已 ready 的平台重跑只复核，不重建草稿', async (t) => {
  const pkg = await makePkg(t);
  const first = await executeMock(pkg, { jobId: 'job-ready-rerun', operation: 'new' });
  assert.equal(first.exitCode, 0);
  const drafts = Object.fromEntries(
    PLATFORM_IDS.map((platform) => [platform, first.job.platforms[platform].draft.id]),
  );
  const uploadAttempts = Object.fromEntries(
    PLATFORM_IDS.map((platform) => [platform, first.job.platforms[platform].attempts.upload]),
  );
  const second = await executeMock(pkg, { jobId: 'job-ready-rerun', operation: null });
  assert.equal(second.exitCode, 0);
  assert.equal(second.job.status, 'complete');
  for (const platform of PLATFORM_IDS) {
    const ps = second.job.platforms[platform];
    assert.equal(ps.state, 'ready');
    assert.equal(ps.draft.id, drafts[platform]);
    assert.equal(ps.attempts.upload, uploadAttempts[platform]);
    assert.equal(ps.attempts.prefill, 1);
    assert.equal(ps.attempts.cover, 1);
    assert.equal(ps.attempts.verify, 1);
    assert.equal(ps.attempts.inspect, 1);
  }
});

test('单平台 blocker 只冻结该平台，其他平台就绪，恢复后全部就绪', async (t) => {
  const pkg = await makePkg(t);
  const first = await executeMock(pkg, {
    jobId: 'job-isolate',
    operation: 'new',
    scenario: { platforms: { bilibili: { blocker: 'risk_control', blockerAt: 'upload' } } },
  });
  assert.equal(first.exitCode, 10);
  assert.equal(first.job.status, 'partial');
  assert.equal(first.job.platforms.bilibili.state, 'blocked');
  assert.equal(first.job.platforms.bilibili.blocker.code, 'risk_control');
  assert.equal(first.job.platforms.bilibili.needsAgent, true);
  assert.equal(first.job.platforms.bilibili.draft, null);
  for (const platform of ['xiaohongshu', 'douyin', 'wechat-channels']) {
    assert.equal(first.job.platforms[platform].state, 'ready');
  }
  const readyDraftBefore = first.job.platforms.xiaohongshu.draft.id;
  const readyUploadAttempts = first.job.platforms.xiaohongshu.attempts.upload;

  const second = await executeMock(pkg, {
    jobId: 'job-isolate',
    operation: 'resume',
    scenario: {},
  });
  assert.equal(second.exitCode, 0);
  assert.equal(second.job.status, 'complete');
  assert.deepEqual(readyPlatforms(second.job), PLATFORM_IDS);
  assert.equal(second.job.platforms.xiaohongshu.draft.id, readyDraftBefore);
  assert.equal(second.job.platforms.xiaohongshu.attempts.upload, readyUploadAttempts);
  assert.ok(second.job.platforms.bilibili.draft.id);
});

test('上传失败与未登录只阻塞对应平台', async (t) => {
  const uploadPkg = await makePkg(t);
  const uploadFail = await executeMock(uploadPkg, {
    jobId: 'job-upload-fail',
    operation: 'new',
    scenario: { platforms: { douyin: { upload: 'fail' } } },
  });
  assert.equal(uploadFail.exitCode, 10);
  assert.equal(uploadFail.job.platforms.douyin.state, 'failed');
  assert.equal(uploadFail.job.platforms.douyin.blocker.kind, 'upload');
  assert.equal(uploadFail.job.platforms.douyin.draft, null);
  for (const platform of ['xiaohongshu', 'bilibili', 'wechat-channels']) {
    assert.equal(uploadFail.job.platforms[platform].state, 'ready');
  }

  const loginPkg = await makePkg(t);
  const loggedOut = await executeMock(loginPkg, {
    jobId: 'job-login',
    operation: 'new',
    scenario: { platforms: { xiaohongshu: { login: 'logged-out' } } },
  });
  assert.equal(loggedOut.exitCode, 10);
  assert.equal(loggedOut.job.platforms.xiaohongshu.state, 'needs_user');
  assert.equal(loggedOut.job.platforms.xiaohongshu.blocker.kind, 'login');
  for (const platform of ['douyin', 'bilibili', 'wechat-channels']) {
    assert.equal(loggedOut.job.platforms[platform].state, 'ready');
  }
  const otherAttempts = loggedOut.job.platforms.douyin.attempts.upload;
  const resumed = await executeMock(loginPkg, {
    jobId: 'job-login',
    operation: 'resume',
    scenario: {},
  });
  assert.equal(resumed.exitCode, 0);
  assert.deepEqual(readyPlatforms(resumed.job), PLATFORM_IDS);
  assert.equal(resumed.job.platforms.douyin.attempts.upload, otherAttempts);
  assert.equal(resumed.job.platforms.xiaohongshu.attempts.upload, 1);
});

test('封面缺失冻结对应平台，恢复时复用上传和填写进度', async (t) => {
  const pkg = await makePkg(t);
  const first = await executeMock(pkg, {
    jobId: 'job-cover-missing',
    operation: 'new',
    scenario: { platforms: { 'wechat-channels': { cover: 'missing' } } },
  });
  assert.equal(first.exitCode, 10);
  const wechat = first.job.platforms['wechat-channels'];
  assert.equal(wechat.state, 'blocked');
  assert.equal(wechat.blocker.code, 'cover_missing');
  assert.equal(wechat.completedSteps.includes('upload'), true);
  assert.equal(wechat.completedSteps.includes('prefill'), true);
  assert.equal(wechat.completedSteps.includes('cover'), false);
  assert.equal(wechat.attempts.upload, 1);
  assert.equal(wechat.attempts.prefill, 1);
  assert.equal(wechat.attempts.cover, 1);
  for (const platform of ['xiaohongshu', 'douyin', 'bilibili']) {
    assert.equal(first.job.platforms[platform].state, 'ready');
  }

  const second = await executeMock(pkg, {
    jobId: 'job-cover-missing',
    operation: 'resume',
    scenario: {},
  });
  assert.equal(second.exitCode, 0);
  const wechatAfter = second.job.platforms['wechat-channels'];
  assert.equal(wechatAfter.state, 'ready');
  assert.equal(wechatAfter.attempts.upload, 1);
  assert.equal(wechatAfter.attempts.prefill, 1);
  assert.equal(wechatAfter.attempts.cover, 2);
  assert.equal(wechatAfter.verify.ready, true);
});

test('用户接管触发全局中止，已 ready 平台不回退，恢复后继续', async (t) => {
  const pkg = await makePkg(t);
  const first = await executeMock(pkg, {
    jobId: 'job-handoff',
    operation: 'new',
    scenario: { userHandoff: { phase: 'check', platform: 'xiaohongshu' } },
  });
  assert.equal(first.exitCode, 20);
  assert.equal(first.job.status, 'aborted');
  assert.ok(first.job.abort);
  assert.equal(first.job.abort.kind, 'user_handoff');
  assert.equal(first.job.platforms.xiaohongshu.state, 'needs_user');
  assert.equal(first.job.platforms.xiaohongshu.blocker.global, true);
  for (const platform of PLATFORM_IDS) {
    assert.equal(first.job.platforms[platform].attempts.upload, 0);
    assert.notEqual(first.job.platforms[platform].state, 'ready');
  }
  assert.equal(first.job.platforms.douyin.state, 'checking');

  const second = await executeMock(pkg, {
    jobId: 'job-handoff',
    operation: 'resume',
    scenario: {},
  });
  assert.equal(second.exitCode, 0);
  assert.equal(second.job.abort, null);
  assert.deepEqual(readyPlatforms(second.job), PLATFORM_IDS);
  for (const platform of PLATFORM_IDS) {
    assert.equal(second.job.platforms[platform].attempts.upload, 1);
  }
});

test('输入通道损坏在串行填写阶段停止整个任务，恢复时复用上传', async (t) => {
  const pkg = await makePkg(t);
  const first = await executeMock(pkg, {
    jobId: 'job-input-broken',
    operation: 'new',
    scenario: { inputChannel: 'broken' },
  });
  assert.equal(first.exitCode, 20);
  assert.equal(first.job.status, 'aborted');
  assert.equal(first.job.abort.kind, 'input_channel_broken');
  assert.equal(first.job.platforms.xiaohongshu.state, 'blocked');
  assert.equal(first.job.platforms.xiaohongshu.attempts.prefill, 1);
  for (const platform of PLATFORM_IDS) {
    assert.equal(first.job.platforms[platform].attempts.upload, 1);
    assert.notEqual(first.job.platforms[platform].state, 'ready');
  }
  for (const platform of ['douyin', 'bilibili', 'wechat-channels']) {
    assert.equal(first.job.platforms[platform].state, 'uploading');
    assert.equal(first.job.platforms[platform].attempts.prefill, 0);
  }

  const second = await executeMock(pkg, {
    jobId: 'job-input-broken',
    operation: 'resume',
    scenario: {},
  });
  assert.equal(second.exitCode, 0);
  assert.deepEqual(readyPlatforms(second.job), PLATFORM_IDS);
  for (const platform of PLATFORM_IDS) {
    assert.equal(second.job.platforms[platform].attempts.upload, 1);
  }
  assert.equal(second.job.platforms.xiaohongshu.attempts.prefill, 2);
  assert.equal(second.job.platforms.douyin.attempts.prefill, 1);
});

test('平台锁阻止另一个 job 操作同一平台，只冻结该平台', async (t) => {
  const pkg = await makePkg(t);
  const held = tryAcquireLock(platformLockPath(pkg.stateDir, 'douyin'), {
    kind: 'platform',
    id: 'douyin',
  });
  assert.equal(held.acquired, true);
  try {
    const result = await executeMock(pkg, {
      jobId: 'job-platform-lock',
      operation: 'new',
      scenario: {},
    });
    assert.equal(result.exitCode, 10);
    assert.equal(result.job.platforms.douyin.state, 'blocked');
    assert.equal(result.job.platforms.douyin.blocker.code, 'platform_locked');
    for (const platform of ['xiaohongshu', 'bilibili', 'wechat-channels']) {
      assert.equal(result.job.platforms[platform].state, 'ready');
    }
  } finally {
    releaseLock(held.handle);
  }
});

test('任务锁阻止同一 job 并发运行', async (t) => {
  const pkg = await makePkg(t);
  const held = tryAcquireLock(jobLockPath(pkg.stateDir, 'job-lock-busy'), {
    kind: 'job',
    id: 'job-lock-busy',
  });
  assert.equal(held.acquired, true);
  try {
    await assert.rejects(
      () => executeMock(pkg, { jobId: 'job-lock-busy', operation: 'new' }),
      (error) => error instanceof LockError && error.exitCode === 20 && error.code === 'job_locked',
    );
    assert.equal(fs.existsSync(path.join(pkg.stateDir, 'jobs', 'job-lock-busy')), false);
  } finally {
    releaseLock(held.handle);
  }
});

test('中断恢复先检查页面：已完成上传复用，未完成上传重传', async (t) => {
  const pkg = await makePkg(t);
  const jobId = 'job-resume-upload';
  const hash8 = pkg.pkgResult.hash.slice(0, 8);
  const session = createNewJob({
    stateDir: pkg.stateDir,
    jobId,
    driver: 'mock',
    packagePath: pkg.packagePath,
    packageSha256: pkg.pkgResult.hash,
    selectedPlatforms: PLATFORM_IDS,
    operation: 'new',
  });
  await session.mutate((job) => {
    const xhs = job.platforms.xiaohongshu;
    xhs.state = 'uploading';
    xhs.completedSteps = ['check'];
    xhs.draft = {
      id: `mock-draft-${jobId}-xiaohongshu-${hash8}`,
      url: `mock://spacecut-publish/draft/${jobId}/xiaohongshu/${hash8}`,
      title: pkg.draft.title,
    };
    xhs.upload = { completed: true, at: new Date().toISOString() };
    xhs.attempts.upload = 1;

    const douyin = job.platforms.douyin;
    douyin.state = 'uploading';
    douyin.completedSteps = ['check'];
    douyin.attempts.upload = 1;
  });

  const result = await executeMock(pkg, { jobId, operation: 'resume', scenario: {} });
  assert.equal(result.exitCode, 0);
  assert.deepEqual(readyPlatforms(result.job), PLATFORM_IDS);
  assert.equal(result.job.platforms.xiaohongshu.attempts.upload, 1);
  assert.equal(result.job.platforms.douyin.attempts.upload, 2);
  assert.ok(result.job.platforms.douyin.draft.id);
});

test('新 job 遇到已就绪草稿需显式 repost，已发布永不重跑', async (t) => {
  const pkg = await makePkg(t);
  const first = await executeMock(pkg, { jobId: 'job-repost-base', operation: 'new' });
  assert.equal(first.exitCode, 0);

  await assert.rejects(
    () => executeMock(pkg, { jobId: 'job-new-dup', operation: 'new' }),
    (error) => error instanceof ArgError && error.code === 'repost_required',
  );
  assert.equal(fs.existsSync(path.join(pkg.stateDir, 'jobs', 'job-new-dup')), false);

  const repost = await executeMock(pkg, { jobId: 'job-repost-ok', operation: 'repost' });
  assert.equal(repost.exitCode, 0);
  assert.deepEqual(readyPlatforms(repost.job), PLATFORM_IDS);
  // 旧任务仍然保持 ready
  const oldJob = JSON.parse(
    fs.readFileSync(path.join(pkg.stateDir, 'jobs', 'job-repost-base', 'job.json'), 'utf8'),
  );
  assert.equal(oldJob.platforms.xiaohongshu.state, 'ready');

  // 模拟已发布后，即使 repost 也拒绝
  const baseSession = loadJobSession(pkg.stateDir, 'job-repost-base');
  await baseSession.mutate((job) => {
    job.platforms.xiaohongshu.state = 'published';
    job.platforms.xiaohongshu.publish = { state: 'published', url: 'mock://published', at: new Date().toISOString() };
  });
  await assert.rejects(
    () =>
      executeMock(pkg, {
        jobId: 'job-repost-after-publish',
        operation: 'repost',
        selectedPlatforms: ['xiaohongshu'],
      }),
    (error) => error instanceof ArgError && error.code === 'published_platform_never_rerun',
  );
});

test('cleanup 只退役全部已发布的任务，不碰待发布或当前任务', async (t) => {
  const pkg = await makePkg(t);
  const ready = await executeMock(pkg, { jobId: 'job-clean-ready', operation: 'new' });
  assert.equal(ready.exitCode, 0);
  const published = await executeMock(pkg, { jobId: 'job-clean-published', operation: 'repost' });
  assert.equal(published.exitCode, 0);
  const session = loadJobSession(pkg.stateDir, 'job-clean-published');
  await session.mutate((job) => {
    for (const platform of PLATFORM_IDS) {
      job.platforms[platform].state = 'published';
      job.platforms[platform].publish = {
        state: 'published',
        url: `mock://work/${platform}`,
        at: new Date().toISOString(),
      };
    }
    job.status = 'published';
  });

  const protectedRun = await runCleanup({
    stateDir: pkg.stateDir,
    driverName: 'mock',
    driver: createMockDriver({}),
    currentJobId: 'job-clean-published',
  });
  assert.equal(protectedRun.retired.length, 0);
  assert.ok(protectedRun.skipped.some((item) => item.jobId === 'job-clean-published' && item.reason === 'current_job'));
  assert.ok(protectedRun.skipped.some((item) => item.jobId === 'job-clean-ready' && item.reason === 'pending_or_unconfirmed_platforms'));

  const cleaned = await runCleanup({
    stateDir: pkg.stateDir,
    driverName: 'mock',
    driver: createMockDriver({}),
  });
  assert.ok(cleaned.retired.some((item) => item.jobId === 'job-clean-published'));
  assert.ok(!cleaned.retired.some((item) => item.jobId === 'job-clean-ready'));
  const publishedJob = JSON.parse(
    fs.readFileSync(path.join(pkg.stateDir, 'jobs', 'job-clean-published', 'job.json'), 'utf8'),
  );
  assert.ok(publishedJob.retiredAt);
  const readyJob = JSON.parse(
    fs.readFileSync(path.join(pkg.stateDir, 'jobs', 'job-clean-ready', 'job.json'), 'utf8'),
  );
  assert.equal(readyJob.retiredAt, null);
});

test('mock 场景配置校验与预设', () => {
  const scenario = normalizeScenario({
    platforms: { xiaohongshu: { login: 'logged-out' } },
    coverMissing: ['bilibili'],
  });
  assert.equal(scenario.platforms.xiaohongshu.login, 'logged-out');
  assert.equal(scenario.platforms.bilibili.cover, 'missing');

  const preset = normalizeScenario({ preset: 'upload-failed', platform: 'douyin' });
  assert.equal(preset.platforms.douyin.upload, 'fail');

  const abort = normalizeScenario({ abort: { kind: 'user-handoff', phase: 'upload' } });
  assert.equal(abort.abort.kind, 'user_handoff');
  assert.equal(abort.abort.phase, 'upload');

  assert.throws(() => normalizeScenario({ unknown: true }), ArgError);
  assert.throws(
    () => normalizeScenario({ platforms: { xiaohongshu: { upload: 'maybe' } } }),
    ArgError,
  );
  assert.throws(() => normalizeScenario({ preset: 'logged-out' }), ArgError);
});
