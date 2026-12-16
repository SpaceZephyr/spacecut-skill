"""报告渲染：中文文本报告与结构化 JSON。"""

from __future__ import annotations

import datetime
from typing import Dict, List, Optional

from fc_engine import (
    PLATFORM_LABELS, fmt_timecode, format_region, MAX_HITS_RENDER, verdict_from_findings,
)

SCHEMA_VERSION = "1.0"
TOOL_NAME = "spacecut-frame-check"
TOOL_LABEL = "SpaceCut 抽帧检测"

STATIC_UNCOVERED = [
    "音频与口播内容未检测，本工具只看画面。",
    "只检测抽帧画面，两帧之间转瞬即逝的闪现可能漏检。",
    "图像 logo 未做图像识别，水印只通过画面文字和画面形态判断。",
    "未检查音乐、字体、肖像等版权素材。",
    "规则是发前预检，不代表任何平台的实际审核结论。",
]

LAYER_LABELS = {
    "block": "硬拦截",
    "warn": "警告",
    "observe": "观察",
    "allow": "白名单",
}


def _clean_frame(frame: dict, index: int) -> dict:
    out = {
        "index": index,
        "time": round(float(frame.get("time", 0.0) or 0.0), 3),
        "timecode": fmt_timecode(frame.get("time", 0.0)),
        "file": frame.get("frame") or frame.get("file") or "",
        "width": frame.get("width"),
        "height": frame.get("height"),
        "text_lines": frame.get("text_lines") or [],
        "barcodes": frame.get("barcodes") or [],
        "visual": frame.get("visual"),
    }
    if frame.get("error"):
        out["error"] = frame.get("error")
    return out


def build_report(
    *,
    platform: str,
    mode: str,
    frames: List[dict],
    evaluation: dict,
    video: Optional[str] = None,
    video_meta: Optional[dict] = None,
    sampling: Optional[dict] = None,
    ocr_json: Optional[str] = None,
    rules_path: Optional[str] = None,
    rules_doc: Optional[dict] = None,
    profile_path: Optional[str] = None,
    profile: Optional[dict] = None,
    frames_dir: Optional[str] = None,
    elapsed: Optional[float] = None,
    extra_uncovered: Optional[List[str]] = None,
) -> dict:
    """组装完整 JSON 报告结构。"""
    meta = video_meta or {}
    findings = evaluation.get("findings") or []
    verdict = evaluation.get("verdict") or verdict_from_findings(findings)
    duration = meta.get("duration")
    if duration is None and frames:
        duration = round(max(float(f.get("time", 0.0) or 0.0) for f in frames), 3)
    input_summary = {
        "mode": mode,
        "video": video,
        "video_name": video.rsplit("/", 1)[-1] if video else None,
        "platform": platform,
        "platform_label": PLATFORM_LABELS.get(platform, platform),
        "duration": duration,
        "duration_timecode": fmt_timecode(duration) if duration is not None else None,
        "width": meta.get("width"),
        "height": meta.get("height"),
        "fps": meta.get("fps"),
        "sampling": sampling,
        "ocr_json": ocr_json,
        "rules_path": rules_path,
        "rules_version": (rules_doc or {}).get("version"),
        "rules_schema_version": (rules_doc or {}).get("schema_version"),
        "profile_path": profile_path,
        "profile_present": bool(profile),
        "frames_dir": frames_dir,
        "frames_kept": bool(frames_dir),
        "elapsed_seconds": round(float(elapsed), 2) if elapsed is not None else None,
    }
    uncovered = list(STATIC_UNCOVERED)
    for gap in evaluation.get("coverage_gaps") or []:
        if gap not in uncovered:
            uncovered.append(gap)
    for gap in extra_uncovered or []:
        if gap not in uncovered:
            uncovered.append(gap)
    clean_frames = [_clean_frame(f, i) for i, f in enumerate(frames)]
    stats = dict(evaluation.get("stats") or {})
    if "frames" not in stats:
        stats["frames"] = len(clean_frames)

    report = {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "verdict": verdict,
        "input": input_summary,
        "profile": {
            "present": bool(profile),
            "path": profile_path,
            "keys": sorted(profile.keys()) if isinstance(profile, dict) else [],
        },
        "frames": clean_frames,
        "findings": findings,
        "skipped_rules": evaluation.get("skipped_rules") or [],
        "uncovered": uncovered,
        "stats": stats,
    }
    return report


def _hit_line(hit: dict) -> List[str]:
    lines = [
        "    - {}  {}  {}".format(hit.get("timecode", "00:00.0"), hit.get("frame", ""),
                                 hit.get("region", "")),
    ]
    if hit.get("text"):
        lines.append("      命中文字: {}".format(hit.get("text")))
    if hit.get("detail"):
        lines.append("      说明: {}".format(hit.get("detail")))
    return lines


def _render_finding(idx: int, finding: dict) -> List[str]:
    layer = finding.get("layer", "warn")
    label = LAYER_LABELS.get(layer, layer)
    lines = ["{}. [{}] {}".format(idx, label, finding.get("title", ""))]
    rule_layer = finding.get("rule_layer", layer)
    rule_desc = rule_layer
    if finding.get("conflict"):
        rule_desc = "{} 层，与交易引导同帧冲突，转警告".format(rule_layer)
    elif rule_layer != layer:
        rule_desc = "{} 层，按 {} 处理".format(rule_layer, layer)
    lines.append("   规则: {}（{}，依据 {}，置信度 {:.2f}）".format(
        finding.get("rule_id", ""), rule_desc, finding.get("provenance", ""),
        float(finding.get("confidence", 0.0))))
    hits = finding.get("hits") or []
    total = int(finding.get("count") or len(hits))
    lines.append("   命中 {} 处{}:".format(total, "（展示前 {} 处）".format(min(total, MAX_HITS_RENDER))
                                           if total > MAX_HITS_RENDER else ""))
    for hit in hits[:MAX_HITS_RENDER]:
        lines.extend(_hit_line(hit))
    if total > MAX_HITS_RENDER:
        lines.append("    ... 其余 {} 处见 JSON 输出。".format(total - MAX_HITS_RENDER))
    if finding.get("evidence"):
        lines.append("   证据: {}".format(finding.get("evidence")))
    if finding.get("why"):
        lines.append("   为什么: {}".format(finding.get("why")))
    if finding.get("fix"):
        lines.append("   怎么改: {}".format(finding.get("fix")))
    if finding.get("note"):
        lines.append("   备注: {}".format(finding.get("note")))
    return lines


def render_text(report: dict) -> str:
    """把 JSON 报告渲染成中文文本报告。"""
    verdict = report.get("verdict") or {}
    inp = report.get("input") or {}
    findings = report.get("findings") or []
    lines: List[str] = []
    lines.append("{} 报告".format(TOOL_LABEL))
    lines.append("=" * 24)
    lines.append("")
    lines.append("结论: {}（退出码 {}）".format(verdict.get("label", ""), verdict.get("exit_code", 0)))
    lines.append("摘要: {}".format(verdict.get("summary", "")))
    lines.append("")

    lines.append("输入")
    if inp.get("mode") == "ocr_json":
        lines.append("  模式: 外部识别结果导入（--ocr-json）")
    else:
        lines.append("  模式: 视频抽帧检测")
    if inp.get("video"):
        lines.append("  视频: {}".format(inp.get("video")))
    else:
        lines.append("  视频: 未提供")
    lines.append("  平台: {}（{}）".format(inp.get("platform_label", ""), inp.get("platform", "")))
    if inp.get("duration") is not None:
        lines.append("  时长: {}".format(inp.get("duration_timecode")))
    else:
        lines.append("  时长: 未知")
    if inp.get("width") and inp.get("height"):
        lines.append("  分辨率: {}x{}".format(inp.get("width"), inp.get("height")))
    else:
        lines.append("  分辨率: 未提供")
    if inp.get("fps"):
        lines.append("  帧率: {} fps".format(inp.get("fps")))
    sampling = inp.get("sampling")
    stats = report.get("stats") or {}
    if sampling:
        lines.append("  抽帧: 共 {} 帧，分桶 {} 秒，首尾各 {} 秒加密到 {} fps".format(
            stats.get("frames", 0), sampling.get("bucket"), sampling.get("edge_seconds"),
            sampling.get("edge_fps")))
    else:
        lines.append("  抽帧: 共 {} 帧（外部识别结果）".format(stats.get("frames", 0)))
    if inp.get("rules_path"):
        lines.append("  规则: 版本 {}（{}）".format(inp.get("rules_version") or "未知", inp.get("rules_path")))
    if inp.get("profile_present"):
        lines.append("  Profile: 已加载（{}）".format(inp.get("profile_path")))
    else:
        lines.append("  Profile: 未提供（{} 不存在），依赖 profile 的规则已跳过并列入下方".format(
            inp.get("profile_path") or "profile.json"))
    if inp.get("ocr_json"):
        lines.append("  识别结果: {}".format(inp.get("ocr_json")))
    if inp.get("frames_dir"):
        lines.append("  帧文件: 保留在 {}".format(inp.get("frames_dir")))
    else:
        lines.append("  帧文件: 未保留（加 --keep-frames 可保留到数据目录）")
    if inp.get("elapsed_seconds") is not None:
        lines.append("  耗时: {:.2f} 秒".format(float(inp.get("elapsed_seconds"))))
    lines.append("")

    main_findings = [f for f in findings if f.get("layer") in ("block", "warn")]
    observe_findings = [f for f in findings if f.get("layer") == "observe"]

    lines.append("命中列表")
    lines.append("-" * 8)
    if not main_findings:
        lines.append("  没有硬拦截或警告命中。")
    else:
        for i, f in enumerate(main_findings, start=1):
            lines.extend(_render_finding(i, f))
            lines.append("")
    if main_findings:
        lines.pop()
    lines.append("")

    lines.append("观察项（只提示，不影响退出码）")
    lines.append("-" * 8)
    if not observe_findings:
        lines.append("  无。")
    else:
        for i, f in enumerate(observe_findings, start=1):
            lines.extend(_render_finding(i, f))
            lines.append("")
        lines.pop()
    lines.append("")

    lines.append("白名单命中: {} 处（单独出现不列入命中列表）".format(stats.get("allow_matches", 0)))
    lines.append("")

    lines.append("未覆盖的检查项")
    lines.append("-" * 8)
    for item in report.get("uncovered") or []:
        lines.append("  - {}".format(item))
    for entry in report.get("skipped_rules") or []:
        lines.append("  - 规则 {}（{}）：{}".format(
            entry.get("id", ""), entry.get("title", ""), entry.get("reason", "")))
    lines.append("")
    return "\n".join(lines)


def frame_preview(report: dict, limit: int = 5) -> str:
    """简短的帧清单预览，便于排查。"""
    out = []
    for f in (report.get("frames") or [])[:limit]:
        out.append("{}  {}  {}x{}  文本行 {}  条码 {}".format(
            f.get("timecode"), f.get("file"), f.get("width") or "?", f.get("height") or "?",
            len(f.get("text_lines") or []), len(f.get("barcodes") or [])))
    return "\n".join(out)
