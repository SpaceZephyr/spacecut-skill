#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""脚本检测引擎。

输入是标题、正文、话题和口播脚本，输出 findings、已忽略的命中、白名单命中和结论。
引擎只判断「触发了哪些条件」，不预测平台会怎么判，也不替你决定要不要改。

规则包是 JSON，见 rules/script_rules.json。规则可以复制一份再用 --rules 指过去改。
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1.0"
PLATFORMS = ("xiaohongshu", "douyin", "bilibili", "wechat-channels")
COOP_VALUES = ("none", "reported", "unreported")
LAYERS = ("block", "warn", "observe", "allow")

# 短行拼接：两行都够短、时间上挨得够近，就拼成一段再匹配，防止把一句话切成两行就漏掉。
SHORT_LINE_MAX = 48.0
JOIN_GAP_MAX_S = 2.0

# 纯文本估时：每秒 4.0 字，和 SpaceCut 的「字数除以 4」一致。
DEFAULT_CPS = 4.0

PLACEHOLDER_KEYS = {
    "{BRAND}": "brands",
    "{DOMAIN}": "domains",
    "{PAID}": "paid_tiers",
    "{WHITELIST}": "whitelist",
    "{BLOCKED_PLATFORMS}": "blocked_platforms",
}

CLAUSE_BREAKS = set("，。！？；：、,.;!?:\n\r")
# 句尾转折词：去掉之后再查否定，避免「别加我微信，但加我微信」这种被误判成否定。
# 具体取值在下面 _sort_desc 定义之后赋值。

# 否定词。命中前最后一个分句以这些词收尾，或者命中本身含这些词，就按否定语境忽略。
# 单字否定词（别、勿、甭、没、不）容易撞进别的词，靠 NEG_EXCEPTIONS 整词跳过。
NEG_WORDS = (
    "不要", "不用", "不能", "不会", "不是", "不必", "不许", "不准", "不需", "不需要",
    "不再", "别再", "切勿", "请勿", "万勿", "禁止", "避免", "免得", "防止", "杜绝",
    "无需", "没必要", "没有", "并不", "并非", "绝不", "决不", "从不", "从未", "未曾",
    "不曾", "切莫", "别", "勿", "甭", "没", "不",
)
# 看起来像否定、其实不是的词。扫描时优先整词跳过。
# 例如「特别」里的「别」、「可以免费」里的「以免」、「不错」里的「不」。
NEG_EXCEPTIONS = (
    "不但", "不管", "不只", "不仅", "不过", "不错", "不少", "不同", "不断", "不停",
    "不限", "不妨", "不免", "不时", "不定", "不外乎", "不言", "不辞", "不愧", "不胜",
    "不虚", "不朽", "不屑", "不至于", "不如", "不比", "不及", "不致", "不凡", "不菲",
    "不懈", "不由", "不觉", "不亦", "不齿", "不安", "不便", "不利", "不良", "不满",
    "不公", "不易", "不一", "不单", "不管怎样",
    "没关系", "没所谓", "没什么", "没落", "没得",
    "特别", "区别", "分别", "告别", "个别", "识别", "差别", "类别", "性别", "级别",
    "派别", "别人", "别的", "别处", "别名", "别致",
    "无所谓", "无论", "非常",
)


def _sort_desc(words: Sequence[str]) -> Tuple[str, ...]:
    return tuple(sorted(words, key=len, reverse=True))


NEG_WORDS = _sort_desc(NEG_WORDS)
NEG_EXCEPTIONS = _sort_desc(NEG_EXCEPTIONS)
CONJUNCTIONS = _sort_desc(
    ("但是", "不过", "可是", "然而", "其实", "而是", "只是", "只不过", "但", "却")
)


# --------------------------------------------------------------------------- #
# 文本工具
# --------------------------------------------------------------------------- #

def normalize(text: str) -> str:
    """NFKC 加小写。匹配一律在归一化文本上做，证据展示用原始行。"""
    return unicodedata.normalize("NFKC", text).casefold()


def weighted_len(text: str) -> float:
    """加权长度：ASCII 算 0.5，其他字符算 1。"""
    total = 0.0
    for ch in text:
        total += 0.5 if ord(ch) < 128 else 1.0
    return total


def spoken_units(text: str) -> int:
    """口播字数：汉字和数字算 1，英文单词算 2。标点算停顿，不计。"""
    cjk = 0
    for ch in text:
        if ch.isspace() or ch in CLAUSE_BREAKS:
            continue
        code = ord(ch)
        if code >= 0x2E80 or ch.isdigit():
            cjk += 1
    words = len(re.findall(r"[A-Za-z]+", text))
    return cjk + 2 * words


def estimate_seconds(text: str, cps: float = DEFAULT_CPS) -> float:
    units = spoken_units(text)
    return units / cps if cps > 0 else 0.0


def scan_words(text: str, words: Sequence[str], exceptions: Sequence[str] = ()) -> List[Tuple[int, int, str]]:
    """最长优先、不重叠地扫描词表。返回 (起, 止, 词)。"""
    out: List[Tuple[int, int, str]] = []
    i = 0
    n = len(text)
    while i < n:
        for w in exceptions:
            if w and text.startswith(w, i):
                i += len(w)
                break
        else:
            for w in words:
                if w and text.startswith(w, i):
                    out.append((i, i + len(w), w))
                    i += len(w)
                    break
            else:
                i += 1
    return out


def clause_start(text: str, pos: int) -> int:
    i = pos - 1
    while i >= 0 and text[i] not in CLAUSE_BREAKS:
        i -= 1
    return i + 1


def tail_negated(prefix: str) -> bool:
    """分句前缀是否以否定词收尾。"""
    if not prefix:
        return False
    p = prefix
    changed = True
    while changed and len(p) > 1:
        changed = False
        for conj in CONJUNCTIONS:
            if p.endswith(conj) and len(p) > len(conj):
                p = p[: -len(conj)]
                changed = True
                break
    spans = scan_words(p, NEG_WORDS, NEG_EXCEPTIONS)
    # 否定词的最后一个字落在分句末尾三个字之内才算数。
    return any(end >= len(p) - 2 for _, end, _ in spans)


def match_negated(seg_text: str, start: int, end: int) -> bool:
    """命中是否处在否定语境里。"""
    prefix = seg_text[clause_start(seg_text, start):start]
    if tail_negated(prefix):
        return True
    return bool(scan_words(seg_text[start:end], NEG_WORDS, NEG_EXCEPTIONS))


def fmt_time(seconds: Optional[float]) -> str:
    if seconds is None:
        return "无时间"
    seconds = max(0.0, float(seconds))
    return "%02d:%04.1f" % (int(seconds // 60), seconds % 60)


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #

@dataclass
class Line:
    channel: str
    index: int
    text: str
    start: Optional[float] = None
    end: Optional[float] = None


@dataclass
class Part:
    line: Line
    seg_start: int
    seg_end: int


@dataclass
class Segment:
    channel: str
    text: str
    parts: List[Part]
    start: Optional[float] = None
    end: Optional[float] = None

    def covering(self, start: int, end: int) -> List[Part]:
        return [p for p in self.parts if min(end, p.seg_end) > max(start, p.seg_start)]


@dataclass
class Hit:
    channel: str
    start: int
    end: int
    matched: str
    pattern: str
    lines: List[int]
    time_start: Optional[float]
    time_end: Optional[float]
    negated: bool
    spans_lines: bool

    def to_evidence(self, seg: Segment) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for part in seg.covering(self.start, self.end):
            lo = max(self.start, part.seg_start)
            hi = min(self.end, part.seg_end)
            out.append({
                "channel": self.channel,
                "line": part.line.index,
                "line_text": part.line.text,
                "matched": seg.text[lo:hi],
                "offset": [lo - part.seg_start, hi - part.seg_start],
                "time_start": part.line.start,
                "time_end": part.line.end,
                "spans_lines": self.spans_lines,
            })
        return out


@dataclass
class Finding:
    rule_id: str
    layer: str
    title: str
    detector: str
    channel: str
    hits: int
    confidence: int
    confidence_cap: int
    provenance: str
    provisional: bool
    why: str
    fix: str
    counterexamples: List[str]
    evidence: List[Dict[str, Any]]
    cap_reason: str = ""
    kind: str = "finding"
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "layer": self.layer,
            "kind": self.kind,
            "title": self.title,
            "detector": self.detector,
            "channel": self.channel,
            "hits": self.hits,
            "confidence": self.confidence,
            "confidence_cap": self.confidence_cap,
            "cap_reason": self.cap_reason,
            "provenance": self.provenance,
            "provisional": self.provisional,
            "why": self.why,
            "fix": self.fix,
            "counterexamples": self.counterexamples,
            "evidence": self.evidence,
            "detail": self.detail,
        }


@dataclass
class Document:
    platform: str
    title: str = ""
    desc: str = ""
    tags: List[str] = field(default_factory=list)
    script: List[Line] = field(default_factory=list)
    coop: Optional[str] = None
    time_source: str = "none"
    duration: Optional[float] = None
    notes: List[str] = field(default_factory=list)

    @property
    def script_duration(self) -> float:
        """脚本时长。优先用脚本行自己的时间，工程时长只在没有行时间时兜底。"""
        ends = [ln.end for ln in self.script if ln.end is not None]
        if ends:
            return max(ends)
        return float(self.duration) if self.duration is not None else 0.0

    def channel_lines(self, channel: str) -> List[Line]:
        if channel == "title":
            return [Line("title", 1, self.title)] if self.title.strip() else []
        if channel == "desc":
            out = []
            for i, raw in enumerate(self.desc.splitlines(), start=1):
                if raw.strip():
                    out.append(Line("desc", i, raw.strip()))
            return out
        if channel == "tags":
            return [Line("tags", i, t.strip()) for i, t in enumerate(self.tags, start=1) if t.strip()]
        if channel == "script":
            return list(self.script)
        return []


@dataclass
class Result:
    platform: str
    verdict: str
    exit_code: int
    findings: List[Finding]
    suppressed: List[Dict[str, Any]]
    allow_hits: List[Dict[str, Any]]
    notes: List[str]
    skipped_rules: List[Dict[str, str]]
    input_summary: Dict[str, Any]
    rules_version: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "tool": "spacecut-script-check",
            "rules_version": self.rules_version,
            "platform": self.platform,
            "verdict": self.verdict,
            "exit_code": self.exit_code,
            "input": self.input_summary,
            "findings": [f.to_dict() for f in self.findings],
            "suppressed": self.suppressed,
            "allow_hits": self.allow_hits,
            "notes": self.notes,
            "skipped_rules": self.skipped_rules,
        }


# --------------------------------------------------------------------------- #
# 规则包
# --------------------------------------------------------------------------- #

class RulesError(Exception):
    pass


def load_rules(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RulesError("找不到规则包：%s" % path)
    except json.JSONDecodeError as exc:
        raise RulesError("规则包不是合法 JSON：%s（%s）" % (path, exc))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise RulesError("规则包缺少 rules 数组：%s" % path)
    for rule in data["rules"]:
        for key in ("id", "layer", "title", "detector"):
            if key not in rule:
                raise RulesError("规则缺少字段 %s：%s" % (key, rule.get("id", "未知")))
        if rule["layer"] not in LAYERS:
            raise RulesError("规则 %s 的 layer 不合法：%s" % (rule["id"], rule["layer"]))
        for pat in _raw_patterns(rule):
            try:
                re.compile(pat, re.IGNORECASE)
            except re.error as exc:
                raise RulesError("规则 %s 的正则有误：%s（%s）" % (rule["id"], pat, exc))
    return data


def _raw_patterns(rule: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    out.extend(rule.get("patterns") or [])
    for group in (rule.get("groups") or {}).values():
        out.extend(group)
    return out


# --------------------------------------------------------------------------- #
# 引擎
# --------------------------------------------------------------------------- #

class ScriptChecker:
    def __init__(
        self,
        rules_pack: Dict[str, Any],
        profile: Optional[Dict[str, Any]] = None,
        cps: float = DEFAULT_CPS,
    ) -> None:
        self.pack = rules_pack
        self.rules: List[Dict[str, Any]] = rules_pack.get("rules", [])
        self.lexicons: Dict[str, List[str]] = {
            k: [normalize(w) for w in v] for k, v in (rules_pack.get("lexicons") or {}).items()
        }
        self.defaults = rules_pack.get("defaults") or {}
        self.profile = profile or {}
        self.cps = cps
        self._seg_cache: Dict[Tuple[str, bool], List[Segment]] = {}
        self._compiled: Dict[str, re.Pattern] = {}

    # ---- 片段 ---------------------------------------------------------- #

    def segments(self, doc: Document, channel: str, join: bool = True) -> List[Segment]:
        key = (channel, join)
        if key in self._seg_cache:
            return self._seg_cache[key]
        lines = doc.channel_lines(channel)
        segs: List[Segment] = []
        cur: List[Part] = []
        cur_text: List[str] = []
        cur_len = 0
        prev: Optional[Line] = None

        def flush() -> None:
            nonlocal cur, cur_text, cur_len, prev
            if cur:
                text = "".join(cur_text)
                starts = [p.line.start for p in cur if p.line.start is not None]
                ends = [p.line.end for p in cur if p.line.end is not None]
                segs.append(Segment(
                    channel=channel,
                    text=text,
                    parts=list(cur),
                    start=min(starts) if starts else None,
                    end=max(ends) if ends else None,
                ))
            cur, cur_text, cur_len = [], [], 0

        for ln in lines:
            norm = normalize(ln.text)
            if not norm.strip():
                continue
            joinable = False
            if join and prev is not None:
                gap = 0.0
                if prev.end is not None and ln.start is not None:
                    gap = ln.start - prev.end
                joinable = (
                    weighted_len(prev.text) <= SHORT_LINE_MAX
                    and weighted_len(ln.text) <= SHORT_LINE_MAX
                    and gap <= JOIN_GAP_MAX_S
                )
            if not joinable:
                flush()
            cur_text.append(norm)
            cur.append(Part(ln, cur_len, cur_len + len(norm)))
            cur_len += len(norm)
            prev = ln
        flush()
        self._seg_cache[key] = segs
        return segs

    def compile(self, pattern: str) -> "re.Pattern[str]":
        if pattern not in self._compiled:
            self._compiled[pattern] = re.compile(pattern, re.IGNORECASE)
        return self._compiled[pattern]

    # ---- 规则解析 ------------------------------------------------------ #

    def resolve_platforms(self, rule: Dict[str, Any]) -> Optional[List[str]]:
        out: List[str] = []
        for item in rule.get("platforms") or ["all"]:
            if item == "{BLOCKED_PLATFORMS}":
                vals = self.profile.get("blocked_platforms") or []
                if not vals:
                    return None
                out.extend(str(v) for v in vals)
            else:
                out.append(item)
        return out

    def resolve_patterns(self, rule: Dict[str, Any]) -> List[str]:
        out: List[str] = []
        for pat in rule.get("patterns") or []:
            resolved = pat
            for token, key in PLACEHOLDER_KEYS.items():
                if token in resolved:
                    vals = [str(v) for v in (self.profile.get(key) or []) if str(v).strip()]
                    if not vals:
                        resolved = ""
                        break
                    alt = "|".join(re.escape(v) for v in vals)
                    resolved = resolved.replace(token, "(?:%s)" % alt)
            if resolved:
                out.append(resolved)
        return out

    def resolve_groups(self, rule: Dict[str, Any]) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for name, pats in (rule.get("groups") or {}).items():
            kept: List[str] = []
            for pat in pats:
                resolved = pat
                for token, key in PLACEHOLDER_KEYS.items():
                    if token in resolved:
                        vals = [str(v) for v in (self.profile.get(key) or []) if str(v).strip()]
                        if not vals:
                            resolved = ""
                            break
                        resolved = resolved.replace(token, "(?:%s)" % "|".join(re.escape(v) for v in vals))
                if resolved:
                    kept.append(resolved)
            out[name] = kept
        return out

    def profile_missing(self, rule: Dict[str, Any]) -> List[str]:
        return [k for k in (rule.get("requires_profile") or []) if not (self.profile.get(k) or [])]

    # ---- 命中收集 ------------------------------------------------------ #

    def collect(self, doc: Document, rule: Dict[str, Any], patterns: Sequence[str], join: bool) -> List[Tuple[Hit, Segment]]:
        found: List[Tuple[Hit, Segment]] = []
        for channel in rule.get("channels") or []:
            if channel == "input":
                continue
            for seg in self.segments(doc, channel, join):
                for pat in patterns:
                    rx = self.compile(pat)
                    for m in rx.finditer(seg.text):
                        if m.end() <= m.start():
                            continue
                        parts = seg.covering(m.start(), m.end())
                        lines = [p.line.index for p in parts]
                        starts = [p.line.start for p in parts if p.line.start is not None]
                        ends = [p.line.end for p in parts if p.line.end is not None]
                        found.append((
                            Hit(
                                channel=channel,
                                start=m.start(),
                                end=m.end(),
                                matched=seg.text[m.start():m.end()],
                                pattern=pat,
                                lines=lines,
                                time_start=min(starts) if starts else None,
                                time_end=max(ends) if ends else None,
                                negated=match_negated(seg.text, m.start(), m.end()),
                                spans_lines=len(lines) > 1,
                            ),
                            seg,
                        ))
        return self._dedupe(found)

    @staticmethod
    def _dedupe(found: List[Tuple[Hit, Segment]]) -> List[Tuple[Hit, Segment]]:
        """同一个位置被多条正则命中时只留一条，优先保留更长的命中。"""
        ordered = sorted(found, key=lambda item: (item[0].channel, item[0].start, -(item[0].end - item[0].start)))
        kept: List[Tuple[Hit, Segment]] = []
        for hit, seg in ordered:
            dup = False
            for other, _ in kept:
                if other.channel != hit.channel:
                    continue
                if other.start <= hit.start and hit.end <= other.end:
                    dup = True
                    break
            if not dup:
                kept.append((hit, seg))
        return kept

    # ---- 置信度 -------------------------------------------------------- #

    def confidence(self, rule: Dict[str, Any], base: int, platform: str) -> Tuple[int, int]:
        prov = rule.get("provenance", "heuristic")
        if prov in ("platform_policy", "platform_text"):
            verified = set(rule.get("verified_platforms") or []) | set(self.profile.get("platform_text_verified") or [])
            cap = 85 if platform in verified else 50
        elif prov in ("observation", "heuristic"):
            cap = 70 if self.profile.get("own_data_verified") else 50
        elif prov == "user_declared":
            cap = 70
        else:
            cap = 50
        cap = min(cap, int(rule.get("confidence_cap_pct", 100)))
        if rule.get("provisional"):
            base = min(base, 60)
        return max(5, min(base, cap)), cap

    # ---- 主流程 -------------------------------------------------------- #

    def check(self, doc: Document) -> Result:
        self._seg_cache = {}
        findings: List[Finding] = []
        suppressed: List[Dict[str, Any]] = []
        allow_records: List[Dict[str, Any]] = []
        notes: List[str] = list(doc.notes)
        skipped: List[Dict[str, str]] = []

        for rule in self.rules:
            rid = rule["id"]
            platforms = self.resolve_platforms(rule)
            if platforms is None:
                skipped.append({"rule_id": rid, "reason": "profile 没有声明 blocked_platforms"})
                continue
            if "all" not in platforms and doc.platform not in platforms:
                continue
            if doc.coop and doc.coop in (rule.get("skip_coop") or []):
                skipped.append({"rule_id": rid, "reason": "已声明报备合作，跳过"})
                continue
            missing = self.profile_missing(rule)
            if missing:
                skipped.append({"rule_id": rid, "reason": "profile 缺少 %s" % "、".join(missing)})
                continue

            detector = rule["detector"]
            if detector == "pattern":
                res = self._det_pattern(rule, doc, findings, suppressed, allow_records, notes)
            elif detector == "combo":
                res = self._det_combo(rule, doc, findings, suppressed, allow_records, notes)
            elif detector == "density":
                res = self._det_density(rule, doc, findings, notes)
            elif detector == "opening":
                res = self._det_opening(rule, doc, findings, notes)
            elif detector == "limit":
                res = self._det_limit(rule, doc, findings)
            elif detector == "input":
                res = self._det_input(rule, doc, findings, notes)
            else:
                raise RulesError("规则 %s 的 detector 不支持：%s" % (rid, detector))
            if res is None:
                skipped.append({"rule_id": rid, "reason": "没有可用输入"})

        conflicts = self._conflicts(findings, allow_records)
        findings.extend(conflicts)

        order = {"block": 0, "warn": 1, "observe": 2, "allow": 3}
        findings.sort(key=lambda f: (order.get(f.layer, 9), -f.confidence, f.rule_id))

        has_block = any(f.layer == "block" for f in findings)
        has_warn = any(f.layer == "warn" for f in findings)
        verdict = "block" if has_block else ("warn" if has_warn else "pass")
        exit_code = {"block": 20, "warn": 10, "pass": 0}[verdict]

        summary = {
            "platform": doc.platform,
            "title_chars": len(doc.title),
            "title_weighted": weighted_len(doc.title),
            "desc_lines": len([l for l in doc.desc.splitlines() if l.strip()]),
            "tags": len(doc.tags),
            "script_lines": len(doc.script),
            "script_duration_s": round(doc.script_duration, 2),
            "time_source": doc.time_source,
            "coop": doc.coop,
        }
        return Result(
            platform=doc.platform,
            verdict=verdict,
            exit_code=exit_code,
            findings=findings,
            suppressed=suppressed,
            allow_hits=allow_records,
            notes=notes,
            skipped_rules=skipped,
            input_summary=summary,
            rules_version=str(self.pack.get("version", "unknown")),
        )

    # ---- 各类检测器 ---------------------------------------------------- #

    def cap_reason(self, rule: Dict[str, Any], platform: str) -> str:
        """置信度上限是怎么来的，报告里要讲清楚。"""
        prov = rule.get("provenance", "heuristic")
        if prov in ("platform_policy", "platform_text"):
            verified = set(rule.get("verified_platforms") or []) | set(self.profile.get("platform_text_verified") or [])
            reason = "平台原文已核对" if platform in verified else "平台原文没有逐条核对"
        elif prov in ("observation", "heuristic"):
            reason = "自有数据已核对" if self.profile.get("own_data_verified") else "样本只有单账号，没有平台阈值"
        elif prov == "user_declared":
            reason = "你在 profile 里声明的约定"
        else:
            reason = "运营约定，不是平台规则"
        if rule.get("confidence_cap_pct"):
            reason += "，规则自带上限 %d%%" % int(rule["confidence_cap_pct"])
        return reason

    def _emit(self, rule: Dict[str, Any], doc: Document, base: int, channel: str, hits: int,
              evidence: List[Dict[str, Any]], detail: Dict[str, Any]) -> Finding:
        conf, cap = self.confidence(rule, base, doc.platform)
        return Finding(
            rule_id=rule["id"],
            layer=rule["layer"],
            title=rule.get("title", ""),
            detector=rule["detector"],
            channel=channel,
            hits=hits,
            confidence=conf,
            confidence_cap=cap,
            provenance=rule.get("provenance", "heuristic"),
            provisional=bool(rule.get("provisional")),
            why=rule.get("why", ""),
            fix=rule.get("fix", ""),
            counterexamples=list(rule.get("counterexamples") or []),
            evidence=evidence,
            cap_reason=self.cap_reason(rule, doc.platform),
            detail=detail,
        )

    def _det_pattern(self, rule, doc, findings, suppressed, allow_records, notes):
        patterns = self.resolve_patterns(rule)
        if not patterns:
            return None
        join = bool((rule.get("thresholds") or {}).get("join_lines", True))
        found = self.collect(doc, rule, patterns, join)
        if not found and not any(doc.channel_lines(c) for c in (rule.get("channels") or [])):
            return None
        live: List[Tuple[Hit, Segment]] = []
        for hit, seg in found:
            if hit.negated:
                suppressed.append({
                    "rule_id": rule["id"],
                    "reason": "否定语境",
                    "matched": hit.matched,
                    "channel": hit.channel,
                    "lines": hit.lines,
                })
            else:
                live.append((hit, seg))

        thresholds = rule.get("thresholds") or {}
        min_hits = int(thresholds.get("min_hits", 1))
        if len(live) < min_hits:
            return True
        min_per_min = thresholds.get("min_per_min")
        if min_per_min is not None:
            duration = doc.script_duration
            if duration <= 0:
                notes.append("规则 %s 需要脚本时长才能算密度，当前没有脚本时间。" % rule["id"])
                return True
            if len(live) / (duration / 60.0) < float(min_per_min):
                return True

        evidence: List[Dict[str, Any]] = []
        channels: List[str] = []
        for hit, seg in live:
            evidence.extend(hit.to_evidence(seg))
            if hit.channel not in channels:
                channels.append(hit.channel)

        if rule["layer"] == "allow":
            for hit, seg in live:
                allow_records.append({
                    "rule_id": rule["id"],
                    "title": rule.get("title", ""),
                    "channel": hit.channel,
                    "lines": hit.lines,
                    "matched": hit.matched,
                    "start": hit.start,
                    "end": hit.end,
                    "yield_to_trade": bool(rule.get("yield_to_trade")),
                })
            return True

        base = 70 + 5 * (len(live) - 1)
        findings.append(self._emit(
            rule, doc, min(base, 90), "、".join(channels), len(live), evidence,
            {"min_hits": min_hits, "min_per_min": min_per_min},
        ))
        return True

    def _det_combo(self, rule, doc, findings, suppressed, allow_records, notes):
        groups = self.resolve_groups(rule)
        groups = {k: v for k, v in groups.items() if v}
        if not groups:
            return None
        join = bool((rule.get("thresholds") or {}).get("join_lines", True))
        thresholds = rule.get("thresholds") or {}
        window_s = float(thresholds.get("window_s", 60))
        min_groups = int(thresholds.get("min_groups", 2))

        live_by_group: Dict[str, List[Tuple[Hit, Segment]]] = {}
        for name, pats in groups.items():
            sub_rule = dict(rule)
            sub_rule["channels"] = rule.get("channels") or []
            hits: List[Tuple[Hit, Segment]] = []
            for channel in sub_rule["channels"]:
                if channel == "input":
                    continue
                for seg in self.segments(doc, channel, join):
                    for pat in pats:
                        rx = self.compile(pat)
                        for m in rx.finditer(seg.text):
                            if m.end() <= m.start():
                                continue
                            parts = seg.covering(m.start(), m.end())
                            starts = [p.line.start for p in parts if p.line.start is not None]
                            ends = [p.line.end for p in parts if p.line.end is not None]
                            hit = Hit(
                                channel=channel,
                                start=m.start(),
                                end=m.end(),
                                matched=seg.text[m.start():m.end()],
                                pattern=pat,
                                lines=[p.line.index for p in parts],
                                time_start=min(starts) if starts else None,
                                time_end=max(ends) if ends else None,
                                negated=match_negated(seg.text, m.start(), m.end()),
                                spans_lines=len(parts) > 1,
                            )
                            if hit.negated:
                                suppressed.append({
                                    "rule_id": rule["id"],
                                    "reason": "否定语境",
                                    "matched": hit.matched,
                                    "channel": hit.channel,
                                    "lines": hit.lines,
                                    "group": name,
                                })
                            else:
                                hits.append((hit, seg))
            live_by_group[name] = self._dedupe(hits)

        present = {g: hs for g, hs in live_by_group.items() if hs}
        if len(present) < min_groups:
            return True
        chosen = self._combo_window(present, window_s, min_groups)
        if not chosen:
            return True

        evidence: List[Dict[str, Any]] = []
        channels: List[str] = []
        total = 0
        for name in sorted(chosen):
            for hit, seg in present[name]:
                ev = hit.to_evidence(seg)
                for item in ev:
                    item["group"] = name
                evidence.extend(ev)
                total += 1
                if hit.channel not in channels:
                    channels.append(hit.channel)

        if rule["layer"] == "allow":
            for name in sorted(chosen):
                for hit, seg in present[name]:
                    allow_records.append({
                        "rule_id": rule["id"],
                        "title": rule.get("title", ""),
                        "channel": hit.channel,
                        "lines": hit.lines,
                        "matched": hit.matched,
                        "start": hit.start,
                        "end": hit.end,
                        "yield_to_trade": bool(rule.get("yield_to_trade")),
                        "group": name,
                    })
            return True

        base = 65 + 5 * (len(chosen) - min_groups)
        findings.append(self._emit(
            rule, doc, min(base, 85), "、".join(channels), total, evidence,
            {"groups": sorted(chosen), "window_s": window_s, "min_groups": min_groups},
        ))
        return True

    @staticmethod
    def _combo_window(present: Dict[str, List[Tuple[Hit, Segment]]], window_s: float, min_groups: int):
        """找出在 window_s 内同现的不同组。没有时间的输入视为始终在窗内。"""
        timeless = {g for g, hs in present.items() if all(h.time_start is None for h, _ in hs)}
        timed = {g: [h for h, _ in hs if h.time_start is not None] for g, hs in present.items()}
        anchors = sorted({h.time_start for hs in timed.values() for h in hs})
        best = set()
        for anchor in anchors:
            covered = set(timeless)
            for g, hs in timed.items():
                if any(abs(h.time_start - anchor) <= window_s for h in hs):
                    covered.add(g)
            if len(covered) > len(best):
                best = covered
        if len(best) < min_groups and len(timeless) >= min_groups:
            best = set(timeless)
        if len(best) < min_groups:
            return None
        return best

    def _det_density(self, rule, doc, findings, notes):
        terms = self.lexicons.get(rule.get("lexicon", ""), [])
        if not terms:
            return None
        segs = self.segments(doc, "script", True)
        if not segs:
            return None
        duration = doc.script_duration
        if duration <= 0:
            notes.append("规则 %s 需要脚本时长，当前没有脚本时间。" % rule["id"])
            return True
        min_duration = float((rule.get("thresholds") or {}).get("min_duration_s", 20))
        if duration < min_duration:
            notes.append("脚本只有 %.1f 秒，短于 %.0f 秒，规则 %s 不评估密度。" % (
                duration, min_duration, rule["id"]))
            return True
        baseline_key = (rule.get("thresholds") or {}).get("baseline", rule.get("lexicon"))
        base = ((self.defaults.get("baselines") or {}).get(baseline_key) or {}).get("per_min")
        override = ((self.profile.get("baselines") or {}).get(baseline_key) or {}).get("per_min")
        per_min = float(override if override is not None else (base if base is not None else 2.5))
        spans: List[Tuple[Hit, Segment]] = []
        for seg in segs:
            for start, end, term in scan_words(seg.text, _sort_desc(terms)):
                parts = seg.covering(start, end)
                starts = [p.line.start for p in parts if p.line.start is not None]
                ends = [p.line.end for p in parts if p.line.end is not None]
                spans.append((
                    Hit("script", start, end, term, term, [p.line.index for p in parts],
                        min(starts) if starts else None, max(ends) if ends else None,
                        False, len(parts) > 1),
                    seg,
                ))
        count = len(spans)
        rate = count / (duration / 60.0)
        if rate <= per_min:
            return True
        evidence: List[Dict[str, Any]] = []
        for hit, seg in spans[:12]:
            evidence.extend(hit.to_evidence(seg))
        findings.append(self._emit(
            rule, doc, 70, "script", count, evidence,
            {"rate_per_min": round(rate, 2), "baseline_per_min": per_min,
             "duration_s": round(duration, 2), "lexicon": rule.get("lexicon")},
        ))
        return True

    def _det_opening(self, rule, doc, findings, notes):
        terms = self.lexicons.get(rule.get("lexicon", ""), [])
        counter = self.lexicons.get(rule.get("counter_lexicon", ""), [])
        if not terms:
            return None
        thresholds = rule.get("thresholds") or {}
        window_s = float(thresholds.get("window_s", 30))
        min_lex = int(thresholds.get("min_lexicon", 4))
        max_counter = int(thresholds.get("max_counter", 1))
        segs = [s for s in self.segments(doc, "script", True)
                if s.start is None or s.start < window_s]
        if not segs:
            return None
        lex_hits: List[Tuple[Hit, Segment]] = []
        counter_count = 0
        for seg in segs:
            for start, end, term in scan_words(seg.text, _sort_desc(terms)):
                parts = seg.covering(start, end)
                lex_hits.append((
                    Hit("script", start, end, term, term, [p.line.index for p in parts],
                        seg.start, seg.end, False, len(parts) > 1),
                    seg,
                ))
            if counter:
                counter_count += len(scan_words(seg.text, _sort_desc(counter)))
        if len(lex_hits) < min_lex or counter_count > max_counter:
            return True
        evidence: List[Dict[str, Any]] = []
        for hit, seg in lex_hits[:12]:
            evidence.extend(hit.to_evidence(seg))
        findings.append(self._emit(
            rule, doc, 70, "script", len(lex_hits), evidence,
            {"window_s": window_s, "lexicon_hits": len(lex_hits),
             "counter_hits": counter_count, "min_lexicon": min_lex,
             "max_counter": max_counter},
        ))
        return True

    def _det_limit(self, rule, doc, findings):
        limits = (rule.get("limits") or {}).get(doc.platform)
        if not limits:
            return True
        if not doc.title.strip():
            return None
        if "weighted" in limits:
            measured = weighted_len(doc.title)
            limit = float(limits["weighted"])
            unit = "加权长度"
        else:
            measured = float(len(doc.title))
            limit = float(limits["chars"])
            unit = "字符数"
        if measured <= limit:
            return True
        evidence = [{
            "channel": "title",
            "line": 1,
            "line_text": doc.title,
            "matched": doc.title,
            "offset": [0, len(doc.title)],
            "time_start": None,
            "time_end": None,
            "spans_lines": False,
        }]
        findings.append(self._emit(
            rule, doc, 75, "title", 1, evidence,
            {"measured": measured, "limit": limit, "unit": unit},
        ))
        return True

    def _det_input(self, rule, doc, findings, notes):
        want = (rule.get("thresholds") or {}).get("coop") or []
        if doc.coop is None:
            notes.append("没有声明是否商单（--coop none|reported|unreported），规则 %s 没有检查。" % rule["id"])
            return True
        if doc.coop not in want:
            return True
        evidence = [{
            "channel": "input",
            "line": 0,
            "line_text": "coop=%s" % doc.coop,
            "matched": doc.coop,
            "offset": [0, len(doc.coop)],
            "time_start": None,
            "time_end": None,
            "spans_lines": False,
        }]
        findings.append(self._emit(rule, doc, 80, "input", 1, evidence, {"coop": doc.coop}))
        return True

    # ---- 白名单与交易信号冲突 ------------------------------------------ #

    def _conflicts(self, findings: List[Finding], allow_records: List[Dict[str, Any]]) -> List[Finding]:
        trade = [f for f in findings if f.rule_id and self._is_trade(f.rule_id)]
        if not trade or not allow_records:
            return []
        out: List[Finding] = []
        seen = set()
        for rec in allow_records:
            for tf in trade:
                if rec["channel"] not in tf.channel.split("、"):
                    continue
                tf_lines = {e.get("line") for e in tf.evidence if e.get("channel") == rec["channel"]}
                same_line = bool(tf_lines & set(rec["lines"]))
                if not (same_line or rec.get("yield_to_trade")):
                    continue
                key = (rec["rule_id"], tf.rule_id, rec["channel"])
                if key in seen:
                    continue
                seen.add(key)
                out.append(Finding(
                    rule_id="%s + %s" % (rec["rule_id"], tf.rule_id),
                    layer="warn",
                    title="白名单和交易引导同时出现，需要人工复核",
                    detector="conflict",
                    channel=rec["channel"],
                    hits=1,
                    confidence=45,
                    confidence_cap=50,
                    provenance="heuristic",
                    provisional=False,
                    why="白名单只覆盖「只是提到」的情况。同一处或同一段里出现交易、拉新或行动引导时，白名单不再成立。",
                    fix="确认这句话有没有把观众引到站外。有就按交易引导处理，没有就可以保留。",
                    counterexamples=["白名单命中和交易引导不在同一段时不算冲突"],
                    evidence=[{
                        "channel": rec["channel"],
                        "line": rec["lines"][0] if rec["lines"] else 0,
                        "line_text": "",
                        "matched": rec["matched"],
                        "offset": [rec["start"], rec["end"]],
                        "time_start": None,
                        "time_end": None,
                        "spans_lines": False,
                    }],
                    kind="conflict",
                    detail={"allow_rule": rec["rule_id"], "trade_rule": tf.rule_id},
                ))
        return out

    def _is_trade(self, rule_id: str) -> bool:
        for rule in self.rules:
            if rule["id"] == rule_id:
                return bool(rule.get("trade_signal"))
        return False


def load_profile(path: Optional[Path]) -> Dict[str, Any]:
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RulesError("profile 不是合法 JSON：%s（%s）" % (p, exc))
    if not isinstance(data, dict):
        raise RulesError("profile 顶层必须是对象：%s" % p)
    return data
