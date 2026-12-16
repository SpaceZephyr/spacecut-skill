import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  approvePrepared,
  makeDraft,
  makeTempDir,
  parseJsonOutput,
  prepareAndApprove,
  prepareDraft,
  readJson,
  runCli,
  writeJson,
} from './helpers.mjs';

const ALL_PLATFORMS = ['xiaohongshu', 'douyin', 'bilibili', 'wechat-channels'];

async function setupApproved(t, draftOverrides = {}, stateDirName = 'state') {
  const dir = makeTempDir(t);
  const stateDir = path.join(dir, stateDirName);
  const draft = makeDraft(dir, draftOverrides);
  const prepared = await prepareAndApprove({ dir, draft, stateDir });
  return {
    dir,
    stateDir,
    draft,
    preparedPath: prepared.preparedPath,
    draftPath: prepared.draftPath,
    prepareJson: prepared.json,
  };
}

async function runJson(t, args, options = {}) {
  const result = await runCli(args, options);
  let json = null;
  try {
    json = JSON.parse(result.stdout);
  } catch {
    json = null;
  }
  return { result, json };
}

test('--help 与参数错误退出码', async () => {
  const help = await runCli(['--help']);
  assert.equal(help.code, 0);
  assert.ok(help.stdout.includes('prepare'));
  assert.ok(help.stdout.includes('confirm-publish'));
  assert.ok(help.stdout.includes('--driver'));
  assert.ok(help.stdout.includes('退出码'));

  const noArgs = await runCli([]);
  assert.equal(noArgs.code, 0);
  assert.ok(noArgs.stdout.includes('用法'));

  const unknownCommand = await runCli(['publish-everything']);
  assert.equal(unknownCommand.code, 2);
  assert.ok(unknownCommand.stderr.includes('未知命令'));

  const unknownOption = await runCli(['prepare', '--bogus', '1']);
  assert.equal(unknownOption.code, 2);
  assert.ok(unknownOption.stderr.includes('未知选项'));

  const missingPackage = await runCli(['prepare', '--json']);
  assert.equal(missingPackage.code, 2);
  const parsed = parseJsonOutput(missingPackage);
  assert.equal(parsed.exitCode, 2);
  assert.equal(parsed.error.code, 'missing_package');

  const badDriver = await runCli(['run', '--package', '/tmp/none.json', '--driver', 'other']);
  assert.equal(badDriver.code, 2);
  const badDriverJson = parseJsonOutput(await runCli(['run', '--package', '/tmp/none.json', '--driver', 'other', '--json']));
  assert.equal(badDriverJson.error.code, 'file_not_found');
});

test('prepare 生成内容包、打印预览并返回 0', async (t) => {
  const dir = makeTempDir(t);
  const stateDir = path.join(dir, 'state');
  const draft = makeDraft(dir);
  const prepared = await prepareDraft({ dir, draft, stateDir });
  assert.equal(prepared.result.code, 0);
  const json = parseJsonOutput(prepared.result);
  assert.equal(json.exitCode, 0);
  assert.equal(json.command, 'prepare');
  assert.equal(json.hash.length, 64);
  assert.ok(fs.existsSync(json.preparedPath));
  const written = readJson(json.preparedPath);
  assert.equal(written.approval, undefined);
  assert.equal(written.video, draft.video);
  assert.equal(written.title, draft.title);
  assert.equal(written.topics.length, 4);
  assert.ok(json.preview.includes('SpaceCut 发布内容包预览'));
  assert.ok(json.preview.includes('video.mp4'));
  assert.ok(json.preview.includes('小红书'));
  assert.ok(json.preview.includes('描述字数（不计空白）'));
  assert.ok(json.preview.includes('cover-3x4.png'));
  assert.ok(json.preview.includes('300x400'));
  assert.ok(json.preview.includes('依据：素材由本人拍摄并剪辑'));
  assert.ok(json.preview.includes('待用户确认'));
  assert.ok(json.preview.includes('已登录、权限已处理不等于批准'));

  // 人可读模式
  const draftPath = path.join(dir, 'draft-human.json');
  writeJson(draftPath, draft);
  const human = await runCli(['prepare', '--package', draftPath, '--state-dir', stateDir]);
  assert.equal(human.code, 0);
  assert.ok(human.stdout.includes('SpaceCut 发布内容包预览'));
  assert.ok(human.stdout.includes('已生成内容包：'));
  assert.ok(human.stdout.includes('批准信息写入示例'));

  // 默认状态目录可通过 SPACECUT_SKILLS_HOME 覆盖
  const home = path.join(dir, 'skills-home');
  const envPrepare = await runCli(
    ['prepare', '--package', draftPath, '--json'],
    { env: { SPACECUT_SKILLS_HOME: home } },
  );
  assert.equal(envPrepare.code, 0);
  const envJson = parseJsonOutput(envPrepare);
  assert.ok(envJson.preparedPath.startsWith(path.join(home, 'publish', 'prepared')));
  assert.ok(fs.existsSync(envJson.preparedPath));
});

test('prepare 平台级阻塞返回 10 或 20，内容包错误返回 2', async (t) => {
  const dir = makeTempDir(t);
  const stateDir = path.join(dir, 'state');
  const base = makeDraft(dir);

  const partial = await prepareDraft({
    dir,
    stateDir,
    draft: { ...base, covers: { '3x4': base.covers['3x4'] } },
  });
  assert.equal(partial.result.code, 10);
  const partialJson = parseJsonOutput(partial.result);
  assert.equal(partialJson.exitCode, 10);
  assert.equal(partialJson.platforms.bilibili.ready, false);
  assert.equal(partialJson.platforms.xiaohongshu.ready, true);
  assert.equal(partialJson.platforms.douyin.ready, true);
  assert.equal(partialJson.platforms['wechat-channels'].ready, true);

  const allBlocked = await prepareDraft({
    dir,
    stateDir,
    draft: { ...base, covers: { '16x9': base.covers['16x9'] } },
  });
  assert.equal(allBlocked.result.code, 20);
  const allBlockedJson = parseJsonOutput(allBlocked.result);
  assert.equal(allBlockedJson.exitCode, 20);
  for (const platform of ALL_PLATFORMS) {
    assert.equal(allBlockedJson.platforms[platform].ready, false);
  }

  const badCoverDir = makeTempDir(t);
  const badCover = path.join(badCoverDir, 'bad-3x4.png');
  fs.copyFileSync(base.covers['3x4'], badCover);
  // 替换成比例偏差超过 2% 的封面
  const badDraft = makeDraft(badCoverDir, {
    covers: { ...base.covers, '3x4': badCover },
  });
  // 用现有 4x3 的字节伪装成 3x4 文件内容，触发比例校验失败
  fs.copyFileSync(base.covers['4x3'], badCover);
  const invalid = await prepareDraft({
    dir: badCoverDir,
    stateDir: path.join(badCoverDir, 'state'),
    draft: badDraft,
  });
  assert.equal(invalid.result.code, 2);
  const invalidJson = parseJsonOutput(invalid.result);
  assert.equal(invalidJson.exitCode, 2);
  assert.equal(invalidJson.error.code, 'invalid_package');
  assert.ok(invalidJson.error.problems.some((item) => item.includes('偏差超过 2%')));
});

test('run 批准闸门：缺 approval 或哈希不匹配拒绝执行且不创建任务', async (t) => {
  const dir = makeTempDir(t);
  const stateDir = path.join(dir, 'state');
  const draft = makeDraft(dir);
  const prepared = await prepareDraft({ dir, draft, stateDir });
  assert.equal(prepared.result.code, 0);
  const preparedPath = parseJsonOutput(prepared.result).preparedPath;

  const noApproval = await runJson(t, [
    'run',
    '--package',
    preparedPath,
    '--job-id',
    'job-no-approval',
    '--state-dir',
    stateDir,
    '--json',
  ]);
  assert.equal(noApproval.result.code, 2);
  assert.equal(noApproval.json.error.code, 'approval_missing');
  assert.equal(noApproval.json.exitCode, 2);
  assert.equal(fs.existsSync(path.join(stateDir, 'jobs', 'job-no-approval')), false);

  const tampered = readJson(preparedPath);
  tampered.approval = {
    package_sha256: '0'.repeat(64),
    approved_at: '2026-12-16T00:00:00.000Z',
  };
  writeJson(preparedPath, tampered);
  const mismatch = await runJson(t, [
    'run',
    '--package',
    preparedPath,
    '--job-id',
    'job-wrong-approval',
    '--state-dir',
    stateDir,
    '--json',
  ]);
  assert.equal(mismatch.result.code, 2);
  assert.equal(mismatch.json.error.code, 'approval_mismatch');
  assert.equal(fs.existsSync(path.join(stateDir, 'jobs', 'job-wrong-approval')), false);

  // 修改标题后旧哈希失效
  const hash = parseJsonOutput(prepared.result).hash;
  await approvePrepared(preparedPath, hash);
  const edited = readJson(preparedPath);
  edited.title = '编辑后的标题';
  writeJson(preparedPath, edited);
  const stale = await runJson(t, [
    'run',
    '--package',
    preparedPath,
    '--job-id',
    'job-stale-approval',
    '--state-dir',
    stateDir,
    '--json',
  ]);
  assert.equal(stale.result.code, 2);
  assert.equal(stale.json.error.code, 'approval_mismatch');
});

test('run mock 四平台全部就绪退出码 0，未登录场景退出码 10，恢复后退出码 0', async (t) => {
  const readyPkg = await setupApproved(t);
  const allReady = await runJson(t, [
    'run',
    '--package',
    readyPkg.preparedPath,
    '--job-id',
    'job-cli-all',
    '--state-dir',
    readyPkg.stateDir,
    '--json',
  ]);
  assert.equal(allReady.result.code, 0);
  assert.equal(allReady.json.exitCode, 0);
  assert.equal(allReady.json.status, 'complete');
  for (const platform of ALL_PLATFORMS) {
    assert.equal(allReady.json.platforms[platform].state, 'ready');
  }

  // 场景二：一个平台未登录，其余平台仍 ready，退出码 10
  const loginPkg = await setupApproved(t);
  const scenario = JSON.stringify({ platforms: { xiaohongshu: { login: 'logged-out' } } });
  const loggedOut = await runJson(t, [
    'run',
    '--package',
    loginPkg.preparedPath,
    '--job-id',
    'job-cli-login',
    '--state-dir',
    loginPkg.stateDir,
    '--mock-scenario',
    scenario,
    '--json',
  ]);
  assert.equal(loggedOut.result.code, 10);
  assert.equal(loggedOut.json.exitCode, 10);
  assert.equal(loggedOut.json.platforms.xiaohongshu.state, 'needs_user');
  for (const platform of ['douyin', 'bilibili', 'wechat-channels']) {
    assert.equal(loggedOut.json.platforms[platform].state, 'ready');
  }
  const resumed = await runJson(t, [
    'run',
    '--package',
    loginPkg.preparedPath,
    '--job-id',
    'job-cli-login',
    '--operation',
    'resume',
    '--state-dir',
    loginPkg.stateDir,
    '--json',
  ]);
  assert.equal(resumed.result.code, 0);
  for (const platform of ALL_PLATFORMS) {
    assert.equal(resumed.json.platforms[platform].state, 'ready');
  }

  // 全部上传失败与全局中止退出码 20
  const failPkg = await setupApproved(t);
  const allFailScenario = JSON.stringify({
    platforms: {
      xiaohongshu: { upload: 'fail' },
      douyin: { upload: 'fail' },
      bilibili: { upload: 'fail' },
      'wechat-channels': { upload: 'fail' },
    },
  });
  const allFail = await runJson(t, [
    'run',
    '--package',
    failPkg.preparedPath,
    '--job-id',
    'job-cli-all-fail',
    '--state-dir',
    failPkg.stateDir,
    '--mock-scenario',
    allFailScenario,
    '--json',
  ]);
  assert.equal(allFail.result.code, 20);
  assert.equal(allFail.json.exitCode, 20);
  assert.equal(allFail.json.status, 'blocked');

  const abortPkg = await setupApproved(t);
  const aborted = await runJson(t, [
    'run',
    '--package',
    abortPkg.preparedPath,
    '--job-id',
    'job-cli-abort',
    '--state-dir',
    abortPkg.stateDir,
    '--mock-scenario',
    JSON.stringify({ inputChannel: 'broken' }),
    '--json',
  ]);
  assert.equal(aborted.result.code, 20);
  assert.equal(aborted.json.exitCode, 20);
  assert.equal(aborted.json.abort.kind, 'input_channel_broken');

  const badScenario = await runJson(t, [
    'run',
    '--package',
    abortPkg.preparedPath,
    '--job-id',
    'job-bad-scenario',
    '--state-dir',
    abortPkg.stateDir,
    '--mock-scenario',
    '{"platforms":{"xiaohongshu":{"upload":"maybe"}}}',
    '--json',
  ]);
  assert.equal(badScenario.result.code, 2);
  assert.equal(badScenario.json.error.code, 'invalid_mock_scenario');
});

test('confirm-publish 缺确认短语被拒绝，正确短语发布并写回证据', async (t) => {
  const pkg = await setupApproved(t);
  const jobId = 'job-cli-publish';
  const runResult = await runJson(t, [
    'run',
    '--package',
    pkg.preparedPath,
    '--job-id',
    jobId,
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(runResult.result.code, 0);

  // 入参缺少 --confirm
  const missing = await runJson(t, [
    'confirm-publish',
    '--job-id',
    jobId,
    '--platforms',
    'xiaohongshu',
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(missing.result.code, 2);
  assert.equal(missing.json.error.code, 'confirm_required');

  // 短语不匹配
  const wrong = await runJson(t, [
    'confirm-publish',
    '--job-id',
    jobId,
    '--platforms',
    'xiaohongshu',
    '--confirm',
    '发布 其他任务 xiaohongshu',
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(wrong.result.code, 2);
  assert.equal(wrong.json.error.code, 'confirm_mismatch');

  let job = readJson(path.join(pkg.stateDir, 'jobs', jobId, 'job.json'));
  assert.equal(job.platforms.xiaohongshu.state, 'ready');
  assert.equal(job.platforms.xiaohongshu.attempts.publish, 0);

  // 正确短语
  const confirm = await runJson(t, [
    'confirm-publish',
    '--job-id',
    jobId,
    '--platforms',
    'xiaohongshu',
    '--confirm',
    `发布 ${jobId} xiaohongshu`,
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(confirm.result.code, 0);
  assert.equal(confirm.json.exitCode, 0);
  assert.equal(confirm.json.refused, false);
  assert.equal(confirm.json.platforms.xiaohongshu.state, 'published');
  job = readJson(path.join(pkg.stateDir, 'jobs', jobId, 'job.json'));
  assert.equal(job.platforms.xiaohongshu.state, 'published');
  assert.equal(job.platforms.xiaohongshu.attempts.publish, 1);

  // 已发布后再次确认会被守卫拒绝
  const again = await runJson(t, [
    'confirm-publish',
    '--job-id',
    jobId,
    '--platforms',
    'xiaohongshu',
    '--confirm',
    `发布 ${jobId} xiaohongshu`,
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(again.result.code, 20);
  assert.equal(again.json.refused, true);
  assert.equal(again.json.exitCode, 20);
  job = readJson(path.join(pkg.stateDir, 'jobs', jobId, 'job.json'));
  assert.equal(job.platforms.xiaohongshu.attempts.publish, 1);
});

test('status/inspect/cleanup 与人工写回状态', async (t) => {
  const pkg = await setupApproved(t);
  const jobId = 'job-cli-status';
  const scenario = JSON.stringify({ platforms: { xiaohongshu: { login: 'logged-out' } } });
  const runResult = await runJson(t, [
    'run',
    '--package',
    pkg.preparedPath,
    '--job-id',
    jobId,
    '--state-dir',
    pkg.stateDir,
    '--mock-scenario',
    scenario,
    '--json',
  ]);
  assert.equal(runResult.result.code, 10);

  // status 指定 job：部分就绪退出码 10
  const status = await runJson(t, [
    'status',
    '--job-id',
    jobId,
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(status.result.code, 10);
  assert.equal(status.json.platforms.xiaohongshu.state, 'needs_user');
  assert.equal(status.json.platforms.douyin.state, 'ready');

  // status 无 job：列出任务，退出码 0
  const statusAll = await runJson(t, ['status', '--state-dir', pkg.stateDir, '--json']);
  assert.equal(statusAll.result.code, 0);
  assert.ok(statusAll.json.jobs.some((job) => job.jobId === jobId));

  // inspect：部分就绪退出码 10
  const inspect = await runJson(t, [
    'inspect',
    '--job-id',
    jobId,
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(inspect.result.code, 10);
  assert.equal(inspect.json.platforms.xiaohongshu.ok, false);
  assert.equal(inspect.json.platforms.douyin.ok, true);

  // inspect 单平台非 ready：退出码 20
  const inspectBlocked = await runJson(t, [
    'inspect',
    '--job-id',
    jobId,
    '--platforms',
    'xiaohongshu',
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(inspectBlocked.result.code, 20);

  // status --set 写回人工处理结果和证据
  const evidencePath = path.join(pkg.dir, 'manual-evidence.txt');
  fs.writeFileSync(evidencePath, 'snapshot: 用户已手动登录并确认草稿页面\n');
  const manual = await runJson(t, [
    'status',
    '--job-id',
    jobId,
    '--set',
    'xiaohongshu:blocked',
    '--evidence',
    evidencePath,
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(manual.result.code, 10);
  assert.equal(manual.json.set.platform, 'xiaohongshu');
  assert.equal(manual.json.platforms.xiaohongshu.state, 'blocked');
  assert.equal(manual.json.platforms.xiaohongshu.manual, true);
  const record = manual.json.platforms.xiaohongshu.evidence.at(-1);
  assert.equal(record.path, evidencePath);
  assert.match(record.sha256, /^[0-9a-f]{64}$/);

  // 不允许 --set published
  const illegal = await runJson(t, [
    'status',
    '--job-id',
    jobId,
    '--set',
    'xiaohongshu:published',
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(illegal.result.code, 2);
  assert.equal(illegal.json.error.code, 'invalid_set');

  // 证据文件不存在
  const missingEvidence = await runJson(t, [
    'status',
    '--job-id',
    jobId,
    '--set',
    'xiaohongshu:blocked',
    '--evidence',
    path.join(pkg.dir, 'not-exists.txt'),
    '--state-dir',
    pkg.stateDir,
    '--json',
  ]);
  assert.equal(missingEvidence.result.code, 2);
  assert.equal(missingEvidence.json.error.code, 'evidence_not_found');

  // cleanup 不退役待发布任务
  const cleanup = await runJson(t, ['cleanup', '--state-dir', pkg.stateDir, '--json']);
  assert.equal(cleanup.result.code, 0);
  assert.ok(cleanup.json.skipped.some((item) => item.jobId === jobId));
  assert.equal(cleanup.json.retired.length, 0);
});
