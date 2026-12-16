"""封面方案生成：文案整理、模板选择、排版、拟合并给出可读的方案 JSON。

方案只写到数据目录或 --out 指定的文件，绝不修改工程。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shlex
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv_model
import cv_timemap


PLATFORM_RATIO_SIZES = {}


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _text_units(line: str) -> float:
    total = 0.0
    for ch in line:
        if ch.isspace():
            total += 0.33
        elif ord(ch) > 127:
            total += 1.0
        elif ch.isupper() or ch.isdigit():
            total += 0.62
        elif ch.isalpha():
            total += 0.52
        else:
            total += 0.38
    return max(total, 0.5)


def measure_block(text: str, size: float, max_w: float, ratio: float,
                  vertical: bool = False, spacing: float = 0.0) -> Tuple[float, float, float]:
    """近似估算字块占画布宽、高的比例。返回 (宽比例, 高比例, 自动缩小系数)。"""
    if vertical:
        chars = len([c for c in text if not c.isspace()])
        if chars <= 0:
            chars = 1
        em_h = size * min(ratio, 1.0)
        raw_h = em_h * ((1.06 + spacing) * (chars - 1) + 1.0)
        shrink = min(1.0, 0.94 / raw_h) if raw_h > 0 else 1.0
        em_w = size * min(1.0, 1.0 / ratio) * shrink
        return em_w, raw_h * shrink, shrink
    lines = text.split("\n") if text else [""]
    units = max(_text_units(ln) for ln in lines)
    em_w = size * min(1.0, 1.0 / ratio)
    raw_w = em_w * units
    shrink = min(1.0, max_w / raw_w) if raw_w > 0 else 1.0
    w = raw_w * shrink
    em_h = size * min(ratio, 1.0) * shrink
    h = em_h * 1.14 * len(lines)
    return w, h, shrink


_PLATE_W_EM = {"": 0.0, "box": 0.6, "round": 0.9, "skew": 0.85, "marker": 0.55, "tape": 0.75}
_PLATE_H_EM = {"": 0.0, "box": 0.25, "round": 0.45, "skew": 0.3, "marker": 0.15, "tape": 0.25}


def _style_extra_em(style_obj: Dict[str, Any]) -> Tuple[float, float]:
    """描边、外圈、底色块、立体、发光、阴影大致会让可见字形往外多占多少 em。"""
    stroke = float(style_obj.get("strokeW", 0.0) or 0.0)
    outer = float(style_obj.get("outerW", 0.0) or 0.0)
    depth_x = abs(float(style_obj.get("depthX", 0.0) or 0.0))
    depth_y = abs(float(style_obj.get("depthY", 0.0) or 0.0))
    plate = str(style_obj.get("plate", "") or "")
    glow = 0.35 if style_obj.get("glow", "") else 0.0
    shadow = 0.12 if float(style_obj.get("shadow", 0.0) or 0.0) > 0 else 0.0
    base = 2.0 * (stroke + outer) + glow + shadow + 0.06
    ex_w = base + _PLATE_W_EM.get(plate, 0.6) + depth_x
    ex_h = base + _PLATE_H_EM.get(plate, 0.25) + depth_y
    return ex_w, ex_h


def visual_measure(text: str, size: float, max_w: float, ratio: float,
                   vertical: bool, spacing: float, style_obj: Dict[str, Any],
                   angle: float = 0.0) -> Tuple[float, float, float]:
    """估算含描边、底色块、立体和旋转后的可见框，占画布宽、高的比例。"""
    w, h, shrink = measure_block(text, size, max_w, ratio, vertical, spacing)
    em_w = size * min(1.0, 1.0 / ratio) * shrink
    em_h = size * min(ratio, 1.0) * shrink
    ex_w, ex_h = _style_extra_em(style_obj)
    w0 = w + ex_w * em_w
    h0 = h + ex_h * em_h
    ang = math.radians(abs(float(angle or 0.0)))
    if ang > 1e-6:
        c, sn = math.cos(ang), math.sin(ang)
        # 换算成像素比例再算旋转后的外接框：宽比例以 W 为 1，高比例以 H 为 1
        wp = w0 * c + (h0 / ratio) * sn
        hp = h0 * c + (w0 * ratio) * sn
        return wp, hp, shrink
    return w0, h0, shrink


def _units_for_text(text: str, vertical: bool) -> float:
    if vertical:
        return 1.0
    lines = text.split("\n") if text else [""]
    return max(_text_units(ln) for ln in lines)


def fit_width_size(size: float, text: str, max_w: float, ratio: float,
                   vertical: bool, spacing: float, style_obj: Dict[str, Any],
                   angle: float, avail_w: float) -> float:
    """可见宽度超出安全区时，二分找出能放下的最大字号；放得下就保留原字号。"""
    w, _h, _sh = visual_measure(text, size, max_w, ratio, vertical, spacing, style_obj, angle)
    if w <= avail_w + 1e-6:
        return size
    lo = 0.02
    hi = size
    w_lo, _h, _sh = visual_measure(text, lo, max_w, ratio, vertical, spacing, style_obj, angle)
    if w_lo > avail_w + 1e-6:
        return lo
    for _ in range(28):
        mid = (lo + hi) / 2.0
        wm, _hm, _sm = visual_measure(text, mid, max_w, ratio, vertical, spacing, style_obj, angle)
        if wm <= avail_w + 1e-6:
            lo = mid
        else:
            hi = mid
    return max(0.02, round(lo, 4))


def _anchor_x(align: str, margin: float) -> float:
    if align == "left":
        return margin
    if align == "right":
        return 1.0 - margin
    return 0.5


def layout_blocks(tpl: Dict[str, Any], title_text: str, subtitle: Optional[str],
                  ratio: float, rules: Dict[str, Any],
                  font_override: Optional[str] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]], Dict[str, Any]]:
    """把主标题和可选副标题排进安全边距内，返回 (字块列表, 警告, 布局摘要)。"""
    lm_cfg = rules.get("layout", {})
    margin = float(lm_cfg.get("layout_margin", 0.11))
    gap = 0.032
    inner = 1.0 - 2.0 * margin
    min_main = float(lm_cfg.get("min_main_size", 0.09))
    min_sub = float(lm_cfg.get("min_sub_size", 0.045))

    main_cfg = tpl["main"]
    sub_cfg = tpl["sub"]
    zone = main_cfg.get("zone", "top")
    sub_place = main_cfg.get("sub_place", "below")
    vertical = bool(main_cfg.get("vertical", False))
    if vertical and zone == "middle":
        zone = "top"

    main_font = font_override or main_cfg["font"]
    sub_font = font_override or sub_cfg.get("font", "hei")
    main_align = main_cfg["align"]
    sub_align = sub_cfg.get("align", main_align)
    main_max_w = float(main_cfg.get("max_w", lm_cfg.get("max_block_width", 0.76)))
    sub_max_w = float(main_cfg.get("sub_max_w", lm_cfg.get("max_block_width", 0.76)))
    main_angle = float(main_cfg.get("angle", 0.0))
    sub_angle = float(sub_cfg.get("angle", 0.0))
    main_spacing = float(main_cfg.get("spacing", 0.0))
    sub_spacing = float(sub_cfg.get("spacing", 0.0))

    avail_w = 1.0 - 2.0 * margin
    sub_vertical = bool(sub_cfg.get("vertical", False))
    base_main = fit_width_size(main_cfg["size"], title_text, main_max_w, ratio,
                               vertical, main_spacing, main_cfg["style"], main_angle, avail_w)
    base_sub = 0.0
    if subtitle:
        base_sub = fit_width_size(sub_cfg["size"], subtitle, sub_max_w, ratio,
                                  sub_vertical, sub_spacing, sub_cfg["style"], sub_angle, avail_w)
    scale_m = 1.0
    scale_s = 1.0
    fit_ok = False
    w_m = h_m = w_s = h_s = 0.0
    for _ in range(80):
        main_size_try = base_main * scale_m
        sub_size_try = base_sub * scale_s if subtitle else 0.0
        w_m, h_m, _ = visual_measure(title_text, main_size_try, main_max_w, ratio,
                                     vertical, main_spacing, main_cfg["style"], main_angle)
        if subtitle:
            w_s, h_s, _ = visual_measure(subtitle, sub_size_try, sub_max_w, ratio,
                                         sub_vertical, sub_spacing, sub_cfg["style"], sub_angle)
        else:
            w_s = h_s = 0.0
        if not subtitle:
            height_ok = h_m <= inner + 1e-6
        elif sub_place == "bottom_edge" and zone != "bottom":
            sub_top = 1.0 - margin - h_s
            if zone == "top":
                height_ok = margin + h_m + gap <= sub_top + 1e-6
            else:
                avail_h = sub_top - gap - margin
                height_ok = h_m <= avail_h + 1e-6
        else:
            height_ok = h_m + gap + h_s <= inner + 1e-6
        fit_ok = height_ok
        if fit_ok:
            break
        if main_size_try * 0.94 < min_main and (not subtitle or sub_size_try * 0.94 < min_sub):
            scale_m *= 0.96
            scale_s *= 0.96
            break
        scale_m *= 0.94
        scale_s *= 0.94
    main_size = round(base_main * scale_m, 4)
    sub_size = round(base_sub * scale_s, 4) if subtitle else 0.0
    w_m, h_m, _ = visual_measure(title_text, main_size, main_max_w, ratio,
                                 vertical, main_spacing, main_cfg["style"], main_angle)
    if subtitle:
        w_s, h_s, _ = visual_measure(subtitle, sub_size, sub_max_w, ratio,
                                     sub_vertical, sub_spacing, sub_cfg["style"], sub_angle)

    warnings: List[Dict[str, str]] = []
    if not fit_ok:
        warnings.append({"path": "layout", "severity": "warning",
                         "message": "文案行数偏多，字号已压到很小仍接近安全边距，建议减少行数或缩短文案"})

    main_cy = 0.45
    sub_cy = 0.0
    if not subtitle:
        if zone == "top":
            main_cy = margin + h_m / 2
        elif zone == "bottom":
            main_cy = 1.0 - margin - h_m / 2
        else:
            main_cy = 0.45
    elif sub_place == "bottom_edge" and zone != "bottom":
        sub_cy = 1.0 - margin - h_s / 2
        sub_top = 1.0 - margin - h_s
        if zone == "top":
            main_cy = margin + h_m / 2
        else:
            main_cy = (margin + sub_top - gap) / 2.0
            main_cy = min(main_cy, 0.45)
    elif zone == "top":
        main_cy = margin + h_m / 2
        sub_cy = margin + h_m + gap + h_s / 2
    elif zone == "bottom":
        if sub_place == "above":
            main_cy = 1.0 - margin - h_m / 2
            sub_cy = 1.0 - margin - h_m - gap - h_s / 2
        else:
            sub_cy = 1.0 - margin - h_s / 2
            main_cy = 1.0 - margin - h_s - gap - h_m / 2
    else:  # middle
        total = h_m + gap + h_s
        start = max(margin, 0.45 - total / 2.0)
        main_cy = start + h_m / 2
        sub_cy = start + h_m + gap + h_s / 2

    def clamp_cy(cy: float, h: float) -> float:
        lo = margin + h / 2.0
        hi = 1.0 - margin - h / 2.0
        if hi < lo:
            return 0.5
        return min(max(cy, lo), hi)

    main_cy = clamp_cy(main_cy, h_m)
    if subtitle:
        sub_cy = clamp_cy(sub_cy, h_s)
        # 防止两块字重叠
        if main_cy + h_m / 2 > sub_cy - h_s / 2 - 0.004:
            if sub_place != "bottom_edge":
                shift = (main_cy + h_m / 2) - (sub_cy - h_s / 2 - gap)
                main_cy = clamp_cy(main_cy - max(0.0, shift), h_m)
            if main_cy + h_m / 2 > sub_cy - h_s / 2 - 0.004 and sub_place == "below":
                sub_cy = clamp_cy(main_cy + h_m / 2 + gap + h_s / 2, h_s)

    main_cx = round(_anchor_x(main_align, margin), 4)
    main_cy = round(main_cy, 4)
    texts: List[Dict[str, Any]] = []
    taken = set()
    tid = cv_model.deterministic_text_id(100, title_text, main_cx, main_cy, taken)
    taken.add(tid)
    texts.append({
        "id": tid,
        "slot": 100,
        "edited": True,
        "text": title_text,
        "font": main_font,
        "size": float(main_size),
        "maxW": float(round(main_max_w, 4)),
        "cx": main_cx,
        "cy": main_cy,
        "align": main_align,
        "angle": float(main_angle),
        "spacing": float(main_spacing),
        "vertical": vertical,
        "style": json.loads(json.dumps(main_cfg["style"])),
    })
    if subtitle:
        sub_cx = round(_anchor_x(sub_align, margin), 4)
        sub_cy = round(sub_cy, 4)
        tid2 = cv_model.deterministic_text_id(101, subtitle, sub_cx, sub_cy, taken)
        texts.append({
            "id": tid2,
            "slot": 101,
            "edited": True,
            "text": subtitle,
            "font": sub_font,
            "size": float(sub_size),
            "maxW": float(round(sub_max_w, 4)),
            "cx": sub_cx,
            "cy": sub_cy,
            "align": sub_align,
            "angle": float(sub_angle),
            "spacing": float(sub_spacing),
            "vertical": bool(sub_cfg.get("vertical", False)),
            "style": json.loads(json.dumps(sub_cfg["style"])),
        })
    zone_name = {"top": "上方", "middle": "中部", "bottom": "下方"}.get(zone, "中部")
    align_name = {"left": "左对齐", "center": "居中", "right": "右对齐"}.get(main_align, "居中")
    if sub_place == "bottom_edge" and subtitle:
        layout_summary = "主标题{}{}安全区内，副标题贴底部边距；主字号 {:.2f}，副字号 {:.2f}".format(
            zone_name, align_name, main_size, sub_size)
    elif subtitle:
        layout_summary = "主标题和副标题{}{}排布；主字号 {:.2f}，副字号 {:.2f}；重要内容距四边至少约 {:.0f}%".format(
            zone_name, align_name, main_size, sub_size, margin * 100)
    else:
        layout_summary = "主标题{}{}；主字号 {:.2f}；重要内容距四边至少约 {:.0f}%".format(
            zone_name, align_name, main_size, margin * 100)
    return texts, warnings, {"zone": zone, "align": main_align, "sub_place": sub_place,
                             "main_size": main_size, "sub_size": sub_size if subtitle else None,
                             "summary": layout_summary}


# MARK: - 文案处理


def _clean_script_text(raw: str) -> str:
    lines = []
    in_code = False
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if not s:
            continue
        if s.startswith("--") or s == "图片":
            continue
        if re.match(r"^\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->", s):
            continue
        if re.match(r"^\d+$", s):
            continue
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"^[-*+]\s+", "", s)
        s = re.sub(r"^\d+[.、)]\s*", "", s)
        if s:
            lines.append(s)
    return " ".join(lines)


def _strip_title_decor(text: str) -> str:
    s = text.strip()
    pairs = [("“", "”"), ("‘", "’"), ('"', '"'), ("'", "'"), ("「", "」"), ("【", "】"), ("《", "》")]
    for a, b in pairs:
        if len(s) >= 2 and s.startswith(a) and s.endswith(b):
            s = s[len(a):-len(b)].strip()
    s = re.sub(r"[。！？!?；;，,、：:]+$", "", s).strip()
    s = re.sub(r"\s+", " ", s)
    return s


def _split_sentences(text: str) -> List[str]:
    parts = re.split(r"[。！？!?；;\n]+", text)
    return [p.strip() for p in parts if p.strip()]


def derive_title_subtitle(title: Optional[str], script: Optional[str], rules: Dict[str, Any]) -> Tuple[str, Optional[str], str]:
    """返回 (主标题, 副标题或 None, 来源说明)。"""
    text_rules = rules.get("text", {})
    max_title = int(text_rules.get("title_max_chars", 14))
    max_sub = int(text_rules.get("subtitle_max_chars", 22))
    script_text = _clean_script_text(script) if script else ""
    subtitle: Optional[str] = None
    source = "用户输入"
    title_raw = (title or "").strip()
    if title_raw:
        # 支持 --title 里用 | 或 / 手动分行
        parts = re.split(r"[|｜/／\n]+", title_raw)
        parts = [_strip_title_decor(p) for p in parts if _strip_title_decor(p)]
        if len(parts) > 1:
            clean_title = "\n".join(parts)
        else:
            clean_title = _strip_title_decor(title_raw)
        if script_text:
            title_flat = clean_title.replace("\n", "")
            for sent in _split_sentences(script_text):
                cand = _strip_title_decor(sent)
                if not cand or cand == title_flat or title_flat in cand and cv_model.count_copy_chars(cand) <= cv_model.count_copy_chars(title_flat) + 2:
                    continue
                if cand == title_flat:
                    continue
                sub = cand
                while cv_model.count_copy_chars(sub) > max_sub and len(sub) > 1:
                    sub = sub[:-1]
                sub = re.sub(r"[，,、；;：:]+$", "", sub).strip()
                if cv_model.count_copy_chars(sub) >= 4:
                    subtitle = sub
                    source = "标题由用户输入，副标题由脚本提炼"
                    break
    else:
        sentences = _split_sentences(script_text)
        if not sentences:
            clean_title = ""
            source = "缺少标题和脚本"
        else:
            cand = _strip_title_decor(sentences[0])
            # 去掉句首常见的口语引子
            cand = re.sub(r"^(今天|这期|大家|我们|家人们)[，,\s]*", "", cand)
            if cv_model.count_copy_chars(cand) > max_title:
                # 尽量在标点或空格处截到上限
                cut = cand
                while cv_model.count_copy_chars(cut) > max_title and len(cut) > 1:
                    cut = cut[:-1]
                cut = re.sub(r"[，,、；;：:]+$", "", cut).strip()
                # 最后一刀不要切在英文单词中间
                cand = cut
            clean_title = cand
            source = "由脚本首句提炼"
            if len(sentences) > 1:
                rest = _strip_title_decor("，".join(sentences[1:]))
                if rest and cv_model.count_copy_chars(rest) >= 4:
                    sub = rest
                    while cv_model.count_copy_chars(sub) > max_sub and len(sub) > 1:
                        sub = sub[:-1]
                    sub = re.sub(r"[，,、；;：:]+$", "", sub).strip()
                    if sub and cv_model.count_copy_chars(sub) <= max_sub:
                        subtitle = sub
    return clean_title, subtitle, source


def _wrap_title(title: str, rules: Dict[str, Any], issues: List[Dict[str, str]]) -> List[str]:
    text_rules = rules.get("text", {})
    max_lines = int(text_rules.get("title_max_lines", 3))
    raw_lines: List[str] = []
    for chunk in title.split("\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        # 单行较长时自动折成两行，优先在标点或空格处断开
        if len(chunk) > 9 and not re.search(r"[|｜/／]", chunk):
            mid = len(chunk) // 2
            best = None
            for i in range(max(1, mid - 2), min(len(chunk) - 1, mid + 3)):
                if chunk[i] in "，,、：:；; ":
                    best = i
                    break
            if best is None:
                best = mid
            # 避免把英文单词劈开
            if 0 < best < len(chunk) and chunk[best - 1].isascii() and chunk[best - 1].isalpha() and chunk[best].isascii() and chunk[best].isalpha():
                j = best
                while j > 0 and chunk[j].isascii() and chunk[j].isalpha():
                    j -= 1
                if j > 0:
                    best = j
            a = chunk[:best].strip()
            b = chunk[best:].strip()
            if count_single(b) == 1 and len(a) > 2:
                a, b = a[:-1].strip(), a[-1] + b
            raw_lines.extend([a, b])
        else:
            raw_lines.append(chunk)
    if len(raw_lines) > max_lines:
        issues.append({"path": "copy.title_lines", "severity": "error",
                       "message": "主标题共 {} 行，超过上限 {} 行；请在 --title 里用 1 到 3 行表达".format(len(raw_lines), max_lines)})
    return raw_lines


def count_single(text: str) -> int:
    return cv_model.count_copy_chars(text)


def copy_issues(title_lines: List[str], subtitle: Optional[str], rules: Dict[str, Any]) -> List[Dict[str, str]]:
    tr = rules.get("text", {})
    issues: List[Dict[str, str]] = []
    joined = "".join(title_lines)
    chars = cv_model.count_copy_chars(joined)
    lo = int(tr.get("title_min_chars", 6))
    hi = int(tr.get("title_max_chars", 14))
    if chars == 0:
        issues.append({"path": "copy.title", "severity": "error",
                       "message": "缺少主标题：请用 --title 提供，或在 --script 里写一句完整文案"})
    elif chars < lo:
        issues.append({"path": "copy.title", "severity": "error",
                       "message": "主标题 {} 字，少于下限 {} 字，钩子不够具体；建议补上对象或结果".format(chars, lo)})
    elif chars > hi:
        issues.append({"path": "copy.title", "severity": "error",
                       "message": "主标题 {} 字，超过上限 {} 字；封面文案要更短，可把补充信息放到副标题".format(chars, hi)})
    n_lines = len([ln for ln in title_lines if ln.strip()])
    if n_lines < int(tr.get("title_min_lines", 1)):
        issues.append({"path": "copy.title_lines", "severity": "error", "message": "主标题至少需要 1 行"})
    if n_lines > int(tr.get("title_max_lines", 3)):
        issues.append({"path": "copy.title_lines", "severity": "error",
                       "message": "主标题 {} 行，超过上限 {} 行".format(n_lines, int(tr.get("title_max_lines", 3)))})
    if subtitle:
        sc = cv_model.count_copy_chars(subtitle)
        smax = int(tr.get("subtitle_max_chars", 22))
        if sc > smax:
            issues.append({"path": "copy.subtitle", "severity": "error",
                           "message": "副标题 {} 字，超过上限 {} 字；可删修饰词只留结果".format(sc, smax)})
    return issues


# MARK: - 模板选择


def _count_hits(text: str, words: List[str]) -> Tuple[int, List[str]]:
    hits = []
    low = text.lower()
    for w in words:
        if w.isascii():
            if w.lower() in low:
                hits.append(w)
        elif w in text:
            hits.append(w)
    return len(hits), hits


def _hash_order(seed: str, items: List[str]) -> List[str]:
    return sorted(items, key=lambda x: hashlib.sha256((seed + "|" + x).encode("utf-8")).hexdigest())


def choose_template(text: str, seed_text: str, requested: Optional[str], rules: Dict[str, Any]) -> Dict[str, Any]:
    if requested:
        if requested not in cv_model.TEMPLATE_BY_ID:
            raise cv_model.InputError("未知模板 id: {}；可用模板: {}".format(requested, ", ".join(cv_model.TEMPLATE_IDS)))
        return {"template": cv_model.TEMPLATE_BY_ID[requested], "reason": "用户通过 --template 指定模板「{}」".format(
            cv_model.TEMPLATE_BY_ID[requested]["name"])}
    group_scores = {}
    group_hits = {}
    for g in cv_model.TEMPLATE_GROUPS:
        n, hits = _count_hits(text, cv_model.GROUP_KEYWORDS.get(g, []))
        group_scores[g] = n
        group_hits[g] = hits
    seed = seed_text + "|" + text
    max_g = max(group_scores.values())
    if max_g > 0:
        tied = [g for g in cv_model.TEMPLATE_GROUPS if group_scores[g] == max_g]
        group = _hash_order(seed, tied)[0]
    else:
        group = _hash_order(seed, cv_model.TEMPLATE_GROUPS)[0]
    candidates = [t for t in cv_model.TEMPLATES if t["group"] == group]
    tpl_scores = {}
    tpl_hits = {}
    for t in candidates:
        n, hits = _count_hits(text, t["keywords"])
        tpl_scores[t["id"]] = n
        tpl_hits[t["id"]] = hits
    max_t = max(tpl_scores.values())
    if max_t > 0:
        pool = [t["id"] for t in candidates if tpl_scores[t["id"]] == max_t]
    else:
        pool = [t["id"] for t in candidates]
    chosen_id = _hash_order(seed, pool)[0]
    tpl = cv_model.TEMPLATE_BY_ID[chosen_id]
    if max_t > 0:
        hits = tpl_hits[chosen_id]
        reason = "标题或脚本命中关键词「{}」，归入「{}」家族，匹配模板「{}」".format("、".join(hits[:4]), group, tpl["name"])
    elif max_g > 0:
        hits = group_hits[group]
        reason = "标题或脚本命中关键词「{}」，归入「{}」家族，在同组模板中轮换到「{}」以换构图不换气质".format(
            "、".join(hits[:4]), group, tpl["name"])
    else:
        reason = "没有命中明显关键词，按标题指纹在「{}」家族内轮换到模板「{}」，保证系列封面有变化".format(group, tpl["name"])
    return {"template": tpl, "reason": reason}


def accent_color(tpl: Dict[str, Any]) -> str:
    sub_style = tpl["sub"]["style"]
    main_style = tpl["main"]["style"]
    candidates = [
        sub_style.get("plateColor", ""),
        sub_style.get("stroke", ""),
        sub_style.get("color", ""),
        main_style.get("color2", ""),
        main_style.get("glow", ""),
        main_style.get("color", ""),
    ]
    for c in candidates:
        if isinstance(c, str) and cv_model.HEX_RE.match(c) and c.upper() not in ("#FFFFFF", "#151515", "#0D110F", "#141414"):
            return c
    return main_style.get("color", "#FFFFFF")


# MARK: - 改动清单


def build_changes(current_cover: Optional[Dict[str, Any]], new_cover: Dict[str, Any]) -> List[Dict[str, Any]]:
    changes: List[Dict[str, Any]] = []
    cur = current_cover if isinstance(current_cover, dict) else None
    changes.append({
        "file": "project.json",
        "field": "cover",
        "before": cv_model.summarize_cover(cur),
        "after": cv_model.summarize_cover(new_cover),
        "impact": "写入封面配置；SpaceCut 导出时会在成片旁另存 <工程名>-封面.jpg" if cur else "从无到有新增封面配置；SpaceCut 导出时会在成片旁另存 <工程名>-封面.jpg",
    })
    impacts = {
        "time": "决定封面取哪一帧（源时间秒）；即使这段后来被剪掉，封面仍取得到",
        "image": "留空表示用工程帧画面；填工程内相对路径则改用图片作为底图",
        "ratio": "排字画布宽高比，必须与 canvas.aspect 算出的比例一致",
        "template": "记录使用的模板 id，方便以后在 SpaceCut 里继续调整",
        "shade": "压暗位置：空不压暗，top 压顶部，bottom 压底部，all 整体压暗，用来衬托文字",
        "border": "四周边框颜色，空表示没有边框",
    }
    for key in ("time", "image", "ratio", "template", "shade", "border"):
        before = cur.get(key) if cur else None
        after = new_cover.get(key)
        changes.append({
            "file": "project.json",
            "field": "cover." + key,
            "before": before,
            "after": after,
            "impact": impacts[key],
        })
    cur_texts = (cur or {}).get("texts") or []
    new_texts = new_cover.get("texts") or []
    changes.append({
        "file": "project.json",
        "field": "cover.texts",
        "before": [{"id": t.get("id"), "slot": t.get("slot"), "text": t.get("text")}
                   for t in cur_texts if isinstance(t, dict)],
        "after": [{"id": t.get("id"), "slot": t.get("slot"), "text": t.get("text")}
                  for t in new_texts if isinstance(t, dict)],
        "impact": "共 {} 块字；slot 从 100 起；同文案同位置重复应用会复用已有字块，不新增重复块".format(len(new_texts)),
    })
    for i, t in enumerate(new_texts):
        before_match = None
        for old in cur_texts:
            if not isinstance(old, dict):
                continue
            if old.get("id") == t.get("id") or (
                old.get("slot") == t.get("slot")
                and old.get("text") == t.get("text")
                and abs(float(old.get("cx", 0)) - float(t.get("cx", 0))) < 0.002
                and abs(float(old.get("cy", 0)) - float(t.get("cy", 0))) < 0.002
            ):
                before_match = {
                    "id": old.get("id"), "slot": old.get("slot"), "text": old.get("text"),
                    "font": old.get("font"), "size": old.get("size"),
                    "cx": old.get("cx"), "cy": old.get("cy"), "align": old.get("align"),
                }
                break
        after_match = {
            "id": t.get("id"), "slot": t.get("slot"), "text": t.get("text"),
            "font": t.get("font"), "size": t.get("size"),
            "cx": t.get("cx"), "cy": t.get("cy"), "align": t.get("align"),
        }
        changes.append({
            "file": "project.json",
            "field": "cover.texts[slot={}]".format(t.get("slot")),
            "before": before_match,
            "after": after_match,
            "impact": "更新已有字块，保持原 id 不新增重复块" if before_match else "新增字块，slot={}，id={}".format(t.get("slot"), t.get("id")),
        })
    return changes


# MARK: - 方案入口


def choose_cover_time(project: Dict[str, Any], tm: cv_timemap.TimeMap, requested: Optional[float]) -> float:
    duration = float(project.get("duration") or 0.0)
    if requested is not None:
        if not isinstance(requested, (int, float)) or isinstance(requested, bool):
            raise cv_model.InputError("--time 必须是数字（源时间秒）")
        t = float(requested)
        if t != t or t < 0:
            raise cv_model.InputError("--time 不能小于 0")
        if t > duration + 0.001:
            raise cv_model.InputError("--time={} 超过工程总时长 {:.3f} 秒".format(requested, duration))
        return round(min(t, duration), 3)
    if duration <= 0.05 or tm.output_duration <= 0.05:
        return 0.0
    out = min(tm.output_duration * 0.25, max(0.0, tm.output_duration - 0.05))
    if out < 0:
        out = 0.0
    return round(tm.output_to_source(out), 3)


def generate_plan(
    project_dir: Path,
    project: Dict[str, Any],
    rules: Dict[str, Any],
    platform_id: str,
    ratio: Optional[str] = None,
    title: Optional[str] = None,
    script: Optional[str] = None,
    subtitle: Optional[str] = None,
    time_value: Optional[float] = None,
    template_id: Optional[str] = None,
    font_id: Optional[str] = None,
    app_path: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    platforms = rules.get("platforms", {})
    if platform_id not in platforms:
        raise cv_model.InputError("未知平台 {}；可用平台: {}".format(platform_id, ", ".join(platforms.keys())))
    pinfo = platforms[platform_id]
    ratios = pinfo.get("ratios", {})
    ratio_label = ratio if ratio is not None else pinfo.get("default_ratio")
    if ratio_label not in ratios:
        raise cv_model.InputError("平台 {} 不支持比例 {}；可选: {}".format(platform_id, ratio_label, ", ".join(ratios.keys())))
    platform_ratio = cv_model.ratio_from_label(ratio_label)
    size_for_platform = ratios[ratio_label]

    if font_id is not None and font_id not in cv_model.FONT_BY_ID:
        raise cv_model.InputError("未知字体 id: {}；可用字体: {}".format(font_id, ", ".join(cv_model.FONT_IDS)))

    issues: List[Dict[str, str]] = []
    title_clean, derived_sub, source_note = derive_title_subtitle(title, script, rules)
    if subtitle is not None:
        subtitle_clean = _strip_title_decor(subtitle)
        if not subtitle_clean:
            subtitle_clean = None
    else:
        subtitle_clean = derived_sub
    title_lines = _wrap_title(title_clean, rules, issues) if title_clean else []
    title_text = "\n".join(title_lines)
    issues.extend(copy_issues(title_lines, subtitle_clean, rules))

    ci = cv_model.canvas_info(project, rules)
    canvas_ratio = float(ci["ratio"])
    tm = cv_timemap.TimeMap(project)
    time_src = choose_cover_time(project, tm, time_value)
    output_time = round(tm.source_to_output(time_src), 3)

    seed_text = str(project.get("name") or project_dir.name)
    choice_text = "{} {}".format(title_text.replace("\n", " "), subtitle_clean or "")
    chosen = choose_template(choice_text, seed_text, template_id, rules)
    tpl = chosen["template"]
    group = tpl["group"]
    family = cv_model.GROUP_FAMILY.get(group, {})
    main_font = font_id or tpl["main"]["font"]

    texts, layout_warnings, layout_info = layout_blocks(tpl, title_text, subtitle_clean, platform_ratio, rules, font_id)
    issues.extend(layout_warnings)
    if subtitle_clean:
        # 副标题过短提示
        if cv_model.count_copy_chars(subtitle_clean) < 2:
            issues.append({"path": "copy.subtitle", "severity": "warning", "message": "副标题只有 1 个字，信息量不足，可删掉或补全"})

    cover = {
        "time": float(time_src),
        "image": "",
        "ratio": round(canvas_ratio, 6),
        "template": tpl["id"],
        "texts": texts,
        "shade": tpl.get("shade", ""),
        "border": tpl.get("border", ""),
    }
    ratio_adjustment = None
    if abs(canvas_ratio - platform_ratio) > 0.005:
        fitted, moved = cv_model.fitted_texts(texts, platform_ratio, canvas_ratio)
        cover["texts"] = fitted
        ratio_adjustment = {
            "from_ratio": round(platform_ratio, 6),
            "from_label": ratio_label,
            "to_ratio": round(canvas_ratio, 6),
            "canvas_aspect": ci["aspect"],
            "moved_count": len(moved),
            "moved": moved,
            "note": "工程画布比例与平台比例不一致。布局按平台比例 {} 设计，再按 SpaceCut 的 CoverSpec.fitted 规则换算 cx、cy 并把 cover.ratio 设为画布比例 {:.4f}，换比例重新摆字时不会跑位。".format(
                ratio_label, canvas_ratio),
        }
        issues.append({
            "path": "cover.ratio",
            "severity": "warning",
            "message": ratio_adjustment["note"],
        })

    cover_issues = cv_model.validate_cover(cover, rules, project)
    issues.extend(cover_issues)
    # 去重
    seen = set()
    uniq_issues = []
    for it in issues:
        key = (it.get("path"), it.get("severity"), it.get("message"))
        if key not in seen:
            seen.add(key)
            uniq_issues.append(it)
    issues = uniq_issues
    level = cv_model.exit_level(issues)

    ctx_hash = cv_model.project_context_sha256(project)
    app = app_path or rules.get("defaults", {}).get("spacecut_app", "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut")
    frame_cmd = cv_timemap.frame_command(str(project_dir), output_time, "<输出.png>", app)
    preview_cmd = " ".join(shlex.quote(x) for x in frame_cmd)
    plan_path_placeholder = "<方案.json>"
    tool_path = str(Path(__file__).resolve().parent / "cover_tool.py")
    apply_command = "python3 {} apply --project {} --plan {} --confirm".format(
        shlex.quote(tool_path), shlex.quote(str(project_dir)), plan_path_placeholder)

    plan: Dict[str, Any] = {
        "schema": "spacecut-cover-plan/1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "project": {
            "directory": str(project_dir),
            "name": project.get("name") or project_dir.name,
            "duration": project.get("duration"),
            "speed": project.get("speed", 1.0),
            "canvas_aspect": ci["aspect"],
            "canvas_ratio": round(canvas_ratio, 6),
            "canvas_pixels": ci.get("pixels"),
            "context_sha256": ctx_hash,
            "existing_cover": cv_model.summarize_cover(project.get("cover")),
            "timemap": tm.describe(),
        },
        "platform": {
            "id": platform_id,
            "label": pinfo.get("label"),
            "ratio_id": ratio_label,
            "ratio": round(platform_ratio, 6),
            "size": size_for_platform,
            "description": pinfo.get("description", ""),
        },
        "copy": {
            "title_input": title,
            "title": title_text,
            "title_lines": title_lines,
            "title_chars": cv_model.count_copy_chars("".join(title_lines)),
            "title_line_count": len([ln for ln in title_lines if ln.strip()]),
            "subtitle": subtitle_clean,
            "subtitle_chars": cv_model.count_copy_chars(subtitle_clean) if subtitle_clean else 0,
            "source": source_note,
            "script_supplied": bool(script),
        },
        "design": {
            "template": tpl["id"],
            "template_name": tpl["name"],
            "group": group,
            "template_suitable": tpl["suitable"],
            "font": main_font,
            "font_name": cv_model.FONT_BY_ID[main_font]["name"],
            "family": {
                "name": family.get("name", group),
                "fixed": {
                    "primary_color": family.get("primary_color"),
                    "secondary_color": family.get("secondary_color"),
                    "main_font": family.get("main_font"),
                    "title_zone": family.get("title_zone"),
                },
                "varied_this_time": {
                    "template": "{} {}".format(tpl["id"], tpl["name"]),
                    "layout": layout_info["summary"],
                    "accent_color": accent_color(tpl),
                    "hierarchy": "主字号 {}，副字号 {}".format(
                        layout_info["main_size"],
                        layout_info["sub_size"] if layout_info["sub_size"] is not None else "无"),
                    "frame_time": time_src,
                },
                "note": "同一账号长期固定主色、辅色、主字体和标题位置区，可用 --template 与 --font 锁定；每条视频在同组模板里换构图、画面、强调色和信息层级。",
            },
            "choice_reason": chosen["reason"],
            "layout": layout_info,
            "palette": {
                "primary": family.get("primary_color"),
                "secondary": family.get("secondary_color"),
                "accent": accent_color(tpl),
            },
        },
        "ratio_adjustment": ratio_adjustment,
        "cover": cover,
        "changes": build_changes(project.get("cover"), cover),
        "preview": {
            "source_time": time_src,
            "output_time": output_time,
            "frame_command": preview_cmd,
            "note": "cover.time 是源时间秒；SpaceCut --frame 的第二个参数是成片秒数。这里已按剪切和倍速换算好，可直接用 frame_command 抓对应画面。",
        },
        "issues": issues,
        "status": "needs_fix" if level == 20 else ("warning" if level == 10 else "ok"),
        "apply": {
            "command": apply_command,
            "requires_confirm": True,
            "note": "方案尚未写入工程。请逐条核对改动清单，用户明确确认后执行带 --confirm 的命令。",
        },
    }
    return plan, issues


def format_plan(plan: Dict[str, Any]) -> str:
    p = plan["project"]
    pl = plan["platform"]
    c = plan["copy"]
    d = plan["design"]
    lines: List[str] = []
    lines.append("SpaceCut 封面方案（未写入工程）")
    lines.append("=" * 36)
    lines.append("工程: {} ({})".format(p["name"], p["directory"]))
    lines.append("画布: {}，比例 {:.4f}，像素 {}".format(p["canvas_aspect"], p["canvas_ratio"], p["canvas_pixels"]))
    tm = p.get("timemap") or {}
    lines.append("时间轴: 源时长 {:.3f}s，剪掉 {} 段，倍速 {}，成片时长 {:.3f}s".format(
        float(tm.get("duration", 0)), len(tm.get("cuts", [])), tm.get("speed", 1), float(tm.get("output_duration", 0))))
    lines.append("当前封面: {}".format("已设置" if p.get("existing_cover") else "未设置"))
    lines.append("")
    lines.append("目标平台: {} ({})，比例 {}，建议尺寸 {}×{}".format(pl["label"], pl["id"], pl["ratio_id"], pl["size"][0], pl["size"][1]))
    lines.append("封面文案:")
    lines.append("  主标题: {} 字，{} 行".format(c["title_chars"], c["title_line_count"]))
    for ln in c["title_lines"]:
        lines.append("    {}".format(ln))
    lines.append("  副标题: {}".format(("{} 字：{}".format(c["subtitle_chars"], c["subtitle"])) if c["subtitle"] else "无"))
    lines.append("  文案来源: {}".format(c["source"]))
    lines.append("")
    lines.append("设计:")
    lines.append("  模板: {}（{}），{}".format(d["template"], d["template_name"], d["template_suitable"]))
    lines.append("  字体: {}（{}）".format(d["font"], d["font_name"]))
    lines.append("  选择原因: {}".format(d["choice_reason"]))
    lines.append("  排版: {}".format(d["layout"]["summary"]))
    lines.append("  家族: {}；固定主色 {} 辅色 {} 主字体 {}；本条变化 模板 {}、强调色 {}、字号层级 {}、取帧 {}s".format(
        d["family"]["name"], d["family"]["fixed"]["primary_color"], d["family"]["fixed"]["secondary_color"],
        d["family"]["fixed"]["main_font"], d["family"]["varied_this_time"]["template"],
        d["family"]["varied_this_time"]["accent_color"], d["family"]["varied_this_time"]["hierarchy"],
        d["family"]["varied_this_time"]["frame_time"]))
    lines.append("  压暗: {}；边框: {}".format(plan["cover"]["shade"] or "无", plan["cover"]["border"] or "无"))
    lines.append("  取帧时间: 源时间 {:.3f}s，对应成片时间 {:.3f}s".format(plan["preview"]["source_time"], plan["preview"]["output_time"]))
    lines.append("  抓帧命令: {}".format(plan["preview"]["frame_command"]))
    if plan.get("ratio_adjustment"):
        ra = plan["ratio_adjustment"]
        lines.append("  比例换算: {} 与画布比例不一致，已按拟合规则换算 {} 块字的 cx、cy，cover.ratio 改为 {:.4f}".format(
            ra["from_label"], ra["moved_count"], ra["to_ratio"]))
    lines.append("")
    lines.append("改动清单（文件 | 字段 | 改动前 | 改动后 | 影响）:")
    for ch in plan["changes"]:
        before = ch["before"]
        after = ch["after"]
        btxt = "无" if before is None else (_compact(before) if not isinstance(before, str) else (before or "空"))
        atxt = "空" if after is None or after == "" else (_compact(after) if not isinstance(after, str) else after)
        if len(btxt) > 110:
            btxt = btxt[:107] + "..."
        if len(atxt) > 110:
            atxt = atxt[:107] + "..."
        lines.append("  [{}] {} | 改动前: {} | 改动后: {} | 影响: {}".format(
            ch["field"], ch["file"], btxt, atxt, ch["impact"]))
    lines.append("")
    errors = [x for x in plan["issues"] if x["severity"] == "error"]
    warnings = [x for x in plan["issues"] if x["severity"] == "warning"]
    if errors:
        lines.append("必须修的问题:")
        for e in errors:
            lines.append("  [{}] {}".format(e["path"], e["message"]))
    if warnings:
        lines.append("提醒:")
        for w in warnings:
            lines.append("  [{}] {}".format(w["path"], w["message"]))
    if not errors and not warnings:
        lines.append("检查: 没有发现问题")
    lines.append("")
    if errors:
        lines.append("结论: 方案还有必须修的问题，先调整文案或参数后重新生成；现在不应执行写入。")
    else:
        lines.append("结论: 方案可写入。请先人工核对上面的改动清单，用户明确说「确认执行」后再运行:")
        lines.append("  " + plan["apply"]["command"])
    lines.append("提示: 方案 JSON 可以手动修改（比如改某块字的文案、字号或位置），改完再 apply。")
    return "\n".join(lines)
