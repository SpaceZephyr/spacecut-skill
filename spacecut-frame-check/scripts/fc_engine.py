"""判定引擎：纯 Python 标准库，可脱离 ffmpeg、Swift 与真实视频单测。

输入是已解析的帧识别结果（frame, time, text_lines, barcodes, visual）与规则包、
profile，输出 findings、跳过规则、覆盖缺口与结论。

判定口径：
- block 层命中：硬拦截（退出码 20）。
- warn 层命中，或 allow 层白名单与交易引导同帧冲突：警告（退出码 10）。
- observe 层命中：只提示，不影响退出码。
- allow 层单独命中不进 findings，其文字在评估其他文本规则前被遮蔽。
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PLATFORMS = ("xiaohongshu", "douyin", "bilibili", "wechat-channels")
PLATFORM_LABELS = {
    "xiaohongshu": "小红书",
    "douyin": "抖音",
    "bilibili": "哔哩哔哩",
    "wechat-channels": "微信视频号",
}
LAYERS = ("block", "warn", "observe", "allow")
PROVENANCE_VALUES = ("platform_policy", "observation", "heuristic", "convention", "user_declared")
DETECTORS = (
    "text_regex", "cooccur", "barcode", "band_persistent",
    "desktop_untrimmed", "visual_solid", "external_domain",
)
REQUIRED_RULE_FIELDS = (
    "id", "layer", "title", "platforms", "detector", "thresholds",
    "provenance", "evidence", "why", "fix", "counterexamples",
)
LAYER_ORDER = {"block": 0, "warn": 1, "observe": 2}

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
CLAUSE_PUNCT = "，。；！？,;!?\n"
NEGATION_PREFIX_CHARS = 30
DEFAULT_NEGATION_WINDOW = 8
MAX_HITS_STORED = 30
MAX_HITS_RENDER = 8

PUNCT_STRIP = " \t\r\n，。；！？,;!?、:：\"'“”‘’（）()[]【】"


class RuleError(Exception):
    """规则包格式错误，退出码 2。"""


class InputError(Exception):
    """输入数据错误，退出码 2。"""


class MissingProfileField(Exception):
    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


# MARK: - 展示辅助


def fmt_timecode(t) -> str:
    """秒转为 mm:ss.s 时间码。"""
    try:
        t = max(0.0, float(t))
    except (TypeError, ValueError):
        t = 0.0
    tenths = int(round(t * 10))
    minutes = tenths // 600
    rem = (tenths % 600) / 10.0
    return "{:02d}:{:04.1f}".format(minutes, rem)


def normalize_box(raw) -> List[float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return [0.0, 0.0, 1.0, 1.0]
    try:
        x, y, w, h = (float(v) for v in raw)
    except (TypeError, ValueError):
        return [0.0, 0.0, 1.0, 1.0]
    if x != x or y != y or w != w or h != h:
        return [0.0, 0.0, 1.0, 1.0]
    x = min(max(0.0, x), 1.0)
    y = min(max(0.0, y), 1.0)
    w = min(max(0.0, w), 1.0 - x)
    h = min(max(0.0, h), 1.0 - y)
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def box_center(box) -> Tuple[float, float]:
    x, y, w, h = box
    return x + w / 2.0, y + h / 2.0


def region_name(box) -> str:
    """归一化框转中文方位，例如 顶部居中、右下。"""
    bx = normalize_box(box)
    cx, cy = box_center(bx)
    if cx < 1.0 / 3.0:
        col = "左"
    elif cx > 2.0 / 3.0:
        col = "右"
    else:
        col = "中"
    if cy < 1.0 / 3.0:
        row = "top"
    elif cy > 2.0 / 3.0:
        row = "bottom"
    else:
        row = "mid"
    return {
        ("top", "左"): "左上",
        ("top", "中"): "顶部居中",
        ("top", "右"): "右上",
        ("mid", "左"): "左侧中部",
        ("mid", "中"): "画面中央",
        ("mid", "右"): "右侧中部",
        ("bottom", "左"): "左下",
        ("bottom", "中"): "底部居中",
        ("bottom", "右"): "右下",
    }[(row, col)]


def format_region(box) -> str:
    bx = normalize_box(box)
    return "{} (x={:.3f}, y={:.3f}, w={:.3f}, h={:.3f})".format(
        region_name(bx), bx[0], bx[1], bx[2], bx[3])


def _clip(text: str, limit: int = 80) -> str:
    s = " ".join(str(text).split())
    if len(s) <= limit:
        return s
    return s[:limit] + "..."


def _norm_sym(raw) -> str:
    s = str(raw or "").strip().upper()
    if s.startswith("VNBARCODESYMBOLOGY"):
        s = s[len("VNBARCODESYMBOLOGY"):]
    return s


# MARK: - 规则加载与校验


def _substitute_placeholders_for_check(pattern: str) -> str:
    return PLACEHOLDER_RE.sub("x", pattern)


def _compile(pattern: str, case_insensitive: bool = True) -> re.Pattern:
    flags = re.IGNORECASE if case_insensitive else 0
    return re.compile(pattern, flags)


def validate_rules(doc) -> dict:
    """校验规则包结构，失败抛 RuleError。"""
    if not isinstance(doc, dict):
        raise RuleError("规则包必须是 JSON 对象")
    rules = doc.get("rules")
    if not isinstance(rules, list) or not rules:
        raise RuleError("规则包缺少非空的 rules 数组")
    seen = set()
    for i, r in enumerate(rules):
        if not isinstance(r, dict):
            raise RuleError("第 {} 条规则不是 JSON 对象".format(i + 1))
        rid = r.get("id") or "#{}".format(i + 1)
        for field in REQUIRED_RULE_FIELDS:
            if field not in r:
                raise RuleError("规则 {} 缺少字段 {}".format(rid, field))
        if not isinstance(rid, str) or not rid.strip():
            raise RuleError("第 {} 条规则的 id 必须是非空字符串".format(i + 1))
        if rid in seen:
            raise RuleError("规则 id 重复: {}".format(rid))
        seen.add(rid)
        if r["layer"] not in LAYERS:
            raise RuleError("规则 {} 的 layer 必须是 {}".format(rid, "/".join(LAYERS)))
        if r["provenance"] not in PROVENANCE_VALUES:
            raise RuleError("规则 {} 的 provenance 必须是 {}".format(rid, "/".join(PROVENANCE_VALUES)))
        if not isinstance(r["title"], str) or not r["title"].strip():
            raise RuleError("规则 {} 的 title 必须是非空字符串".format(rid))
        for field in ("evidence", "why", "fix"):
            if not isinstance(r[field], str) or not r[field].strip():
                raise RuleError("规则 {} 的 {} 必须是非空字符串".format(rid, field))
        ce = r["counterexamples"]
        if not isinstance(ce, list) or not ce or not all(isinstance(x, str) and x.strip() for x in ce):
            raise RuleError("规则 {} 的 counterexamples 必须是非空字符串数组".format(rid))
        plats = r["platforms"]
        if not isinstance(plats, list) or not plats:
            raise RuleError("规则 {} 的 platforms 必须是非空数组".format(rid))
        for p in plats:
            if p != "*" and p not in PLATFORMS:
                raise RuleError("规则 {} 的 platforms 含未知平台: {}".format(rid, p))
        if "platforms_from_profile" in r and (not isinstance(r["platforms_from_profile"], str)
                                              or not r["platforms_from_profile"].strip()):
            raise RuleError("规则 {} 的 platforms_from_profile 必须是字段名字符串".format(rid))
        if "requires_profile" in r:
            req = r["requires_profile"]
            if not isinstance(req, list) or not all(isinstance(x, str) and x for x in req):
                raise RuleError("规则 {} 的 requires_profile 必须是字段名数组".format(rid))
        if not isinstance(r["thresholds"], dict):
            raise RuleError("规则 {} 的 thresholds 必须是对象".format(rid))
        det = r["detector"]
        if det not in DETECTORS:
            raise RuleError("规则 {} 的 detector 不支持: {}".format(rid, det))
        case_sensitive = bool(r["thresholds"].get("case_sensitive", False))
        try:
            if det in ("text_regex", "external_domain"):
                pats = r.get("patterns")
                if not isinstance(pats, list) or not pats or not all(isinstance(p, str) and p for p in pats):
                    raise RuleError("规则 {} 缺少非空的 patterns 数组".format(rid))
                for p in pats:
                    _compile(_substitute_placeholders_for_check(p), not case_sensitive)
            elif det == "cooccur":
                ga = r.get("group_a_patterns")
                gb = r.get("group_b_keywords")
                if not isinstance(ga, list) or not ga or not all(isinstance(p, str) and p for p in ga):
                    raise RuleError("规则 {} 缺少非空的 group_a_patterns".format(rid))
                if not isinstance(gb, list) or not gb or not all(isinstance(k, str) and k for k in gb):
                    raise RuleError("规则 {} 缺少非空的 group_b_keywords".format(rid))
                for p in ga:
                    _compile(_substitute_placeholders_for_check(p), not case_sensitive)
            elif det == "band_persistent":
                kws = r.get("keywords")
                if not isinstance(kws, list) or not kws or not all(isinstance(k, str) and k for k in kws):
                    raise RuleError("规则 {} 缺少非空的 keywords".format(rid))
            if "negations" in r:
                negs = r["negations"]
                if not isinstance(negs, list) or not all(isinstance(p, str) and p for p in negs):
                    raise RuleError("规则 {} 的 negations 必须是字符串数组".format(rid))
                for p in negs:
                    _compile(p, not case_sensitive)
        except re.error as exc:
            raise RuleError("规则 {} 的正则无法编译: {}".format(rid, exc))
    if "signals" in doc and not isinstance(doc["signals"], dict):
        raise RuleError("signals 必须是对象")
    return doc


def load_rules(path) -> dict:
    p = Path(path)
    if not p.is_file():
        raise InputError("规则文件不存在: {}".format(path))
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError("无法读取规则文件: {}".format(exc))
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InputError("规则文件不是合法 JSON: {}".format(exc))
    try:
        return validate_rules(doc)
    except RuleError as exc:
        raise InputError("规则文件格式错误: {}".format(exc))


def load_profile(data_dir) -> Tuple[Optional[dict], str, bool]:
    """读取数据目录下的 profile.json，返回 (profile 或 None, 路径, 是否存在)。"""
    path = Path(data_dir) / "profile.json"
    if not path.is_file():
        return None, str(path), False
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError("无法读取 profile.json: {}".format(exc))
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InputError("profile.json 不是合法 JSON: {}".format(exc))
    if not isinstance(data, dict):
        raise InputError("profile.json 必须是 JSON 对象")
    return data, str(path), True


# MARK: - 文本匹配基础


def _compact(text: str) -> Tuple[str, List[int]]:
    chars = []
    idx = []
    for i, ch in enumerate(text):
        if not ch.isspace():
            chars.append(ch)
            idx.append(i)
    return "".join(chars), idx


def _negation_prefix(text: str, start: int) -> str:
    s = max(0, start - NEGATION_PREFIX_CHARS)
    prefix = text[s:start]
    cut = -1
    for ch in CLAUSE_PUNCT:
        pos = prefix.rfind(ch)
        if pos > cut:
            cut = pos
    if cut >= 0:
        prefix = prefix[cut + 1:]
    return prefix


def _negation_suffix(text: str, end: int, window: int) -> str:
    if window <= 0:
        return ""
    suffix = text[end:end + window]
    for ch in CLAUSE_PUNCT:
        pos = suffix.find(ch)
        if pos >= 0:
            suffix = suffix[:pos]
    return suffix


def _is_negated(text: str, start: int, end: int, negations, window: int) -> bool:
    if not negations:
        return False
    prefix = _negation_prefix(text, start)
    suffix = _negation_suffix(text, end, window)
    for neg in negations:
        if prefix and neg.search(prefix):
            return True
        if suffix and neg.search(suffix):
            return True
    return False


def _match_line(text: str, patterns, negations, window: int, squash: bool = True) -> List[dict]:
    """在一行文字里跑正则，支持去空格变体与否定语境。返回原文下标区间。"""
    if not text:
        return []
    results: List[dict] = []
    seen = set()
    compact, cmap = _compact(text)
    variants = [("raw", text, None)]
    if squash and compact and compact != text:
        variants.append(("compact", compact, cmap))
    for _kind, vtext, vmap in variants:
        for pat in patterns:
            for m in pat.finditer(vtext):
                if m.end() <= m.start():
                    continue
                if vmap is None:
                    s_raw, e_raw = m.start(), m.end()
                else:
                    s_raw = vmap[m.start()]
                    e_raw = vmap[m.end() - 1] + 1
                key = (s_raw, e_raw)
                if key in seen:
                    continue
                if _is_negated(text, s_raw, e_raw, negations, window):
                    continue
                seen.add(key)
                results.append({"text": m.group(0), "start": s_raw, "end": e_raw})
    results.sort(key=lambda x: (x["start"], -(x["end"] - x["start"])))
    kept = []
    last_end = -1
    for m in results:
        if m["start"] < last_end:
            continue  # 同一行里被更长命中覆盖的短命中不重复记录
        kept.append(m)
        last_end = m["end"]
    kept.sort(key=lambda x: (x["start"], x["end"]))
    return kept


def _drop_substrings(texts):
    uniq = list(dict.fromkeys(t for t in texts if t))
    return [t for t in uniq if not any(t != o and t in o for o in uniq)]


def _keyword_pattern(keywords: List[str], case_insensitive: bool = True) -> re.Pattern:
    ordered = sorted({str(k) for k in keywords if str(k)}, key=len, reverse=True)
    body = "|".join(re.escape(k) for k in ordered)
    return _compile("(?:{})".format(body), case_insensitive)


def _in_region(box, region: dict) -> bool:
    cx, cy = box_center(box)
    if not isinstance(region, dict):
        return True
    x_min = float(region.get("x_min", 0.0))
    x_max = float(region.get("x_max", 1.0))
    y_min = float(region.get("y_min", 0.0))
    y_max = float(region.get("y_max", 1.0))
    return x_min <= cx <= x_max and y_min <= cy <= y_max


def _extract_host(token: str) -> Optional[str]:
    s = token.strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)
    s = s.split("/", 1)[0]
    if "@" in s:
        s = s.rsplit("@", 1)[-1]
    s = s.split(":", 1)[0]
    s = s.strip(".")
    if not s or "." not in s:
        return None
    return s


def _bare_host(host: str) -> str:
    h = host.lower().strip(".")
    while h.startswith("www."):
        h = h[4:]
    return h


def _is_local_host(host: str) -> bool:
    h = host.lower()
    if h in ("localhost", "0.0.0.0", "::1", "127.0.0.1") or h.endswith(".local"):
        return True
    if h.startswith("127.") or h.startswith("10.") or h.startswith("192.168."):
        return True
    m = re.match(r"^172\.(\d{1,3})\.", h)
    if m and 16 <= int(m.group(1)) <= 31:
        return True
    return False


# MARK: - 评估上下文


class EvalContext:
    def __init__(self, doc: dict, profile: Optional[dict], frames: List[dict], platform: str,
                 has_barcodes: bool = True, has_visual: bool = True):
        self.doc = doc
        self.profile = profile or {}
        self.has_profile = bool(profile)
        self.frames = []
        for idx, fr in enumerate(frames):
            f = dict(fr)
            f["time"] = float(fr.get("time", 0.0) or 0.0)
            f["frame"] = str(fr.get("frame") or fr.get("file") or "frame_{}.jpg".format(idx))
            f["index"] = idx
            f["text_lines"] = [ln for ln in (fr.get("text_lines") or []) if isinstance(ln, dict) and str(ln.get("text", "")).strip()]
            f["barcodes"] = list(fr.get("barcodes") or [])
            f["visual"] = fr.get("visual") if isinstance(fr.get("visual"), dict) else None
            self.frames.append(f)
        self.platform = platform
        self.has_barcodes = bool(has_barcodes)
        self.has_visual = bool(has_visual)
        defaults = doc.get("defaults") or {}
        try:
            self.min_conf = float(defaults.get("min_text_conf", 0.35))
        except (TypeError, ValueError):
            self.min_conf = 0.35
        self.default_case_sensitive = bool(defaults.get("case_sensitive", False))
        try:
            self.default_neg_window = int(defaults.get("negation_window", DEFAULT_NEGATION_WINDOW))
        except (TypeError, ValueError):
            self.default_neg_window = DEFAULT_NEGATION_WINDOW

        # 原文行与遮蔽后的行，索引一一对应
        self.raw_lines: List[List[dict]] = []
        self.masked_lines: List[List[dict]] = []
        for f in self.frames:
            lines = []
            for ln in f["text_lines"]:
                lines.append({
                    "text": str(ln.get("text", "")),
                    "conf": float(ln.get("conf", 0.0) or 0.0),
                    "box": normalize_box(ln.get("box")),
                })
            self.raw_lines.append(lines)
            self.masked_lines.append([dict(ln) for ln in lines])

        self.allow_rule_hits: Dict[str, List[dict]] = {}
        self.skipped_rules: List[dict] = []
        self.coverage_gaps: List[str] = []
        self.transaction_frames: Dict[int, List[Tuple[dict, List[dict]]]] = {}

    def tx_pattern(self) -> Optional[re.Pattern]:
        signals = self.doc.get("signals") or {}
        kws = signals.get("transaction_keywords") or []
        if not isinstance(kws, list) or not kws:
            return None
        return _keyword_pattern(kws, True)


# MARK: - 规则解析与占位符


def _expand_pattern(pattern: str, profile: dict) -> str:
    def repl(m):
        key = m.group(1)
        val = profile.get(key) if isinstance(profile, dict) else None
        if isinstance(val, str):
            vals = [val.strip()] if val.strip() else []
        elif isinstance(val, list):
            vals = [str(v).strip() for v in val if str(v).strip()]
        else:
            vals = []
        if not vals:
            raise MissingProfileField(key)
        vals = sorted(dict.fromkeys(vals), key=len, reverse=True)
        return "(?:{})".format("|".join(re.escape(v) for v in vals))
    return PLACEHOLDER_RE.sub(repl, pattern)


def _resolve_rule(rule: dict, ctx: EvalContext):
    """返回 (resolved dict 或 None, skip 原因 或 None)。"""
    rid = rule["id"]
    profile = ctx.profile
    platforms = rule["platforms"]
    if "platforms_from_profile" in rule:
        key = rule["platforms_from_profile"]
        val = profile.get(key)
        if not isinstance(val, list) or not [p for p in val if p in PLATFORMS]:
            reason = "profile 缺少字段 {}，规则跳过".format(key) if ctx.has_profile else \
                "未提供 profile（缺少字段 {}），规则跳过".format(key)
            return None, reason
        platforms = [p for p in val if p in PLATFORMS]
    req = rule.get("requires_profile") or []
    if req:
        if not ctx.has_profile:
            return None, "未提供 profile（缺少字段 {}），规则跳过".format(", ".join(req))
        missing = []
        for key in req:
            val = profile.get(key)
            if val is None or val == "" or (isinstance(val, list) and not val):
                missing.append(key)
        if missing:
            return None, "profile 缺少字段 {}，规则跳过".format(", ".join(missing))

    resolved = dict(rule)
    case_insensitive = not bool(rule["thresholds"].get("case_sensitive", False)) and not ctx.default_case_sensitive
    window = rule["thresholds"].get("negation_window", ctx.default_neg_window)
    try:
        window = max(0, int(window))
    except (TypeError, ValueError):
        window = ctx.default_neg_window
    resolved["_window"] = window
    resolved["_negations"] = [_compile(p, case_insensitive) for p in (rule.get("negations") or [])]
    try:
        det = rule["detector"]
        if det in ("text_regex", "external_domain"):
            resolved["_patterns"] = [_compile(_expand_pattern(p, profile), case_insensitive)
                                     for p in rule["patterns"]]
        elif det == "cooccur":
            resolved["_group_a"] = [_compile(_expand_pattern(p, profile), case_insensitive)
                                    for p in rule["group_a_patterns"]]
            resolved["_group_b"] = [_compile(_expand_pattern("(?:{})".format(
                "|".join(re.escape(k) for k in rule["group_b_keywords"])), profile), case_insensitive)]
        elif det == "band_persistent":
            resolved["_keyword_re"] = _keyword_pattern(rule["keywords"], case_insensitive)
    except MissingProfileField as exc:
        return None, "profile 缺少字段 {}，规则跳过".format(exc.key)
    except re.error as exc:
        raise RuleError("规则 {} 的正则无法编译: {}".format(rid, exc))

    if "*" not in platforms and ctx.platform not in platforms:
        if "platforms_from_profile" in rule:
            return None, "当前平台 {} 不在 profile.{} 清单内，规则不适用".format(
                ctx.platform, rule["platforms_from_profile"])
        return None, "当前平台 {} 不在规则适用平台内，规则不适用".format(ctx.platform)
    resolved["_platforms"] = platforms
    return resolved, None


# MARK: - 命中结构


def _make_hit(frame: dict, box, text: str, detail: str, conf: float = 0.0) -> dict:
    bx = normalize_box(box)
    return {
        "time": round(float(frame.get("time", 0.0)), 3),
        "timecode": fmt_timecode(frame.get("time", 0.0)),
        "frame": frame.get("frame", ""),
        "box": bx,
        "region": format_region(bx),
        "text": _clip(text, 90),
        "detail": _clip(detail, 200),
        "_conf": float(conf or 0.0),
    }


def _finalize_finding(rule: dict, hits: List[dict], *, confidence: float, evidence: str,
                      title: Optional[str] = None, layer: Optional[str] = None,
                      rule_layer: Optional[str] = None, provenance: Optional[str] = None,
                      why: Optional[str] = None, fix: Optional[str] = None,
                      conflict: bool = False, note: Optional[str] = None) -> dict:
    clean_hits = []
    for h in hits[:MAX_HITS_STORED]:
        hh = {k: v for k, v in h.items() if not k.startswith("_")}
        clean_hits.append(hh)
    finding = {
        "rule_id": rule["id"],
        "layer": layer or rule["layer"],
        "rule_layer": rule_layer or rule["layer"],
        "title": title or rule["title"],
        "provenance": provenance or rule["provenance"],
        "confidence": round(min(1.0, max(0.0, float(confidence))), 2),
        "count": len(hits),
        "evidence": evidence,
        "why": why or rule["why"],
        "fix": fix or rule["fix"],
        "hits": clean_hits,
    }
    if conflict:
        finding["conflict"] = True
    if note:
        finding["note"] = note
    if len(hits) > MAX_HITS_STORED:
        finding["truncated"] = True
    return finding


# MARK: - 各检测器


def _display_text(raw_text: str, match: dict, use_masked: bool) -> str:
    """遮蔽后命中的区间下标和原文一致，展示时取原文片段更清楚。"""
    if not use_masked:
        return match["text"]
    s = max(0, min(len(raw_text), match["start"]))
    e = max(s, min(len(raw_text), match["end"]))
    disp = raw_text[s:e]
    return disp if disp.strip() else match["text"]


def _eval_text_regex(rule: dict, ctx: EvalContext, use_masked: bool) -> Tuple[List[dict], float]:
    th = rule["thresholds"]
    min_conf = max(ctx.min_conf, float(th.get("min_confidence", ctx.min_conf)))
    cap_ = float(th.get("confidence_cap", 0.95))
    region = th.get("region")
    squash = bool(th.get("squash_spaces", True))
    window = rule["_window"]
    hits = []
    for i, frame in enumerate(ctx.frames):
        lines = ctx.masked_lines[i] if use_masked else ctx.raw_lines[i]
        raw_lines = ctx.raw_lines[i]
        for ln_idx, ln in enumerate(lines):
            if ln["conf"] < min_conf:
                continue
            if region and not _in_region(ln["box"], region):
                continue
            matches = _match_line(ln["text"], rule["_patterns"], rule["_negations"], window, squash)
            if not matches:
                continue
            raw_text = raw_lines[ln_idx]["text"] if use_masked else ln["text"]
            uniq = _drop_substrings(_display_text(raw_text, m, use_masked) for m in matches)
            hits.append(_make_hit(
                frame, ln["box"], "、".join(uniq[:4]),
                "识别原文：{}".format(_clip(raw_text, 90)), conf=ln["conf"]))
    return hits, cap_


def _eval_cooccur(rule: dict, ctx: EvalContext) -> Tuple[List[dict], float]:
    th = rule["thresholds"]
    min_conf = max(ctx.min_conf, float(th.get("min_confidence", ctx.min_conf)))
    same_line = bool(th.get("same_line", False))
    cap_ = float(th.get("confidence_cap", 0.9))
    window = rule["_window"]
    hits = []
    for i, frame in enumerate(ctx.frames):
        a_list = []
        b_list = []
        masked = ctx.masked_lines[i]
        raw_lines = ctx.raw_lines[i]
        for ln_idx, ln in enumerate(masked):
            if ln["conf"] < min_conf:
                continue
            raw_text = raw_lines[ln_idx]["text"]
            for m in _match_line(ln["text"], rule["_group_a"], rule["_negations"], window, True):
                a_list.append((ln_idx, ln, _display_text(raw_text, m, True), raw_text))
            for m in _match_line(ln["text"], rule["_group_b"], rule["_negations"], window, True):
                b_list.append((ln_idx, ln, _display_text(raw_text, m, True), raw_text))
        if not a_list or not b_list:
            continue
        if same_line:
            shared = {a[0] for a in a_list} & {b[0] for b in b_list}
            if not shared:
                continue
            a_sel = [a for a in a_list if a[0] in shared]
            b_sel = [b for b in b_list if b[0] in shared]
        else:
            a_sel, b_sel = a_list, b_list
        a_texts = list(dict.fromkeys(a[2] for a in a_sel))[:3]
        b_texts = list(dict.fromkeys(b[2] for b in b_sel))[:4]
        line = b_sel[0][1]
        raw_text = b_sel[0][3]
        text = "{} + {}".format("、".join(a_texts), "、".join(b_texts))
        detail = "域名或链接：{}；转化入口：{}；识别原文：{}".format(
            "、".join(a_texts), "、".join(b_texts), _clip(raw_text, 90))
        conf = max([x[1]["conf"] for x in a_sel] + [x[1]["conf"] for x in b_sel])
        hits.append(_make_hit(frame, line["box"], text, detail, conf=conf))
    return hits, cap_


def _eval_barcode(rule: dict, ctx: EvalContext) -> Tuple[List[dict], float]:
    th = rule["thresholds"]
    syms = {_norm_sym(s) for s in (th.get("symbologies") or ["QR"])}
    min_conf = float(th.get("min_confidence", 0.3))
    min_count = max(1, int(th.get("min_count", 1)))
    cap_ = float(th.get("confidence_cap", 0.95))
    hits = []
    for frame in ctx.frames:
        for code in frame.get("barcodes") or []:
            sym = _norm_sym(code.get("sym"))
            if syms and sym not in syms:
                continue
            try:
                conf = float(code.get("conf", 1.0))
            except (TypeError, ValueError):
                conf = 1.0
            if conf < min_conf:
                continue
            payload = str(code.get("payload") or "")
            box = normalize_box(code.get("box"))
            text = (sym + " " + payload).strip()
            detail = "检测到条码类型 {}，内容：{}".format(sym, payload or "未能解析")
            hits.append(_make_hit(frame, box, text, detail, conf=conf))
    if len(hits) < min_count:
        return [], cap_
    return hits, cap_


def _eval_band_persistent(rule: dict, ctx: EvalContext) -> Tuple[List[dict], float, str]:
    th = rule["thresholds"]
    min_frames = max(1, int(th.get("min_frames", 3)))
    min_ratio = float(th.get("min_frame_ratio", 0.6))
    y_tol = float(th.get("y_tolerance", 0.05))
    color_tol = float(th.get("color_tolerance", 50))
    min_height = float(th.get("min_band_height", 0.02))
    min_kw_ratio = float(th.get("min_keyword_frame_ratio", 0.5))
    min_kw_hits = max(1, int(th.get("min_keyword_hits", 2)))
    min_conf = max(ctx.min_conf, float(th.get("min_confidence", ctx.min_conf)))
    cap_ = float(th.get("confidence_cap", 0.85))
    kw_re = rule["_keyword_re"]

    visual_idx = [i for i, f in enumerate(ctx.frames) if isinstance(f.get("visual"), dict)]
    if not visual_idx:
        return [], cap_, "识别数据不含画面形态字段 visual，常驻条带规则未执行。"

    clusters = []
    for i in visual_idx:
        for band in (ctx.frames[i]["visual"].get("bands") or []):
            if not isinstance(band, dict):
                continue
            edge = band.get("edge")
            if edge not in ("top", "bottom"):
                continue
            try:
                y0 = float(band.get("y0", 0.0))
                y1 = float(band.get("y1", 0.0))
            except (TypeError, ValueError):
                continue
            if y1 - y0 < min_height:
                continue
            color = band.get("color") or [0, 0, 0]
            if not isinstance(color, (list, tuple)) or len(color) != 3:
                color = [0, 0, 0]
            try:
                color = [float(c) for c in color]
            except (TypeError, ValueError):
                color = [0.0, 0.0, 0.0]
            matched = None
            for c in clusters:
                if c["edge"] != edge:
                    continue
                if any(fi == i for fi, _ in c["frames"]):
                    continue
                if (abs(c["y0"] - y0) <= y_tol and abs(c["y1"] - y1) <= y_tol
                        and max(abs(color[k] - c["color"][k]) for k in range(3)) <= color_tol):
                    matched = c
                    break
            if matched is None:
                clusters.append({"edge": edge, "y0": y0, "y1": y1, "color": color,
                                 "frames": [(i, band)]})
            else:
                matched["frames"].append((i, band))

    need = max(min_frames, int(math.ceil(min_ratio * len(visual_idx))))
    best = None
    for cluster in clusters:
        count = len(cluster["frames"])
        if count < need:
            continue
        y0 = round(sum(float(b.get("y0", cluster["y0"])) for _, b in cluster["frames"]) / count, 4)
        y1 = round(sum(float(b.get("y1", cluster["y1"])) for _, b in cluster["frames"]) / count, 4)
        band_box = [0.0, y0, 1.0, round(y1 - y0, 4)]
        kw_frame_count = 0
        total_kw = 0
        kw_samples = []
        for i, _band in cluster["frames"]:
            frame = ctx.frames[i]
            matched_lines = []
            raw_texts = []
            for ln_idx, ln in enumerate(ctx.masked_lines[i]):
                if ln["conf"] < min_conf:
                    continue
                _cx, cy = box_center(ln["box"])
                if not (y0 - 0.01 <= cy <= y1 + 0.01):
                    continue
                ms = _match_line(ln["text"], [kw_re], [], 0, True)
                if not ms:
                    continue
                matched_lines.append(ms)
                raw_texts.append(ctx.raw_lines[i][ln_idx]["text"])
                total_kw += len(ms)
            if matched_lines:
                kw_frame_count += 1
                if len(kw_samples) < 12:
                    kw_samples.append((i, band_box, raw_texts))
        need_kw_frames = max(1, int(math.ceil(min_kw_ratio * count)))
        if kw_frame_count < need_kw_frames or total_kw < min_kw_hits:
            continue
        candidate = {
            "cluster": cluster, "count": count, "y0": y0, "y1": y1, "band_box": band_box,
            "kw_frame_count": kw_frame_count, "total_kw": total_kw, "kw_samples": kw_samples,
            "margin": kw_frame_count / max(1, count),
        }
        if best is None or candidate["margin"] > best["margin"]:
            best = candidate

    if best is None:
        return [], cap_, ""

    edge_label = "顶部" if best["cluster"]["edge"] == "top" else "底部"
    samples = []
    for i, _box, raw_texts in best["kw_samples"][:4]:
        for t in raw_texts:
            tt = _clip(t, 40)
            if tt not in samples:
                samples.append(tt)
    hits = []
    for i, band_box, raw_texts in best["kw_samples"]:
        text = " / ".join(dict.fromkeys(_clip(t, 40) for t in raw_texts[:3]))
        detail = "{}常驻条带 y={:.2f} 到 {:.2f}，覆盖 {}/{} 帧，其中 {} 帧含入口词".format(
            edge_label, best["y0"], best["y1"], best["count"], len(visual_idx), best["kw_frame_count"])
        hits.append(_make_hit(ctx.frames[i], band_box, text, detail,
                              conf=ctx.frames[i].get("text_lines") and 0.6 or 0.5))
    evidence = "{}常驻条带（y {:.2f} 到 {:.2f}）在 {}/{} 帧稳定出现，其中 {} 帧文字包含入口词；示例文字：{}".format(
        edge_label, best["y0"], best["y1"], best["count"], len(visual_idx),
        best["kw_frame_count"], " / ".join(samples[:4]) or "无")
    confidence = min(cap_, round(0.55 + 0.35 * best["margin"], 2))
    return hits, confidence, evidence


def _eval_desktop_untrimmed(rule: dict, ctx: EvalContext) -> Tuple[List[dict], float, str]:
    th = rule["thresholds"]
    min_score = float(th.get("min_score", 0.55))
    min_ratio = float(th.get("min_frame_ratio", 0.5))
    min_frames = max(1, int(th.get("min_frames", 2)))
    cap_ = float(th.get("confidence_cap", 0.8))
    visual_idx = [i for i, f in enumerate(ctx.frames) if isinstance(f.get("visual"), dict)]
    if not visual_idx:
        return [], cap_, "|识别数据不含画面形态字段 visual，未裁剪桌面录屏规则未执行。"
    scored = []
    for i in visual_idx:
        v = ctx.frames[i]["visual"]
        d = v.get("desktop") if isinstance(v.get("desktop"), dict) else {}
        try:
            score = float(d.get("untrimmed_score", 0.0))
        except (TypeError, ValueError):
            score = 0.0
        is_un = bool(d.get("is_untrimmed", score >= min_score))
        if is_un or score >= min_score:
            scored.append((i, score, d))
    need = max(min_frames, int(math.ceil(min_ratio * len(visual_idx))))
    if len(scored) < need:
        return [], cap_, ""
    hits = []
    for i, score, d in scored[:12]:
        detail = "未裁剪桌面录屏得分 {:.2f}（菜单栏 {:.2f}，Dock {:.2f}，窗口边框 {:.2f}，壁纸 {:.2f}）".format(
            score, float(d.get("menubar", 0.0) or 0.0), float(d.get("dock", 0.0) or 0.0),
            float(d.get("border", 0.0) or 0.0), float(d.get("wallpaper", 0.0) or 0.0))
        hits.append(_make_hit(ctx.frames[i], [0.0, 0.0, 1.0, 1.0], "未裁剪桌面录屏", detail, conf=score))
    scores_sorted = sorted(s for _, s, _ in scored)
    median = scores_sorted[len(scores_sorted) // 2]
    evidence = "在 {}/{} 帧里识别出系统界面形态（菜单栏、Dock、窗口边框或大面积壁纸），未裁剪得分中位数 {:.2f}".format(
        len(scored), len(visual_idx), median)
    return hits, min(cap_, round(median, 2)), evidence


def _eval_visual_solid(rule: dict, ctx: EvalContext) -> Tuple[List[dict], float, str]:
    th = rule["thresholds"]
    dom_th = float(th.get("dominant_ratio", 0.97))
    black_th = float(th.get("black_ratio", 0.92))
    luma_th = float(th.get("mean_luma", 0.045))
    min_frames = max(1, int(th.get("min_frames", 1)))
    min_ratio = float(th.get("min_frame_ratio", 0.0))
    cap_ = float(th.get("confidence_cap", 0.7))
    visual_idx = [i for i, f in enumerate(ctx.frames) if isinstance(f.get("visual"), dict)]
    if not visual_idx:
        return [], cap_, "|识别数据不含画面形态字段 visual，纯色与黑场规则未执行。"
    hits = []
    for i in visual_idx:
        v = ctx.frames[i]["visual"]
        try:
            dom = float(v.get("dominant_ratio", 0.0))
            black = float(v.get("black_ratio", 0.0))
            mean_l = float(v.get("mean_luma", 1.0))
        except (TypeError, ValueError):
            continue
        is_black = bool(v.get("is_black", False)) or mean_l < luma_th or black >= black_th
        is_solid = bool(v.get("is_solid", False)) or dom >= dom_th
        if not is_black and not is_solid:
            continue
        if is_black:
            text = "黑场"
            detail = "近黑像素占比 {:.0%}，平均亮度 {:.2f}".format(black, mean_l)
        else:
            text = "大面积纯色"
            detail = "主色占比 {:.0%}，平均亮度 {:.2f}".format(dom, mean_l)
        hits.append(_make_hit(ctx.frames[i], [0.0, 0.0, 1.0, 1.0], text, detail, conf=0.6))
    need = max(min_frames, int(math.ceil(min_ratio * len(visual_idx)))) if min_ratio > 0 else min_frames
    if len(hits) < need:
        return [], cap_, ""
    evidence = "有 {}/{} 帧接近全黑或大面积纯色，可能是贴纸遮盖、导出故障或有意转场。".format(
        len(hits), len(visual_idx))
    return hits, cap_, evidence


def _eval_external_domain(rule: dict, ctx: EvalContext) -> Tuple[List[dict], float]:
    th = rule["thresholds"]
    region = th.get("region") or {"y_min": 0.0, "y_max": 0.26}
    min_conf = max(ctx.min_conf, float(th.get("min_confidence", ctx.min_conf)))
    cap_ = float(th.get("confidence_cap", 0.8))
    own = []
    for d in (ctx.profile.get("domains") or []):
        try:
            host = _extract_host(str(d))
        except Exception:
            host = None
        if host:
            own.append(_bare_host(host))
    hits = []
    for frame_idx, frame in enumerate(ctx.frames):
        raw_lines = ctx.raw_lines[frame_idx]
        for ln_idx, ln in enumerate(ctx.masked_lines[frame_idx]):
            if ln["conf"] < min_conf:
                continue
            if not _in_region(ln["box"], region):
                continue
            raw_text = raw_lines[ln_idx]["text"]
            matches = _match_line(ln["text"], rule["_patterns"], rule["_negations"], 0, True)
            for m in matches:
                disp = _display_text(raw_text, m, True)
                host = _extract_host(disp)
                if not host:
                    continue
                bare = _bare_host(host)
                if _is_local_host(host) or _is_local_host(bare):
                    continue
                if any(bare == d or bare.endswith("." + d) for d in own):
                    continue
                hits.append(_make_hit(
                    frame, ln["box"], disp,
                    "顶部地址栏区域出现外部域名 {}；识别原文：{}".format(host, _clip(raw_text, 90)),
                    conf=ln["conf"]))
    return hits, cap_


# MARK: - 白名单与交易信号


def _collect_allow(rule: dict, ctx: EvalContext) -> List[dict]:
    th = rule["thresholds"]
    min_conf = float(th.get("min_confidence", 0.3))
    squash = bool(th.get("squash_spaces", True))
    out = []
    for i, frame in enumerate(ctx.frames):
        for ln_idx, ln in enumerate(ctx.raw_lines[i]):
            if ln["conf"] < min_conf:
                continue
            matches = _match_line(ln["text"], rule["_patterns"], [], 0, squash)
            for m in matches:
                out.append({
                    "frame_idx": i, "line_idx": ln_idx, "start": m["start"], "end": m["end"],
                    "text": m["text"], "box": ln["box"], "conf": ln["conf"],
                })
    return out


def _apply_masking(ctx: EvalContext, allow_hits: List[dict]) -> None:
    for hit in allow_hits:
        i = hit["frame_idx"]
        ln = ctx.masked_lines[i][hit["line_idx"]]
        text = ln["text"]
        s = max(0, min(len(text), hit["start"]))
        e = max(s, min(len(text), hit["end"]))
        if e > s:
            ln["text"] = text[:s] + (" " * (e - s)) + text[e:]


def _collect_transaction_frames(ctx: EvalContext) -> None:
    pat = ctx.tx_pattern()
    if pat is None:
        return
    for i, lines in enumerate(ctx.raw_lines):
        found = []
        for ln in lines:
            if ln["conf"] < ctx.min_conf:
                continue
            ms = _match_line(ln["text"], [pat], [], 0, True)
            if ms:
                found.append((ln, ms))
        if found:
            ctx.transaction_frames[i] = found


# MARK: - 主入口


def _sort_findings(findings: List[dict]) -> List[dict]:
    def key(f):
        times = [h.get("time", 0.0) for h in f.get("hits") or []]
        return (LAYER_ORDER.get(f.get("layer"), 9), min(times) if times else 0.0, f.get("rule_id", ""))
    return sorted(findings, key=key)


def verdict_from_findings(findings: List[dict]) -> dict:
    counts = {
        "block": sum(1 for f in findings if f.get("layer") == "block"),
        "warn": sum(1 for f in findings if f.get("layer") == "warn"),
        "observe": sum(1 for f in findings if f.get("layer") == "observe"),
    }
    if counts["block"] > 0:
        code, exit_code, label = "block", 20, "硬拦截"
        summary = "发现 {} 项硬拦截、{} 项警告、{} 项观察，建议修改后再发布。".format(
            counts["block"], counts["warn"], counts["observe"])
    elif counts["warn"] > 0:
        code, exit_code, label = "warn", 10, "有警告"
        summary = "没有硬拦截，有 {} 项警告、{} 项观察，发布前建议逐项确认。".format(
            counts["warn"], counts["observe"])
    else:
        code, exit_code, label = "pass", 0, "通过"
        if counts["observe"] > 0:
            summary = "没有硬拦截和警告，有 {} 项观察（只提示）。".format(counts["observe"])
        else:
            summary = "没有硬拦截、警告和观察项。"
    return {"code": code, "exit_code": exit_code, "label": label,
            "summary": summary, "counts": counts}


def evaluate(doc: dict, profile: Optional[dict], frames: List[dict], platform: str, *,
             has_barcodes: bool = True, has_visual: bool = True) -> dict:
    """对帧识别结果跑全部规则。返回 findings 等结构化结果。"""
    if platform not in PLATFORMS:
        raise InputError("未知平台 ID: {}，可选值: {}".format(platform, ", ".join(PLATFORMS)))
    doc = validate_rules(doc)
    ctx = EvalContext(doc, profile, frames, platform, has_barcodes=has_barcodes, has_visual=has_visual)

    if not ctx.has_barcodes:
        ctx.coverage_gaps.append("识别数据不含 barcodes 字段，二维码与条码规则未执行。")
    if not ctx.has_visual:
        ctx.coverage_gaps.append("识别数据不含 visual 字段，画面形态相关规则未执行。")
    errored = [f["frame"] for f in ctx.frames if f.get("error")]
    if errored:
        ctx.coverage_gaps.append("有 {} 帧识别失败：{}。".format(len(errored), "、".join(errored[:3])))

    rules = doc["rules"]
    resolved_rules = []
    allow_rules = []
    for rule in rules:
        resolved, skip_reason = _resolve_rule(rule, ctx)
        if resolved is None:
            entry = {"id": rule["id"], "title": rule["title"], "reason": skip_reason}
            ctx.skipped_rules.append(entry)
            continue
        if rule["detector"] == "barcode" and not ctx.has_barcodes:
            ctx.skipped_rules.append({"id": rule["id"], "title": rule["title"],
                                      "reason": "识别数据不含 barcodes 字段，规则未执行"})
            continue
        if rule["detector"] in ("band_persistent", "desktop_untrimmed", "visual_solid") and not ctx.has_visual:
            ctx.skipped_rules.append({"id": rule["id"], "title": rule["title"],
                                      "reason": "识别数据不含 visual 字段，规则未执行"})
            continue
        if rule["layer"] == "allow":
            allow_rules.append(resolved)
        else:
            resolved_rules.append(resolved)

    # 1. 白名单匹配与遮蔽
    all_allow_hits: List[dict] = []
    for rule in allow_rules:
        hits = _collect_allow(rule, ctx)
        ctx.allow_rule_hits[rule["id"]] = hits
        all_allow_hits.extend(hits)
    _apply_masking(ctx, all_allow_hits)
    _collect_transaction_frames(ctx)

    # 2. 普通规则
    findings: List[dict] = []
    for rule in resolved_rules:
        det = rule["detector"]
        cap_ = float(rule["thresholds"].get("confidence_cap", 0.95))
        if det == "text_regex":
            use_masked = bool(rule["thresholds"].get("mask_allow", True))
            hits, cap_ = _eval_text_regex(rule, ctx, use_masked=use_masked)
            if not hits:
                continue
            conf = min(cap_, max(h["_conf"] for h in hits))
            evidence = "命中 {} 帧，示例文字：{}".format(len(hits), hits[0]["text"])
            findings.append(_finalize_finding(rule, hits, confidence=conf, evidence=evidence))
        elif det == "cooccur":
            hits, cap_ = _eval_cooccur(rule, ctx)
            if not hits:
                continue
            conf = min(cap_, max(h["_conf"] for h in hits))
            evidence = "命中 {} 帧，同帧同时出现链接或域名与转化入口。".format(len(hits))
            findings.append(_finalize_finding(rule, hits, confidence=conf, evidence=evidence))
        elif det == "barcode":
            hits, cap_ = _eval_barcode(rule, ctx)
            if not hits:
                continue
            conf = min(cap_, max(h["_conf"] for h in hits))
            evidence = "命中 {} 处条码或二维码。".format(len(hits))
            findings.append(_finalize_finding(rule, hits, confidence=conf, evidence=evidence))
        elif det == "band_persistent":
            hits, conf, evidence = _eval_band_persistent(rule, ctx)
            if not hits:
                if evidence.endswith("未执行。"):
                    ctx.coverage_gaps.append(evidence)
                continue
            findings.append(_finalize_finding(rule, hits, confidence=conf, evidence=evidence))
        elif det == "desktop_untrimmed":
            hits, conf, evidence = _eval_desktop_untrimmed(rule, ctx)
            if not hits:
                if evidence.startswith("|"):
                    ctx.coverage_gaps.append(evidence[1:])
                continue
            findings.append(_finalize_finding(rule, hits, confidence=conf, evidence=evidence,
                                              note="只影响观感，不是违规。"))
        elif det == "visual_solid":
            hits, conf, evidence = _eval_visual_solid(rule, ctx)
            if not hits:
                if evidence.startswith("|"):
                    ctx.coverage_gaps.append(evidence[1:])
                continue
            findings.append(_finalize_finding(rule, hits, confidence=conf, evidence=evidence,
                                              note="只提示，请回看对应时间码确认。"))
        elif det == "external_domain":
            hits, cap_ = _eval_external_domain(rule, ctx)
            if not hits:
                continue
            conf = min(cap_, max(h["_conf"] for h in hits))
            evidence = "命中 {} 帧，顶部地址栏区域露出外部域名。".format(len(hits))
            findings.append(_finalize_finding(rule, hits, confidence=conf, evidence=evidence))
        else:
            continue

    # 3. 白名单与交易引导同帧冲突，转成警告
    if all_allow_hits and ctx.transaction_frames:
        conflict_cfg = doc.get("allow_conflict") or {}
        c_title = conflict_cfg.get("title", "白名单内容与交易引导出现在同一帧")
        c_why = conflict_cfg.get("why", "白名单内容本身不拦，但同一帧出现交易引导时，可能被看成站外导流的一部分。")
        c_fix = conflict_cfg.get("fix", "把白名单内容和交易引导拆到不同画面，或去掉同一帧里的交易引导词。")
        c_ev = conflict_cfg.get("evidence", "同一帧既命中白名单，又命中交易引导词。")
        c_cap = float(conflict_cfg.get("confidence_cap", 0.7))
        for rule in allow_rules:
            hits_by_frame: Dict[int, List[dict]] = {}
            for h in ctx.allow_rule_hits.get(rule["id"], []):
                if h["frame_idx"] in ctx.transaction_frames:
                    hits_by_frame.setdefault(h["frame_idx"], []).append(h)
            if not hits_by_frame:
                continue
            hits = []
            for i in sorted(hits_by_frame):
                frame = ctx.frames[i]
                ahits = hits_by_frame[i]
                allow_texts = _drop_substrings(h["text"] for h in ahits)[:3]
                tx_entries = ctx.transaction_frames[i]
                tx_texts = []
                tx_lines = []
                for ln, ms in tx_entries:
                    for m in ms:
                        if m["text"] not in tx_texts:
                            tx_texts.append(m["text"])
                    tx_lines.append(ln["text"])
                box = ahits[0]["box"]
                hit = _make_hit(
                    frame, box,
                    "{} + {}".format("、".join(allow_texts), "、".join(tx_texts[:3])),
                    "白名单内容：{}；交易引导：{}；识别原文：{}".format(
                        "、".join(allow_texts), "、".join(tx_texts[:3]), _clip(" / ".join(tx_lines[:2]), 90)),
                    conf=max([h["conf"] for h in ahits] + [0.5]))
                hits.append(hit)
            conf = min(c_cap, max(h["_conf"] for h in hits))
            findings.append(_finalize_finding(
                rule, hits, confidence=conf, evidence=c_ev,
                title=c_title, layer="warn", rule_layer="allow",
                provenance=rule["provenance"], why=c_why, fix=c_fix, conflict=True,
                note="白名单内容单独出现不进 findings，和交易引导同帧时才给警告。"))

    findings = _sort_findings(findings)
    verdict = verdict_from_findings(findings)

    stats = {
        "frames": len(ctx.frames),
        "text_lines": sum(len(f["text_lines"]) for f in ctx.frames),
        "barcodes": sum(len(f["barcodes"]) for f in ctx.frames),
        "frames_with_visual": sum(1 for f in ctx.frames if isinstance(f.get("visual"), dict)),
        "allow_matches": len(all_allow_hits),
        "findings": len(findings),
    }
    return {
        "findings": findings,
        "skipped_rules": ctx.skipped_rules,
        "coverage_gaps": list(dict.fromkeys(ctx.coverage_gaps)),
        "verdict": verdict,
        "stats": stats,
    }
