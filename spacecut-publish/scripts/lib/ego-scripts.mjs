import {
  DEFAULT_COVER_WAIT_MS,
  DEFAULT_PUBLISH_WAIT_MS,
  DEFAULT_UPLOAD_WAIT_MS,
  RESULT_PREFIX,
} from './constants.mjs';

const CHECK_BODY = `
let currentUrl = (await page.url()) || "";
let pageTitle = "";
try { pageTitle = await page.title(); } catch (e) { pageTitle = ""; }
let snapshot = await snap();
if (!currentUrl || currentUrl === "about:blank" || (CFG.entryHost && currentUrl.indexOf(CFG.entryHost) === -1)) {
  try {
    await page.goto(CFG.entryUrl, { timeout: 30000 });
    await page.waitForSelector("body", { state: "visible", timeout: 15000 }).catch(() => {});
  } catch (e) {
    return await needAgent("navigation_failed", "打开平台入口失败：" + String(e && e.message || e), { evidence: { url: currentUrl } });
  }
  currentUrl = (await page.url()) || "";
  try { pageTitle = await page.title(); } catch (e) { pageTitle = ""; }
  snapshot = await snap();
}
const text = snapshot + "\\n" + pageTitle;
const loginMarkers = (CFG.selectors.loginMarkers || []).map(markerText).filter(Boolean);
const loggedInMarkers = (CFG.selectors.loggedInMarkers || []).map(markerText).filter(Boolean);
const loginUrl = /login|signin|passport/i.test(currentUrl);
const hasLogin = loginUrl || loginMarkers.some((m) => text.indexOf(m) !== -1);
const hasLoggedIn = loggedInMarkers.some((m) => text.indexOf(m) !== -1);
if (hasLogin && !hasLoggedIn) {
  return { ok: false, state: "needs_user", needsAgent: true, blocker: { kind: "login", code: "login_required", message: "检测到登录页面，需要用户登录", global: false }, evidence: { step: "check", platform: CFG.platform, url: currentUrl, loggedIn: false, snapshot } };
}
if (!hasLoggedIn) {
  return await needAgent("login_state_unknown", "无法确定登录状态，请人工核对页面", { evidence: { url: currentUrl, title: pageTitle } });
}
const uploadMarkers = (CFG.selectors.uploadCompleteMarkers || []).map(markerText).filter(Boolean);
const hasUploadMarker = uploadMarkers.some((m) => snapshot.indexOf(m) !== -1);
const looksLikeDraft = /publish|upload|create|edit|draft/i.test(currentUrl);
const expected = CFG.expectedDraft || null;
if (expected && expected.id) {
  if (hasUploadMarker && looksLikeDraft) {
    return { ok: true, state: "checking", needsAgent: false, evidence: { step: "check", platform: CFG.platform, url: currentUrl, title: pageTitle, loggedIn: true, uploadCompleted: true, draftId: expected.id, draftMatches: true, prefillCompleted: null, snapshot: snapshot.slice(0, 6000) } };
  }
  return await needAgent("resume_state_unknown", "已存在草稿，但当前页面无法确认上传完成状态，请人工核对", { evidence: { url: currentUrl, title: pageTitle, expectedDraftId: expected.id } });
}
return { ok: true, state: "checking", needsAgent: false, evidence: { step: "check", platform: CFG.platform, url: currentUrl, title: pageTitle, loggedIn: true, uploadCompleted: false, draftId: null, draftMatches: false, prefillCompleted: null, snapshot: snapshot.slice(0, 6000) } };
`;

const UPLOAD_BODY = `
let currentUrl = (await page.url()) || "";
const onPlatform = Boolean(CFG.entryHost && currentUrl.indexOf(CFG.entryHost) !== -1);
const looksEditor = /publish|upload|create|edit|draft/i.test(currentUrl);
if (!onPlatform || currentUrl === "about:blank" || !looksEditor) {
  try {
    await page.goto(CFG.uploadUrl || CFG.entryUrl, { timeout: 30000 });
    await page.waitForSelector("body", { state: "visible", timeout: 15000 }).catch(() => {});
  } catch (e) {
    return await needAgent("navigation_failed", "打开发布或上传入口失败：" + String(e && e.message || e), { evidence: { url: currentUrl } });
  }
  currentUrl = (await page.url()) || "";
  await page.waitForTimeout(1000);
}
const inputCount = await page.evaluate(() => document.querySelectorAll('input[type="file"]').length).catch(() => -1);
if (inputCount !== 1) {
  return await needAgent("upload_input_ambiguous", "找到 " + inputCount + " 个文件输入框，无法确定视频上传入口", { evidence: { url: currentUrl } });
}
try {
  await page.setInputFiles('input[type="file"]', [CFG.videoPath]);
} catch (e) {
  return await needAgent("upload_input_failed", "设置上传文件失败：" + String(e && e.message || e), { evidence: { url: currentUrl } });
}
const markers = (CFG.selectors.uploadCompleteMarkers || []).map(markerText).filter(Boolean);
let completed = false;
let lastSnapshot = "";
const deadline = Date.now() + (CFG.uploadWaitMs || 120000);
while (Date.now() < deadline) {
  lastSnapshot = await snap();
  if (markers.some((m) => lastSnapshot.indexOf(m) !== -1)) { completed = true; break; }
  if (/上传失败|文件格式不支持|格式不支持|超过大小/.test(lastSnapshot)) {
    return { ok: false, state: "failed", needsAgent: false, blocker: { kind: "upload", code: "upload_failed", message: "页面上传失败提示", global: false }, evidence: { step: "upload", platform: CFG.platform, url: await page.url(), snapshot: lastSnapshot } };
  }
  await page.waitForTimeout(1000);
}
if (!completed) {
  return await needAgent("upload_state_unknown", "上传完成状态无法确认", { evidence: { url: await page.url() } });
}
const afterUrl = (await page.url()) || "";
const titleForId = CFG.title || "";
const draftId = afterUrl + "|" + titleForId;
return { ok: true, state: "uploading", needsAgent: false, evidence: { step: "upload", platform: CFG.platform, url: afterUrl, draft: { id: draftId, url: afterUrl, title: titleForId }, uploadComplete: true, snapshot: lastSnapshot.slice(0, 4000) } };
`;

const PREFILL_BODY = `
const snapshot = await snap();
const loginMarkers = (CFG.selectors.loginMarkers || []).map(markerText).filter(Boolean);
if (loginMarkers.some((m) => snapshot.indexOf(m) !== -1)) {
  return { ok: false, state: "needs_user", needsAgent: true, blocker: { kind: "login", code: "login_required", message: "页面出现登录提示，需要用户处理", global: false }, evidence: { step: "prefill", platform: CFG.platform, snapshot } };
}
const titleSelector = CFG.selectors.title;
if (!titleSelector) {
  return await needAgent("title_selector_missing", "缺少标题输入框定位提示", {});
}
try {
  await page.fill(titleSelector, CFG.title);
} catch (e) {
  return await needAgent("title_input_failed", "无法唯一定位或填写标题输入框：" + String(e && e.message || e), {});
}
const titleValue = await page.evaluate((sel) => { const el = document.querySelector(sel); if (!el) return null; if ("value" in el) return el.value; return el.textContent; }, titleSelector).catch(() => null);
if (titleValue !== CFG.title) {
  return await needAgent("title_value_mismatch", "标题写入后校验不一致", { fields: { expected: CFG.title, actual: titleValue } });
}
if (CFG.description) {
  const descriptionSelector = CFG.selectors.description;
  if (!descriptionSelector) {
    return await needAgent("description_selector_missing", "缺少描述输入框定位提示", {});
  }
  try {
    await page.fill(descriptionSelector, CFG.description);
  } catch (e) {
    return await needAgent("description_input_failed", "无法唯一定位或填写描述输入框：" + String(e && e.message || e), {});
  }
  const descriptionValue = await page.evaluate((sel) => { const el = document.querySelector(sel); if (!el) return null; if ("value" in el) return el.value; return el.textContent; }, descriptionSelector).catch(() => null);
  if (descriptionValue !== CFG.description) {
    return await needAgent("description_value_mismatch", "描述写入后校验不一致", { fields: { expected: CFG.description, actual: descriptionValue } });
  }
}
for (const topic of CFG.topics || []) {
  const topicInput = CFG.selectors.topicInput;
  if (!topicInput) {
    return await needAgent("topic_input_selector_missing", "缺少话题输入框定位提示", {});
  }
  try {
    await page.fill(topicInput, topic);
  } catch (e) {
    return await needAgent("topic_input_failed", "无法填写话题输入框：" + String(e && e.message || e), { fields: { topic } });
  }
  await page.waitForTimeout(800);
  const candidateSelector = CFG.selectors.topicCandidate || '[role="option"], li';
  const candidates = await page.evaluate(({ topicText, selector }) => {
    let nodes = [];
    try { nodes = Array.from(document.querySelectorAll(selector)); } catch (e) { nodes = []; }
    return nodes.map((node, index) => ({ index, text: String(node.textContent || "").replace(/\\s+/g, " ").trim() })).filter((item) => item.text && item.text.indexOf(topicText) !== -1).slice(0, 10);
  }, { topicText: topic, selector: candidateSelector }).catch(() => []);
  if (candidates.length === 0) {
    return await needAgent("topic_candidate_missing", "话题候选列表未找到匹配项：" + topic, { fields: { topic } });
  }
  const exact = candidates.filter((item) => item.text === topic || item.text === "#" + topic || item.text.indexOf(topic + " ") === 0 || item.text.indexOf("#" + topic + " ") === 0);
  const pool = exact.length === 1 ? exact : candidates.length === 1 ? candidates : [];
  if (pool.length !== 1) {
    return await needAgent("topic_candidate_ambiguous", "话题候选不唯一，需要人工点选：" + topic, { fields: { topic, candidates } });
  }
  const candidateText = pool[0].text;
  if (candidateText.indexOf('"') !== -1) {
    return await needAgent("topic_candidate_unclickable", "候选文本含引号，需要人工点选：" + topic, { fields: { topic, candidateText } });
  }
  try {
    await page.click('text="' + candidateText + '"');
  } catch (e) {
    return await needAgent("topic_candidate_click_failed", "无法点选话题候选：" + topic, { fields: { topic, candidateText } });
  }
  await page.waitForTimeout(500);
  const afterSnapshot = await snap();
  if (afterSnapshot.indexOf(topic) === -1) {
    return await needAgent("topic_node_unconfirmed", "点选话题后未确认话题节点：" + topic, { fields: { topic } });
  }
}
const finalSnapshot = await snap();
return { ok: true, state: "prefilling", needsAgent: false, evidence: { step: "prefill", platform: CFG.platform, title: CFG.title, descriptionChars: CFG.descriptionChars, topics: CFG.topics, snapshot: finalSnapshot.slice(0, 6000) } };
`;

const COVER_BODY = `
const coverSelector = CFG.selectors.coverInput || 'input[type="file"][accept*="image"]';
const count = await page.evaluate((sel) => { try { return document.querySelectorAll(sel).length; } catch (e) { return -1; } }, coverSelector).catch(() => -1);
if (count !== 1) {
  return await needAgent("cover_input_ambiguous", "找到 " + count + " 个封面文件输入框，无法唯一确定", { evidence: { url: await page.url() } });
}
try {
  await page.setInputFiles(coverSelector, [CFG.coverPath]);
} catch (e) {
  return await needAgent("cover_input_failed", "设置封面文件失败：" + String(e && e.message || e), { evidence: { url: await page.url() } });
}
const markers = (CFG.selectors.coverSavedMarkers || []).map(markerText).filter(Boolean);
let saved = false;
let lastSnapshot = "";
const deadline = Date.now() + (CFG.coverWaitMs || 30000);
while (Date.now() < deadline) {
  lastSnapshot = await snap();
  if (markers.some((m) => lastSnapshot.indexOf(m) !== -1)) { saved = true; break; }
  if (/保存失败|上传失败|格式不支持|尺寸不符|比例不符/.test(lastSnapshot)) {
    return { ok: false, state: "failed", needsAgent: false, blocker: { kind: "cover", code: "cover_save_failed", message: "封面保存出现失败提示", global: false }, evidence: { step: "cover", platform: CFG.platform, snapshot: lastSnapshot } };
  }
  await page.waitForTimeout(1000);
}
if (!saved) {
  return await needAgent("cover_save_unconfirmed", "未观察到封面保存成功提示，请人工确认封面已保存", { evidence: { url: await page.url() } });
}
const afterUrl = (await page.url()) || "";
const draftId = afterUrl + "|" + (CFG.title || "");
return { ok: true, state: "cover", needsAgent: false, evidence: { step: "cover", platform: CFG.platform, url: afterUrl, draft: { id: draftId, url: afterUrl, title: CFG.title || "" }, cover: { ratio: CFG.coverRatio, path: CFG.coverPath, saved: true, marker: markers.find((m) => lastSnapshot.indexOf(m) !== -1) || null }, snapshot: lastSnapshot.slice(0, 4000) } };
`;

const VERIFY_BODY = `
const snapshot = await snap();
const currentUrl = (await page.url()) || "";
const loginMarkers = (CFG.selectors.loginMarkers || []).map(markerText).filter(Boolean);
if (loginMarkers.some((m) => snapshot.indexOf(m) !== -1)) {
  return { ok: false, state: "needs_user", needsAgent: true, blocker: { kind: "login", code: "login_required", message: "页面出现登录提示，需要用户处理", global: false }, evidence: { step: "verify", platform: CFG.platform, snapshot } };
}
const titlePresent = snapshot.indexOf(CFG.title) !== -1;
const missingTopics = (CFG.topics || []).filter((topic) => snapshot.indexOf(topic) === -1);
const coverMarkers = (CFG.selectors.coverSavedMarkers || []).map(markerText).filter(Boolean);
const coverConfirmed = coverMarkers.some((m) => snapshot.indexOf(m) !== -1);
if (!titlePresent || missingTopics.length > 0) {
  return await needAgent("verify_fields_missing", "草稿页面未确认到标题或话题节点", { fields: { titlePresent, missingTopics } });
}
if (!coverConfirmed) {
  return await needAgent("cover_unconfirmed", "草稿页面未确认到封面保存提示", { fields: { coverMarkers } });
}
const draftId = currentUrl + "|" + CFG.title;
return { ok: true, state: "ready", needsAgent: false, evidence: { step: "verify", platform: CFG.platform, ready: true, url: currentUrl, draft: { id: draftId, url: currentUrl, title: CFG.title }, titlePresent, missingTopics, coverConfirmed, snapshot: snapshot.slice(0, 6000) } };
`;

const INSPECT_BODY = `
const currentUrl = (await page.url()) || "";
let pageTitle = "";
try { pageTitle = await page.title(); } catch (e) { pageTitle = ""; }
const snapshot = await snap();
const loginMarkers = (CFG.selectors.loginMarkers || []).map(markerText).filter(Boolean);
if (loginMarkers.some((m) => snapshot.indexOf(m) !== -1)) {
  return { ok: false, state: "needs_user", needsAgent: true, blocker: { kind: "login", code: "login_required", message: "页面出现登录提示，需要用户处理", global: false }, evidence: { step: "inspect", platform: CFG.platform, url: currentUrl, ready: false, draftMatches: false, finalControlVisible: false, finalControlTexts: [], snapshot } };
}
const expected = CFG.expectedDraft || null;
const draftId = currentUrl + "|" + (CFG.title || "");
const draftView = { id: draftId, url: currentUrl, title: CFG.title || "" };
const titlePresent = snapshot.indexOf(CFG.title) !== -1;
const draftMatches = Boolean(expected && expected.id && draftId === expected.id);
const finalControl = CFG.finalControl || {};
const allowedText = finalControl.allowedText || [];
const avoidText = finalControl.avoidText || [];
const finalTexts = await page.evaluate(({ allowed, avoid }) => {
  const nodes = Array.from(document.querySelectorAll('button, [role="button"], a'));
  const textOf = (el) => String(el.textContent || "").replace(/\\s+/g, " ").trim();
  const isVisible = (el) => { const rect = el.getBoundingClientRect(); const style = window.getComputedStyle(el); return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none"; };
  return nodes.filter((el) => isVisible(el)).map((el) => textOf(el)).filter((text) => text && allowed.some((t) => text === t) && !avoid.some((t) => text.indexOf(t) !== -1)).slice(0, 10);
}, { allowed: allowedText, avoid: avoidText }).catch(() => []);
const finalControlVisible = finalTexts.length > 0;
const ready = titlePresent;
const ok = ready && draftMatches && finalControlVisible;
let blocker = null;
if (!ready) blocker = { kind: "draft", code: "draft_title_missing", message: "页面上未找到草稿标题", global: false };
else if (!draftMatches) blocker = { kind: "draft", code: "draft_identity_mismatch", message: "草稿身份与任务记录不一致", global: false };
else if (!finalControlVisible) blocker = { kind: "ui", code: "final_control_not_visible", message: "最终发布按钮不可见", global: false };
return { ok, state: "ready", needsAgent: !ok, blocker, evidence: { step: "inspect", platform: CFG.platform, ready, published: false, draft: draftView, draftMatches, finalControlVisible, finalControlTexts: finalTexts, url: currentUrl, title: pageTitle, snapshot } };
`;

const FINAL_PUBLISH_BODY = `
const currentUrl = (await page.url()) || "";
let pageTitle = "";
try { pageTitle = await page.title(); } catch (e) { pageTitle = ""; }
const snapshot = await snap();
const expected = CFG.expectedDraft || null;
const draftId = currentUrl + "|" + (CFG.title || "");
const draftMatches = Boolean(expected && expected.id && draftId === expected.id);
const titlePresent = snapshot.indexOf(CFG.title) !== -1;
const finalControl = CFG.finalControl || {};
const allowedText = finalControl.allowedText || [];
const avoidText = finalControl.avoidText || [];
const finalTexts = await page.evaluate(({ allowed, avoid }) => {
  const nodes = Array.from(document.querySelectorAll('button, [role="button"], a'));
  const textOf = (el) => String(el.textContent || "").replace(/\\s+/g, " ").trim();
  const isVisible = (el) => { const rect = el.getBoundingClientRect(); const style = window.getComputedStyle(el); return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none"; };
  return nodes.filter((el) => isVisible(el)).map((el) => textOf(el)).filter((text) => text && allowed.some((t) => text === t) && !avoid.some((t) => text.indexOf(t) !== -1)).slice(0, 10);
}, { allowed: allowedText, avoid: avoidText }).catch(() => []);
if (!draftMatches || !titlePresent || finalTexts.length !== 1) {
  return await needAgent("final_guard_failed", "发布前核对失败：草稿身份、标题或最终控件不满足唯一可点击条件", { evidence: { url: currentUrl, title: pageTitle, draftMatches, titlePresent, finalTexts } });
}
const finalText = finalTexts[0];
if (finalText.indexOf('"') !== -1) {
  return await needAgent("final_control_unclickable", "最终控件文本含引号，需要人工处理", { evidence: { finalText } });
}
try {
  await page.click('text="' + finalText + '"', { label: "确认最终发布" });
} catch (e) {
  return { ok: false, state: "unconfirmed", needsAgent: true, blocker: { kind: "unconfirmed", code: "final_click_uncertain", message: "点击最终控件时出现异常，发布结果未确认", global: false }, evidence: { step: "finalPublish", platform: CFG.platform, clicked: false, verified: false, clickError: String(e && e.message || e), snapshot: await snap() } };
}
const successMarkers = (CFG.selectors.successMarkers || []).map(markerText).filter(Boolean);
let successMarker = null;
let successUrl = null;
const deadline = Date.now() + (CFG.publishWaitMs || 30000);
let afterSnapshot = "";
while (Date.now() < deadline) {
  afterSnapshot = await snap();
  const matched = successMarkers.find((m) => afterSnapshot.indexOf(m) !== -1);
  if (matched) { successMarker = matched; successUrl = (await page.url()) || currentUrl; break; }
  const nowUrl = (await page.url()) || "";
  if (nowUrl && nowUrl !== currentUrl && /success|published|note|video|work|detail/i.test(nowUrl)) { successMarker = "url_changed"; successUrl = nowUrl; break; }
  await page.waitForTimeout(1000);
}
if (!successMarker) {
  return { ok: false, state: "unconfirmed", needsAgent: true, blocker: { kind: "unconfirmed", code: "publish_unconfirmed", message: "发布结果未确认，不重复点击", global: false }, evidence: { step: "finalPublish", platform: CFG.platform, clicked: true, verified: false, url: (await page.url()) || currentUrl, snapshot: afterSnapshot || await snap() } };
}
const finalUrl = successUrl || (await page.url()) || currentUrl;
return { ok: true, state: "published", needsAgent: false, evidence: { step: "finalPublish", platform: CFG.platform, clicked: true, verified: true, url: finalUrl, finalControlText: finalText, successMarker, title: CFG.title, draft: { id: draftId, url: currentUrl, title: CFG.title }, snapshot: (afterSnapshot || await snap()).slice(0, 6000) } };
`;

const STEP_BODIES = {
  check: CHECK_BODY,
  upload: UPLOAD_BODY,
  prefill: PREFILL_BODY,
  cover: COVER_BODY,
  verify: VERIFY_BODY,
  inspect: INSPECT_BODY,
  finalPublish: FINAL_PUBLISH_BODY,
};

function hostOf(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return '';
  }
}

export function buildEgoScript(step, ctx) {
  const body = STEP_BODIES[step];
  if (!body) {
    throw new Error(`不支持的 ego 步骤：${step}`);
  }
  const { job, platformState, plan, contract } = ctx;
  const selectors = { ...(contract.selectors || {}) };
  delete selectors.finalButton;
  if (step !== 'finalPublish') delete selectors.successMarkers;
  const cfg = {
    step,
    platform: plan.platform,
    platformName: contract.name,
    jobId: job.jobId,
    spaceId: job.taskSpaceId ?? null,
    spaceName: job.spaceName || `spacecut-publish:${job.jobId}`,
    pageLabel: platformState?.pageLabel || null,
    usedLabels: ctx.usedLabels || [],
    entryHost: hostOf(contract.entry.url),
    entryUrl: contract.entry.url,
    uploadUrl: contract.entry.uploadUrl || contract.entry.url,
    title: plan.title,
    description: plan.description,
    descriptionChars: plan.descriptionChars,
    topics: plan.topics,
    coverPath: plan.coverPath,
    coverRatio: plan.coverRatio,
    videoPath: plan.video?.path || null,
    videoName: plan.video?.fileName || null,
    declarations: plan.declarations || {},
    commercial: plan.commercial,
    selectors,
    expectedDraft: platformState?.draft || null,
    uploadWaitMs: ctx.uploadWaitMs || DEFAULT_UPLOAD_WAIT_MS,
    coverWaitMs: ctx.coverWaitMs || DEFAULT_COVER_WAIT_MS,
    publishWaitMs: ctx.publishWaitMs || DEFAULT_PUBLISH_WAIT_MS,
  };
  if (step === 'inspect' || step === 'finalPublish') {
    cfg.finalControl = contract.finalControl || {};
  }

  const lines = [];
  lines.push(`const CFG = ${JSON.stringify(cfg)};`);
  lines.push(`const RESULT_PREFIX = ${JSON.stringify(RESULT_PREFIX)};`);
  lines.push('const emit = (payload) => { console.log(RESULT_PREFIX + JSON.stringify(payload)); };');
  lines.push('const main = async () => {');
  lines.push('  let task = null;');
  lines.push('  let page = null;');
  lines.push('  const markerText = (m) => String(m || "").replace(/^text=/, "").replace(/^"|"$/g, "").trim();');
  lines.push('  const session = () => (task ? { taskSpaceId: task.spaceId, pageLabel: page ? page.label : (CFG.pageLabel || null) } : null);');
  lines.push('  const finish = (payload) => { emit(Object.assign({}, payload, { session: session() })); };');
  lines.push('  try {');
  lines.push('    const spaceId = CFG.spaceId === undefined ? null : CFG.spaceId;');
  lines.push('    if (spaceId === null) {');
  lines.push('      task = await taskSpace(CFG.spaceName);');
  lines.push('    } else {');
  lines.push('      const spaces = await listTaskSpaces();');
  lines.push('      const existing = spaces.find((s) => String(s.id) === String(spaceId));');
  lines.push('      if (!existing) {');
  lines.push('        finish({ ok: false, state: "blocked", needsAgent: true, blocker: { kind: "draft", code: "task_space_missing", message: "任务空间不存在，请人工确认浏览器页面状态", global: false }, evidence: { step: CFG.step, platform: CFG.platform, snapshot: null } });');
  lines.push('        return;');
  lines.push('      }');
  lines.push('      try {');
  lines.push('        if (existing.ownership === "user") { task = await claimTaskSpace(existing.id); }');
  lines.push('        else if (existing.ownership === "agentDelegatedToUser") { task = await takeOverTaskSpace(existing.id); }');
  lines.push('        else { task = await taskSpace(existing.id); }');
  lines.push('      } catch (spaceError) {');
  lines.push('        finish({ ok: false, state: "blocked", needsAgent: true, blocker: { kind: "draft", code: "task_space_unavailable", message: "任务空间无法恢复：" + String(spaceError && spaceError.message || spaceError), global: false }, evidence: { step: CFG.step, platform: CFG.platform, snapshot: null } });');
  lines.push('        return;');
  lines.push('      }');
  lines.push('    }');
  lines.push('    const pages = await task.pages();');
  lines.push('    if (CFG.pageLabel) {');
  lines.push('      const found = pages.find((p) => p.label === CFG.pageLabel);');
  lines.push('      if (found) { page = found; }');
  lines.push('      else {');
  lines.push('        const tabs = await task.tabs();');
  lines.push('        const unmanaged = tabs.filter((t) => !t.label);');
  lines.push('        const hostMatched = unmanaged.filter((t) => !CFG.entryHost || String(t.url || "").indexOf(CFG.entryHost) !== -1);');
  lines.push('        const pool = hostMatched.length > 0 ? hostMatched : unmanaged;');
  lines.push('        if (pool.length === 1) {');
  lines.push('          page = await task.adopt(pool[0].page);');
  lines.push('        } else {');
  lines.push('          finish({ ok: false, state: "blocked", needsAgent: true, blocker: { kind: "draft", code: "page_label_missing", message: "无法唯一确定恢复页面，请人工核对标签页", global: false }, evidence: { step: CFG.step, platform: CFG.platform, snapshot: null, tabs: tabs.map((t) => ({ label: t.label || null, url: t.url || "", title: t.title || "" })) } });');
  lines.push('          return;');
  lines.push('        }');
  lines.push('      }');
  lines.push('    } else {');
  lines.push('      const used = new Set(CFG.usedLabels || []);');
  lines.push('      const free = pages.find((p) => !used.has(p.label));');
  lines.push('      if (free) { page = free; } else { page = await task.newPage(); }');
  lines.push('    }');
  lines.push('    const snap = async () => {');
  lines.push('      try { return await page.snapshot({ scope: "full_page" }); } catch (e1) {');
  lines.push('        try { return await page.snapshot(); } catch (e2) { return ""; }');
  lines.push('      }');
  lines.push('    };');
  lines.push('    const needAgent = async (code, message, extra) => {');
  lines.push('      const snapshot = await snap();');
  lines.push('      const info = extra || {};');
  lines.push('      return { ok: false, state: info.state || "blocked", needsAgent: true, blocker: { kind: info.kind || "ui", code, message, global: false }, evidence: Object.assign({ step: CFG.step, platform: CFG.platform, snapshot }, info.evidence || {}, info.fields ? { fields: info.fields } : {}) };');
  lines.push('    };');
  lines.push('    const result = await (async () => {');
  lines.push(body);
  lines.push('    })();');
  lines.push('    finish(result);');
  lines.push('  } catch (error) {');
  lines.push('    finish({ ok: false, state: "failed", needsAgent: false, blocker: { kind: "driver", code: "ego_script_error", message: String(error && error.message || error), global: false }, evidence: { step: CFG.step, platform: CFG.platform, error: String(error && error.message || error) } });');
  lines.push('  }');
  lines.push('};');
  lines.push('await main();');
  return lines.join('\n');
}

export function buildCleanupScript(options = {}) {
  const keepJobIds = options.keepJobIds || [];
  const prefix = options.prefix || 'spacecut-publish:';
  const cfg = { keepJobIds, prefix };
  const lines = [];
  lines.push(`const CFG = ${JSON.stringify(cfg)};`);
  lines.push(`const RESULT_PREFIX = ${JSON.stringify(RESULT_PREFIX)};`);
  lines.push('const main = async () => {');
  lines.push('  try {');
  lines.push('    const spaces = await listTaskSpaces();');
  lines.push('    const keep = new Set(CFG.keepJobIds || []);');
  lines.push('    const results = [];');
  lines.push('    for (const space of spaces) {');
  lines.push('      const name = String(space.name || "");');
  lines.push('      if (name.indexOf(CFG.prefix) !== 0) continue;');
  lines.push('      const jobId = name.slice(CFG.prefix.length);');
  lines.push('      if (keep.has(jobId)) { results.push({ id: space.id, name, skipped: true, reason: "active_job" }); continue; }');
  lines.push('      if (space.ownership === "user" || space.ownership === "agentDelegatedToUser" || space.ownership === "inactive") {');
  lines.push('        results.push({ id: space.id, name, skipped: true, reason: "ownership:" + String(space.ownership || "unknown") });');
  lines.push('        continue;');
  lines.push('      }');
  lines.push('      try {');
  lines.push('        const task = await taskSpace(space.id);');
  lines.push('        await task.finish({ keep: [] });');
  lines.push('        results.push({ id: space.id, name, finished: true });');
  lines.push('      } catch (error) {');
  lines.push('        results.push({ id: space.id, name, finished: false, error: String(error && error.message || error) });');
  lines.push('      }');
  lines.push('    }');
  lines.push('    console.log(RESULT_PREFIX + JSON.stringify({ ok: true, spaces: results }));');
  lines.push('  } catch (error) {');
  lines.push('    console.log(RESULT_PREFIX + JSON.stringify({ ok: false, spaces: [], error: String(error && error.message || error) }));');
  lines.push('  }');
  lines.push('};');
  lines.push('await main();');
  return lines.join('\n');
}
