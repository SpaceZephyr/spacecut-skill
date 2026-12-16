import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  buildTitleVariant,
  canonicalJson,
  computeApprovalHash,
  suggestWeightedTruncate,
  validatePackage,
  visibleCharCount,
  weightedLength,
} from '../scripts/lib/package.mjs';
import { ApprovalError, ValidationError } from '../scripts/lib/errors.mjs';
import { parseImageSize, ratioDeviation } from '../scripts/lib/image.mjs';
import { applyProjectToDraft, resolveProject } from '../scripts/lib/project.mjs';
import { getContract } from '../scripts/platforms/index.mjs';
import {
  ensureFixtures,
  makeDraft,
  makeJpegHeader,
  makePng,
  makeTempDir,
} from './helpers.mjs';

const fakeProbe = async () => ({
  mode: 'ffprobe',
  width: 192,
  height: 1080,
  duration: 12.5,
  codec: 'h264',
});

function validate(draft, extra = {}) {
  return validatePackage(draft, { probeVideo: fakeProbe, ...extra });
}

test('加权标题长度计算与截断建议不静默改写', async (t) => {
  assert.equal(weightedLength('abcd'), 2);
  assert.equal(weightedLength('中文'), 2);
  assert.equal(weightedLength('中文ab'), 3);
  assert.equal(weightedLength('a中'), 1.5);
  assert.equal(weightedLength('中文标题 abc'), 6);
  assert.equal(suggestWeightedTruncate('中'.repeat(20) + 'a', 20), '中'.repeat(20));

  const contract = getContract('xiaohongshu');
  const exact = buildTitleVariant('中'.repeat(20), contract);
  assert.equal(exact.length, 20);
  assert.equal(exact.overLimit, false);
  assert.equal(exact.suggested, '中'.repeat(20));

  const asciiOk = buildTitleVariant('a'.repeat(40), contract);
  assert.equal(asciiOk.length, 20);
  assert.equal(asciiOk.overLimit, false);

  const over = buildTitleVariant('中'.repeat(20) + 'a', contract);
  assert.equal(over.length, 20.5);
  assert.equal(over.overLimit, true);
  assert.equal(over.suggested, '中'.repeat(20));
  assert.equal(over.suggestedLength, 20);

  const dir = makeTempDir(t);
  const draft = makeDraft(dir);
  const okResult = await validate({ ...draft, title: '中'.repeat(20) });
  assert.deepEqual(okResult.platformBlockers.xiaohongshu, []);
  assert.equal(okResult.normalized.title, '中'.repeat(20));

  const overResult = await validate({ ...draft, title: '中'.repeat(20) + 'a' });
  const blockers = overResult.platformBlockers.xiaohongshu;
  assert.ok(blockers.some((item) => item.code === 'title_over_limit'));
  const titleBlocker = blockers.find((item) => item.code === 'title_over_limit');
  assert.equal(titleBlocker.details.suggestedTitle, '中'.repeat(20));
  assert.equal(overResult.normalized.title, '中'.repeat(20) + 'a');
  assert.equal(overResult.titleVariants.xiaohongshu.suggested, '中'.repeat(20));
  assert.equal(overResult.titleVariants.xiaohongshu.text, '中'.repeat(20) + 'a');

  // 其他平台只给出截断提示，不强制阻塞
  const longForVideoChannels = await validate({ ...draft, title: '这是一个超过十六个字符的标题用于测试' });
  assert.ok(!longForVideoChannels.platformBlockers['wechat-channels'].some((item) => item.code === 'title_over_limit'));
  assert.ok(longForVideoChannels.warnings.some((text) => text.includes('微信视频号') && text.includes('建议截断')));
});

test('描述可见字符计数不计算空白', async (t) => {
  assert.equal(visibleCharCount('你好 世界\n\t  ok'), 6);
  assert.equal(visibleCharCount('  \n\t '), 0);
  const dir = makeTempDir(t);
  const draft = makeDraft(dir, { description: '第一行 文字\n第二行\t文字' });
  const result = await validate(draft);
  assert.equal(result.descriptionChars, 10);
});

test('PNG 与 JPEG 头解析及封面比例 2% 容差', async (t) => {
  const png = parseImageSize(makePng(300, 400));
  assert.deepEqual(png, { format: 'png', width: 300, height: 400 });
  const jpeg = parseImageSize(makeJpegHeader(400, 300));
  assert.deepEqual(jpeg, { format: 'jpeg', width: 400, height: 300 });
  assert.equal(parseImageSize(Buffer.from('not an image')), null);

  const deviation = ratioDeviation(300, 397, '3x4');
  assert.ok(deviation < 0.02);

  const dir = makeTempDir(t);
  const fixtures = ensureFixtures(dir);
  const near = path.join(dir, 'cover-near.png');
  fs.writeFileSync(near, makePng(300, 397));
  const nearResult = await validate(makeDraft(dir, { covers: { '3x4': near } }));
  assert.deepEqual(nearResult.platformBlockers.xiaohongshu, []);

  const bad = path.join(dir, 'cover-bad.png');
  fs.writeFileSync(bad, makePng(300, 390));
  await assert.rejects(
    () => validate(makeDraft(dir, { covers: { '3x4': bad } })),
    (error) => {
      assert.ok(error instanceof ValidationError);
      assert.ok(error.problems.some((item) => item.includes('偏差超过 2%')));
      return true;
    },
  );

  const textCover = path.join(dir, 'cover.txt');
  fs.writeFileSync(textCover, 'plain text');
  await assert.rejects(
    () => validate(makeDraft(dir, { covers: { '3x4': textCover } })),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('PNG/JPEG')),
  );

  // 封面只影响需要的平台
  const only4x3 = await validate(makeDraft(dir, { covers: { '4x3': fixtures.cover4x3 } }));
  assert.ok(only4x3.platformBlockers.xiaohongshu.some((item) => item.code === 'cover_missing'));
  assert.equal(only4x3.platformBlockers.bilibili.length, 0);
  assert.equal(only4x3.platformBlockers.douyin.length, 0);
  assert.equal(only4x3.platformBlockers['wechat-channels'].length, 0);
  assert.equal(only4x3.platformPlans.bilibili.coverRatio, '4x3');

  const only3x4 = await validate(makeDraft(dir, { covers: { '3x4': fixtures.cover3x4 } }));
  assert.ok(only3x4.platformBlockers.bilibili.some((item) => item.code === 'cover_missing'));
  assert.equal(only3x4.platformBlockers.xiaohongshu.length, 0);
  assert.equal(only3x4.platformBlockers.douyin.length, 0);
  assert.equal(only3x4.platformBlockers['wechat-channels'].length, 0);
  assert.equal(only3x4.platformPlans.douyin.coverRatio, '3x4');

  const missingFile = path.join(dir, 'missing-4x3.png');
  const missingResult = await validate(
    makeDraft(dir, { covers: { '3x4': fixtures.cover3x4, '4x3': missingFile } }),
  );
  assert.ok(missingResult.platformBlockers.bilibili.some((item) => item.code === 'cover_missing'));
  assert.equal(missingResult.platformBlockers.xiaohongshu.length, 0);
});

test('视频校验记录大小与 SHA-256，并支持 ffprobe 降级', async (t) => {
  const dir = makeTempDir(t);
  const draft = makeDraft(dir);
  const result = await validate(draft);
  assert.equal(result.video.path, draft.video);
  assert.ok(result.video.bytes > 0);
  assert.match(result.video.sha256, /^[0-9a-f]{64}$/);
  assert.equal(result.video.width, 192);
  assert.equal(result.video.height, 1080);
  assert.equal(result.video.duration, 12.5);
  assert.equal(result.video.probeMode, 'ffprobe');

  const fallback = await validatePackage(draft, {
    probeVideo: async () => ({
      mode: 'fallback',
      width: null,
      height: null,
      duration: null,
      note: 'ffprobe 不可用，已降级为只校验文件大小和扩展名',
    }),
  });
  assert.equal(fallback.video.probeMode, 'fallback');
  assert.equal(fallback.video.width, null);
  assert.equal(fallback.video.bytes, result.video.bytes);
  assert.equal(fallback.video.sha256, result.video.sha256);
  assert.ok(fallback.warnings.some((item) => item.includes('降级')));

  await assert.rejects(
    () => validatePackage(draft, { probeVideo: async () => { throw new Error('bad video'); } }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('无法读取视频时长和分辨率')),
  );
});

test('视频路径、扩展名和空文件错误会阻塞校验', async (t) => {
  const dir = makeTempDir(t);
  const draft = makeDraft(dir);
  await assert.rejects(
    () => validate({ ...draft, video: 'video.mp4' }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('绝对路径')),
  );
  const wrongExt = path.join(dir, 'video.txt');
  fs.copyFileSync(draft.video, wrongExt);
  await assert.rejects(
    () => validate({ ...draft, video: wrongExt }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('扩展名不受支持')),
  );
  const empty = path.join(dir, 'empty.mp4');
  fs.writeFileSync(empty, '');
  await assert.rejects(
    () => validate({ ...draft, video: empty }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('大小为 0')),
  );
  const missing = path.join(dir, 'missing.mp4');
  await assert.rejects(
    () => validate({ ...draft, video: missing }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('不存在或不可读')),
  );
});

test('真实 ffprobe 可读取内嵌微型视频，不存在时可降级', async (t) => {
  const dir = makeTempDir(t);
  const draft = makeDraft(dir);
  const result = await validatePackage(draft);
  assert.ok(['ffprobe', 'fallback'].includes(result.video.probeMode));
  if (result.video.probeMode === 'ffprobe') {
    assert.equal(result.video.width, 144);
    assert.equal(result.video.height, 192);
    assert.ok(result.video.duration > 0.5);
  } else {
    assert.ok(result.warnings.some((item) => item.includes('降级')));
  }
  const injectedFallback = await validatePackage(draft, {
    probeVideo: async () => ({ mode: 'fallback', width: null, height: null, duration: null }),
  });
  assert.equal(injectedFallback.video.probeMode, 'fallback');
});

test('结构校验：话题数量、声明依据、商业内容、未知字段与平台', async (t) => {
  const dir = makeTempDir(t);
  const base = makeDraft(dir);

  await assert.rejects(
    () => validate({ ...base, topics: ['一', '二', '三'] }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('4 到 6')),
  );
  await assert.rejects(
    () => validate({ ...base, topics: ['一', '二', '三', '四', '五', '六', '七'] }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('4 到 6')),
  );
  await assert.rejects(
    () => validate({ ...base, topics: ['一', '一', '二', '三'] }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('重复')),
  );
  await assert.rejects(
    () => validate({
      ...base,
      declarations: { original: { value: true } },
    }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('缺少依据字段 basis')),
  );
  await assert.rejects(
    () => validate({ ...base, declarations: {} }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('至少包含一项声明')),
  );
  await assert.rejects(
    () => validate({ ...base, commercial: 'unknown' }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('commercial')),
  );
  await assert.rejects(
    () => validate({ ...base, extra: 1 }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('未知字段')),
  );
  await assert.rejects(
    () => validate({ ...base, platforms: ['xiaohongshu', 'weibo'] }),
    (error) => error instanceof ValidationError && error.problems.some((item) => item.includes('不是有效平台 ID')),
  );
  const onlyAi = await validate({ ...base, declarations: { ai_generated: { value: true, basis: '由模型生成' } } });
  assert.ok(onlyAi.platformBlockers.xiaohongshu.some((item) => item.code === 'declaration_missing'));

  for (const commercial of ['none', 'reported', 'unreported']) {
    const result = await validate({ ...base, commercial });
    assert.equal(result.normalized.commercial, commercial);
  }
});

test('批准哈希只覆盖去掉 approval 后的规范化内容包', async (t) => {
  const dir = makeTempDir(t);
  const draft = makeDraft(dir);
  const first = await validate(draft);
  const { approval: _approval, ...rest } = { ...draft, description: '这是描述 第一行\n第二行' };
  assert.equal(computeApprovalHash(first.normalized), first.hash);
  assert.equal(
    computeApprovalHash({ ...first.normalized, approval: { package_sha256: 'x', note: 'y' } }),
    first.hash,
  );
  assert.notEqual(
    canonicalJson({ b: 1, a: 2 }),
    canonicalJson({ a: 2, b: 1, c: 3 }),
  );
  assert.equal(canonicalJson({ b: 1, a: 2 }), '{"a":2,"b":1}');

  await assert.rejects(
    () => validatePackage(draft, { requireApproval: true, probeVideo: fakeProbe }),
    (error) => error instanceof ApprovalError && error.code === 'approval_missing',
  );
  await assert.rejects(
    () => validatePackage({ ...draft, approval: { package_sha256: '0'.repeat(64) } }, { requireApproval: true, probeVideo: fakeProbe }),
    (error) => error instanceof ApprovalError && error.code === 'approval_mismatch',
  );

  const approved = {
    ...draft,
    approval: {
      package_sha256: first.hash,
      approved_at: '2026-12-16T00:00:00.000Z',
      note: '用户明确同意',
      extra: 'approval 字段不参与哈希',
    },
  };
  const passed = await validatePackage(approved, { requireApproval: true, probeVideo: fakeProbe });
  assert.equal(passed.hash, first.hash);

  const changed = {
    ...approved,
    title: `${draft.title} 改了`,
  };
  await assert.rejects(
    () => validatePackage(changed, { requireApproval: true, probeVideo: fakeProbe }),
    (error) => error instanceof ApprovalError && error.code === 'approval_mismatch',
  );

  // 描述缺省和空字符串规范化一致
  const noDesc = await validate({ ...makeDraft(dir), description: undefined });
  const emptyDesc = await validate({ ...makeDraft(dir), description: '' });
  assert.equal(noDesc.hash, emptyDesc.hash);
  assert.equal(noDesc.normalized.description, '');
});

test('--project 帮助定位 SpaceCut 导出成片与封面', async (t) => {
  const dir = makeTempDir(t);
  const home = path.join(dir, 'home');
  const name = '2026-12-16-120000';
  const docDir = path.join(home, 'Documents', 'SpaceCut');
  fs.mkdirSync(path.join(docDir, name), { recursive: true });
  const exportedVideo = path.join(docDir, name, `${name}.mp4`);
  fs.copyFileSync(ensureFixtures(dir).video, exportedVideo);
  const exportedCover = path.join(docDir, `${name}-封面.jpg`);
  fs.writeFileSync(exportedCover, makeJpegHeader(160, 90));
  const projectDir = path.join(dir, `${name}.srproj`);
  fs.mkdirSync(projectDir, { recursive: true });
  fs.writeFileSync(path.join(projectDir, 'project.json'), '{}\n');

  const project = resolveProject(projectDir, { homeDir: home });
  assert.equal(project.name, name);
  assert.equal(project.video, exportedVideo);
  assert.equal(project.cover, exportedCover);

  const draft = { video: '@project', title: '标题', description: '', topics: ['一', '二', '三', '四'], covers: {}, platforms: ['xiaohongshu'], declarations: {}, commercial: 'none' };
  const resolved = applyProjectToDraft(draft, project);
  assert.equal(resolved.video, exportedVideo);
  assert.equal(resolved.covers['16x9'], exportedCover);

  const placeholderDraft = { ...draft, covers: { '16x9': '@project-cover' } };
  assert.equal(applyProjectToDraft(placeholderDraft, project).covers['16x9'], exportedCover);

  const fallbackProjectDir = path.join(dir, 'fallback.srproj');
  fs.mkdirSync(path.join(fallbackProjectDir, 'exports'), { recursive: true });
  fs.writeFileSync(path.join(fallbackProjectDir, 'project.json'), '{}\n');
  const fallbackVideo = path.join(fallbackProjectDir, 'exports', 'fallback.mp4');
  fs.copyFileSync(ensureFixtures(dir).video, fallbackVideo);
  const fallbackCover = path.join(fallbackProjectDir, 'exports', 'fallback-封面.jpg');
  fs.writeFileSync(fallbackCover, makeJpegHeader(160, 90));
  const fallback = resolveProject(fallbackProjectDir, { homeDir: path.join(dir, 'empty-home') });
  assert.equal(fallback.video, fallbackVideo);
  assert.equal(fallback.cover, fallbackCover);
});
