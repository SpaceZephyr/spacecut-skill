#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告渲染：把 Result 变成中文文本或 JSON。

文案约定：不用破折号，不用 emoji，结论先说。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from sc_engine import Finding, Result, fmt_time

VERDICT_LABEL = {"pass": "通过", "warn": "有警告", "block": "有硬拦截"}
LAYER_LABEL = {"block": "硬拦截", "warn": "警告", "observe": "观察", "allow": "白名单"}
CHANNEL_LABEL = {
    "title": "标题",
    "desc": "正文",
    "tags": "话题",
    "script": "脚本",
    "input": "声明",
}
TIME_SOURCE_LABEL = {
    "none": "没有脚本",
    "estimate": "按每秒 4.0 字估算",
    "srt": "字幕文件真实时间",
    "vtt": "字幕文件真实时间",
    "analysis": "SpaceCut 词级时间",
    "cues": "SpaceCut 字幕时间",
}
PROVENANCE_LABEL = {
    "platform_policy": "平台规则",
    "platform_text": "平台原文",
    "observation": "单账号观察",
    "heuristic": "经验启发",
    "convention": "运营约定",
    "user_declared": "你自己声明的约定",
}


def _channel(name: str) -> str:
    return CHANNEL_LABEL.get(name, name)


def _position(ev: Dict[str, Any]) -> str:
    parts = [_channel(ev.get("channel", ""))]
    line = ev.get("line")
    if line:
        parts.append("第 %s 行" % line)
    t = ev.get("time_start")
    if t is not None:
        parts.append(fmt_time(t))
    if ev.get("spans_lines"):
        parts.append("跨行")
    return " ".join(parts)


def _finding_block(f: Finding, index: int) -> List[str]:
    out: List[str] = []
    head = "%d. [%s] %s" % (index, f.rule_id, f.title)
    if f.provisional:
        head += "（暂定规则，样本不足）"
    out.append(head)

    groups: Dict[Any, Dict[str, Any]] = {}
    order: List[Any] = []
    for ev in f.evidence:
        key = (ev.get("channel"), ev.get("line"))
        if key not in groups:
            groups[key] = {
                "channel": ev.get("channel", ""),
                "line": ev.get("line"),
                "line_text": ev.get("line_text", ""),
                "time_start": ev.get("time_start"),
                "spans_lines": ev.get("spans_lines"),
                "matched": [],
            }
            order.append(key)
        item = groups[key]
        matched = ev.get("matched", "")
        if matched and matched not in item["matched"]:
            item["matched"].append(matched)
        if not item["line_text"] and ev.get("line_text"):
            item["line_text"] = ev["line_text"]

    for key in order[:6]:
        item = groups[key]
        out.append("   位置：%s" % _position(item))
        if item["line_text"]:
            out.append("   原文：%s" % item["line_text"])
        if item["matched"]:
            out.append("   命中：%s" % "、".join("「%s」" % m for m in item["matched"]))
    if len(order) > 6:
        out.append("   另有 %d 处命中，完整列表见 JSON" % (len(order) - 6))

    out.append("   置信度：%d%%（上限 %d%%，%s，%s）" % (
        f.confidence, f.confidence_cap,
        PROVENANCE_LABEL.get(f.provenance, f.provenance), f.cap_reason))
    if f.why:
        out.append("   为什么：%s" % f.why)
    if f.fix:
        out.append("   怎么改：%s" % f.fix)
    for item in f.counterexamples:
        out.append("   反例：%s" % item)
    detail = _detail_text(f.detail)
    if detail:
        out.append("   细节：%s" % detail)
    return out


def _detail_text(detail: Dict[str, Any]) -> str:
    if not detail:
        return ""
    keys = ("groups", "window_s", "min_groups", "min_hits", "min_per_min",
            "rate_per_min", "baseline_per_min", "measured", "limit", "unit",
            "duration_s", "lexicon_hits", "counter_hits", "coop",
            "allow_rule", "trade_rule")
    parts = []
    for k in keys:
        if k in detail and detail[k] is not None:
            v = detail[k]
            if isinstance(v, list):
                v = "、".join(str(x) for x in v)
            parts.append("%s=%s" % (k, v))
    return "，".join(parts)


def render(result: Result) -> str:
    out: List[str] = []
    summary = result.input_summary
    out.append("结论：%s（退出码 %d）" % (VERDICT_LABEL.get(result.verdict, result.verdict), result.exit_code))
    out.append("平台：%s" % result.platform)
    out.append("规则包版本：%s" % result.rules_version)
    out.append("输入：标题 %s 字（加权 %.1f），正文 %s 行，话题 %s 个，脚本 %s 行，脚本时长 %.1f 秒（%s）" % (
        summary["title_chars"], summary["title_weighted"], summary["desc_lines"],
        summary["tags"], summary["script_lines"], summary["script_duration_s"],
        TIME_SOURCE_LABEL.get(summary["time_source"], summary["time_source"])))
    if summary.get("coop"):
        out.append("商单声明：%s" % summary["coop"])
    else:
        out.append("商单声明：没有声明")
    out.append("")

    for layer in ("block", "warn", "observe"):
        items = [f for f in result.findings if f.layer == layer]
        if not items:
            continue
        out.append("%s（%d）" % (LAYER_LABEL[layer], len(items)))
        for i, f in enumerate(items, start=1):
            out.extend(_finding_block(f, i))
        out.append("")

    if result.suppressed:
        out.append("已按否定语境忽略（%d）" % len(result.suppressed))
        for i, item in enumerate(result.suppressed[:20], start=1):
            out.append("%d. [%s] 「%s」 %s 第 %s 行" % (
                i, item["rule_id"], item["matched"], _channel(item["channel"]),
                "、".join(str(x) for x in item["lines"])))
        out.append("")

    if result.allow_hits:
        out.append("白名单命中（不计入结论）（%d）" % len(result.allow_hits))
        for i, item in enumerate(result.allow_hits[:20], start=1):
            out.append("%d. [%s] 「%s」 %s 第 %s 行" % (
                i, item["rule_id"], item["matched"], _channel(item["channel"]),
                "、".join(str(x) for x in item["lines"])))
        out.append("")

    if result.skipped_rules:
        out.append("没有检查的规则（%d）" % len(result.skipped_rules))
        for i, item in enumerate(result.skipped_rules, start=1):
            out.append("%d. %s：%s" % (i, item["rule_id"], item["reason"]))
        out.append("")

    if result.notes:
        out.append("提示")
        for i, note in enumerate(result.notes, start=1):
            out.append("%d. %s" % (i, note))
        out.append("")

    out.append("说明：命中只说明触发了哪些条件，不代表平台会怎么判。置信度是本工具对这条命中有多可信的估计。")
    return "\n".join(out) + "\n"


def render_json(result: Result, indent: int = 2) -> str:
    return json.dumps(result.to_dict(), ensure_ascii=False, indent=indent) + "\n"


def render_rules(rules: List[Dict[str, Any]]) -> str:
    out = ["规则清单（%d 条）" % len(rules), ""]
    for rule in rules:
        out.append("[%s] %s %s" % (rule["id"], LAYER_LABEL.get(rule["layer"], rule["layer"]), rule.get("title", "")))
        out.append("   检测器：%s，渠道：%s，平台：%s" % (
            rule.get("detector"), "、".join(rule.get("channels") or []),
            "、".join(rule.get("platforms") or [])))
        if rule.get("evidence"):
            out.append("   依据：%s" % rule["evidence"])
    return "\n".join(out) + "\n"


def render_rule_detail(rule: Dict[str, Any]) -> str:
    out = ["[%s] %s" % (rule["id"], rule.get("title", "")), ""]
    out.append("层：%s" % LAYER_LABEL.get(rule["layer"], rule["layer"]))
    out.append("检测器：%s" % rule.get("detector"))
    out.append("渠道：%s" % "、".join(rule.get("channels") or []))
    out.append("平台：%s" % "、".join(rule.get("platforms") or []))
    out.append("来源：%s" % PROVENANCE_LABEL.get(rule.get("provenance", ""), rule.get("provenance", "")))
    if rule.get("evidence"):
        out.append("依据：%s" % rule["evidence"])
    if rule.get("why"):
        out.append("为什么：%s" % rule["why"])
    if rule.get("fix"):
        out.append("怎么改：%s" % rule["fix"])
    for item in rule.get("counterexamples") or []:
        out.append("反例：%s" % item)
    out.append("")
    out.append("原始定义：")
    out.append(json.dumps(rule, ensure_ascii=False, indent=2))
    return "\n".join(out) + "\n"
