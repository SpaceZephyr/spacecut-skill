import { COVER_RATIOS, PLATFORM_NAMES } from './constants.mjs';

function formatWeight(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '未知';
  return Number.isInteger(number) ? String(number) : number.toFixed(1).replace(/\.0$/, '');
}

function formatPercent(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '未知';
  return `${(Number(value) * 100).toFixed(2)}%`;
}

function formatBytes(bytes) {
  if (!Number.isFinite(Number(bytes))) return '未知';
  if (bytes < 1024) return `${bytes} 字节`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) return '未知';
  return `${Number(seconds).toFixed(2)} 秒`;
}

function formatValue(value) {
  if (typeof value === 'string') return value;
  return JSON.stringify(value);
}

function coverLine(ratio, status) {
  if (!status) return `  - ${ratio}：未提供`;
  if (status.ok) {
    return `  - ${ratio}：${status.path}（${status.width}x${status.height}，${status.format.toUpperCase()}，比例偏差 ${formatPercent(status.deviation)}）`;
  }
  if (status.reason === 'not_provided') return `  - ${ratio}：未提供`;
  if (status.reason === 'missing') {
    return `  - ${ratio}：缺失（${status.path || '未指定路径'}）`;
  }
  if (status.reason === 'invalid_format') {
    return `  - ${ratio}：格式无法解析（${status.path || '未指定路径'}）`;
  }
  if (status.reason === 'ratio_mismatch') {
    return `  - ${ratio}：比例不符（${status.width}x${status.height}，偏差 ${formatPercent(status.deviation)}）`;
  }
  if (status.reason === 'relative_path') {
    return `  - ${ratio}：必须是绝对路径（${status.path || ''}）`;
  }
  return `  - ${ratio}：不可用（${status.reason || '未知原因'}）`;
}

export function formatPreview(result, meta = {}) {
  const selected = meta.selectedPlatforms || result.selectedPlatforms;
  const lines = [];
  lines.push('SpaceCut 发布内容包预览');
  lines.push(`内容包路径：${meta.packagePath || '(未提供)'}`);
  if (meta.preparedPath) lines.push(`已生成内容包：${meta.preparedPath}`);
  lines.push('');
  lines.push('成片');
  const video = result.video;
  if (video) {
    lines.push(`  文件：${video.path}`);
    lines.push(`  文件名：${video.fileName}`);
    lines.push(
      `  信息：时长 ${formatDuration(video.duration)}，分辨率 ${video.width && video.height ? `${video.width}x${video.height}` : '未读取'}，大小 ${formatBytes(video.bytes)}`,
    );
    lines.push(`  SHA-256：${video.sha256 || '未知'}`);
    lines.push(
      `  探测方式：${video.probeMode === 'ffprobe' ? 'ffprobe' : '降级（ffprobe 不可用，仅校验文件大小和扩展名）'}`,
    );
    if (video.probeNote) lines.push(`  说明：${video.probeNote}`);
  } else {
    lines.push('  未读取到视频信息');
  }
  lines.push('');
  lines.push(
    `目标平台：${selected.map((id) => `${PLATFORM_NAMES[id] || id} (${id})`).join('、')}`,
  );
  lines.push('');
  lines.push(`标题：${result.normalized.title}`);
  lines.push('平台标题变体：');
  for (const platform of selected) {
    const variant = result.titleVariants[platform];
    if (!variant) continue;
    const name = PLATFORM_NAMES[platform] || platform;
    if (variant.mode === 'weighted') {
      lines.push(
        `  - ${name}：${variant.text}（加权长度 ${formatWeight(variant.length)}/${variant.limit}，${variant.overLimit ? '超限' : '未超限'}）`,
      );
    } else {
      lines.push(
        `  - ${name}：${variant.text}（字数 ${variant.length}/${variant.limit}，${variant.overLimit ? '超过提示上限' : '未超限'}）`,
      );
    }
    if (variant.overLimit) {
      lines.push(`    截断建议（未自动改写）：${variant.suggested}（长度 ${formatWeight(variant.suggestedLength)}）`);
    }
  }
  lines.push('');
  lines.push(`描述字数（不计空白）：${result.descriptionChars}`);
  lines.push(`话题（${result.normalized.topics.length} 个）：${result.normalized.topics.join('、')}`);
  lines.push('');
  lines.push('封面：');
  for (const ratio of COVER_RATIOS) {
    lines.push(coverLine(ratio, result.covers[ratio]));
  }
  lines.push('');
  lines.push('声明：');
  for (const [key, entry] of Object.entries(result.normalized.declarations || {})) {
    lines.push(`  - ${key}：value=${formatValue(entry.value)}，依据：${entry.basis}`);
  }
  lines.push('');
  lines.push(`商业内容：${result.normalized.commercial}`);
  lines.push(`内容包哈希（approval.package_sha256）：${result.hash}`);
  if (meta.approvalMatched === true) {
    lines.push('批准状态：已批准，approval.package_sha256 与当前内容包一致');
  } else if (meta.approvalPresent) {
    lines.push('批准状态：未通过，approval.package_sha256 与当前内容包不一致');
  } else {
    lines.push('批准状态：待用户确认，尚未写入 approval');
  }
  lines.push('');
  lines.push('平台就绪（内容包层面）：');
  for (const platform of selected) {
    const blockers = result.platformBlockers[platform] || [];
    const name = PLATFORM_NAMES[platform] || platform;
    if (blockers.length === 0) {
      lines.push(`  - ${name} (${platform})：就绪`);
    } else {
      lines.push(`  - ${name} (${platform})：阻塞`);
      for (const blocker of blockers) {
        lines.push(`    - ${blocker.message}`);
        if (blocker.code === 'title_over_limit' && blocker.details?.suggestedTitle) {
          lines.push(`      建议标题（未自动改写）：${blocker.details.suggestedTitle}`);
        }
      }
    }
  }
  if (result.warnings.length > 0) {
    lines.push('');
    lines.push('提示与警告：');
    for (const warning of result.warnings) {
      lines.push(`  - ${warning}`);
    }
  }
  lines.push('');
  lines.push('批准信息写入示例（内容包中 approval 字段不参与哈希计算）：');
  lines.push('  "approval": {');
  lines.push(`    "package_sha256": "${result.hash}",`);
  lines.push('    "approved_at": "<取得用户明确同意的时间>",');
  lines.push('    "note": "用户已明确同意发布本次内容"');
  lines.push('  }');
  lines.push('');
  lines.push('重要：必须先把以上完整预览展示给用户并取得明确同意，再写入 approval 并运行 run。');
  lines.push('已登录、权限已处理不等于批准。');
  return lines.join('\n');
}

export function formatJobSummary(job, options = {}) {
  const selected = options.selectedPlatforms || job.selectedPlatforms || [];
  const lines = [];
  lines.push(`任务 ID：${job.jobId}`);
  lines.push(`任务状态：${job.status || 'unknown'}`);
  lines.push(`驱动：${job.driver || '未知'}`);
  lines.push(`内容包哈希：${job.packageSha256 || '未知'}`);
  if (job.taskSpaceId !== null && job.taskSpaceId !== undefined) {
    lines.push(`任务空间 ID：${job.taskSpaceId}`);
  }
  if (job.retiredAt) lines.push(`退役时间：${job.retiredAt}`);
  if (job.abort) {
    lines.push(`全局中止：${job.abort.kind}，阶段 ${job.abort.phase || '未知'}，平台 ${job.abort.platform || '未知'}，原因：${job.abort.message || ''}`);
  }
  lines.push(`所选平台：${selected.map((id) => `${PLATFORM_NAMES[id] || id} (${id})`).join('、')}`);
  lines.push('');
  lines.push('平台状态：');
  for (const platform of selected) {
    const state = job.platforms?.[platform];
    if (!state) {
      lines.push(`  - ${PLATFORM_NAMES[platform] || platform} (${platform})：无状态记录`);
      continue;
    }
    lines.push(`  - ${PLATFORM_NAMES[platform] || platform} (${platform})：${state.state}`);
    if (state.draft?.id) {
      lines.push(`    草稿身份：${state.draft.id}${state.draft.url ? `，地址：${state.draft.url}` : ''}`);
    }
    if (state.cover?.ratio) {
      lines.push(`    封面：${state.cover.ratio}，${state.cover.path}，保存回执：${state.cover.receipt || '无'}`);
    }
    if (state.publish?.state) {
      lines.push(`    发布状态：${state.publish.state}${state.publish.url ? `，链接：${state.publish.url}` : ''}`);
    }
    if (state.blocker) {
      lines.push(`    阻塞：${state.blocker.kind || state.blocker.code || '未知'}，${state.blocker.message || ''}`);
    }
    if (state.needsAgent) {
      lines.push('    需要 Agent 或用户接手处理，处理后可用 status --set 写回状态');
    }
    if (Array.isArray(state.evidence) && state.evidence.length > 0) {
      const last = state.evidence[state.evidence.length - 1];
      lines.push(`    证据数量：${state.evidence.length}，最近证据：${last.file || last.path || '无'}`);
    }
    if (state.failedStep) {
      lines.push(`    最近失败步骤：${state.failedStep}`);
    }
  }
  return lines.join('\n');
}

export function formatInspectResult(platform, result) {
  const name = PLATFORM_NAMES[platform] || platform;
  const lines = [];
  lines.push(`  - ${name} (${platform})：${result.ok ? '复核通过' : '复核未通过'}，状态 ${result.state}`);
  if (result.evidence?.draft?.id) {
    lines.push(`    草稿身份：${result.evidence.draft.id}`);
  }
  if (result.evidence) {
    lines.push(
      `    页面就绪：${result.evidence.ready === true ? '是' : '否'}，草稿身份一致：${result.evidence.draftMatches === true ? '是' : '否'}，最终控件可见：${result.evidence.finalControlVisible === true ? '是' : '否'}`,
    );
  }
  if (result.blocker) {
    lines.push(`    原因：${result.blocker.code || result.blocker.kind || '未知'}，${result.blocker.message || ''}`);
  }
  return lines.join('\n');
}
