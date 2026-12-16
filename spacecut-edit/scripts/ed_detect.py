#!/usr/bin/env python3
"""候选识别：在词级时间上逐类扫描删除候选（纯函数，可单测）。

七类：静音、语气词、连续语气词、卡顿结巴、句内逐字重复、残句、重说纠正和整句重复。
所有删除方向默认「删前保后」；用户明确说前面更顺时用 keep_first 反向。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from ed_model import Word, r3

TYPE_NAMES = {
    "silence": "静音",
    "filler": "语气词",
    "filler_run": "连续语气词",
    "stutter": "卡顿",
    "dup_phrase": "逐字重复",
    "truncated": "残句",
    "rephrase": "整句重复",
}

TYPE_ORDER = ["truncated", "rephrase", "dup_phrase", "filler_run", "filler", "stutter", "silence"]

KIND_BY_TYPE = {
    "silence": "silence",
    "filler": "filler",
    "filler_run": "filler",
    "stutter": "repeat",
    "dup_phrase": "repeat",
    "truncated": "slip",
    "rephrase": "repeat",
}


@dataclass
class Candidate:
    start: float
    end: float
    type: str
    text: str
    risk: str  # low / high
    keep_ref: str
    reason: str
    kind: str = ""
    w0: int = -1
    w1: int = -1
    keep_w0: int = -1
    keep_w1: int = -1

    @property
    def type_name(self) -> str:
        return TYPE_NAMES.get(self.type, self.type)

    @property
    def risk_name(self) -> str:
        return "低" if self.risk == "low" else "高"

    def public(self) -> dict[str, Any]:
        return {
            "start": r3(self.start),
            "end": r3(self.end),
            "type": self.type,
            "text": self.text,
            "risk": self.risk,
            "keep_ref": self.keep_ref,
            "reason": self.reason,
        }


@dataclass
class DetectResult:
    candidates: list[Candidate]
    notes: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# 文本与时间辅助
# ---------------------------------------------------------------------------


def join_words(words: list[Word], a: int, b: int) -> str:
    if a < 0 or b < 0 or a >= len(words) or b >= len(words) or b < a:
        return ""
    s = "".join(words[i].text for i in range(a, b + 1)).strip()
    return s


def snippet(s: str, limit: int = 16) -> str:
    s = (s or "").strip()
    if len(s) <= limit:
        return s
    return s[:limit] + "…"


def common_prefix_len(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def _has_any(s: str, chars: set[str]) -> bool:
    return any(ch in chars for ch in (s or ""))


def _phrase_span(words: list[Word], start: int, max_words: int = 3) -> tuple[int, int]:
    """从 start 起、同一短语内最多取 max_words 个词，用于保留去向的摘录。"""
    if start < 0 or start >= len(words):
        return -1, -1
    end = start
    while end + 1 < len(words) and words[end + 1].phrase == words[start].phrase and (end - start + 1) < max_words:
        end += 1
    return start, end


def _make_word_candidate(
    words: list[Word],
    type_: str,
    w0: int,
    w1: int,
    risk: str,
    reason: str,
    rules: dict[str, Any],
    keep_label: str,
    keep_w0: int = -1,
    keep_w1: int = -1,
) -> Candidate | None:
    """按被删词范围和保留词范围生成候选；剪切范围留小边并夹紧，避免吃到保留词。"""
    if w0 < 0 or w1 < w0 or w1 >= len(words):
        return None
    cut_cfg = rules.get("cut", {})
    is_sentence = type_ in ("truncated", "rephrase")
    pad = float(cut_cfg.get("sentence_pad" if is_sentence else "word_pad", 0.05 if is_sentence else 0.03))
    margin = float(cut_cfg.get("keep_margin", 0.02))
    min_cut = float(cut_cfg.get("min_cut", 0.02))
    start = words[w0].speech_start - pad
    end = words[w1].speech_end + pad
    if w0 > 0:
        start = max(start, words[w0 - 1].speech_end + margin)
    if w1 + 1 < len(words):
        end = min(end, words[w1 + 1].speech_start - margin)
    start = max(0.0, start)
    end = max(start, end)
    if end - start < min_cut:
        return None
    text = join_words(words, w0, w1)
    keep_ref = ""
    if keep_w0 >= 0 and keep_w1 >= keep_w0 and keep_w1 < len(words):
        kt = join_words(words, keep_w0, keep_w1)
        keep_ref = f"{keep_label}「{snippet(kt)}」（{words[keep_w0].t:.2f} 秒起）"
    elif keep_label:
        keep_ref = keep_label
    return Candidate(
        start=r3(start),
        end=r3(end),
        type=type_,
        text=text,
        risk=risk,
        keep_ref=keep_ref,
        reason=reason,
        kind=KIND_BY_TYPE.get(type_, "other"),
        w0=w0,
        w1=w1,
        keep_w0=keep_w0,
        keep_w1=keep_w1,
    )


# ---------------------------------------------------------------------------
# 静音段
# ---------------------------------------------------------------------------


def _detect_silence(words: list[Word], duration: float, rules: dict[str, Any]) -> list[Candidate]:
    cfg = rules.get("silence", {})
    gap_thr = float(cfg.get("gap", 0.2))
    pad_before = float(cfg.get("pad_before", 0.12))
    pad_after = float(cfg.get("pad_after", 0.15))
    tail_keep = float(cfg.get("tail_keep", 0.35))
    min_cut = float(cfg.get("min_cut", 0.05))
    out: list[Candidate] = []

    def add(start: float, end: float, text: str, keep_ref: str, reason: str) -> None:
        start, end = r3(max(0.0, start)), r3(min(duration, end))
        if end - start >= min_cut - 1e-9:
            out.append(Candidate(start=start, end=end, type="silence", text=text, risk="low",
                                 keep_ref=keep_ref, reason=reason, kind="silence"))

    # 词间停顿：删停顿不删话，两端各留气口
    for i in range(len(words) - 1):
        a, b = words[i], words[i + 1]
        gap = b.speech_start - a.speech_end
        if gap + 1e-9 >= gap_thr:
            cs = a.speech_end + pad_after
            ce = b.speech_start - pad_before
            add(
                cs,
                ce,
                f"{gap:.2f}s",
                f"保留前后词语「{snippet(a.text)}」「{snippet(b.text)}」，不删话",
                f"词间停顿 {gap:.2f} 秒，两端各留气口后压缩 {max(0.0, ce - cs):.2f} 秒",
            )

    if cfg.get("include_edges", True) and words:
        first = words[0]
        head_gap = first.speech_start
        if head_gap >= pad_before + min_cut:
            add(
                0.0,
                head_gap - pad_before,
                f"{head_gap:.2f}s",
                f"保留开头第一句「{snippet(join_words(words, 0, min(3, len(words) - 1)))}」",
                f"开头停顿 {head_gap:.2f} 秒，保留 {pad_before:.2f} 秒气口",
            )
        last = words[-1]
        tail_start = last.speech_end + tail_keep
        if duration - tail_start >= min_cut:
            add(
                tail_start,
                duration,
                f"{duration - last.speech_end:.2f}s",
                f"保留结尾最后一句「{snippet(join_words(words, max(0, len(words) - 4), len(words) - 1))}」",
                f"结尾停顿 {duration - last.speech_end:.2f} 秒，保留 {tail_keep:.2f} 秒尾音",
            )
    return out


# ---------------------------------------------------------------------------
# 语气词
# ---------------------------------------------------------------------------


def _detect_fillers(words: list[Word], rules: dict[str, Any]) -> list[Candidate]:
    cfg = rules.get("fillers", {})
    hesitations = [str(x) for x in cfg.get("hesitations", [])]
    phrases = [str(x) for x in cfg.get("phrases", [])]
    contextual = [str(x) for x in cfg.get("contextual", [])]
    context_pause = float(cfg.get("context_pause", 0.1))
    low_max = int(cfg.get("low_max_chars", 3))
    entries: list[tuple[str, str]] = []
    for e in hesitations:
        entries.append((e, "hesitation"))
    for e in phrases:
        entries.append((e, "phrase"))
    for e in contextual:
        entries.append((e, "contextual"))
    entries.sort(key=lambda x: -len(x[0]))
    entry_terms = set(hesitations) | set(phrases) | set(contextual)

    def right_context_ok(m: int) -> bool:
        # 上下文语气词（这个、那个）只在后面有停顿、标点、换段或另一个语气词时才算填充
        if m >= len(words) - 1:
            return True
        w = words[m]
        nxt = words[m + 1]
        if w.p and any(not ch.isspace() for ch in w.p):
            return True
        if nxt.phrase != w.phrase:
            return True
        if nxt.speech_start - w.speech_end >= context_pause - 1e-9:
            return True
        if nxt.norm in entry_terms:
            return True
        return False

    spans: list[dict[str, Any]] = []
    k = 0
    while k < len(words):
        w = words[k]
        if not w.norm:
            k += 1
            continue
        matched = None
        for entry, kind in entries:
            acc = ""
            m = k
            ok = False
            while m < len(words) and words[m].phrase == w.phrase and len(acc) < len(entry):
                acc += words[m].norm
                if acc == entry:
                    ok = True
                    break
                if not entry.startswith(acc):
                    break
                m += 1
            if not ok:
                continue
            if kind == "contextual":
                repeated = m + 1 < len(words) and words[m + 1].norm == entry
                if not (right_context_ok(m) or repeated):
                    continue
            matched = (k, m, entry, kind)
            break
        if matched:
            spans.append({"k": matched[0], "m": matched[1], "entry": matched[2], "kind": matched[3]})
            k = matched[1] + 1
        else:
            k += 1

    # 相邻语气词合并成连续语气词整串
    groups: list[list[dict[str, Any]]] = []
    for sp in spans:
        if groups and sp["k"] == groups[-1][-1]["m"] + 1:
            groups[-1].append(sp)
        else:
            groups.append([sp])

    out: list[Candidate] = []
    for g in groups:
        w0, w1 = g[0]["k"], g[-1]["m"]
        chars = sum(len(x["entry"]) for x in g)
        text = join_words(words, w0, w1)
        is_run = len(g) > 1
        type_ = "filler_run" if is_run else "filler"
        risk = "low" if chars <= low_max else "high"
        if is_run:
            reason = f"连续 {len(g)} 个语气词「{snippet(text, 20)}」，整串删除，保留后面第一个实词"
        else:
            reason = f"语气词或填充词「{snippet(text, 20)}」，删字不删意思"
            if chars > low_max:
                reason += "；超过低风险字数，需复核"
        if w1 + 1 < len(words):
            keep_label = "保留后面第一个实词"
            kw0, kw1 = _phrase_span(words, w1 + 1, 3)
        else:
            keep_label = "保留前面内容"
            kw0, kw1 = max(0, w0 - 3), max(0, w0 - 1)
        c = _make_word_candidate(words, type_, w0, w1, risk, reason, rules, keep_label, kw0, kw1)
        if c:
            out.append(c)
    return out


# ---------------------------------------------------------------------------
# 卡顿和结巴
# ---------------------------------------------------------------------------


def _detect_stutter(words: list[Word], rules: dict[str, Any]) -> list[Candidate]:
    cfg = rules.get("stutter", {})
    allowed_chars = set(str(x) for x in cfg.get("allowed_duplicated_chars", []))
    allowed_tandem = set(str(x) for x in rules.get("dup_phrase", {}).get("allowed_tandem", []))
    low_max = int(cfg.get("low_max_chars", 3))
    out: list[Candidate] = []

    # 1. 整词相同重复（中英混说都适用，例如 ment ment）
    i = 0
    while i < len(words):
        unit = words[i].norm
        if not unit:
            i += 1
            continue
        j = i
        while j + 1 < len(words) and words[j + 1].norm == unit:
            j += 1
        count = j - i + 1
        if count >= 2:
            joined = unit * count
            allowed = False
            if len(unit) == 1 and unit in allowed_chars:
                allowed = True
            if joined in allowed_tandem or (len(unit) >= 2 and (unit + unit) in allowed_tandem):
                allowed = True
            if not allowed:
                w0, w1 = i, j - 1  # 删前面的重复，保最后一次
                deleted_chars = len(unit) * (count - 1)
                risk = "low" if deleted_chars <= low_max else "high"
                reason = f"同一个词连续重复 {count} 次，删前面重复，保最后一次"
                if risk == "high":
                    reason += "；重复字数较多，需复核"
                kw0, kw1 = _phrase_span(words, j, 3)
                c = _make_word_candidate(words, "stutter", w0, w1, risk, reason, rules,
                                         "保留最后一次", kw0, kw1)
                if c:
                    out.append(c)
        i = j + 1

    # 2. 单字连续重复，覆盖「我我我」「这这个」这种跨词或半个词的卡壳
    chars: list[str] = []
    owner: list[int] = []
    off: list[int] = []
    word_char_start: dict[int, int] = {}
    word_char_end: dict[int, int] = {}
    for w in words:
        word_char_start[w.idx] = len(chars)
        for k, ch in enumerate(w.norm):
            chars.append(ch)
            owner.append(w.idx)
            off.append(k)
        word_char_end[w.idx] = len(chars)
    n = len(chars)
    idx = 0
    while idx < n:
        j = idx + 1
        ch = chars[idx]
        while j < n and chars[j] == ch:
            j += 1
        run = j - idx
        if run >= 2 and ch not in allowed_chars:
            # 删前 run-1 个，留最后一个
            del_start, del_end = idx, j - 2  # 被删字符闭区间
            w_first = owner[del_start]
            w_last = owner[del_end]
            full_words = word_char_start[w_first] == del_start and word_char_end[w_last] == del_end + 1
            if full_words and w_last < owner[j - 1]:
                deleted_chars = del_end - del_start + 1
                risk = "low" if deleted_chars <= low_max else "high"
                reason = f"同一个字「{ch}」连续重复 {run} 次，删前面重复，保最后一次"
                if risk == "high":
                    reason += "；重复字数较多，需复核"
                kw0, kw1 = _phrase_span(words, owner[j - 1], 3)
                c = _make_word_candidate(words, "stutter", w_first, w_last, risk, reason, rules,
                                         "保留最后一次", kw0, kw1)
                if c:
                    out.append(c)
        idx = j
    return out


# ---------------------------------------------------------------------------
# 单元切分（句级和句内）
# ---------------------------------------------------------------------------


def build_units(words: list[Word], rules: dict[str, Any]) -> list[dict[str, Any]]:
    s_cfg = rules.get("sentence", {})
    term = set(str(s_cfg.get("terminal_punct", "。！？!?；;")))
    soft = set(str(s_cfg.get("soft_punct", "，,、：:")))
    gap_thr = float(s_cfg.get("gap", 0.45))
    units: list[dict[str, Any]] = []
    cur: list[int] = []
    for i, w in enumerate(words):
        cur.append(i)
        boundary = i == len(words) - 1
        if not boundary:
            nxt = words[i + 1]
            punct = w.p or ""
            if _has_any(punct, term) or _has_any(punct, soft):
                boundary = True
            elif nxt.speech_start - w.speech_end >= gap_thr - 1e-9:
                boundary = True
        if boundary:
            unit = _make_unit(words, cur)
            if unit["s"]:
                units.append(unit)
            cur = []
    return units


def _make_unit(words: list[Word], idxs: list[int]) -> dict[str, Any]:
    chars: list[str] = []
    owner: list[int] = []
    off: list[int] = []
    for wi in idxs:
        for k, ch in enumerate(words[wi].norm):
            chars.append(ch)
            owner.append(wi)
            off.append(k)
    w0, w1 = idxs[0], idxs[-1]
    return {
        "w0": w0,
        "w1": w1,
        "words": list(idxs),
        "s": "".join(chars),
        "owner": owner,
        "off": off,
        "start": words[w0].speech_start,
        "end": words[w1].speech_end,
        "first_t": words[w0].t,
        "last_end": words[w1].end,
        "end_punct": words[w1].p or "",
    }


def _unit_text(words: list[Word], unit: dict[str, Any]) -> str:
    return join_words(words, unit["w0"], unit["w1"])


# ---------------------------------------------------------------------------
# 句内逐字重复
# ---------------------------------------------------------------------------


def _detect_dup_phrase(words: list[Word], units: list[dict[str, Any]], rules: dict[str, Any]) -> list[Candidate]:
    cfg = rules.get("dup_phrase", {})
    min_chars = int(cfg.get("min_chars", 2))
    max_chars = int(cfg.get("max_chars", 30))
    high_min = int(cfg.get("high_min_chars", 8))
    allowed_tandem = set(str(x) for x in cfg.get("allowed_tandem", []))
    out: list[Candidate] = []

    for unit in units:
        s = unit["s"]
        owner = unit["owner"]
        off = unit["off"]
        n = len(s)
        i = 0
        while i <= n - 2 * min_chars:
            found = 0
            max_l = min(max_chars, (n - i) // 2)
            for L in range(max_l, min_chars - 1, -1):
                if s[i:i + L] == s[i + L:i + 2 * L]:
                    # 被删片段必须从词首开始、在词尾结束，避免切半个词
                    if off[i] != 0:
                        continue
                    last_del_w = owner[i + L - 1]
                    if off[i + L - 1] != len(words[last_del_w].norm) - 1:
                        continue
                    found = L
                    break
            if not found:
                i += 1
                continue
            L = found
            tandem = s[i:i + 2 * L]
            if tandem in allowed_tandem:
                i += 1
                continue
            w0 = owner[i]
            w1 = owner[i + L - 1]
            keep_first_char = i + L
            kw0 = owner[keep_first_char]
            kw1 = unit["w1"]  # 保留后面整段，保留去向文本包含逐字延续后面的完整部分
            risk = "low" if L < high_min else "high"
            reason = f"句内逐字重复「{snippet(s[i:i + L], 20)}」，只删前面重复片段，保留后面完整版"
            if risk == "high":
                reason += f"；被删片段 {L} 字，达到长片段阈值 {high_min}，需复核"
            c = _make_word_candidate(words, "dup_phrase", w0, w1, risk, reason, rules,
                                     "保留后面完整版", kw0, kw1)
            if c:
                out.append(c)
            i += L
    return out


# ---------------------------------------------------------------------------
# 残句、重说纠正和整句重复
# ---------------------------------------------------------------------------


def _detect_sentences(
    words: list[Word],
    units: list[dict[str, Any]],
    rules: dict[str, Any],
    keep_first: bool,
) -> tuple[list[Candidate], list[dict[str, Any]]]:
    cfg = rules.get("sentence", {})
    term = set(str(cfg.get("terminal_punct", "。！？!?；;")))
    trunc_max = int(cfg.get("truncated_max_chars", 12))
    anchor_min = int(cfg.get("anchor_min", 2))
    anchor_ratio = float(cfg.get("anchor_ratio", 0.5))
    rephrase_min = float(cfg.get("rephrase_min_ratio", 0.75))
    diverged_min = float(cfg.get("diverged_note_ratio", 0.5))
    high_min_chars = int(rules.get("dup_phrase", {}).get("high_min_chars", 8))
    out: list[Candidate] = []
    notes: list[dict[str, Any]] = []

    def subset_candidate(a_unit: dict[str, Any], b_unit: dict[str, Any]) -> None:
        """前句是后句的逐字开头：删前句等于删掉重复片段，保留后面更完整的版本。"""
        la = len(a_unit["s"])
        if keep_first:
            c = _make_word_candidate(
                words, "dup_phrase", b_unit["w0"], b_unit["w1"], "high",
                "前句更完整，用户指定前面更顺，删后保前", rules,
                "保留前面更顺的一版", a_unit["w0"], a_unit["w1"],
            )
        else:
            risk = "low" if la < high_min_chars else "high"
            reason = "前面是后面的逐字开头（逐字子集重复），只删前面重复片段，保留后面完整版"
            if risk == "high":
                reason += f"；被删片段 {la} 字，达到长片段阈值 {high_min_chars}，需复核"
            c = _make_word_candidate(
                words, "dup_phrase", a_unit["w0"], a_unit["w1"], risk, reason, rules,
                "保留后面完整版", b_unit["w0"], b_unit["w1"],
            )
        if c:
            out.append(c)

    def sentence_candidate(type_: str, a_unit: dict[str, Any], b_unit: dict[str, Any], base_reason: str) -> None:
        # 默认删前保后：删 A 留 B；keep_first 时反过来，删 B 留 A
        if keep_first:
            d, k = b_unit, a_unit
            keep_label = "保留前面更顺的一版"
            direction_note = "用户指定前面更顺，删后保前"
        else:
            d, k = a_unit, b_unit
            keep_label = "保留后面更完整版"
            direction_note = "删前保后"
        reason = f"{base_reason}，{direction_note}"
        c = _make_word_candidate(
            words,
            type_,
            d["w0"],
            d["w1"],
            "high",
            reason,
            rules,
            keep_label,
            k["w0"],
            k["w1"],
        )
        if c:
            out.append(c)

    # 1. 同一单元内说了一半就重起（无标点无长停顿）
    for unit in units:
        s = unit["s"]
        n = len(s)
        max_j = min(trunc_max, n - anchor_min)
        for j in range(anchor_min, max_j + 1):
            A, B = s[:j], s[j:]
            la, lb = len(A), len(B)
            if lb <= la:
                continue
            if B.startswith(A):
                continue  # 后半是前半的逐字延续，归句内逐字重复，不算残句
            owner, off = unit["owner"], unit["off"]
            if off[j] != 0:
                continue  # 重起点必须落在词首
            last_w = owner[j - 1]
            if off[j - 1] != len(words[last_w].norm) - 1:
                continue  # 残句结尾必须落在词尾
            cp = common_prefix_len(A, B)
            if cp >= max(anchor_min, int(math.ceil(anchor_ratio * la))):
                if keep_first:
                    # 删后保前：删后半 B，保前半 A
                    d_w0, d_w1 = owner[j], unit["w1"]
                    k_w0, k_w1 = unit["w0"], owner[j - 1]
                    c = _make_word_candidate(
                        words, "truncated", d_w0, d_w1, "high",
                        "前一句更完整，用户指定前面更顺，删后保前", rules,
                        "保留前面更顺的一版", k_w0, k_w1,
                    )
                else:
                    d_w0, d_w1 = unit["w0"], owner[j - 1]
                    k_w0, k_w1 = owner[j], unit["w1"]
                    c = _make_word_candidate(
                        words, "truncated", d_w0, d_w1, "high",
                        "前一句说到一半就重起，删残句保后面完整版", rules,
                        "保留后面完整版", k_w0, k_w1,
                    )
                if c:
                    out.append(c)
                break

    # 2. 相邻单元：残句、整句重说、开头相同结尾分叉
    for idx in range(len(units) - 1):
        A_unit, B_unit = units[idx], units[idx + 1]
        A, B = A_unit["s"], B_unit["s"]
        la, lb = len(A), len(B)
        if la == 0 or lb == 0:
            continue
        cp = common_prefix_len(A, B)
        anchor_required = max(anchor_min, int(math.ceil(anchor_ratio * la)))
        ends_terminal = _has_any(A_unit["end_punct"], term)
        if B.startswith(A) and lb > la:
            # 后半是前半的逐字延续：归逐字子集重复，按重复片段处理，不按残句
            subset_candidate(A_unit, B_unit)
            continue
        if (not ends_terminal) and la <= trunc_max and lb > la and cp >= anchor_required:
            sentence_candidate("truncated", A_unit, B_unit, "前一句说到一半就重起，删残句")
            continue
        ratio = SequenceMatcher(None, A, B).ratio()
        if cp >= anchor_min and ratio >= rephrase_min:
            sentence_candidate("rephrase", A_unit, B_unit, "相邻两句几乎相同，删前句留后句")
            continue
        min_len = min(la, lb)
        if (
            cp >= anchor_min
            and min_len >= 3
            and cp / max(1, min_len) >= 0.5
            and diverged_min <= ratio < rephrase_min
        ):
            notes.append({
                "a_start": r3(A_unit["start"]),
                "a_end": r3(A_unit["end"]),
                "a_text": _unit_text(words, A_unit),
                "b_start": r3(B_unit["start"]),
                "b_end": r3(B_unit["end"]),
                "b_text": _unit_text(words, B_unit),
                "note": "开头相同，结尾分叉，不算重复，两句都保留",
            })
    return out, notes


# ---------------------------------------------------------------------------
# 总入口
# ---------------------------------------------------------------------------


def detect(
    words: list[Word],
    rules: dict[str, Any],
    duration: float | None = None,
    keep_first: bool = False,
) -> DetectResult:
    """扫描全部候选。

    words 来自 ed_model.load_words；duration 不传时取最后一个词结束时间。
    返回按开始时间排序、互不重叠的候选，以及未列为候选的相近句说明。
    """
    if duration is None:
        duration = words[-1].end if words else 0.0
    units = build_units(words, rules)
    sentence_cands, notes = _detect_sentences(words, units, rules, keep_first)
    dup_cands = _detect_dup_phrase(words, units, rules)
    filler_cands = _detect_fillers(words, rules)
    stutter_cands = _detect_stutter(words, rules)
    silence_cands = _detect_silence(words, duration, rules)

    # 按优先级占位：整句删除、逐字重复、语气词、卡顿，互不重叠
    selected: list[Candidate] = []
    occupied: set[int] = set()

    def try_add(cands: list[Candidate]) -> None:
        for c in sorted(cands, key=lambda x: (x.start, x.end)):
            if c.w0 < 0:
                continue
            span = set(range(c.w0, c.w1 + 1))
            if span & occupied:
                continue
            occupied.update(span)
            selected.append(c)

    try_add(sentence_cands)
    try_add(filler_cands)
    try_add(stutter_cands)
    try_add(dup_cands)

    # 静音不占词，但已被整段删除包住的静音不再单列
    for c in sorted(silence_cands, key=lambda x: (x.start, x.end)):
        covered = any(
            c.start >= s.start - 0.02 and c.end <= s.end + 0.02
            for s in selected
        )
        if not covered:
            selected.append(c)

    selected.sort(key=lambda x: (x.start, x.end, TYPE_ORDER.index(x.type) if x.type in TYPE_ORDER else 99))
    notes.sort(key=lambda n: n["a_start"])
    return DetectResult(candidates=selected, notes=notes)


def summarize_risk(cands: list[Candidate]) -> dict[str, int]:
    low = sum(1 for c in cands if c.risk == "low")
    high = sum(1 for c in cands if c.risk == "high")
    return {"low": low, "high": high}
