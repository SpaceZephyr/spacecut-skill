import test from 'node:test';
import assert from 'node:assert/strict';
import {
  RESULT_PREFIX,
} from '../scripts/lib/constants.mjs';
import { RuntimeError } from '../scripts/lib/errors.mjs';
import {
  createEgoDriver,
  parseEgoResult,
} from '../scripts/lib/ego-driver.mjs';
import {
  buildCleanupScript,
  buildEgoScript,
} from '../scripts/lib/ego-scripts.mjs';
import { getContract } from '../scripts/platforms/index.mjs';

function makeCtx(overrides = {}) {
  return {
    job: {
      jobId: 'job-ego',
      taskSpaceId: null,
      spaceName: 'spacecut-publish:job-ego',
      ...(overrides.job || {}),
    },
    platformState: {
      pageLabel: null,
      draft: {
        id: 'draft-1',
        url: 'https://creator.xiaohongshu.com/publish/1',
        title: '测试 标题',
      },
      cover: { saved: true, ratio: '3x4' },
      ...(overrides.platformState || {}),
    },
    plan: {
      platform: 'xiaohongshu',
      title: '测试 标题',
      description: '描述 内容',
      descriptionChars: 4,
      topics: ['效率工具', '录屏剪辑', '开源软件', '工作流'],
      coverPath: '/tmp/cover-3x4.png',
      coverRatio: '3x4',
      video: { path: '/tmp/video.mp4', fileName: 'video.mp4', sha256: 'a'.repeat(64) },
      declarations: { original: { value: true, basis: '原创' } },
      commercial: 'none',
      ...(overrides.plan || {}),
    },
    contract: overrides.contract || getContract('xiaohongshu'),
    usedLabels: overrides.usedLabels || ['p1'],
  };
}

function assertValidScript(script) {
  assert.ok(script.includes(RESULT_PREFIX));
  assert.ok(script.includes('const CFG = '));
  assert.ok(script.includes('await main();'));
  // 使用 Function 构造器仅做语法解析，不执行脚本
  const compile = new Function(`return (async () => {\n${script}\n})`);
  assert.equal(typeof compile, 'function');
}

test('ego 脚本生成语法有效，且只有最终发布脚本包含最终控件点击', () => {
  const ctx = makeCtx();
  const steps = ['check', 'upload', 'prefill', 'cover', 'verify', 'inspect', 'finalPublish'];
  for (const step of steps) {
    const script = buildEgoScript(step, ctx);
    assertValidScript(script);
    assert.ok(script.includes('taskSpace'));
  }

  for (const step of ['check', 'upload', 'cover', 'verify']) {
    const script = buildEgoScript(step, ctx);
    assert.ok(!script.includes('"finalControl"'), `${step} 不应包含最终控件配置`);
    assert.ok(!script.includes('确认最终发布'), `${step} 不应包含最终发布点击`);
  }
  const prefill = buildEgoScript('prefill', ctx);
  assert.ok(!prefill.includes('"finalControl"'));
  assert.ok(!prefill.includes('确认最终发布'));
  assert.ok(prefill.includes('topicCandidate'));
  assert.ok(prefill.includes('page.click('));

  const inspect = buildEgoScript('inspect', ctx);
  assert.ok(inspect.includes('"finalControl"'));
  assert.ok(!inspect.includes('page.click('));

  const finalPublish = buildEgoScript('finalPublish', ctx);
  assert.ok(finalPublish.includes('"finalControl"'));
  assert.ok(finalPublish.includes('确认最终发布'));
  assert.ok(finalPublish.includes("page.click('text=\"' + finalText + '\"'"));
  assert.ok(finalPublish.includes('unconfirmed'));

  const cleanup = buildCleanupScript({ keepJobIds: ['job-a'] });
  assertValidScript(cleanup);
  assert.ok(cleanup.includes('task.finish({ keep: [] })'));
  assert.ok(cleanup.includes('job-a'));
});

test('ego 脚本续用任务空间与页面标签', () => {
  const ctx = makeCtx({
    job: { taskSpaceId: 7, spaceName: 'spacecut-publish:job-ego' },
    platformState: { pageLabel: 'p2' },
  });
  const script = buildEgoScript('check', ctx);
  assert.ok(script.includes('"spaceId":7'));
  assert.ok(script.includes('"pageLabel":"p2"'));
  assert.ok(script.includes('listTaskSpaces'));
  assert.ok(script.includes('claimTaskSpace'));
  assert.ok(script.includes('takeOverTaskSpace'));
  assert.ok(script.includes('taskSpace(existing.id)'));
  assert.ok(script.includes('task.adopt'));
  assert.ok(script.includes('task.newPage'));
  assert.ok(!script.includes('task.finish('));
});

test('解析固定前缀结果行', () => {
  const payload = { ok: true, state: 'ready', evidence: { ready: true } };
  const stdout = `some log\n${RESULT_PREFIX}${JSON.stringify(payload)}\nend\n`;
  assert.deepEqual(parseEgoResult(stdout), payload);

  const two = `${RESULT_PREFIX}${JSON.stringify({ ok: false })}\n${RESULT_PREFIX}${JSON.stringify({ ok: true })}\n`;
  assert.deepEqual(parseEgoResult(two), { ok: true });

  const bad = parseEgoResult(`${RESULT_PREFIX}{not json`);
  assert.equal(bad.__parseError, true);
  assert.equal(parseEgoResult('no marker here'), null);
});

test('ego 驱动解析结果、透传 needsAgent 与 session', async () => {
  const captured = [];
  const runner = async ({ script }) => {
    captured.push(script);
    return {
      stdout: `noise\n${RESULT_PREFIX}${JSON.stringify({
        ok: true,
        state: 'ready',
        needsAgent: false,
        evidence: {
          ready: true,
          draftMatches: true,
          finalControlVisible: true,
          draft: { id: 'draft-1', url: 'https://creator.xiaohongshu.com/publish/1', title: '测试 标题' },
          snapshot: 'snapshot text',
        },
        session: { taskSpaceId: 12, pageLabel: 'p2' },
      })}\n`,
      stderr: '',
      code: 0,
      timedOut: false,
    };
  };
  const driver = createEgoDriver({ runner, timeoutMs: 5000, bin: 'ego-browser' });
  const ctx = makeCtx();
  const result = await driver.inspect(ctx);
  assert.equal(result.ok, true);
  assert.equal(result.state, 'ready');
  assert.equal(result.evidence.via, 'ego');
  assert.equal(result.evidence.ready, true);
  assert.deepEqual(result.session, { taskSpaceId: 12, pageLabel: 'p2' });
  assert.equal(captured.length, 1);
  assert.ok(captured[0].includes('"step":"inspect"'));

  const needsRunner = async () => ({
    stdout: `${RESULT_PREFIX}${JSON.stringify({
      ok: false,
      state: 'blocked',
      needsAgent: true,
      blocker: { kind: 'ui', code: 'title_input_failed', message: '找不到标题输入框', global: false },
      evidence: { step: 'prefill', platform: 'xiaohongshu', snapshot: 'snapshot 内容' },
      session: { taskSpaceId: 12, pageLabel: 'p2' },
    })}\n`,
    stderr: '',
    code: 0,
    timedOut: false,
  });
  const needsDriver = createEgoDriver({ runner: needsRunner, timeoutMs: 5000, bin: 'ego-browser' });
  const needs = await needsDriver.prefill(ctx);
  assert.equal(needs.ok, false);
  assert.equal(needs.state, 'blocked');
  assert.equal(needs.needsAgent, true);
  assert.equal(needs.blocker.code, 'title_input_failed');
  assert.equal(needs.evidence.snapshot, 'snapshot 内容');
  assert.equal(needs.evidence.via, 'ego');
});

test('ego 驱动处理超时、无结果行、结果解析失败与运行失败', async () => {
  const ctx = makeCtx();
  const timeoutDriver = createEgoDriver({
    runner: async () => ({ stdout: '', stderr: '', code: null, timedOut: true }),
    timeoutMs: 1234,
    bin: 'ego-browser',
  });
  const timedOut = await timeoutDriver.check(ctx);
  assert.equal(timedOut.ok, false);
  assert.equal(timedOut.state, 'failed');
  assert.equal(timedOut.blocker.code, 'ego_timeout');
  assert.equal(timedOut.evidence.timeoutMs, 1234);

  const noResultDriver = createEgoDriver({
    runner: async () => ({ stdout: 'not a result', stderr: 'stderr text', code: 1, timedOut: false }),
    timeoutMs: 5000,
    bin: 'ego-browser',
  });
  const noResult = await noResultDriver.upload(ctx);
  assert.equal(noResult.ok, false);
  assert.equal(noResult.blocker.code, 'ego_no_result');
  assert.equal(noResult.evidence.code, 1);

  const badJsonDriver = createEgoDriver({
    runner: async () => ({
      stdout: `${RESULT_PREFIX}{bad json}\n`,
      stderr: '',
      code: 0,
      timedOut: false,
    }),
    timeoutMs: 5000,
    bin: 'ego-browser',
  });
  const badJson = await badJsonDriver.verify(ctx);
  assert.equal(badJson.ok, false);
  assert.equal(badJson.blocker.code, 'ego_result_parse_failed');

  const invalidShapeDriver = createEgoDriver({
    runner: async () => ({
      stdout: `${RESULT_PREFIX}[]\n`,
      stderr: '',
      code: 0,
      timedOut: false,
    }),
    timeoutMs: 5000,
    bin: 'ego-browser',
  });
  const invalidShape = await invalidShapeDriver.setCover(ctx);
  assert.equal(invalidShape.ok, false);
  assert.equal(invalidShape.blocker.code, 'ego_result_invalid');

  const runtimeDriver = createEgoDriver({
    runner: async () => {
      throw new RuntimeError('无法启动 ego-browser', 'ego_binary_not_found');
    },
    timeoutMs: 5000,
    bin: 'ego-browser',
  });
  await assert.rejects(() => runtimeDriver.check(ctx), (error) => error instanceof RuntimeError);
});

test('ego 驱动 finalPublish 只由 confirm-publish 调用，cleanupSpaces 使用独立脚本', async () => {
  const scripts = [];
  const results = [];
  const runner = async ({ script }) => {
    scripts.push(script);
    const next = results.shift() || {
      ok: true,
      state: 'published',
      evidence: { clicked: true, verified: true, url: 'https://example.test/work/1', successMarker: '发布成功' },
      session: { taskSpaceId: 21, pageLabel: 'p2' },
    };
    return {
      stdout: `${RESULT_PREFIX}${JSON.stringify(next)}\n`,
      stderr: '',
      code: 0,
      timedOut: false,
    };
  };
  const driver = createEgoDriver({ runner, timeoutMs: 5000, bin: 'ego-browser' });
  const ctx = makeCtx();
  const published = await driver.finalPublish(ctx);
  assert.equal(published.ok, true);
  assert.equal(published.state, 'published');
  assert.ok(scripts[0].includes('确认最终发布'));

  results.push({ ok: true, spaces: [{ id: 3, name: 'spacecut-publish:job-old', finished: true }] });
  const cleaned = await driver.cleanupSpaces({ keepJobIds: ['job-keep'] });
  assert.equal(cleaned.ok, true);
  assert.equal(cleaned.spaces.length, 1);
  assert.ok(scripts[1].includes('task.finish({ keep: [] })'));
  assert.ok(scripts[1].includes('job-keep'));
});
