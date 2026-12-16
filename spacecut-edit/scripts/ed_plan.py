#!/usr/bin/env python3
"""剪切方案：删前保后、风险分层、合并计算与逐条改动方案。

只生成方案文件，不碰工程。
"""

from __future__ import annotations

import json
import re
from typing import Any

from ed_detect import TYPE_NAMES, Candidate, detect
from ed_model import (
    ProjectData,
    Word,
    build_time_map,
    normalize_cuts,
    r3,
    sha256_bytes,
    subtitle_info,
    subtitle_notice_short,
    subtract_range,
)

PLAN_SCHEMA = "spacecut-edit-plan/v1"
PLAN_VERSION = 1


def _next_id_counters(auto_cuts: list[dict[str, Any]]) -> dict[str, int]:
    counters = {"c": 0, "s": 0}
    for item in auto_cuts:
        m = re.match(r"^([cs])(\d+)$", str(item.get("id", "")))
        if m:
            k = m.group(1)
            counters[k] = max(counters[k], int(m.group(2)))
    return counters


def _fmt_ranges(ranges: list[dict[str, float]]) -> str:
    return "、".join(f"{float(r['start']):.2f} 到 {float(r['end']):.2f}" for r in ranges)


def _kind_filter_match(c: Candidate, kinds: set[str]) -> bool:
    return c.type in kinds or c.kind in kinds or c.type_name in kinds


def build_plan(
    project: ProjectData,
    words: list[Word],
    rules: dict[str, Any],
    only: str | None = None,
    kinds: list[str] | None = None,
    keep_first: bool = False,
) -> dict[str, Any]:
    """生成方案字典。不写任何文件。"""
    min_cut = float(rules.get("cut", {}).get("min_cut", 0.02))
    duration = project.duration
    speed = project.speed
    existing_cuts = normalize_cuts(project.cuts, duration)
    before_tm = build_time_map(existing_cuts, duration, speed)
    sub_info = subtitle_info(project)

    det = detect(words, rules, duration=duration, keep_first=keep_first)
    cands = det.candidates
    if kinds:
        kset = {str(k) for k in kinds}
        cands = [c for c in cands if _kind_filter_match(c, kset)]
    if only in ("low", "high"):
        cands = [c for c in cands if c.risk == only]

    changes: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    # 先按开始时间排，再为生效项分配自动剪编号
    for c in sorted(cands, key=lambda x: (x.start, x.end)):
        pieces = [{"start": float(c.start), "end": float(c.end)}]
        for ec in existing_cuts:
            pieces = subtract_range(pieces, float(ec["start"]), float(ec["end"]))
        pieces = [
            {"start": r3(p["start"]), "end": r3(p["end"])}
            for p in pieces
            if float(p["end"]) - float(p["start"]) >= min_cut - 1e-9
        ]
        new_len = sum(p["end"] - p["start"] for p in pieces)
        if new_len < min_cut - 1e-9:
            skipped.append({
                "type": c.type,
                "type_name": c.type_name,
                "start": r3(c.start),
                "end": r3(c.end),
                "text": c.text,
                "reason": "该区间已在剪切中，无需重复剪",
            })
            continue
        raw_len = max(0.0, float(c.end) - float(c.start))
        changes.append({
            "type": c.type,
            "type_name": c.type_name,
            "risk": c.risk,
            "kind": c.kind,
            "start": r3(c.start),
            "end": r3(c.end),
            "new_ranges": pieces,
            "text": c.text,
            "keep_ref": c.keep_ref,
            "reason": c.reason,
            "partially_cut": new_len < raw_len - 0.005,
        })

    counters = _next_id_counters(project.auto_cuts)
    auto_cuts_to_add: list[dict[str, Any]] = []
    for idx, ch in enumerate(changes, start=1):
        if ch["kind"] == "silence":
            counters["s"] += 1
            auto_id = f"s{counters['s']}"
        else:
            counters["c"] += 1
            auto_id = f"c{counters['c']}"
        ch["index"] = idx
        ch["id"] = auto_id
        new_len = sum(p["end"] - p["start"] for p in ch["new_ranges"])
        auto_text = f"{new_len:.1f}s" if ch["kind"] == "silence" else ch["text"]
        auto_cuts_to_add.append({
            "id": auto_id,
            "kind": ch["kind"],
            "ranges": ch["new_ranges"],
            "text": auto_text,
            "reason": ch["reason"],
            "applied": True,
        })

    all_new_ranges: list[dict[str, float]] = []
    for ch in changes:
        all_new_ranges.extend(ch["new_ranges"])
    merged_cuts = normalize_cuts(existing_cuts + all_new_ranges, duration)
    after_tm = build_time_map(merged_cuts, duration, speed)

    clear_all_risk = (len(merged_cuts) == 0) and (len(existing_cuts) > 0 or len(changes) > 0)

    raw_splits = project.data.get("splits") if isinstance(project.data.get("splits"), list) else []
    splits_to_remove: list[float] = []
    for s in raw_splits:
        try:
            sv = float(s)
        except (TypeError, ValueError):
            continue
        if any(c["start"] + 0.01 < sv < c["end"] - 0.01 for c in merged_cuts):
            splits_to_remove.append(sv)

    risk_low = sum(1 for ch in changes if ch["risk"] == "low")
    risk_high = sum(1 for ch in changes if ch["risk"] == "high")
    high_risk_items = [
        {
            "id": ch["id"],
            "type": ch["type"],
            "type_name": ch["type_name"],
            "start": ch["start"],
            "end": ch["end"],
            "text": ch["text"],
            "keep_ref": ch["keep_ref"],
            "reason": ch["reason"],
        }
        for ch in changes
        if ch["risk"] == "high"
    ]

    # 逐条改动方案：文件、字段、改动前、改动后、影响
    for ch in changes:
        # 单条改动对成片时长的影响：按被剪源时长除以倍速估算
        cut_src_len = sum(p["end"] - p["start"] for p in ch["new_ranges"])
        delta_out = cut_src_len / speed if speed else cut_src_len
        before_state = "部分已在剪切中，只补未剪部分" if ch["partially_cut"] else "未剪（保留）"
        ch["review"] = {
            "file": "project.json",
            "field": "cuts",
            "before": before_state,
            "after": "剪掉 " + _fmt_ranges(ch["new_ranges"]),
            "impact": (
                f"成片时长减少约 {delta_out:.2f} 秒；"
                f"cuts 与 autoCuts 同时更新，新增自动剪记录 {ch['id']}（kind={ch['kind']}）；"
                f"保留去向：{ch['keep_ref']}；{subtitle_notice_short(project)}"
            ),
        }

    warnings: list[str] = []
    if not sub_info["fromWords"] and changes:
        warnings.append(
            "字幕为手动固定版本（fromWords=false），本次剪切后字幕不会自动重排，需要重新对齐或重新生成字幕。"
        )
    if clear_all_risk:
        warnings.append(
            "全部剪切合并后剩余不足 0.2 秒，SpaceCut 读入时会清空 cuts，已禁止写入计划。"
        )
    if risk_high > 0:
        warnings.append(
            f"有 {risk_high} 处高风险删除（整句删除或长片段重复），必须逐条复核，apply 时要加 --allow-high-risk。"
        )
    if not changes:
        warnings.append("没有新的可删除候选（可能都已在剪切中，或被 --only / --kinds 过滤）。")

    basis = {
        "base_sha256": project.sha256,
        "changes": [
            {
                "id": ch["id"],
                "type": ch["type"],
                "kind": ch["kind"],
                "risk": ch["risk"],
                "new_ranges": ch["new_ranges"],
                "text": ch["text"],
                "reason": ch["reason"],
            }
            for ch in changes
        ],
        "merged_cuts": merged_cuts,
        "splits_to_remove": splits_to_remove,
        "auto_cuts_to_add": auto_cuts_to_add,
    }
    plan_id = sha256_bytes(json.dumps(basis, ensure_ascii=False, sort_keys=True).encode("utf-8"))[:16]

    plan: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "version": PLAN_VERSION,
        "plan_id": plan_id,
        "project": {
            "dir": str(project.dir.resolve()),
            "project_json": str(project.json_path.resolve()),
            "name": project.name,
            "base_sha256": project.sha256,
        },
        "options": {
            "only": only,
            "kinds": list(kinds) if kinds else None,
            "keep_first": bool(keep_first),
            "direction": "删后保前（用户指定前面更顺）" if keep_first else "删前保后（默认）",
        },
        "base": {
            "duration": r3(duration),
            "speed": r3(speed),
            "cuts_count": len(existing_cuts),
            "autoCuts_count": len(project.auto_cuts),
            "edited_duration": r3(before_tm.edited_duration),
            "output_duration": r3(before_tm.output_duration),
        },
        "changes": changes,
        "auto_cuts_to_add": auto_cuts_to_add,
        "merged_cuts": merged_cuts,
        "splits_to_remove": sorted(splits_to_remove),
        "expected": {
            "cuts_count": len(merged_cuts),
            "edited_duration": r3(after_tm.edited_duration),
            "output_duration": r3(after_tm.output_duration),
            "removed_source_seconds": r3(before_tm.edited_duration - after_tm.edited_duration),
            "output_delta_seconds": r3(before_tm.output_duration - after_tm.output_duration),
            "auto_cuts_added": len(auto_cuts_to_add),
        },
        "risk_summary": {
            "low": risk_low,
            "high": risk_high,
            "high_items": high_risk_items,
        },
        "subtitles": sub_info,
        "skipped": skipped,
        "not_listed": det.notes,
        "warnings": warnings,
        "can_apply_without_high_risk_flag": risk_high == 0,
        "clear_all_risk": clear_all_risk,
    }
    return plan


# ---------------------------------------------------------------------------
# 中文输出
# ---------------------------------------------------------------------------


def render_plan_text(plan: dict[str, Any], plan_file: str | None = None, header: str = "剪切改动方案（未写入工程）") -> list[str]:
    lines: list[str] = [header]
    proj = plan.get("project", {})
    base = plan.get("base", {})
    options = plan.get("options", {})
    lines.append(f"工程：{proj.get('dir', '')}（{proj.get('name', '')}）")
    lines.append(f"方案编号：{plan.get('plan_id', '')}　方向：{options.get('direction', '删前保后（默认）')}")
    if plan_file:
        lines.append(f"方案文件：{plan_file}")
    lines.append(
        f"当前：{base.get('cuts_count', 0)} 段剪切，剪后 {base.get('edited_duration', 0)} 秒，"
        f"倍速 {base.get('speed', 1)}，成片 {base.get('output_duration', 0)} 秒，"
        f"自动剪记录 {base.get('autoCuts_count', 0)} 条"
    )
    changes = plan.get("changes", [])
    risks = plan.get("risk_summary", {})
    if not changes:
        lines.append("改动项：0 条")
    else:
        lines.append(f"改动项：{len(changes)} 条（低风险 {risks.get('low', 0)}，高风险 {risks.get('high', 0)}）")
    lines.append("")
    lines.append("逐条改动方案（文件、字段、改动前、改动后、影响）：")
    for ch in changes:
        rv = ch.get("review", {})
        lines.append(
            f"{ch.get('index', '')}. [{ch.get('risk', '')}风险] 源时间 {float(ch.get('start', 0)):.2f} 到 {float(ch.get('end', 0)):.2f} "
            f"{ch.get('type_name', '')}「{ch.get('text', '')}」"
        )
        lines.append(
            f"   文件 {rv.get('file', 'project.json')} · 字段 {rv.get('field', 'cuts')} · "
            f"改动前 {rv.get('before', '')} · 改动后 {rv.get('after', '')}"
        )
        lines.append(f"   影响：{rv.get('impact', '')}")
        lines.append(f"   理由：{ch.get('reason', '')}；新增自动剪记录 {ch.get('id', '')}（kind={ch.get('kind', '')}）")
    if plan.get("skipped"):
        lines.append("")
        lines.append("未列入写入（已跳过）：")
        for sk in plan.get("skipped", []):
            lines.append(
                f"  {float(sk.get('start', 0)):.2f} 到 {float(sk.get('end', 0)):.2f} "
                f"{sk.get('type_name', '')}「{sk.get('text', '')}」：{sk.get('reason', '')}"
            )
    if plan.get("not_listed"):
        lines.append("")
        lines.append("相近但不算重复（两句都保留）：")
        for nt in plan.get("not_listed", []):
            lines.append(
                f"  [{nt.get('a_start', 0):.2f} 到 {nt.get('a_end', 0):.2f}]「{nt.get('a_text', '')}」"
                f"与 [{nt.get('b_start', 0):.2f} 到 {nt.get('b_end', 0):.2f}]「{nt.get('b_text', '')}」：{nt.get('note', '')}"
            )
    exp = plan.get("expected", {})
    lines.append("")
    lines.append(
        f"合并后的 cuts：{exp.get('cuts_count', 0)} 段（已排序、已合并）；"
        f"剪后 {exp.get('edited_duration', 0)} 秒；成片 {exp.get('output_duration', 0)} 秒"
        f"（原 {base.get('output_duration', 0)} 秒，减少 {exp.get('output_delta_seconds', 0)} 秒）；"
        f"新增自动剪记录 {exp.get('auto_cuts_added', 0)} 条"
    )
    lines.append(
        f"autoCuts 字段：追加 {len(plan.get('auto_cuts_to_add', []))} 条（applied=true）；"
        f"splits 字段：移除落在剪切内的分割点 {len(plan.get('splits_to_remove', []))} 个"
    )
    sub = plan.get("subtitles", {})
    lines.append(
        f"subtitles 字段：不修改（fromWords={str(sub.get('fromWords', False)).lower()}，"
        f"{sub.get('cue_count', 0)} 条字幕）。{sub.get('notice', '')}"
    )
    for w in plan.get("warnings", []):
        lines.append(f"提醒：{w}")
    lines.append("")
    if changes:
        cmd = (
            'python3 scripts/edit_tool.py apply --project "'
            + str(proj.get("dir", ""))
            + '" --plan "'
            + (plan_file or "方案文件.json")
            + '" --confirm'
        )
        if risks.get("high", 0) > 0:
            cmd += " --allow-high-risk"
        lines.append(f"用户确认后才写入：{cmd}")
    return lines


def render_candidates_text(
    project: ProjectData,
    words: list[Word],
    cands: list[Candidate],
    notes: list[dict[str, Any]],
) -> list[str]:
    low = sum(1 for c in cands if c.risk == "low")
    high = sum(1 for c in cands if c.risk == "high")
    lines: list[str] = ["候选审核表（只读，不改工程）"]
    lines.append(f"工程：{project.dir}（{project.name}）；词数 {len(words)}；候选 {len(cands)} 条（低风险 {low}，高风险 {high}）")
    if not cands:
        lines.append("没有识别出删除候选。")
    else:
        lines.append("")
        lines.append(f"{'序号':<4}{'源时间':<20}{'类型':<10}{'风险':<6}{'内容':<22}{'保留去向':<24}理由")
        for i, c in enumerate(cands, start=1):
            span = f"{c.start:.2f} 到 {c.end:.2f}"
            lines.append(
                f"{i:<4}{span:<20}{c.type_name:<10}{c.risk_name:<6}"
                f"{('「' + c.text + '」'):<22}{c.keep_ref:<24}{c.reason}"
            )
    lines.append("")
    lines.append("说明：低风险可以批量；高风险必须逐条复核，写入时要加 --allow-high-risk。")
    if notes:
        lines.append("")
        lines.append("相近但不算重复（开头相同、结尾分叉，两句都保留）：")
        for nt in notes:
            lines.append(
                f"  [{nt['a_start']:.2f} 到 {nt['a_end']:.2f}]「{nt['a_text']}」"
                f"与 [{nt['b_start']:.2f} 到 {nt['b_end']:.2f}]「{nt['b_text']}」：{nt['note']}"
            )
    return lines
