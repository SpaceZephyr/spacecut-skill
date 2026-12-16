import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { validatePackage } from '../scripts/lib/package.mjs';
import { executeRun } from '../scripts/lib/scheduler.mjs';
import { createMockDriver } from '../scripts/lib/mock-driver.mjs';
import { confirmPublish, expectedConfirmPhrase } from '../scripts/lib/publish.mjs';
import { loadJobSession } from '../scripts/lib/job.mjs';
import { ArgError } from '../scripts/lib/errors.mjs';
import { PLATFORM_IDS } from '../scripts/lib/constants.mjs';
import { makeDraft, makeTempDir } from './helpers.mjs';

const fakeProbe = async () => ({
  mode: 'ffprobe',
  width: 192,
  height: 1080,
  duration: 12.5,
  codec: 'h264',
});

async function setupReadyJob(t, options = {}) {
  const dir = makeTempDir(t);
  const draft = makeDraft(dir, options.draftOverrides || {});
  const pkgResult = await validatePackage(draft, { probeVideo: fakeProbe });
  const stateDir = path.join(dir, 'state');
  const packagePath = path.join(dir, 'package.json');
  const jobId = options.jobId || 'job-publish';
  const runResult = await executeRun({
    stateDir,
    packagePath,
    pkgResult,
    selectedPlatforms: null,
    jobId,
    operation: 'new',
    driverName: 'mock',
    driver: createMockDriver(options.runScenario || {}),
  });
  return { dir, draft, pkgResult, stateDir, packagePath, jobId, runResult };
}

function confirmMock(pkg, options) {
  const platforms = options.platforms;
  const jobId = options.jobId || pkg.jobId;
  const confirm =
    options.confirm === undefined ? expectedConfirmPhrase(jobId, platforms) : options.confirm;
  return confirmPublish({
    stateDir: pkg.stateDir,
    jobId,
    platforms,
    confirm,
    pkgResult: pkg.pkgResult,
    driverName: 'mock',
    driver: createMockDriver(options.scenario || {}),
  });
}

function readJobFile(pkg, jobId = pkg.jobId) {
  return JSON.parse(
    fs.readFileSync(path.join(pkg.stateDir, 'jobs', jobId, 'job.json'), 'utf8'),
  );
}

test('缺确认短语与确认短语不匹配都会被拒绝，且不点击', async (t) => {
  const pkg = await setupReadyJob(t);
  const before = readJobFile(pkg);

  await assert.rejects(
    () => confirmMock(pkg, { platforms: ['xiaohongshu'], confirm: '' }),
    (error) => error instanceof ArgError && error.code === 'confirm_required' && error.exitCode === 2,
  );
  await assert.rejects(
    () => confirmMock(pkg, { platforms: ['xiaohongshu'], confirm: '发布 其他任务 xiaohongshu' }),
    (error) => error instanceof ArgError && error.code === 'confirm_mismatch',
  );
  await assert.rejects(
    () => confirmMock(pkg, { platforms: ['xiaohongshu', 'douyin'], confirm: '发布 job-publish douyin,xiaohongshu' }),
    (error) => error instanceof ArgError && error.code === 'confirm_mismatch',
  );
  await assert.rejects(
    () => confirmMock(pkg, { platforms: ['xiaohongshu'], confirm: '发布 job-publish xiaohongshu,douyin' }),
    (error) => error instanceof ArgError && error.code === 'confirm_mismatch',
  );
  const after = readJobFile(pkg);
  assert.equal(after.platforms.xiaohongshu.state, 'ready');
  assert.equal(after.platforms.xiaohongshu.attempts.publish, before.platforms.xiaohongshu.attempts.publish);
  assert.equal(after.status, 'complete');
});

test('非 ready 平台拒绝最终发布，多平台守卫一票否决且不点击任何平台', async (t) => {
  const pkg = await setupReadyJob(t, {
    jobId: 'job-guard-blocked',
    runScenario: { platforms: { douyin: { blocker: 'risk_control', blockerAt: 'upload' } } },
  });
  assert.equal(pkg.runResult.exitCode, 10);
  assert.equal(pkg.runResult.job.platforms.douyin.state, 'blocked');

  // 单个非 ready 平台
  const single = await confirmMock(pkg, { platforms: ['douyin'] });
  assert.equal(single.refused, true);
  assert.equal(single.exitCode, 20);
  assert.ok(single.guards[0].reasons.some((item) => item.code === 'not_ready'));
  let job = readJobFile(pkg);
  assert.equal(job.platforms.douyin.state, 'blocked');
  assert.equal(job.platforms.douyin.attempts.publish, 0);

  // 一个 ready 一个 blocked：全部守卫通过后才点击
  const mixed = await confirmMock(pkg, { platforms: ['xiaohongshu', 'douyin'] });
  assert.equal(mixed.refused, true);
  assert.equal(mixed.exitCode, 20);
  assert.ok(mixed.guards.some((guard) => guard.platform === 'douyin' && guard.reasons.length > 0));
  job = readJobFile(pkg);
  assert.equal(job.platforms.xiaohongshu.state, 'ready');
  assert.equal(job.platforms.xiaohongshu.attempts.publish, 0);
  assert.equal(job.platforms.douyin.state, 'blocked');
  assert.equal(job.platforms.douyin.attempts.publish, 0);
});

test('未登录平台重新 inspect 不通过，拒绝最终发布', async (t) => {
  const pkg = await setupReadyJob(t, {
    jobId: 'job-guard-login',
    runScenario: { platforms: { xiaohongshu: { login: 'logged-out' } } },
  });
  assert.equal(pkg.runResult.job.platforms.xiaohongshu.state, 'needs_user');
  const result = await confirmMock(pkg, {
    platforms: ['xiaohongshu'],
    scenario: { platforms: { xiaohongshu: { login: 'logged-out' } } },
  });
  assert.equal(result.refused, true);
  assert.equal(result.exitCode, 20);
  assert.ok(result.guards[0].reasons.some((item) => item.code === 'not_ready'));
  const job = readJobFile(pkg);
  assert.equal(job.platforms.xiaohongshu.attempts.publish, 0);
});

test('草稿身份不一致与最终控件不可见时守卫拒绝', async (t) => {
  const pkg = await setupReadyJob(t, { jobId: 'job-guard-identity' });
  const session = loadJobSession(pkg.stateDir, pkg.jobId);
  await session.mutate((job) => {
    job.platforms.xiaohongshu.draft.id = 'tampered-draft-id';
  });
  const mismatch = await confirmMock(pkg, { platforms: ['xiaohongshu'] });
  assert.equal(mismatch.refused, true);
  assert.equal(mismatch.exitCode, 20);
  assert.ok(
    mismatch.guards[0].reasons.some((item) => item.code === 'draft_identity_mismatch'),
  );
  let job = readJobFile(pkg);
  assert.equal(job.platforms.xiaohongshu.state, 'ready');
  assert.equal(job.platforms.xiaohongshu.attempts.publish, 0);

  const hiddenPkg = await setupReadyJob(t, {
    jobId: 'job-guard-hidden',
    runScenario: { platforms: { bilibili: { finalControl: 'hidden' } } },
  });
  const hidden = await confirmMock(hiddenPkg, {
    platforms: ['bilibili'],
    scenario: { platforms: { bilibili: { finalControl: 'hidden' } } },
  });
  assert.equal(hidden.refused, true);
  assert.equal(hidden.exitCode, 20);
  assert.ok(
    hidden.guards[0].reasons.some((item) => item.code === 'final_control_not_visible'),
  );
  job = readJobFile(hiddenPkg);
  assert.equal(job.platforms.bilibili.attempts.publish, 0);
});

test('全部目标通过守卫后发布成功，写入作品链接与证据', async (t) => {
  const pkg = await setupReadyJob(t);
  const result = await confirmMock(pkg, {
    platforms: ['xiaohongshu', 'douyin'],
  });
  assert.equal(result.refused, false);
  assert.equal(result.exitCode, 0);
  assert.equal(result.job.status, 'complete');
  assert.equal(result.job.platforms.xiaohongshu.state, 'published');
  assert.equal(result.job.platforms.douyin.state, 'published');
  assert.match(result.job.platforms.xiaohongshu.publish.url, /^mock:\/\/spacecut-publish\/work\//);
  assert.equal(result.job.platforms.xiaohongshu.attempts.publish, 1);
  assert.equal(result.job.platforms.bilibili.state, 'ready');
  assert.equal(result.job.platforms.bilibili.attempts.publish, 0);

  const evidenceFile = path.join(
    pkg.stateDir,
    'jobs',
    pkg.jobId,
    result.job.platforms.xiaohongshu.evidence.at(-1).file,
  );
  assert.ok(fs.existsSync(evidenceFile));
  const evidence = JSON.parse(fs.readFileSync(evidenceFile, 'utf8'));
  assert.equal(evidence.step, 'finalPublish');
  assert.equal(evidence.evidence.clicked, true);
  assert.equal(evidence.evidence.verified, true);

  // 剩余两个平台继续发布，最终整个任务为 published
  const rest = await confirmMock(pkg, { platforms: ['bilibili', 'wechat-channels'] });
  assert.equal(rest.exitCode, 0);
  assert.equal(rest.job.status, 'published');
  for (const platform of PLATFORM_IDS) {
    assert.equal(rest.job.platforms[platform].state, 'published');
  }

  // 再次对已发布平台执行最终发布会拒绝，不会再次点击
  const again = await confirmMock(pkg, { platforms: ['xiaohongshu'] });
  assert.equal(again.refused, true);
  assert.equal(again.exitCode, 20);
  assert.equal(again.job.platforms.xiaohongshu.attempts.publish, 1);

  // 已发布平台永不重跑：新 job 即使 repost 也拒绝
  const session = loadJobSession(pkg.stateDir, pkg.jobId);
  assert.equal(session.job.platforms.xiaohongshu.state, 'published');
  await assert.rejects(
    () =>
      executeRun({
        stateDir: pkg.stateDir,
        packagePath: pkg.packagePath,
        pkgResult: pkg.pkgResult,
        selectedPlatforms: ['xiaohongshu'],
        jobId: 'job-repost-after-publish',
        operation: 'repost',
        driverName: 'mock',
        driver: createMockDriver({}),
      }),
    (error) => error instanceof ArgError && error.code === 'published_platform_never_rerun',
  );

  // 同一任务恢复时已发布平台不重跑，退出码按已发布计为 0
  const resume = await executeRun({
    stateDir: pkg.stateDir,
    packagePath: pkg.packagePath,
    pkgResult: pkg.pkgResult,
    selectedPlatforms: ['xiaohongshu'],
    jobId: pkg.jobId,
    operation: 'resume',
    driverName: 'mock',
    driver: createMockDriver({}),
  });
  assert.equal(resume.exitCode, 0);
  assert.equal(resume.job.platforms.xiaohongshu.state, 'published');
  assert.equal(resume.job.platforms.xiaohongshu.attempts.publish, 1);
});

test('发布结果无证据时标记 unconfirmed，不重复点击', async (t) => {
  const pkg = await setupReadyJob(t, {
    jobId: 'job-unconfirmed',
    runScenario: { platforms: { douyin: { publish: 'unconfirmed' } } },
  });
  const result = await confirmMock(pkg, {
    platforms: ['xiaohongshu', 'douyin'],
    scenario: { platforms: { douyin: { publish: 'unconfirmed' } } },
  });
  assert.equal(result.exitCode, 10);
  assert.equal(result.job.platforms.xiaohongshu.state, 'published');
  assert.equal(result.job.platforms.douyin.state, 'unconfirmed');
  assert.equal(result.job.platforms.douyin.blocker.code, 'publish_unconfirmed');
  assert.equal(result.job.platforms.douyin.publish.state, 'unconfirmed');
  assert.equal(result.job.platforms.douyin.publish.clicked, true);
  assert.equal(result.job.platforms.douyin.attempts.publish, 1);
  assert.equal(result.job.status, 'partial');

  const retry = await confirmMock(pkg, {
    platforms: ['douyin'],
    scenario: { platforms: { douyin: { publish: 'unconfirmed' } } },
  });
  assert.equal(retry.refused, true);
  assert.equal(retry.exitCode, 20);
  assert.ok(retry.guards[0].reasons.some((item) => item.code === 'not_ready'));
  const job = readJobFile(pkg);
  assert.equal(job.platforms.douyin.attempts.publish, 1);
});

test('目标全部发布结果未确认时退出码为 20', async (t) => {
  const pkg = await setupReadyJob(t, {
    jobId: 'job-all-unconfirmed',
    runScenario: { platforms: { xiaohongshu: { publish: 'unconfirmed' } } },
  });
  const result = await confirmMock(pkg, {
    platforms: ['xiaohongshu'],
    scenario: { platforms: { xiaohongshu: { publish: 'unconfirmed' } } },
  });
  assert.equal(result.exitCode, 20);
  assert.equal(result.job.platforms.xiaohongshu.state, 'unconfirmed');
  assert.equal(result.job.platforms.xiaohongshu.attempts.publish, 1);
});
