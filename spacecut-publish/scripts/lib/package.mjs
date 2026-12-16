import fs from 'node:fs';
import path from 'node:path';
import {
  ALLOWED_VIDEO_EXTENSIONS,
  COMMERCIAL_VALUES,
  COVER_RATIOS,
  PLATFORM_IDS,
} from './constants.mjs';
import { ApprovalError, ValidationError } from './errors.mjs';
import { isReadableFile, sha256File, sha256Text } from './fs-utils.mjs';
import { MAX_RATIO_DEVIATION, parseImageSize, ratioDeviation } from './image.mjs';
import { probeVideo as defaultProbeVideo } from './ffprobe.mjs';
import { getContract } from '../platforms/index.mjs';

const ALLOWED_TOP_LEVEL = new Set([
  'video',
  'title',
  'description',
  'topics',
  'covers',
  'platforms',
  'declarations',
  'commercial',
  'approval',
]);

const INVISIBLE_RE = /[\s\p{Cf}\p{Cc}]/u;

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

export function canonicalJson(value) {
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(',')}]`;
  }
  if (value && typeof value === 'object') {
    const keys = Object.keys(value).sort();
    return `{${keys
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value);
}

export function computeApprovalHash(normalized) {
  const { approval: _approval, ...rest } = normalized;
  return sha256Text(canonicalJson(rest));
}

export function weightedLength(text, asciiWeight = 0.5, otherWeight = 1) {
  let total = 0;
  for (const ch of String(text ?? '')) {
    const codePoint = ch.codePointAt(0);
    total += codePoint <= 0x7f ? asciiWeight : otherWeight;
  }
  return Math.round(total * 1e6) / 1e6;
}

export function suggestWeightedTruncate(text, max, asciiWeight = 0.5, otherWeight = 1) {
  let total = 0;
  let out = '';
  for (const ch of String(text ?? '')) {
    const codePoint = ch.codePointAt(0);
    const weight = codePoint <= 0x7f ? asciiWeight : otherWeight;
    if (total + weight > max + 1e-9) break;
    out += ch;
    total += weight;
  }
  return out;
}

export function visibleCharCount(text) {
  let count = 0;
  for (const ch of String(text ?? '')) {
    if (INVISIBLE_RE.test(ch)) continue;
    count += 1;
  }
  return count;
}

export function buildTitleVariant(title, contract) {
  const limit = contract.fieldLimits.title;
  if (limit.mode === 'weighted') {
    const asciiWeight = limit.asciiWeight ?? 0.5;
    const otherWeight = limit.otherWeight ?? 1;
    const length = weightedLength(title, asciiWeight, otherWeight);
    const overLimit = length > limit.max + 1e-9;
    const suggested = overLimit
      ? suggestWeightedTruncate(title, limit.max, asciiWeight, otherWeight)
      : title;
    return {
      mode: 'weighted',
      text: title,
      length,
      limit: limit.max,
      asciiWeight,
      otherWeight,
      overLimit,
      suggested,
      suggestedLength: weightedLength(suggested, asciiWeight, otherWeight),
      hardBlock: overLimit,
    };
  }
  const codePoints = Array.from(String(title ?? ''));
  const length = codePoints.length;
  const overLimit = length > limit.max;
  const suggested = overLimit ? codePoints.slice(0, limit.max).join('') : title;
  return {
    mode: 'chars',
    text: title,
    length,
    limit: limit.max,
    overLimit,
    suggested,
    suggestedLength: Array.from(suggested).length,
    hardBlock: false,
  };
}

export async function validatePackage(raw, options = {}) {
  const {
    requireApproval = false,
    probeVideo = defaultProbeVideo,
    hashFile = sha256File,
  } = options;
  const problems = [];
  const warnings = [];

  if (!isPlainObject(raw)) {
    throw new ValidationError('内容包必须是 JSON 对象', ['内容包顶层必须是对象']);
  }

  for (const key of Object.keys(raw)) {
    if (!ALLOWED_TOP_LEVEL.has(key)) {
      problems.push(`未知字段：${key}`);
    }
  }

  let approval = null;
  if (raw.approval !== undefined && raw.approval !== null) {
    if (!isPlainObject(raw.approval)) {
      problems.push('approval 必须是对象');
    } else {
      approval = raw.approval;
    }
  }

  // 视频
  let videoInfo = null;
  const videoRaw = raw.video;
  if (typeof videoRaw !== 'string' || videoRaw.trim() === '') {
    problems.push('video 必须是非空字符串');
  } else if (!path.isAbsolute(videoRaw)) {
    problems.push('video 必须是绝对路径');
  } else if (!isReadableFile(videoRaw)) {
    problems.push(`video 文件不存在或不可读：${videoRaw}`);
  } else {
    const ext = path.extname(videoRaw).toLowerCase();
    if (!ALLOWED_VIDEO_EXTENSIONS.includes(ext)) {
      problems.push(`video 扩展名不受支持：${ext || '(无)'}`);
    } else {
      let stat = null;
      try {
        stat = fs.statSync(videoRaw);
      } catch {
        problems.push(`无法读取 video 文件信息：${videoRaw}`);
      }
      if (stat) {
        if (stat.size <= 0) {
          problems.push('video 文件大小为 0');
        } else {
          let digest = null;
          try {
            digest = await hashFile(videoRaw);
          } catch {
            problems.push('无法计算 video 的 SHA-256');
          }
          let probe = null;
          try {
            probe = await probeVideo(videoRaw);
          } catch (error) {
            problems.push(`无法读取视频时长和分辨率：${error.message}`);
          }
          if (probe) {
            if (probe.mode === 'fallback') {
              warnings.push(probe.note || 'ffprobe 不可用，已降级为只校验文件大小和扩展名');
            }
            videoInfo = {
              path: videoRaw,
              fileName: path.basename(videoRaw),
              bytes: stat.size,
              sha256: digest,
              probeMode: probe.mode,
              width: probe.width ?? null,
              height: probe.height ?? null,
              duration: probe.duration ?? null,
              codec: probe.codec ?? null,
              probeNote: probe.note || null,
            };
          }
        }
      }
    }
  }

  // 标题
  let title = null;
  if (typeof raw.title !== 'string' || raw.title.trim() === '') {
    problems.push('title 必须是非空字符串');
  } else {
    title = raw.title;
  }

  // 描述
  let description = '';
  if (raw.description === undefined || raw.description === null) {
    description = '';
  } else if (typeof raw.description !== 'string') {
    problems.push('description 必须是字符串');
  } else {
    description = raw.description;
  }

  // 话题
  let topics = [];
  if (!Array.isArray(raw.topics)) {
    problems.push('topics 必须是数组');
  } else {
    const seen = new Set();
    for (const [index, item] of raw.topics.entries()) {
      if (typeof item !== 'string' || item.trim() === '') {
        problems.push(`topics[${index}] 必须是非空字符串`);
        continue;
      }
      const value = item.trim();
      if (seen.has(value)) {
        problems.push(`topics 存在重复项：${value}`);
        continue;
      }
      seen.add(value);
      topics.push(value);
    }
    if (raw.topics.length < 4 || raw.topics.length > 6) {
      problems.push('topics 数量必须在 4 到 6 之间');
    }
  }

  // 封面
  const coverStatus = {};
  for (const ratio of COVER_RATIOS) {
    coverStatus[ratio] = { ok: false, reason: 'not_provided' };
  }
  const coversNormalized = {};
  const coversRaw = raw.covers;
  if (!isPlainObject(coversRaw)) {
    problems.push('covers 必须是对象，键为 3x4、4x3、16x9');
  } else {
    for (const key of Object.keys(coversRaw)) {
      if (!COVER_RATIOS.includes(key)) {
        problems.push(`covers 含未知画幅键：${key}`);
      }
    }
    for (const ratio of COVER_RATIOS) {
      if (!Object.prototype.hasOwnProperty.call(coversRaw, ratio)) continue;
      const value = coversRaw[ratio];
      if (typeof value !== 'string' || value.trim() === '') {
        problems.push(`covers.${ratio} 必须是非空绝对路径`);
        coverStatus[ratio] = { ok: false, reason: 'invalid_path' };
        continue;
      }
      if (!path.isAbsolute(value)) {
        problems.push(`covers.${ratio} 必须是绝对路径`);
        coverStatus[ratio] = { ok: false, reason: 'relative_path', path: value };
        continue;
      }
      coversNormalized[ratio] = value;
      if (!isReadableFile(value)) {
        coverStatus[ratio] = {
          ok: false,
          reason: 'missing',
          path: value,
          problem: `封面文件不存在或不可读：${value}`,
        };
        continue;
      }
      let buffer;
      try {
        buffer = fs.readFileSync(value);
      } catch {
        coverStatus[ratio] = {
          ok: false,
          reason: 'missing',
          path: value,
          problem: `封面文件不可读：${value}`,
        };
        continue;
      }
      if (buffer.length === 0) {
        coverStatus[ratio] = {
          ok: false,
          reason: 'missing',
          path: value,
          problem: `封面文件为空：${value}`,
        };
        continue;
      }
      const dims = parseImageSize(buffer);
      if (!dims) {
        problems.push(`covers.${ratio} 不是可解析的 PNG/JPEG：${value}`);
        coverStatus[ratio] = { ok: false, reason: 'invalid_format', path: value };
        continue;
      }
      const deviation = ratioDeviation(dims.width, dims.height, ratio);
      if (deviation === null || deviation > MAX_RATIO_DEVIATION) {
        const percent = deviation === null ? '未知' : `${(deviation * 100).toFixed(2)}%`;
        problems.push(
          `covers.${ratio} 画幅与声明比例偏差超过 2%：实际 ${dims.width}x${dims.height}，偏差 ${percent}`,
        );
        coverStatus[ratio] = {
          ok: false,
          reason: 'ratio_mismatch',
          path: value,
          format: dims.format,
          width: dims.width,
          height: dims.height,
          deviation,
        };
        continue;
      }
      coverStatus[ratio] = {
        ok: true,
        path: value,
        format: dims.format,
        width: dims.width,
        height: dims.height,
        ratio,
        ratioValue: dims.width / dims.height,
        deviation,
      };
    }
  }

  // 平台
  let platforms = [];
  if (!Array.isArray(raw.platforms) || raw.platforms.length === 0) {
    problems.push('platforms 必须是非空数组');
  } else {
    for (const [index, item] of raw.platforms.entries()) {
      if (typeof item !== 'string' || !PLATFORM_IDS.includes(item)) {
        problems.push(`platforms[${index}] 不是有效平台 ID：${item}`);
        continue;
      }
      if (!platforms.includes(item)) platforms.push(item);
    }
    if (platforms.length === 0) {
      problems.push('platforms 至少包含一个有效平台');
    }
  }

  // 声明
  let declarations = null;
  if (!isPlainObject(raw.declarations)) {
    problems.push('declarations 必须是对象，每个声明包含 value 和 basis');
  } else {
    const keys = Object.keys(raw.declarations);
    if (keys.length === 0) {
      problems.push('declarations 至少包含一项声明及依据');
    }
    declarations = {};
    for (const key of keys) {
      if (!key.trim()) {
        problems.push('declarations 含空键');
        continue;
      }
      const entry = raw.declarations[key];
      if (!isPlainObject(entry)) {
        problems.push(`declarations.${key} 必须是对象`);
        continue;
      }
      if (typeof entry.basis !== 'string' || entry.basis.trim() === '') {
        problems.push(`声明 ${key} 缺少依据字段 basis，不能从内容推断`);
        continue;
      }
      if (
        typeof entry.value !== 'boolean' &&
        (typeof entry.value !== 'string' || entry.value.trim() === '')
      ) {
        problems.push(`声明 ${key} 缺少有效 value（布尔值或非空字符串）`);
        continue;
      }
      declarations[key] = {
        ...entry,
        value: typeof entry.value === 'string' ? entry.value.trim() : entry.value,
        basis: entry.basis.trim(),
      };
    }
  }

  // 商业内容
  let commercial = raw.commercial;
  if (typeof commercial !== 'string' || !COMMERCIAL_VALUES.includes(commercial)) {
    problems.push('commercial 必须是 none、reported 或 unreported');
  }

  if (problems.length > 0) {
    throw new ValidationError('内容包校验失败', problems);
  }

  const normalized = {
    video: raw.video,
    title,
    description,
    topics,
    covers: coversNormalized,
    platforms,
    declarations,
    commercial,
  };
  const hash = computeApprovalHash(normalized);

  if (requireApproval) {
    if (!approval) {
      throw new ApprovalError(
        '缺少 approval 字段。必须先向用户展示完整预览并取得明确同意，再写入 approval 并运行。',
        'approval_missing',
      );
    }
    const approvedHash =
      typeof approval.package_sha256 === 'string' ? approval.package_sha256.trim().toLowerCase() : '';
    if (!approvedHash) {
      throw new ApprovalError(
        'approval.package_sha256 缺失。必须先向用户展示完整预览并取得明确同意，再写入 approval 并运行。',
        'approval_missing',
      );
    }
    if (approvedHash !== hash) {
      throw new ApprovalError(
        `批准哈希不匹配：内容包已变化或批准对应其他内容。期望 ${hash}，收到 ${approval.package_sha256}`,
        'approval_mismatch',
        [{ expected: hash, actual: approval.package_sha256 }],
      );
    }
  }

  const descriptionChars = visibleCharCount(description);
  const titleVariants = {};
  const platformBlockers = {};
  const platformPlans = {};

  for (const platform of PLATFORM_IDS) {
    const contract = getContract(platform);
    const variant = buildTitleVariant(title, contract);
    titleVariants[platform] = variant;

    const blockers = [];
    if (variant.overLimit && variant.hardBlock) {
      blockers.push({
        kind: 'asset',
        code: 'title_over_limit',
        message: `${contract.name} 标题超出加权上限 ${variant.limit}，当前 ${variant.length}，未改写原标题`,
        details: {
          length: variant.length,
          limit: variant.limit,
          suggestedTitle: variant.suggested,
        },
      });
    }

    let chosenRatio = null;
    for (const ratio of contract.coverRatios) {
      if (coverStatus[ratio] && coverStatus[ratio].ok) {
        chosenRatio = ratio;
        break;
      }
    }
    if (!chosenRatio) {
      blockers.push({
        kind: 'asset',
        code: 'cover_missing',
        message: `${contract.name} 缺少可用封面，需要画幅：${contract.coverRatios.join(' 或 ')}`,
        details: { requiredRatios: contract.coverRatios },
      });
    }

    for (const declaration of contract.declarations || []) {
      if (
        declaration.required &&
        (!declarations || !Object.prototype.hasOwnProperty.call(declarations, declaration.key))
      ) {
        blockers.push({
          kind: 'asset',
          code: 'declaration_missing',
          message: `${contract.name} 需要声明 ${declaration.label || declaration.key}，请在 declarations.${declaration.key} 提供 value 和 basis`,
          details: { key: declaration.key, label: declaration.label || declaration.key },
        });
      }
    }

    if (variant.overLimit && !variant.hardBlock) {
      warnings.push(
        `${contract.name} 标题超过契约提示上限 ${variant.limit}，当前 ${variant.length}，建议截断为：${variant.suggested}`,
      );
    }
    const descriptionLimit = contract.fieldLimits.description.max;
    if (descriptionLimit && descriptionChars > descriptionLimit) {
      warnings.push(
        `${contract.name} 描述可见字数 ${descriptionChars} 超过契约提示上限 ${descriptionLimit}，以当前页面限制为准`,
      );
    }

    platformBlockers[platform] = blockers;
    platformPlans[platform] = {
      platform,
      name: contract.name,
      contract,
      title,
      titleVariant: variant,
      description,
      descriptionChars,
      topics: [...topics],
      coverRatio: chosenRatio,
      coverPath: chosenRatio ? coverStatus[chosenRatio].path : null,
      cover: chosenRatio ? coverStatus[chosenRatio] : null,
      declarations: { ...declarations },
      declarationItems: contract.declarations || [],
      commercial,
      video: videoInfo,
    };
  }

  if (commercial === 'unreported') {
    warnings.push('商业内容状态为 unreported，发布前需要在平台完成相关声明，不要跳过');
  }

  return {
    normalized,
    hash,
    approval,
    video: videoInfo,
    covers: coverStatus,
    titleVariants,
    platformBlockers,
    platformPlans,
    selectedPlatforms: platforms,
    warnings,
    descriptionChars,
  };
}
