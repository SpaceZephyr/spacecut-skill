import fs from 'node:fs';
import path from 'node:path';
import { PLATFORM_IDS } from './constants.mjs';
import { ArgError } from './errors.mjs';
import { isReadableFile } from './fs-utils.mjs';

const PLATFORM_KEYS = new Set([
  'login',
  'upload',
  'prefill',
  'cover',
  'verify',
  'publish',
  'blocker',
  'blockerAt',
  'finalControl',
]);

const ABORT_PHASES = new Set(['check', 'upload', 'prefill', 'cover', 'verify', 'publish']);
const TOP_LEVEL_KEYS = new Set([
  'preset',
  'platform',
  'reason',
  'userHandoff',
  'inputChannel',
  'abort',
  'coverMissing',
  'platforms',
]);

function badScenario(message) {
  return new ArgError(message, 'invalid_mock_scenario');
}

function normalizeAbort(input) {
  let raw = input;
  if (typeof raw === 'string') {
    raw = { kind: raw };
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw badScenario('abort 必须是字符串或对象');
  }
  const rawKind = String(raw.kind || '');
  let kind;
  if (rawKind === 'user-handoff' || rawKind === 'user_handoff') kind = 'user_handoff';
  else if (rawKind === 'input-channel-broken' || rawKind === 'input_channel_broken') {
    kind = 'input_channel_broken';
  } else {
    throw badScenario(`未知 abort 类型：${rawKind}`);
  }
  const phase = raw.phase || (kind === 'user_handoff' ? 'upload' : 'prefill');
  if (!ABORT_PHASES.has(phase)) {
    throw badScenario(`abort.phase 不受支持：${phase}`);
  }
  let platform = null;
  if (raw.platform !== undefined && raw.platform !== null) {
    if (!PLATFORM_IDS.includes(raw.platform)) {
      throw badScenario(`abort.platform 不是有效平台：${raw.platform}`);
    }
    platform = raw.platform;
  }
  return { kind, phase, platform };
}

function validatePlatformConfig(platform, config) {
  if (!config || typeof config !== 'object' || Array.isArray(config)) {
    throw badScenario(`platforms.${platform} 必须是对象`);
  }
  for (const key of Object.keys(config)) {
    if (!PLATFORM_KEYS.has(key)) {
      throw badScenario(`platforms.${platform} 含未知字段：${key}`);
    }
  }
  const normalized = {};
  for (const key of Object.keys(config)) {
    const value = config[key];
    if (key === 'login') {
      if (!['ok', 'logged-out'].includes(value)) {
        throw badScenario(`platforms.${platform}.login 只能是 ok 或 logged-out`);
      }
      normalized.login = value;
    } else if (key === 'upload') {
      if (!['ok', 'fail'].includes(value)) {
        throw badScenario(`platforms.${platform}.upload 只能是 ok 或 fail`);
      }
      normalized.upload = value;
    } else if (key === 'prefill') {
      if (!['ok', 'blocked'].includes(value)) {
        throw badScenario(`platforms.${platform}.prefill 只能是 ok 或 blocked`);
      }
      normalized.prefill = value;
    } else if (key === 'cover') {
      if (!['ok', 'missing', 'fail'].includes(value)) {
        throw badScenario(`platforms.${platform}.cover 只能是 ok、missing 或 fail`);
      }
      normalized.cover = value;
    } else if (key === 'verify') {
      if (!['ok', 'fail'].includes(value)) {
        throw badScenario(`platforms.${platform}.verify 只能是 ok 或 fail`);
      }
      normalized.verify = value;
    } else if (key === 'publish') {
      if (!['ok', 'unconfirmed'].includes(value)) {
        throw badScenario(`platforms.${platform}.publish 只能是 ok 或 unconfirmed`);
      }
      normalized.publish = value;
    } else if (key === 'finalControl') {
      if (!['visible', 'hidden'].includes(value)) {
        throw badScenario(`platforms.${platform}.finalControl 只能是 visible 或 hidden`);
      }
      normalized.finalControl = value;
    } else if (key === 'blocker') {
      if (value !== null && typeof value !== 'string') {
        throw badScenario(`platforms.${platform}.blocker 必须是字符串或 null`);
      }
      normalized.blocker = value;
    } else if (key === 'blockerAt') {
      if (!['check', 'upload', 'prefill', 'cover', 'verify'].includes(value)) {
        throw badScenario(`platforms.${platform}.blockerAt 不受支持：${value}`);
      }
      normalized.blockerAt = value;
    }
  }
  if (normalized.blocker && !normalized.blockerAt) {
    normalized.blockerAt = 'upload';
  }
  return normalized;
}

export function normalizeScenario(input) {
  if (input === null || input === undefined) {
    return { platforms: {}, abort: null };
  }
  if (typeof input !== 'object' || Array.isArray(input)) {
    throw badScenario('mock 场景必须是 JSON 对象');
  }
  for (const key of Object.keys(input)) {
    if (!TOP_LEVEL_KEYS.has(key)) {
      throw badScenario(`mock 场景含未知字段：${key}`);
    }
  }

  const out = { platforms: {}, abort: null };
  const ensurePlatform = (platform) => {
    if (!PLATFORM_IDS.includes(platform)) {
      throw badScenario(`未知平台：${platform}`);
    }
    if (!out.platforms[platform]) out.platforms[platform] = {};
    return out.platforms[platform];
  };

  if (input.preset !== undefined) {
    const preset = input.preset;
    if (preset === 'all-ready') {
      // 默认场景，无需额外配置
    } else if (preset === 'user-handoff') {
      out.abort = { kind: 'user_handoff', phase: 'upload', platform: input.platform || null };
      if (out.abort.platform && !PLATFORM_IDS.includes(out.abort.platform)) {
        throw badScenario(`未知平台：${out.abort.platform}`);
      }
    } else if (preset === 'input-channel-broken') {
      out.abort = { kind: 'input_channel_broken', phase: 'prefill', platform: input.platform || null };
      if (out.abort.platform && !PLATFORM_IDS.includes(out.abort.platform)) {
        throw badScenario(`未知平台：${out.abort.platform}`);
      }
    } else if (preset === 'logged-out') {
      if (!input.platform) throw badScenario('preset logged-out 需要 platform');
      ensurePlatform(input.platform).login = 'logged-out';
    } else if (preset === 'upload-failed') {
      if (!input.platform) throw badScenario('preset upload-failed 需要 platform');
      ensurePlatform(input.platform).upload = 'fail';
    } else if (preset === 'blocker') {
      if (!input.platform) throw badScenario('preset blocker 需要 platform');
      ensurePlatform(input.platform).blocker = input.reason || 'risk_control';
      ensurePlatform(input.platform).blockerAt = 'upload';
    } else if (preset === 'cover-missing') {
      if (!input.platform) throw badScenario('preset cover-missing 需要 platform');
      ensurePlatform(input.platform).cover = 'missing';
    } else {
      throw badScenario(`未知 preset：${preset}`);
    }
  }

  if (input.userHandoff !== undefined && input.userHandoff !== false) {
    if (input.userHandoff === true) {
      out.abort = { kind: 'user_handoff', phase: 'upload', platform: null };
    } else if (typeof input.userHandoff === 'object' && !Array.isArray(input.userHandoff)) {
      out.abort = normalizeAbort({ ...input.userHandoff, kind: 'user_handoff' });
    } else {
      throw badScenario('userHandoff 必须是布尔值或对象');
    }
  }

  if (input.inputChannel !== undefined) {
    if (input.inputChannel !== 'broken' && input.inputChannel !== 'ok') {
      throw badScenario('inputChannel 只能是 broken 或 ok');
    }
    if (input.inputChannel === 'broken') {
      out.abort = { kind: 'input_channel_broken', phase: 'prefill', platform: null };
    }
  }

  if (input.abort !== undefined && input.abort !== null) {
    out.abort = normalizeAbort(input.abort);
  }

  if (input.coverMissing !== undefined) {
    if (!Array.isArray(input.coverMissing)) {
      throw badScenario('coverMissing 必须是平台 ID 数组');
    }
    for (const platform of input.coverMissing) {
      ensurePlatform(platform).cover = 'missing';
    }
  }

  if (input.platforms !== undefined) {
    if (!input.platforms || typeof input.platforms !== 'object' || Array.isArray(input.platforms)) {
      throw badScenario('platforms 必须是对象');
    }
    for (const [platform, config] of Object.entries(input.platforms)) {
      if (!PLATFORM_IDS.includes(platform)) {
        throw badScenario(`platforms 含未知平台：${platform}`);
      }
      const current = out.platforms[platform] || {};
      const validated = validatePlatformConfig(platform, config);
      out.platforms[platform] = { ...current, ...validated };
    }
  }

  for (const [platform, config] of Object.entries(out.platforms)) {
    out.platforms[platform] = validatePlatformConfig(platform, config);
  }

  return out;
}

export function loadMockScenario(options = {}) {
  const { option = null, env = process.env, cwd = process.cwd() } = options;
  let raw = option;
  if (raw === null || raw === undefined || raw === '') {
    raw = env.SPACECUT_PUBLISH_MOCK_SCENARIO;
  }
  if (raw === null || raw === undefined || raw === '') {
    return normalizeScenario({});
  }
  if (typeof raw === 'object') return normalizeScenario(raw);
  const text = String(raw).trim();
  if (text.startsWith('{') || text.startsWith('[')) {
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch (error) {
      throw badScenario(`mock 场景 JSON 无法解析：${error.message}`);
    }
    return normalizeScenario(parsed);
  }
  const file = path.resolve(cwd, text);
  if (!isReadableFile(file)) {
    throw new ArgError(`mock 场景文件不存在或不可读：${file}`, 'mock_scenario_not_found');
  }
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (error) {
    throw badScenario(`mock 场景文件 JSON 无法解析：${error.message}`);
  }
  return normalizeScenario(parsed);
}

function hash8(ctx) {
  return String(ctx.packageSha256 || '').slice(0, 8);
}

function mockDraftId(ctx) {
  return `mock-draft-${ctx.jobId}-${ctx.platform}-${hash8(ctx)}`;
}

function mockDraftUrl(ctx) {
  return `mock://spacecut-publish/draft/${ctx.jobId}/${ctx.platform}/${hash8(ctx)}`;
}

function mockPublishedUrl(ctx) {
  return `mock://spacecut-publish/work/${ctx.jobId}/${ctx.platform}/${hash8(ctx)}`;
}

function finalControlText(contract) {
  return contract?.finalControl?.allowedText?.[0] || '发布';
}

function loginFailure(step, platform) {
  return {
    ok: false,
    state: 'needs_user',
    needsAgent: true,
    blocker: {
      kind: 'login',
      code: 'login_required',
      message: '平台未登录，需要用户登录后继续',
      global: false,
    },
    evidence: { mock: true, step, platform, loggedIn: false },
  };
}

export function createMockDriver(scenarioInput = {}) {
  const scenario = normalizeScenario(scenarioInput);

  const configFor = (platform) => scenario.platforms[platform] || {};

  const abortResult = (step, platform) => {
    const abort = scenario.abort;
    if (!abort || abort.phase !== step) return null;
    if (abort.platform && abort.platform !== platform) return null;
    const isUser = abort.kind === 'user_handoff';
    const message = isUser ? '用户在浏览器中接管，任务暂停' : '共享输入通道损坏，停止整个任务';
    return {
      ok: false,
      state: isUser ? 'needs_user' : 'blocked',
      needsAgent: true,
      blocker: { kind: abort.kind, code: abort.kind, message, global: true },
      evidence: { mock: true, step, platform, abort: abort.kind, message },
    };
  };

  const blockerResult = (step, platform, config) => {
    if (!config.blocker) return null;
    const at = config.blockerAt || 'upload';
    if (at !== step) return null;
    const isRisk = config.blocker === 'risk_control';
    return {
      ok: false,
      state: 'blocked',
      needsAgent: true,
      blocker: {
        kind: isRisk ? 'risk_control' : 'blocked',
        code: config.blocker,
        message: `平台 blocker：${config.blocker}`,
        global: false,
      },
      evidence: { mock: true, step, platform, blocker: config.blocker },
    };
  };

  const check = (ctx) => {
    const { platform } = ctx;
    const config = configFor(platform);
    const aborted = abortResult('check', platform);
    if (aborted) return aborted;
    if (config.login === 'logged-out') return loginFailure('check', platform);
    const blocked = blockerResult('check', platform, config);
    if (blocked) return blocked;
    const ps = ctx.platformState || {};
    const completed = new Set(ps.completedSteps || []);
    const draftId = ps.draft?.id || null;
    const uploadCompleted = Boolean(
      draftId && (ps.upload?.completed === true || completed.has('upload')),
    );
    const prefillCompleted = Boolean(ps.prefill && completed.has('prefill'));
    return {
      ok: true,
      state: 'checking',
      needsAgent: false,
      evidence: {
        mock: true,
        step: 'check',
        platform,
        loggedIn: true,
        uploadCompleted,
        draftId,
        draftMatches: Boolean(draftId),
        prefillCompleted,
      },
    };
  };

  const upload = (ctx) => {
    const { platform, plan } = ctx;
    const config = configFor(platform);
    const aborted = abortResult('upload', platform);
    if (aborted) return aborted;
    if (config.login === 'logged-out') return loginFailure('upload', platform);
    if (config.upload === 'fail') {
      return {
        ok: false,
        state: 'failed',
        needsAgent: false,
        blocker: { kind: 'upload', code: 'upload_failed', message: '模拟上传失败', global: false },
        evidence: { mock: true, step: 'upload', platform, videoPath: plan.video?.path || null },
      };
    }
    const blocked = blockerResult('upload', platform, config);
    if (blocked) return blocked;
    const draftId = mockDraftId(ctx);
    return {
      ok: true,
      state: 'uploading',
      needsAgent: false,
      evidence: {
        mock: true,
        step: 'upload',
        platform,
        draftId,
        draft: { id: draftId, url: mockDraftUrl(ctx), title: plan.title },
        videoPath: plan.video?.path || null,
        videoSha256: plan.video?.sha256 || null,
        uploadComplete: true,
      },
    };
  };

  const prefill = (ctx) => {
    const { platform, plan } = ctx;
    const config = configFor(platform);
    const aborted = abortResult('prefill', platform);
    if (aborted) return aborted;
    if (config.login === 'logged-out') return loginFailure('prefill', platform);
    if (config.prefill === 'blocked') {
      return {
        ok: false,
        state: 'blocked',
        needsAgent: true,
        blocker: {
          kind: 'prefill',
          code: 'prefill_blocked',
          message: '模拟填写阶段被平台拦截',
          global: false,
        },
        evidence: { mock: true, step: 'prefill', platform, draftId: mockDraftId(ctx) },
      };
    }
    const blocked = blockerResult('prefill', platform, config);
    if (blocked) return blocked;
    return {
      ok: true,
      state: 'prefilling',
      needsAgent: false,
      evidence: {
        mock: true,
        step: 'prefill',
        platform,
        draftId: mockDraftId(ctx),
        title: plan.title,
        titleVariant: plan.titleVariant,
        descriptionChars: plan.descriptionChars,
        topics: plan.topics,
        declarations: plan.declarations,
        commercial: plan.commercial,
      },
    };
  };

  const setCover = (ctx) => {
    const { platform, plan } = ctx;
    const config = configFor(platform);
    const aborted = abortResult('cover', platform);
    if (aborted) return aborted;
    if (config.login === 'logged-out') return loginFailure('cover', platform);
    if (config.cover === 'missing') {
      return {
        ok: false,
        state: 'blocked',
        needsAgent: true,
        blocker: {
          kind: 'asset',
          code: 'cover_missing',
          message: '模拟平台封面素材缺失',
          global: false,
        },
        evidence: {
          mock: true,
          step: 'cover',
          platform,
          draftId: mockDraftId(ctx),
          ratio: plan.coverRatio,
          path: plan.coverPath,
        },
      };
    }
    if (config.cover === 'fail') {
      return {
        ok: false,
        state: 'failed',
        needsAgent: false,
        blocker: {
          kind: 'cover',
          code: 'cover_save_failed',
          message: '模拟封面保存失败',
          global: false,
        },
        evidence: {
          mock: true,
          step: 'cover',
          platform,
          draftId: mockDraftId(ctx),
          ratio: plan.coverRatio,
          path: plan.coverPath,
        },
      };
    }
    const blocked = blockerResult('cover', platform, config);
    if (blocked) return blocked;
    if (!plan.coverPath) {
      return {
        ok: false,
        state: 'blocked',
        needsAgent: true,
        blocker: {
          kind: 'asset',
          code: 'cover_missing',
          message: '内容包没有可用封面',
          global: false,
        },
        evidence: { mock: true, step: 'cover', platform, draftId: mockDraftId(ctx) },
      };
    }
    return {
      ok: true,
      state: 'cover',
      needsAgent: false,
      evidence: {
        mock: true,
        step: 'cover',
        platform,
        draftId: mockDraftId(ctx),
        draft: { id: mockDraftId(ctx), url: mockDraftUrl(ctx), title: plan.title },
        ratio: plan.coverRatio,
        path: plan.coverPath,
        saved: true,
        receiptId: `mock-cover-${ctx.jobId}-${platform}-${plan.coverRatio}-${hash8(ctx)}`,
      },
    };
  };

  const verify = (ctx) => {
    const { platform, plan, platformState, contract } = ctx;
    const config = configFor(platform);
    const aborted = abortResult('verify', platform);
    if (aborted) return aborted;
    if (config.login === 'logged-out') return loginFailure('verify', platform);
    if (config.verify === 'fail') {
      return {
        ok: false,
        state: 'failed',
        needsAgent: false,
        blocker: { kind: 'verify', code: 'verify_failed', message: '模拟验收失败', global: false },
        evidence: { mock: true, step: 'verify', platform, draftId: mockDraftId(ctx) },
      };
    }
    const blocked = blockerResult('verify', platform, config);
    if (blocked) return blocked;
    if (!platformState?.cover?.saved) {
      return {
        ok: false,
        state: 'blocked',
        needsAgent: true,
        blocker: {
          kind: 'asset',
          code: 'cover_receipt_missing',
          message: '缺少封面保存回执，无法验收',
          global: false,
        },
        evidence: { mock: true, step: 'verify', platform, draftId: mockDraftId(ctx) },
      };
    }
    const draftId = mockDraftId(ctx);
    return {
      ok: true,
      state: 'ready',
      needsAgent: false,
      evidence: {
        mock: true,
        step: 'verify',
        platform,
        ready: true,
        draft: { id: draftId, url: mockDraftUrl(ctx), title: plan.title },
        finalControl: {
          visible: config.finalControl !== 'hidden',
          text: finalControlText(contract),
        },
        coverReceipt: platformState?.cover?.receipt || null,
      },
    };
  };

  const inspect = (ctx) => {
    const { platform, plan, platformState, contract } = ctx;
    const ps = platformState || {};
    const draftId = mockDraftId(ctx);
    const draftUrl = mockDraftUrl(ctx);
    const observedDraft = { id: draftId, url: draftUrl, title: plan.title };

    if (ps.state === 'published') {
      return {
        ok: true,
        state: 'published',
        needsAgent: false,
        evidence: {
          mock: true,
          step: 'inspect',
          platform,
          ready: false,
          published: true,
          draft: ps.draft || observedDraft,
          draftMatches: Boolean(ps.draft?.id) && ps.draft.id === draftId,
          finalControlVisible: false,
          finalControlTexts: [],
          url: draftUrl,
          title: plan.title,
          snapshot: `mock snapshot platform=${platform} state=published`,
        },
      };
    }

    const config = configFor(platform);
    const finalVisible = config.finalControl !== 'hidden';
    const finalTexts = finalVisible ? [finalControlText(contract)] : [];

    if (ps.state !== 'ready') {
      return {
        ok: false,
        state: ps.state || 'pending',
        needsAgent: false,
        blocker: {
          kind: 'draft',
          code: 'not_ready',
          message: `平台当前状态为 ${ps.state || 'pending'}，不是 ready`,
          global: false,
        },
        evidence: {
          mock: true,
          step: 'inspect',
          platform,
          ready: false,
          published: false,
          draft: ps.draft || null,
          draftMatches: false,
          finalControlVisible: false,
          finalControlTexts: [],
          url: draftUrl,
          title: plan.title,
          snapshot: `mock snapshot platform=${platform} state=${ps.state || 'pending'}`,
        },
      };
    }

    const draftMatches = Boolean(
      ps.draft &&
        ps.draft.id === draftId &&
        ps.draft.title === plan.title &&
        (!ps.draft.url || ps.draft.url === draftUrl),
    );
    const ok = draftMatches && finalVisible;
    let blocker = null;
    if (!draftMatches) {
      blocker = {
        kind: 'draft',
        code: 'draft_identity_mismatch',
        message: '草稿身份与任务记录不一致',
        global: false,
      };
    } else if (!finalVisible) {
      blocker = {
        kind: 'ui',
        code: 'final_control_not_visible',
        message: '最终发布按钮不可见',
        global: false,
      };
    }
    return {
      ok,
      state: 'ready',
      needsAgent: !ok,
      blocker,
      evidence: {
        mock: true,
        step: 'inspect',
        platform,
        ready: true,
        published: false,
        draft: observedDraft,
        draftMatches,
        finalControlVisible: finalVisible,
        finalControlTexts: finalTexts,
        url: draftUrl,
        title: plan.title,
        snapshot: `mock snapshot platform=${platform} state=ready titlePresent=true draftMatches=${draftMatches} finalControlVisible=${finalVisible}`,
      },
    };
  };

  const finalPublish = (ctx) => {
    const { platform, plan, platformState, contract } = ctx;
    const config = configFor(platform);
    const aborted = abortResult('publish', platform);
    if (aborted) return aborted;
    if (config.login === 'logged-out') return loginFailure('publish', platform);
    const ps = platformState || {};
    if (ps.state !== 'ready') {
      return {
        ok: false,
        state: ps.state || 'blocked',
        needsAgent: true,
        blocker: {
          kind: 'draft',
          code: 'not_ready',
          message: '平台不是 ready 状态，拒绝执行最终发布',
          global: false,
        },
        evidence: { mock: true, step: 'finalPublish', platform, clicked: false },
      };
    }
    const draftId = mockDraftId(ctx);
    if (ps.draft?.id !== draftId || ps.draft?.title !== plan.title) {
      return {
        ok: false,
        state: 'blocked',
        needsAgent: true,
        blocker: {
          kind: 'draft',
          code: 'draft_identity_mismatch',
          message: '草稿身份不一致，拒绝点击最终发布',
          global: false,
        },
        evidence: { mock: true, step: 'finalPublish', platform, clicked: false },
      };
    }
    if (config.finalControl === 'hidden') {
      return {
        ok: false,
        state: 'blocked',
        needsAgent: true,
        blocker: {
          kind: 'ui',
          code: 'final_control_not_visible',
          message: '最终发布按钮不可见，拒绝点击',
          global: false,
        },
        evidence: { mock: true, step: 'finalPublish', platform, clicked: false },
      };
    }
    if (config.publish === 'unconfirmed') {
      return {
        ok: false,
        state: 'unconfirmed',
        needsAgent: true,
        blocker: {
          kind: 'unconfirmed',
          code: 'publish_unconfirmed',
          message: '发布结果未确认',
          global: false,
        },
        evidence: {
          mock: true,
          step: 'finalPublish',
          platform,
          clicked: true,
          verified: false,
          message: '发布结果未确认',
        },
      };
    }
    const url = mockPublishedUrl(ctx);
    return {
      ok: true,
      state: 'published',
      needsAgent: false,
      evidence: {
        mock: true,
        step: 'finalPublish',
        platform,
        clicked: true,
        verified: true,
        url,
        workId: `mock-work-${ctx.jobId}-${platform}-${hash8(ctx)}`,
        title: plan.title,
        coverRatio: plan.coverRatio,
        scope: '公开',
        finalControlText: finalControlText(contract),
        successMarker: 'mock 发布成功',
        draft: { id: draftId, url: mockDraftUrl(ctx), title: plan.title },
      },
    };
  };

  return { check, upload, prefill, setCover, verify, inspect, finalPublish };
}
