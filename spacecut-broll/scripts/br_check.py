#!/usr/bin/env python3
"""SpaceCut B-roll 质量门：Anti-PPT、主对象尺寸、文字锚点、无 emoji、时间轴与点缀层约束。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from br_model import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_WARN,
    InputError,
    validate_spec,
)
from br_plan import estimate_element_duration, estimate_head_end

MOVER_KINDS = {
    "icon", "box", "ellipse", "arrow", "line", "circle", "bar", "count",
    "img", "hatch", "under", "mark", "check", "cross", "stamp",
}


def _issue(severity: str, code: str, message: str, beat: str | None = None) -> dict:
    return {"severity": severity, "code": code, "message": message, "beat": beat}


def _beat_text_fields(beat: dict) -> list[str]:
    out: list[str] = []
    for k in ("title", "kicker", "text", "mover", "change", "camera", "asset", "job", "form"):
        v = beat.get(k)
        if isinstance(v, str):
            out.append(v)
    for k in ("lines", "hl", "icons"):
        v = beat.get(k)
        if isinstance(v, list):
            for x in v:
                if isinstance(x, str):
                    out.append(x)
                elif isinstance(x, dict) and isinstance(x.get("text"), str):
                    out.append(x["text"])
    ff = beat.get("form_fields")
    if isinstance(ff, dict):
        out.extend(_flatten_strings(ff))
    els = beat.get("elements")
    if isinstance(els, list):
        for el in els:
            if isinstance(el, dict) and isinstance(el.get("text"), str):
                out.append(el["text"])
    return out


def _flatten_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, list):
        for x in obj:
            out.extend(_flatten_strings(x))
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(_flatten_strings(v))
    return out


def check_plan(plan: dict, rules: dict) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    infos: list[dict] = []
    stats: dict[str, Any] = {}

    def err(code: str, msg: str, beat: str | None = None) -> None:
        errors.append(_issue("error", code, msg, beat))

    def warn(code: str, msg: str, beat: str | None = None) -> None:
        warnings.append(_issue("warning", code, msg, beat))

    if not isinstance(plan, dict):
        err("plan_type", "方案不是 JSON 对象")
        return _finish(errors, warnings, infos, stats, rules)

    layer = plan.get("layer")
    if layer not in ("cover", "overlay"):
        err("layer", f"layer 必须是 cover 或 overlay，当前为 {layer!r}")
        return _finish(errors, warnings, infos, stats, rules)
    platform = plan.get("platform")
    profile = (rules.get("platforms") or {}).get(platform)
    if not profile:
        err("platform", f"未知平台：{platform!r}")
        profile = {}
    gate = rules["gate"]
    og = gate.get("overlay") or {}
    beats = plan.get("beats")
    if not isinstance(beats, list) or not beats:
        err("beats_empty", "方案没有 beat 或 beats 不是数组")
        return _finish(errors, warnings, infos, stats, rules)

    duration = float((plan.get("project") or {}).get("duration") or 0.0)
    lay = plan.get("layout") or {}
    card_w = int(lay.get("card_w") or 1400)
    card_w = max(1, card_w)
    code = plan.get("beats_code")
    if not isinstance(code, str) or not code.strip():
        err("code_missing", "方案缺少 beats_code（完整可执行的 beats 代码）")
        code = ""
    write_spec = plan.get("write_spec") or {}
    if not isinstance(write_spec, dict):
        err("write_spec", "write_spec 必须是对象")
        write_spec = {}
    ws_code = write_spec.get("beats_code")
    if ws_code is not None and code and ws_code.strip() != code.strip():
        warn("code_mismatch", "write_spec.beats_code 与 beats_code 不一致，写入以 write_spec 为准")

    # 运动论点
    thesis = plan.get("motion_thesis")
    if isinstance(thesis, dict):
        sentence = thesis.get("sentence") or ""
        metaphor = thesis.get("metaphor") or ""
    else:
        sentence = str(thesis or "")
        metaphor = ""
    sentence_clean = sentence.strip()
    if not sentence_clean:
        err("thesis_missing", "缺少运动论点：先用一句话写死视觉隐喻、起止状态和要证明的主张")
    elif len(sentence_clean) < 12:
        err("thesis_short", "运动论点太短，写清视觉隐喻、从什么状态变成什么状态、证明什么")
    elif "从" not in sentence_clean or ("证明" not in sentence_clean and "主张" not in sentence_clean):
        warn("thesis_shape", "运动论点建议包含「从某状态变成某状态」和「证明某主张」")
    if not metaphor and not sentence_clean:
        err("thesis_metaphor", "缺少视觉隐喻名称")
    if sentence_clean and "「" not in sentence_clean:
        warn("thesis_metaphor_shape", "运动论点建议用「」标出视觉隐喻名称")

    # 文本通用检查：emoji 与破折号
    def scan_texts(texts: list[str], where: str, beat_id: str | None) -> None:
        for t in texts:
            if gate.get("emoji_banned", True) and _has_emoji(t):
                err("emoji", f"{where} 里出现 emoji，需要改成几何形状、数字、SVG 线性图标或文字 chip", beat_id)
                break
        for t in texts:
            if gate.get("dash_banned", True) and _has_dash(t):
                err("dash", f"{where} 里出现破折号，换成中文标点或改写", beat_id)
                break

    scan_texts([sentence], "运动论点", None)
    scan_texts([code], "beats 代码", None)
    scan_texts([str(write_spec.get("beats_user_mjs") or "")], "beats.user.mjs", None)

    # write_spec 字段合法性（BrollSpec）
    if write_spec:
        pseudo = {
            "theme": write_spec.get("theme"),
            "refSources": write_spec.get("refSources", []),
            "forms": write_spec.get("forms", []) if layer == "overlay" else [],
        }
        for spec_issue in validate_spec(pseudo, layer, rules, label="write_spec"):
            if spec_issue["severity"] == "error":
                err(spec_issue["field"], spec_issue["message"])
            else:
                warn(spec_issue["field"], spec_issue["message"])
        if write_spec.get("layer") and write_spec.get("layer") != layer:
            err("write_spec_layer", f"write_spec.layer 与方案层不一致：{write_spec.get('layer')!r}")

    theme = write_spec.get("theme") or plan.get("theme")
    if layer == "cover":
        allowed_themes = rules.get("cover_themes") or []
        if theme not in allowed_themes:
            err("theme", f"全屏层 theme 必须是 {'、'.join(allowed_themes)} 之一，当前为 {theme!r}")
    else:
        if theme != "overlay":
            err("theme", f"点缀层 theme 必须固定为 overlay，当前为 {theme!r}")

    # 逐条 beat 检查
    ids: set[str] = set()
    prev_end: float | None = None
    prev_id: str | None = None
    transcript_cues = plan.get("transcript_cues")
    have_cues = isinstance(transcript_cues, list) and len(transcript_cues) > 0
    if not have_cues:
        warn("transcript_missing", "方案缺少 transcript_cues，跳过 beats 时间与字幕对齐检查")
    tol = float(gate.get("cue_align_tolerance_s", 0.35))
    gap_min = float(gate.get("gap_min_s", 0.2))
    hold_min = float(gate.get("hold_min_s", 3.0))
    title_hard = int(gate.get("title_max_chars", 18))
    elements_checked = True

    for i, beat in enumerate(beats):
        if not isinstance(beat, dict):
            err("beat_type", f"第 {i + 1} 段不是对象", None)
            continue
        bid = beat.get("id")
        if not isinstance(bid, str) or not re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", bid):
            err("beat_id", f"第 {i + 1} 段 id 必须以字母开头且只含字母数字下划线：{bid!r}", str(bid) if bid else None)
        elif bid in ids:
            err("beat_id_dup", f"beat id 重复：{bid}", bid)
        else:
            ids.add(bid)
        bname = str(bid) if bid else f"#{i + 1}"

        try:
            start = float(beat.get("start_s"))
            end = float(beat.get("end_s"))
            dur = float(beat.get("dur_s"))
        except (TypeError, ValueError):
            err("beat_time", "start_s、end_s、dur_s 必须是数字", bname)
            continue
        if start < -0.001:
            err("beat_time", "开始时间不能为负数", bname)
        if dur <= 0:
            err("beat_time", "dur_s 必须大于 0", bname)
        if abs((start + dur) - end) > 0.08:
            err("beat_time", f"end_s（{end:.2f}）应等于 start_s + dur_s（{start + dur:.2f}）", bname)
        if duration > 0 and end > duration + 0.15:
            err("beat_bounds", f"结束时间 {end:.1f} 超出视频时长 {duration:.1f}", bname)
        if prev_end is not None:
            gap = start - prev_end
            if gap < -0.02:
                err("beat_overlap", f"与上一段 {prev_id} 重叠 {-gap:.2f} 秒", bname)
            elif gap < gap_min - 0.02:
                err("beat_gap", f"与上一段 {prev_id} 间隔 {gap:.2f} 秒，小于 {gap_min:.1f} 秒", bname)
        prev_end = end
        prev_id = bname

        d = dur
        gate_beat_min = float(gate.get("beat_min_s", 2.4))
        gate_beat_max = float(gate.get("beat_max_s", 40.0))
        if layer == "cover":
            if d < gate_beat_min - 0.01:
                err("beat_dur", f"单段停留 {d:.1f} 秒，短于 {gate_beat_min:.1f} 秒，画面来不及看完", bname)
            if d > gate_beat_max + 0.01:
                warn("beat_dur_long", f"单段停留 {d:.1f} 秒，超过 {gate_beat_max:.0f} 秒，建议拆段", bname)
            prof_max = profile.get("beat_max_s")
            if prof_max and d > float(prof_max) + 0.01:
                warn("beat_dur_platform", f"单段停留 {d:.1f} 秒，超过 {profile.get('name', platform)} 的建议上限 {prof_max} 秒", bname)

        # beats 代码里必须能找到这一段
        if code and isinstance(bid, str) and not re.search(r"id\s*:\s*[\"']" + re.escape(bid) + r"[\"']", code):
            err("code_beat_missing", f"beats 代码里找不到 id 为 {bid} 的段", bname)

        # 时间对齐字幕或脚本
        if have_cues:
            aligned = False
            for cue in transcript_cues:
                if not isinstance(cue, dict):
                    continue
                try:
                    cs = float(cue.get("start"))
                    ce = float(cue.get("end"))
                except (TypeError, ValueError):
                    continue
                if abs(start - cs) <= tol or (cs - tol <= start <= ce + tol):
                    aligned = True
                    break
            if not aligned:
                err("beat_align", f"开始时间 {start:.1f} 没有落在字幕或脚本的时间上（容差 {tol:.2f} 秒）", bname)

        # 文字锚点：扫描 emoji / 破折号
        scan_texts(_beat_text_fields(beat), "beat 字段", bname)

        # 收尾停留：全屏层内容出齐（含动作时长）到退场至少 hold_min 秒，并对齐 SpaceCut build 的 0.45 秒缓冲；
        # 点缀层按 2 到 5 秒单独检查
        content_end = beat.get("content_end_s") if layer == "cover" else None
        if content_end is None and layer == "cover":
            content_end = beat.get("last_action_s")
        if content_end is None and layer == "cover" and isinstance(beat.get("elements"), list) and beat.get("elements"):
            est_end = start + estimate_head_end(str(beat.get("title") or ""))
            for el in beat.get("elements") or []:
                if not isinstance(el, dict):
                    continue
                t = el.get("t")
                t_abs = None
                if isinstance(t, str) and t.startswith("@"):
                    try:
                        t_abs = float(t[1:])
                    except ValueError:
                        t_abs = None
                elif isinstance(t, (int, float)):
                    t_abs = start + float(t)
                if t_abs is None:
                    continue
                d = el.get("duration_s")
                try:
                    d = float(d) if d is not None else estimate_element_duration(el)
                except (TypeError, ValueError):
                    d = 0.0
                if d > 0:
                    est_end = max(est_end, t_abs + d)
            content_end = est_end
        if content_end is None and layer == "cover":
            warn("hold_unknown", "缺少 content_end_s 和元素时间，无法检查收尾停留是否够 3 秒", bname)
        elif content_end is not None:
            try:
                ce = float(content_end)
            except (TypeError, ValueError):
                ce = None
            if ce is not None:
                hold = end - 0.45 - ce
                if hold < hold_min - 0.02:
                    err("hold_short", f"内容出齐到退场只剩 {hold:.2f} 秒（已扣 0.45 秒缓冲），至少需要 {hold_min:.1f} 秒", bname)
                if ce < start - 0.1:
                    err("hold_action_before", f"内容完成时间 {ce:.1f} 早于本段开始 {start:.1f}", bname)
                if ce > end + 0.01:
                    err("action_after_end", f"内容完成时间 {ce:.1f} 超出本段结束 {end:.1f}", bname)

        if layer == "cover":
            # 每段结构要素
            elements = beat.get("elements")
            if isinstance(elements, list) and elements:
                non_text = [el for el in elements if isinstance(el, dict) and (el.get("kind") or el.get("fn")) in MOVER_KINDS]
                if not non_text:
                    err("text_only", "这一段只有文字，没有承载运动的主对象；改成运动、结构或图形", bname)
                derived_text_chars = sum(int(el.get("text_chars") or len(str(el.get("text") or ""))) for el in elements if isinstance(el, dict))
                derived_count = len(elements)
            else:
                derived_text_chars = None
                derived_count = None
                elements_checked = False
            text_chars = beat.get("text_chars")
            if text_chars is None:
                text_chars = derived_text_chars
            limit_text = int(gate.get("beat_text_chars_max", 60))
            if text_chars is not None and int(text_chars) > limit_text:
                err("text_heavy", f"画面文字 {int(text_chars)} 字，超过 {limit_text} 字；文字是锚点不是主角，改成运动或图形", bname)
            ec = beat.get("element_count")
            if ec is None:
                ec = derived_count
            if ec is not None:
                if int(ec) < int(gate.get("beat_elements_min", 3)):
                    err("few_elements", f"内容区只有 {int(ec)} 个元素，少于 {gate.get('beat_elements_min', 3)} 个", bname)
                if int(ec) > int(gate.get("beat_elements_max", 7)):
                    warn("many_elements", f"内容区有 {int(ec)} 个元素，多于 {gate.get('beat_elements_max', 7)} 个，容易变成堆砌", bname)
            # 主对象大小
            span = beat.get("mover_span_px")
            if span is None:
                warn("mover_unknown", "缺少 mover_span_px，无法检查主对象大小", bname)
            else:
                need = max(float(gate.get("mover_min_px", 280)), float(gate.get("mover_min_ratio", 0.2)) * card_w)
                try:
                    span_val = float(span)
                except (TypeError, ValueError):
                    span_val = 0.0
                if span_val + 0.01 < need:
                    err("mover_small", f"主对象最显眼帧只有 {span_val:.0f} 像素，小于 {need:.0f} 像素（卡片宽 {card_w}）", bname)
                ratio = beat.get("mover_ratio")
                if ratio is not None:
                    try:
                        if float(ratio) + 0.005 < float(gate.get("mover_min_ratio", 0.2)):
                            err("mover_small", f"主对象占卡片宽度比例 {float(ratio):.2f}，小于 {gate.get('mover_min_ratio', 0.2)}", bname)
                    except (TypeError, ValueError):
                        pass
            # 标题
            title = beat.get("title")
            if isinstance(title, str):
                if len(title) > title_hard:
                    err("title_long", f"标题 {len(title)} 字，超过 {title_hard} 字，压缩成一句观点", bname)
                prof_title = profile.get("title_max_chars")
                if prof_title and len(title) > int(prof_title):
                    warn("title_platform", f"标题 {len(title)} 字，超过 {profile.get('name', platform)} 建议的 {prof_title} 字", bname)
                for ch in ("" , "\n"):
                    if ch and ch in title:
                        warn("title_newline", "标题里有换行，建议压成一句", bname)
            elif title is None:
                warn("title_missing", "这一段没有 title 标题", bname)
            # 整段 emoji / 破折号之外，再检查标题
            if beat.get("state_change") is not None and not isinstance(beat.get("state_change"), bool):
                warn("state_change_type", "state_change 建议用布尔值", bname)
        else:
            # 点缀层逐形式约束
            form = beat.get("form")
            ff = beat.get("form_fields") if isinstance(beat.get("form_fields"), dict) else {}
            if not form:
                form = ff.get("form")
            if form not in rules.get("overlay_forms", []):
                err("overlay_form", f"未知的点缀形式：{form!r}", bname)
            else:
                allowed_in_plan = plan.get("allowed_forms") or []
                if allowed_in_plan and form not in allowed_in_plan:
                    err("overlay_form_disallowed", f"当前工程不允许 {form} 形式，只能用：{'、'.join(allowed_in_plan)}", bname)
                _check_overlay_form(form, beat, ff, og, rules, err, warn, bname)
            fdur = d
            if fdur < float(og.get("dur_min_s", 2.0)) - 0.01:
                err("overlay_dur", f"点缀停留 {fdur:.1f} 秒，短于 {og.get('dur_min_s', 2.0)} 秒", bname)
            if fdur > float(og.get("dur_max_s", 5.0)) + 0.01:
                err("overlay_dur", f"点缀停留 {fdur:.1f} 秒，超过 {og.get('dur_max_s', 5.0)} 秒，讲完这句就走", bname)

    # 全屏层整体质量门
    if layer == "cover":
        eligible = 0
        passive: list[str] = []
        kinds = set(gate.get("state_change_kinds") or [])
        for beat in beats:
            if not isinstance(beat, dict):
                continue
            kind = beat.get("motion_kind") or ""
            sc = beat.get("state_change")
            if sc is None:
                sc = kind in kinds
            if sc and kind in kinds and kind not in (gate.get("passive_kinds") or []):
                eligible += 1
            else:
                passive.append(str(beat.get("id") or "?"))
        ratio = eligible / len(beats) if beats else 0.0
        min_ratio = float(gate.get("anti_ppt_ratio_min", 0.8))
        stats["anti_ppt_eligible"] = eligible
        stats["anti_ppt_total"] = len(beats)
        stats["anti_ppt_ratio"] = round(ratio, 3)
        if ratio + 1e-9 < min_ratio:
            err(
                "anti_ppt",
                f"Anti-PPT 质量门未通过：只有 {eligible}/{len(beats)} 段（{ratio * 100:.0f}%）有淡入滑入以外的状态变化，"
                f"低于 {min_ratio * 100:.0f}%；退回重排，这些段只有淡入/滑入或缺少状态变化：{'、'.join(passive)}",
            )
        if passive:
            warn("passive_beats", f"这些段没有可见状态变化（生长、聚合、坍缩、路径绘制、替换、变形、点亮）：{'、'.join(passive)}")
        count = len(beats)
        bmin = int(profile.get("beats_min", 0) or 0)
        bmax = int(profile.get("beats_max", 0) or 0)
        if bmin and count < bmin:
            warn("beats_count", f"beat 数量 {count} 少于 {profile.get('name', platform)} 建议的 {bmin} 段")
        if bmax and count > bmax:
            warn("beats_count", f"beat 数量 {count} 多于 {profile.get('name', platform)} 建议的 {bmax} 段")
        if duration > 0:
            rate = count / (duration / 60.0)
            stats["beats_per_minute"] = round(rate, 2)
        if not elements_checked:
            warn("elements_missing", "部分 beat 缺少 elements 明细，跳过主对象与文字量的结构检查")
    else:
        # 点缀层：同一种形式不要连续超过 2 次
        max_repeat = int(og.get("same_form_max_repeat", 2))
        run_form = None
        run_len = 0
        for beat in beats:
            if not isinstance(beat, dict):
                continue
            f = beat.get("form")
            if f == run_form:
                run_len += 1
            else:
                run_form = f
                run_len = 1
            if f and run_len > max_repeat:
                err("overlay_form_repeat", f"同一种形式 {f} 连续出现 {run_len} 次，超过 {max_repeat} 次，换一种形式", str(beat.get("id") or "?"))
        busy = plan.get("busy_intervals") or []
        for beat in beats:
            if not isinstance(beat, dict):
                continue
            try:
                s = float(beat.get("start_s"))
                e = float(beat.get("end_s"))
            except (TypeError, ValueError):
                continue
            for interval in busy:
                if not isinstance(interval, (list, tuple)) or len(interval) != 2:
                    continue
                try:
                    bs, be = float(interval[0]), float(interval[1])
                except (TypeError, ValueError):
                    continue
                if s < be - 0.01 and e > bs + 0.01:
                    err("overlay_busy", f"与本段全屏 B-roll（{bs:.1f} 到 {be:.1f}）重叠，点缀要给全屏层让位", str(beat.get("id") or "?"))
                    break
        min_dur = float(og.get("per_minute_check_min_duration_s", 30))
        if duration >= min_dur and beats:
            rate = len(beats) / (duration / 60.0)
            stats["overlay_per_minute"] = round(rate, 2)
            pmin = float(og.get("per_minute_min", 4))
            pmax = float(og.get("per_minute_max", 8))
            if rate < pmin - 0.01:
                warn("overlay_rate", f"点缀密度 {rate:.1f} 处每分钟，低于建议的 {pmin:.0f} 到 {pmax:.0f} 处")
            elif rate > pmax + 0.01:
                warn("overlay_rate", f"点缀密度 {rate:.1f} 处每分钟，高于建议的 {pmin:.0f} 到 {pmax:.0f} 处，少而精")
    stats["beats_count"] = len(beats)
    return _finish(errors, warnings, infos, stats, rules)


def _check_overlay_form(form: str, beat: dict, ff: dict, og: dict, rules: dict, err, warn, bname: str) -> None:
    if form == "headline":
        lines = ff.get("lines", beat.get("lines"))
        if not isinstance(lines, list) or not lines:
            err("headline_lines", "headline 需要 lines 数组，1 到 3 行", bname)
            return
        if len(lines) < int(og.get("headline_lines_min", 1)) or len(lines) > int(og.get("headline_lines_max", 3)):
            err("headline_lines", f"headline 的 lines 有 {len(lines)} 行，必须是 1 到 3 行", bname)
        max_chars = int(og.get("headline_line_chars_max", 12))
        plain: list[str] = []
        for ln in lines:
            text = ln.get("text") if isinstance(ln, dict) else ln
            if not isinstance(text, str) or not text.strip():
                err("headline_line", "headline 每行必须是非空文字", bname)
                continue
            plain.append(text)
            if len(text) > max_chars:
                err("headline_line_len", f"headline 一行 {len(text)} 字，超过 {max_chars} 字：{text}", bname)
        hl = ff.get("hl", beat.get("hl"))
        if hl is not None:
            if not isinstance(hl, list) or any(not isinstance(x, str) for x in hl):
                err("headline_hl", "headline 的 hl 必须是字符串数组", bname)
            else:
                if len(hl) > int(og.get("headline_hl_max", 2)):
                    warn("headline_hl_count", f"headline 高亮词有 {len(hl)} 个，建议只高亮最关键的一个", bname)
                joined = "".join(plain)
                for h in hl:
                    if h and h not in joined:
                        err("headline_hl_missing", f"高亮词「{h}」没有出现在 headline 的行里", bname)
    elif form == "chip":
        text = ff.get("text", beat.get("text"))
        if not isinstance(text, str) or not text.strip():
            err("chip_text", "chip 需要非空 text", bname)
        elif len(text) > int(og.get("chip_chars_max", 10)):
            err("chip_len", f"chip 的 text 有 {len(text)} 字，超过 {og.get('chip_chars_max', 10)} 字", bname)
        step = ff.get("step")
        of = ff.get("of")
        if (step is None) != (of is None):
            err("chip_progress", "chip 的 step 和 of 必须同时出现", bname)
        elif step is not None:
            if not isinstance(step, int) or not isinstance(of, int) or of <= 0 or step < 1 or step > of:
                err("chip_progress", f"chip 进度不合法：step={step!r} of={of!r}", bname)
    elif form == "icons":
        icons = ff.get("icons", beat.get("icons"))
        if not isinstance(icons, list) or not all(isinstance(x, str) for x in icons):
            err("icons_list", "icons 需要字符串数组", bname)
            return
        lo, hi = int(og.get("icons_min", 2)), int(og.get("icons_max", 6))
        if len(icons) < lo or len(icons) > hi:
            err("icons_count", f"icons 有 {len(icons)} 个，必须是 {lo} 到 {hi} 个", bname)
        allowed = set(rules.get("overlay_icons") or [])
        for ic in icons:
            if ic not in allowed:
                err("icons_name", f"未知的点缀图标名：{ic}", bname)
    elif form == "sticker":
        text = ff.get("text", beat.get("text"))
        if not isinstance(text, str) or not text.strip():
            err("sticker_text", "sticker 需要非空 text", bname)
        elif len(text) > int(og.get("sticker_chars_max", 8)):
            err("sticker_len", f"sticker 的 text 有 {len(text)} 字，超过 {og.get('sticker_chars_max', 8)} 字", bname)
        sub = ff.get("sub")
        if isinstance(sub, str) and len(sub) > int(og.get("sticker_sub_chars_max", 16)):
            warn("sticker_sub_len", f"sticker 的 sub 有 {len(sub)} 字，建议不超过 {og.get('sticker_sub_chars_max', 16)} 字", bname)


def _has_emoji(text: str) -> bool:
    from br_model import has_emoji
    return has_emoji(text)


def _has_dash(text: str) -> bool:
    from br_model import has_forbidden_dash
    return has_forbidden_dash(text)


def _finish(errors: list[dict], warnings: list[dict], infos: list[dict], stats: dict, rules: dict) -> dict:
    if errors:
        code = EXIT_FAIL
    elif warnings:
        code = EXIT_WARN
    else:
        code = EXIT_OK
    return {
        "ok": not errors,
        "exit_code": code,
        "errors": errors,
        "warnings": warnings,
        "infos": infos,
        "stats": stats,
        "thresholds": {
            "anti_ppt_ratio_min": rules.get("gate", {}).get("anti_ppt_ratio_min"),
            "hold_min_s": rules.get("gate", {}).get("hold_min_s"),
            "gap_min_s": rules.get("gate", {}).get("gap_min_s"),
            "mover_min_ratio": rules.get("gate", {}).get("mover_min_ratio"),
        },
    }


def load_plan(path: str | Path) -> dict:
    p = Path(path).expanduser()
    if not p.exists():
        raise InputError(f"方案文件不存在：{p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"方案文件无法解析：{p}（{exc}）") from exc
    if not isinstance(data, dict):
        raise InputError(f"方案顶层不是对象：{p}")
    return data


def format_check_report(result: dict) -> str:
    lines: list[str] = []
    stats = result.get("stats") or {}
    lines.append("质量门检查结果")
    if not result["errors"] and not result["warnings"]:
        lines.append("结论: 通过")
    elif result["errors"]:
        lines.append(f"结论: 未通过（{len(result['errors'])} 个错误，{len(result['warnings'])} 个警告）")
    else:
        lines.append(f"结论: 通过但带警告（{len(result['warnings'])} 个警告）")
    if "anti_ppt_ratio" in stats:
        lines.append(
            f"Anti-PPT: {stats.get('anti_ppt_eligible', 0)}/{stats.get('anti_ppt_total', 0)} 段（{float(stats.get('anti_ppt_ratio', 0)) * 100:.0f}%）"
        )
    if "beats_count" in stats:
        lines.append(f"beat 数: {stats.get('beats_count')}")
    for label, key in (("错误", "errors"), ("警告", "warnings")):
        for it in result.get(key) or []:
            beat = f" [{it['beat']}]" if it.get("beat") else ""
            lines.append(f"  [{label}]{beat} {it['message']}（{it['code']}）")
    return "\n".join(lines)
