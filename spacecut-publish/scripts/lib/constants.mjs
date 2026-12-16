export const SKILL_NAME = 'spacecut-publish';

export const EXIT = Object.freeze({
  OK: 0,
  PARTIAL: 10,
  NOT_READY: 20,
  ARG: 2,
  RUNTIME: 3,
});

export const PLATFORM_IDS = Object.freeze([
  'xiaohongshu',
  'douyin',
  'bilibili',
  'wechat-channels',
]);

export const PLATFORM_NAMES = Object.freeze({
  xiaohongshu: '小红书',
  douyin: '抖音',
  bilibili: 'B站',
  'wechat-channels': '微信视频号',
});

export const COVER_RATIOS = Object.freeze(['3x4', '4x3', '16x9']);

export const COMMERCIAL_VALUES = Object.freeze(['none', 'reported', 'unreported']);

export const PLATFORM_STATES = Object.freeze([
  'pending',
  'checking',
  'uploading',
  'prefilling',
  'cover',
  'verifying',
  'ready',
  'published',
  'blocked',
  'needs_user',
  'failed',
  'unconfirmed',
]);

export const ABNORMAL_STATES = Object.freeze(['blocked', 'needs_user', 'failed', 'unconfirmed']);

export const MANUAL_SET_STATES = Object.freeze([
  'pending',
  'checking',
  'uploading',
  'prefilling',
  'cover',
  'verifying',
  'ready',
  'blocked',
  'needs_user',
  'failed',
]);

export const SUCCESS_STATES = Object.freeze(['ready', 'published']);

export const STEP_ORDER = Object.freeze(['check', 'upload', 'prefill', 'cover', 'verify']);

export const STEP_SUCCESS_STATE = Object.freeze({
  check: 'checking',
  upload: 'uploading',
  prefill: 'prefilling',
  cover: 'cover',
  verify: 'ready',
});

export const DRIVERS = Object.freeze(['mock', 'ego']);
export const OPERATIONS = Object.freeze(['new', 'resume', 'repost']);

export const GLOBAL_ABORT_KINDS = Object.freeze(['user_handoff', 'input_channel_broken']);

export const RESULT_PREFIX = '@@SPACECUT_RESULT@@';

export const JOB_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export const MAX_PARALLEL = 5;

export const DEFAULT_LOCK_TTL_MS = 6 * 60 * 60 * 1000;
export const DEFAULT_EGO_TIMEOUT_MS = 120 * 1000;
export const DEFAULT_UPLOAD_WAIT_MS = 120 * 1000;
export const DEFAULT_COVER_WAIT_MS = 30 * 1000;
export const DEFAULT_PUBLISH_WAIT_MS = 30 * 1000;

export const DEFAULT_SPACE_PREFIX = 'spacecut-publish:';

export const ALLOWED_VIDEO_EXTENSIONS = Object.freeze(['.mp4', '.mov', '.m4v', '.gif']);

export function isSuccessState(state) {
  return state === 'ready' || state === 'published';
}

export function isGlobalAbortKind(kind) {
  return GLOBAL_ABORT_KINDS.includes(kind);
}
