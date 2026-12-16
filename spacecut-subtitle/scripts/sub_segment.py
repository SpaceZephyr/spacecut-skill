#!/usr/bin/env python3
"""字幕断句：纯函数实现，不依赖 SpaceCut 工程、ffmpeg 或 App。

输入是词级时间（Word 列表），输出是字幕条目（Cue 列表）。
断句规则来自 rules/segment_rules.json，可传入覆盖默认值。
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

DEFAULTS = {
    "version": 1,
    "pause_threshold": 0.35,
    "max_chars": 16.0,
    "min_duration": 0.7,
    "max_duration": 5.0,
    "min_gap": 0.04,
    "max_extend": 0.25,
    "cps_limit": 9.0,
    "text_chars_per_second": 4.0,
    "hard_punct": "。！？；!?;…",
    "soft_punct": "，、：,:",
    "trailing_strip": "。，,.、；;",
    "weight_cjk": 1.0,
    "weight_ascii": 0.5,
    "word_duration_cjk": 0.18,
    "word_duration_ascii": 0.09,
    "word_duration_min": 0.08,
    "word_duration_max": 0.4,
}

RULES_PATH = Path(__file__).resolve().parent / "rules" / "segment_rules.json"

PROTECTED_RE = re.compile(
    r"《[^》]*》"
    r"|百分之[零一二三四五六七八九十百两点]+"
    r"|\d+(?:[.,]\d+)?%?"
    r"|[A-Za-z]+(?:['\u2019-][A-Za-z]+)*"
)

FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


@dataclass
class Word:
    """一个词或字的时间片段，时间为源时间（秒）。"""

    text: str
    start: float
    end: float
    punct: str = ""
    break_after: bool = False


@dataclass
class Cue:
    """一条字幕，时间为源时间（秒）。"""

    start: float
    end: float
    text: str


@dataclass
class _Unit:
    """断句前的原子单元，不可再被切开。"""

    text: str
    start: float
    end: float
    space_before: bool = False
    boundary: str | None = None  # "hard" / "soft" / None


@dataclass
class _CharMeta:
    ch: str
    start: float
    end: float
    punct_kind: str | None = None
    break_after: bool = False


@dataclass
class _Segment:
    units: list[_Unit]

    @property
    def start(self) -> float:
        return self.units[0].start

    @property
    def end(self) -> float:
        return self.units[-1].end


def load_rules(path: str | Path | None = None) -> dict:
    """读取规则文件，缺失字段用默认值补齐。"""

    rules = dict(DEFAULTS)
    target = Path(path) if path else RULES_PATH
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = {}
        if isinstance(loaded, dict):
            for key, value in loaded.items():
                rules[key] = value
    return rules


def normalize_text(text: str) -> str:
    """全角数字统一为半角数字，全角空格转普通空格。"""

    if not text:
        return ""
    return text.translate(FULLWIDTH_DIGITS).replace("\u3000", " ")


def normalize_spaces(text: str) -> str:
    """折叠连续空白并去掉首尾空格，保留单个内部空格。"""

    return re.sub(r"\s+", " ", normalize_text(text)).strip()


def weighted_len(text: str, rules: dict | None = None) -> float:
    """加权长度：汉字和全角符号算 1，ASCII 字符算 0.5，空白不算。"""

    r = rules or DEFAULTS
    w_cjk = float(r.get("weight_cjk", 1.0))
    w_ascii = float(r.get("weight_ascii", 0.5))
    total = 0.0
    for ch in text:
        if ch.isspace():
            continue
        if ord(ch) < 128:
            total += w_ascii
        else:
            total += w_cjk
    return total


def strip_line_end(text: str, rules: dict | None = None) -> str:
    """去掉行尾的句号、逗号等，保留问号、叹号和引号。"""

    r = rules or DEFAULTS
    strip_chars = set(str(r.get("trailing_strip", "。，,.、；;")))
    out = normalize_spaces(text)
    while out and out[-1] in strip_chars:
        out = out[:-1].rstrip()
    return out


def _is_punct(ch: str) -> bool:
    if ch in "，。！？；：、…“”‘’（）《》【】「」『』":
        return True
    return unicodedata.category(ch).startswith("P")


def _chars_from_words(words: Sequence[Word], rules: dict) -> list[_CharMeta]:
    hard = set(str(rules.get("hard_punct", "")))
    soft = set(str(rules.get("soft_punct", "")))
    chars: list[_CharMeta] = []
    for word in words:
        text = normalize_text(word.text)
        start = float(word.start)
        end = float(word.end)
        if end < start:
            end = start
        for ch in text:
            chars.append(_CharMeta(ch=ch, start=start, end=end))
        for ch in normalize_text(word.punct):
            kind = "hard" if ch in hard else "soft" if ch in soft else None
            chars.append(_CharMeta(ch=ch, start=start, end=end, punct_kind=kind))
        if word.break_after and chars:
            chars[-1].break_after = True
    return chars


def build_units(words: Sequence[Word], rules: dict | None = None) -> list[_Unit]:
    """把词流整理成原子单元：数字、英文单词、书名号内容不会被切开。"""

    r = rules or DEFAULTS
    chars = _chars_from_words(words, r)
    s = "".join(c.ch for c in chars)
    n = len(s)
    hard = set(str(r.get("hard_punct", "")))
    soft = set(str(r.get("soft_punct", "")))

    units: list[_Unit] = []
    pending_space = False
    pending_prefix = ""
    i = 0

    def append_punct(idx: int) -> None:
        nonlocal pending_prefix
        c = chars[idx]
        if not units:
            pending_prefix += c.ch
            return
        unit = units[-1]
        unit.text += c.ch
        if c.break_after:
            unit.boundary = "hard"
        elif c.punct_kind == "hard" or c.ch in hard:
            unit.boundary = "hard"
        elif (c.punct_kind == "soft" or c.ch in soft) and unit.boundary != "hard":
            unit.boundary = "soft"

    def make_unit(start_idx: int, end_idx: int) -> _Unit:
        nonlocal pending_prefix, pending_space
        seg = chars[start_idx:end_idx]
        text = s[start_idx:end_idx]
        unit = _Unit(
            text=(pending_prefix + text),
            start=seg[0].start,
            end=seg[-1].end,
            space_before=pending_space and bool(units),
        )
        boundary = None
        for item in seg:
            if item.break_after or item.punct_kind == "hard" or item.ch in hard:
                boundary = "hard"
                break
            if item.punct_kind == "soft" or item.ch in soft:
                boundary = "soft"
        unit.boundary = boundary
        pending_prefix = ""
        pending_space = False
        units.append(unit)
        return unit

    while i < n:
        ch = s[i]
        if ch.isspace():
            pending_space = True
            i += 1
            continue
        m = PROTECTED_RE.match(s, i)
        if m:
            make_unit(i, m.end())
            i = m.end()
            continue
        if _is_punct(ch):
            append_punct(i)
            i += 1
            continue
        make_unit(i, i + 1)
        i += 1

    return units


def _units_text(units: Sequence[_Unit]) -> str:
    parts: list[str] = []
    for idx, unit in enumerate(units):
        if idx > 0 and unit.space_before:
            parts.append(" ")
        parts.append(unit.text)
    return normalize_spaces("".join(parts))


def _units_weight(units: Sequence[_Unit], rules: dict) -> float:
    return weighted_len(_units_text(units), rules)


def _partition_units(units: list[_Unit], rules: dict) -> list[_Segment]:
    pause_threshold = float(rules.get("pause_threshold", 0.35))
    max_chars = float(rules.get("max_chars", 16.0))
    max_duration = float(rules.get("max_duration", 5.0))

    segments: list[_Segment] = []
    cur: list[_Unit] = []

    def fits(cand: list[_Unit]) -> bool:
        if _units_weight(cand, rules) > max_chars + 1e-9:
            return False
        if cand[-1].end - cand[0].start > max_duration + 1e-9:
            return False
        return True

    for unit in units:
        if cur:
            prev = cur[-1]
            pause = unit.start - prev.end
            if prev.boundary == "hard" or pause >= pause_threshold - 1e-9:
                segments.append(_Segment(cur))
                cur = []
        if not cur:
            cur = [unit]
            continue

        while True:
            cand = cur + [unit]
            if fits(cand):
                cur = cand
                break
            soft_idx = None
            for j in range(len(cur) - 1, -1, -1):
                if cur[j].boundary == "soft":
                    soft_idx = j
                    break
            if soft_idx is not None:
                left = cur[: soft_idx + 1]
                rest = cur[soft_idx + 1 :]
                segments.append(_Segment(left))
                cur = rest
                if not cur:
                    cur = [unit]
                    break
                continue
            segments.append(_Segment(cur))
            cur = [unit]
            break

    if cur:
        segments.append(_Segment(cur))
    return segments


def _finalize(segments: list[_Segment], rules: dict) -> list[Cue]:
    min_gap = float(rules.get("min_gap", 0.04))
    min_duration = float(rules.get("min_duration", 0.7))
    max_duration = float(rules.get("max_duration", 5.0))
    max_extend = float(rules.get("max_extend", 0.25))

    raw_items: list[tuple[float, float, str]] = []
    for seg in segments:
        text = strip_line_end(_units_text(seg.units), rules)
        if not text:
            continue
        raw_start = max(0.0, float(seg.start))
        raw_end = max(float(seg.end), raw_start)
        raw_items.append((raw_start, raw_end, text))
    if not raw_items:
        return []

    cues: list[Cue] = []
    prev_end = None
    for idx, (raw_start, raw_end, text) in enumerate(raw_items):
        start = raw_start
        if prev_end is not None and start < prev_end + min_gap:
            start = prev_end + min_gap

        end = raw_end
        if end < start:
            end = start
        deficit = (start + min_duration) - end
        if deficit > 0:
            end += min(deficit, max_extend)
        if end > start + max_duration:
            end = start + max_duration

        if idx + 1 < len(raw_items):
            next_start = raw_items[idx + 1][0]
            limit = next_start - min_gap
            if end > limit:
                end = max(start, limit)

        if end <= start:
            end = start + min_gap

        start_r = round(start, 3)
        end_r = round(end, 3)
        if cues:
            prev = cues[-1]
            need_start = round(prev.end + min_gap, 3)
            if start_r < need_start:
                start_r = need_start
            if end_r <= start_r:
                end_r = round(start_r + min_gap, 3)
        cues.append(Cue(start=start_r, end=end_r, text=text))
        prev_end = end_r
    return cues


def segment_words(words: Sequence[Word], rules: dict | None = None) -> list[Cue]:
    """按标点、停顿、长度、时长把词级时间切成字幕条目。"""

    r = dict(DEFAULTS)
    if rules:
        r.update(rules)
    clean = [w for w in words if (w.text or w.punct)]
    if not clean:
        return []
    units = build_units(clean, r)
    if not units:
        return []
    segments = _partition_units(units, r)
    return _finalize(segments, r)


def _split_text_for_cue(text: str, rules: dict, max_chars: float) -> list[str]:
    """把一段长文本按加权长度切成若干块，优先在软边界切。"""

    r = dict(DEFAULTS)
    r.update(rules)
    r["max_chars"] = max_chars
    r["max_duration"] = 1e9
    r["min_gap"] = 0.0
    # 用零时长的伪词流复用同一套原子单元与切分逻辑
    words: list[Word] = []
    for ch in text:
        words.append(Word(text=ch, start=0.0, end=0.0))
    units = build_units(words, r)
    if not units:
        return []
    # 简单按软边界与长度重新切分，忽略时长
    segments: list[list[_Unit]] = []
    cur: list[_Unit] = []
    for unit in units:
        if cur and cur[-1].boundary == "hard":
            segments.append(cur)
            cur = []
        if not cur:
            cur = [unit]
            continue
        while True:
            cand = cur + [unit]
            if _units_weight(cand, r) <= max_chars + 1e-9:
                cur = cand
                break
            soft_idx = None
            for j in range(len(cur) - 1, -1, -1):
                if cur[j].boundary == "soft":
                    soft_idx = j
                    break
            if soft_idx is not None and soft_idx < len(cur) - 1:
                segments.append(cur[: soft_idx + 1])
                cur = cur[soft_idx + 1 :]
                continue
            segments.append(cur)
            cur = [unit]
            break
    if cur:
        segments.append(cur)
    out: list[str] = []
    for seg in segments:
        t = strip_line_end(_units_text(seg), r)
        if t:
            out.append(t)
    return out


def resegment_cues(cues: Sequence[Cue], rules: dict | None = None) -> list[Cue]:
    """整理已有字幕条目：统一文字、去行尾句号逗号，超长时按比例拆成多条。"""

    r = dict(DEFAULTS)
    if rules:
        r.update(rules)
    max_chars = float(r.get("max_chars", 16.0))
    min_gap = float(r.get("min_gap", 0.04))

    out: list[Cue] = []
    for cue in cues:
        start = max(0.0, float(cue.start))
        end = max(start, float(cue.end))
        text = strip_line_end(cue.text, r)
        if not text:
            continue
        if weighted_len(text, r) <= max_chars + 1e-9:
            out.append(Cue(start=round(start, 3), end=round(end, 3), text=text))
            continue
        pieces = _split_text_for_cue(text, r, max_chars)
        if len(pieces) <= 1:
            out.append(Cue(start=round(start, 3), end=round(end, 3), text=text))
            continue
        total_w = sum(weighted_len(p, r) for p in pieces) or 1.0
        duration = max(0.0, end - start)
        gaps = min_gap * (len(pieces) - 1)
        usable = max(0.0, duration - gaps)
        cursor = start
        for idx, piece in enumerate(pieces):
            piece_dur = usable * (weighted_len(piece, r) / total_w)
            piece_start = cursor
            piece_end = piece_start + piece_dur
            if idx + 1 < len(pieces):
                piece_end = max(piece_start, piece_end)
            out.append(
                Cue(
                    start=round(piece_start, 3),
                    end=round(max(piece_end, piece_start), 3),
                    text=piece,
                )
            )
            cursor = piece_end + min_gap
    return out
