#!/usr/bin/env python3
"""字幕质量检查与校对：每秒字符数、时长、重叠、间隔、空格、标点、术语、同音字、数字、竖屏安全区。"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from sub_segment import Cue, Word, weighted_len

FULLWIDTH_DIGIT_RE = re.compile(r"[０-９]")
TRAILING_PUNCT_RE = re.compile(r"[。，,.、；;]\s*$")
LEADING_PUNCT_RE = re.compile(r"^[，。、；：,.;:]")
REPEATED_PUNCT_RE = re.compile(r"[，。、；,.;:]{2,}")
DOUBLE_SPACE_RE = re.compile(r"\s{2,}")
CJK_SPACE_RE = re.compile(r"[\u3400-\u9fff]\s+[\u3400-\u9fff]")

SPOKEN_PERCENT_RE = re.compile(r"百分之([零一二三四五六七八九十百两点]+)")
DIGIT_PERCENT_RE = re.compile(r"\d+(?:\.\d+)?%")

CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

# 同音字与别字候选项，只提示不自动改写
HOMOPHONE_RULES = (
    (re.compile(r"帐号"), "账号"),
    (re.compile(r"帐户"), "账户"),
    (re.compile(r"按装"), "安装"),
    (re.compile(r"即然"), "既然"),
    (re.compile(r"以经"), "已经"),
    (re.compile(r"因该"), "应该"),
    (re.compile(r"在次"), "再次"),
    (re.compile(r"在见"), "再见"),
    (re.compile(r"在来"), "再来"),
    (re.compile(r"在说一遍"), "再说一遍"),
    (re.compile(r"在说一次"), "再说一次"),
    (re.compile(r"在试一次"), "再试一次"),
    (re.compile(r"在做一个"), "再做一个"),
    (re.compile(r"作事"), "做事"),
    (re.compile(r"作饭"), "做饭"),
    (re.compile(r"作视频"), "做视频"),
    (re.compile(r"作完"), "做完"),
    (re.compile(r"作出来"), "做出来"),
    (
        re.compile(r"(做|写|跑|说|唱|吃|睡|玩|用|看|听|走|飞|长|变|活|过)的(很|非常|太|挺|不|真|好|快|慢)"),
        r"\1得\2",
    ),
    (
        re.compile(r"(慢慢|认真|仔细|安静|平静|迅速|飞快|轻轻|悄悄)的(走|说|做|看|听|笑|哭|跑|写|读|想|问|答)"),
        r"\1地\2",
    ),
)

PAIRS = (
    ("《", "》", "书名号"),
    ("“", "”", "双引号"),
    ("（", "）", "圆括号"),
    ("(", ")", "圆括号"),
    ("【", "】", "方括号"),
    ("「", "」", "引号"),
    ("『", "』", "引号"),
)


@dataclass
class Issue:
    severity: str  # "error" / "warn" / "info"
    code: str
    index: int | None
    start: float | None
    end: float | None
    problem: str
    suggestion: str = ""

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "code": self.code,
            "index": self.index,
            "start": round(self.start, 3) if self.start is not None else None,
            "end": round(self.end, 3) if self.end is not None else None,
            "problem": self.problem,
            "suggestion": self.suggestion,
        }


def timecode(t: float, sep: str = ".") -> str:
    ms = max(0, int(round(float(t) * 1000)))
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    frac = ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{frac:03d}"


def _unmatched_pairs(text: str) -> list[str]:
    bad: list[str] = []
    for left, right, name in PAIRS:
        if text.count(left) != text.count(right):
            bad.append(name)
    return bad


def check_cues(
    cues: Sequence[Cue],
    *,
    cps_limit: float = 9.0,
    max_chars: float = 16.0,
    min_duration: float = 0.7,
    max_duration: float = 5.0,
    min_gap: float = 0.04,
    duration: float | None = None,
    vertical: bool = False,
    position: str = "bottom",
) -> list[Issue]:
    """检查字幕条目；error 必须修复，warn 建议修改，info 为提示。"""

    issues: list[Issue] = []
    prev: Cue | None = None

    def add(severity: str, code: str, idx: int | None, cue: Cue | None, problem: str, suggestion: str = "") -> None:
        issues.append(
            Issue(
                severity,
                code,
                idx,
                cue.start if cue else None,
                cue.end if cue else None,
                problem,
                suggestion,
            )
        )

    if vertical and str(position).lower() != "top":
        add(
            "info",
            "vertical_safe_area",
            None,
            None,
            "竖屏字幕位于画面底部，可能被平台界面遮挡",
            "把字幕底部压在画面下方五分之一以上：ASS 输出已按底部至少留 20% 处理；"
            "在 SpaceCut 里可把字幕位置改为 top 或上移 y",
        )

    for i, cue in enumerate(cues, start=1):
        text = cue.text or ""
        dur = cue.end - cue.start

        if cue.start < -1e-9:
            add("error", "negative_start", i, cue, "开始时间为负", "把开始时间调整到 0 或之后")
        if cue.end <= cue.start + 1e-9:
            add("error", "bad_duration", i, cue, "结束时间不晚于开始时间", "调整结束时间，使本条时长大于 0")
        if duration is not None and duration > 0 and cue.end > duration + 0.05:
            add(
                "warn",
                "beyond_duration",
                i,
                cue,
                f"结束时间 {cue.end:.2f} 秒超出素材时长 {duration:.2f} 秒",
                "把结束时间收进素材时长以内，或确认视频是否截短",
            )
        if prev is not None:
            if cue.start < prev.end - 1e-6:
                overlap = prev.end - cue.start
                add(
                    "error",
                    "overlap",
                    i,
                    cue,
                    f"与第 {i - 1} 条重叠 {overlap:.2f} 秒（前一条到 {timecode(prev.end)}）",
                    f"把本条开始时间改到 {timecode(prev.end + min_gap)} 之后，或缩短第 {i - 1} 条",
                )
            else:
                gap = cue.start - prev.end
                if gap < min_gap - 1e-6:
                    add(
                        "warn",
                        "gap_small",
                        i,
                        cue,
                        f"与第 {i - 1} 条间隔 {gap:.3f} 秒，小于 {min_gap:.2f} 秒",
                        f"把本条开始时间移到 {timecode(prev.end + min_gap)} 或把前一条结束时间提前",
                    )

        if dur > 1e-9:
            if dur < min_duration - 1e-6:
                add(
                    "warn",
                    "too_short",
                    i,
                    cue,
                    f"时长 {dur:.2f} 秒，低于最短 {min_duration:.1f} 秒",
                    f"延长到至少 {min_duration:.1f} 秒，或与相邻字幕合并",
                )
            if dur > max_duration + 1e-6:
                add(
                    "warn",
                    "too_long",
                    i,
                    cue,
                    f"时长 {dur:.2f} 秒，超过最长 {max_duration:.1f} 秒",
                    "按标点或停顿拆成多条，每条不超过最长时长",
                )

        if not text.strip():
            add("error", "empty_text", i, cue, "字幕文字为空", "补充文字或删除这一条")
            prev = cue
            continue

        wlen = weighted_len(text)
        if wlen > max_chars + 1e-9:
            pieces = max(2, int(math.ceil(wlen / max_chars)))
            per = wlen / pieces
            add(
                "warn",
                "too_many_chars",
                i,
                cue,
                f"加权长度 {wlen:.1f}，超过单条上限 {max_chars:.1f}",
                f"在逗号或停顿处拆成约 {pieces} 条，每条不超过 {per:.1f} 字",
            )
        if dur > 1e-9:
            cps = wlen / dur
            if cps > cps_limit + 1e-9:
                need_dur = math.ceil((wlen / cps_limit) * 10) / 10
                pieces = max(2, int(math.ceil(wlen / max_chars)), int(math.ceil(cps / cps_limit)))
                per = wlen / pieces
                add(
                    "warn",
                    "cps_high",
                    i,
                    cue,
                    f"每秒 {cps:.1f} 字，超过上限 {cps_limit:.1f}",
                    f"按软边界拆成约 {pieces} 条（每条约 {per:.1f} 字），或延长本条到至少 {need_dur:.1f} 秒",
                )

        if text != text.strip():
            add("warn", "edge_space", i, cue, "行首或行尾有多余空格", "去掉首尾空格")
        if "\n" in text or "\r" in text:
            add("warn", "newline", i, cue, "文字内含换行", "把多行合并成一行")
        if DOUBLE_SPACE_RE.search(text):
            add("warn", "double_space", i, cue, "文字内有连续空格", "合并为一个空格")
        if CJK_SPACE_RE.search(text):
            add("warn", "cjk_space", i, cue, "中文字符之间有多余空格", "去掉中文之间的空格")

        if TRAILING_PUNCT_RE.search(text):
            add("warn", "trailing_punct", i, cue, "行尾有句号或逗号", "去掉行尾的句号、逗号或分号，保留问号和叹号")
        if LEADING_PUNCT_RE.search(text):
            add("warn", "leading_punct", i, cue, "行首有逗号或句号等标点", "去掉行首多余的标点")
        if REPEATED_PUNCT_RE.search(text):
            add("warn", "repeated_punct", i, cue, "有连续重复的标点", "只保留一个标点")
        if FULLWIDTH_DIGIT_RE.search(text):
            add("warn", "fullwidth_digit", i, cue, "含全角数字", "统一改成半角数字")
        bad_pairs = _unmatched_pairs(text)
        if bad_pairs:
            add(
                "warn",
                "unmatched_pair",
                i,
                cue,
                f"成对符号不成对：{'、'.join(bad_pairs)}",
                "检查书名号、引号或括号是否成对",
            )

        prev = cue

    return issues


# ---------------------------------------------------------------------------
# 字幕校对：术语表、同音字、标点与数字
# ---------------------------------------------------------------------------


def parse_cn_number(text: str) -> float | None:
    """解析不超过千位的中文数字，支持小数，例如 八十七、三点五、一百零五。"""

    if not text:
        return None
    int_part = text
    frac_part = ""
    if "点" in text:
        parts = text.split("点", 1)
        int_part, frac_part = parts[0], parts[1]
        if not frac_part or any(ch not in CN_DIGITS for ch in frac_part):
            return None
    if not int_part:
        int_val = 0
    else:
        total = 0
        current = 0
        seen = False
        for ch in int_part:
            if ch in CN_DIGITS:
                current = CN_DIGITS[ch]
                seen = True
            elif ch == "十":
                if current == 0:
                    current = 1
                total += current * 10
                current = 0
                seen = True
            elif ch == "百":
                if current == 0:
                    current = 1
                total += current * 100
                current = 0
                seen = True
            elif ch == "零":
                current = 0
                seen = True
            else:
                return None
        if not seen:
            return None
        int_val = total + current
    value = float(int_val)
    if frac_part:
        scale = 0.1
        for ch in frac_part:
            value += CN_DIGITS[ch] * scale
            scale *= 0.1
    return value


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def convert_spoken_percentages(text: str) -> str:
    """把口播里的百分之八十七规整成 87%。无法解析时保持原样。"""

    def repl(m: re.Match) -> str:
        val = parse_cn_number(m.group(1))
        if val is None:
            return m.group(0)
        return f"{_format_number(val)}%"

    return SPOKEN_PERCENT_RE.sub(repl, text)


def normalize_numbers_in_words(words: Sequence[Word]) -> tuple[list[Word], list[dict]]:
    """断句前按需把词里的 百分之X 规整成 X%，避免先按长文本切开。"""

    out: list[Word] = []
    changes: list[dict] = []
    for w in words:
        new_text = convert_spoken_percentages(w.text)
        if new_text != w.text:
            changes.append({"index": None, "before": w.text, "after": new_text})
        out.append(
            Word(
                text=new_text,
                start=w.start,
                end=w.end,
                punct=w.punct,
                break_after=w.break_after,
            )
        )
    return out, changes


def normalize_numbers_in_cues(cues: Sequence[Cue]) -> tuple[list[Cue], list[dict]]:
    """按需把 百分之X 规整成 X%，返回新条目与逐条改动清单。"""

    out: list[Cue] = []
    changes: list[dict] = []
    for idx, cue in enumerate(cues, start=1):
        new_text = convert_spoken_percentages(cue.text)
        if new_text != cue.text:
            changes.append({"index": idx, "before": cue.text, "after": new_text})
        out.append(Cue(start=cue.start, end=cue.end, text=new_text))
    return out, changes


def load_glossary(path: str | Path) -> list[dict]:
    """读取术语表；文件不存在返回空列表。"""

    p = Path(path).expanduser()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"术语表无法解析：{p}（{exc}）") from exc
    raw_entries = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(raw_entries, list):
        raise ValueError(f"术语表格式不正确：{p}")
    entries: list[dict] = []
    for item in raw_entries:
        if isinstance(item, str):
            term = item.strip()
            aliases: list[str] = []
            note = ""
        elif isinstance(item, dict):
            term = str(item.get("term", "")).strip()
            raw_alias = item.get("aliases") or []
            if isinstance(raw_alias, str):
                aliases = [x.strip() for x in raw_alias.split(",") if x.strip()]
            elif isinstance(raw_alias, list):
                aliases = [str(x).strip() for x in raw_alias if str(x).strip()]
            else:
                aliases = []
            note = str(item.get("note", ""))
        else:
            continue
        if term:
            entries.append({"term": term, "aliases": aliases, "note": note})
    return entries


def check_glossary(cues: Sequence[Cue], entries: Sequence[dict]) -> list[Issue]:
    """检查术语写法是否和术语表一致，只提示不自动改写。"""

    issues: list[Issue] = []
    if not entries:
        return issues
    for i, cue in enumerate(cues, start=1):
        text = cue.text or ""
        for entry in entries:
            term = entry.get("term", "")
            if not term:
                continue
            candidates = [term] + list(entry.get("aliases") or [])
            variants: list[str] = []
            for alias in candidates:
                if not alias:
                    continue
                if all(ord(ch) < 128 for ch in alias):
                    pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])", re.IGNORECASE)
                else:
                    pattern = re.compile(re.escape(alias))
                for m in pattern.finditer(text):
                    matched = m.group(0)
                    if matched != term and matched not in variants:
                        variants.append(matched)
            if variants:
                issues.append(
                    Issue(
                        "warn",
                        "term_variant",
                        i,
                        cue.start,
                        cue.end,
                        f"术语写法不一致：出现「{'、'.join(variants)}」，术语表写法为「{term}」",
                        f"确认后统一用「{term}」；同一集里保持同一种写法",
                    )
                )
    return issues


def check_proofreading(cues: Sequence[Cue], glossary_entries: Sequence[dict] | None = None) -> list[Issue]:
    """校对清单：同音字、术语写法、口播数字写法。逐条列出，不静默改写。"""

    issues: list[Issue] = []
    glossary_entries = glossary_entries or []

    for i, cue in enumerate(cues, start=1):
        text = cue.text or ""
        for pattern, replacement in HOMOPHONE_RULES:
            seen: set[tuple[str, str]] = set()
            for m in pattern.finditer(text):
                snippet = m.group(0)
                suggestion = m.expand(replacement)
                key = (snippet, suggestion)
                if key in seen:
                    continue
                seen.add(key)
                issues.append(
                    Issue(
                        "warn",
                        "homophone_review",
                        i,
                        cue.start,
                        cue.end,
                        f"疑似同音字或别字：「{snippet}」，建议核对是否为「{suggestion}」",
                        "结合上下文确认后再改，不要静默改写原意",
                    )
                )
        for m in SPOKEN_PERCENT_RE.finditer(text):
            converted = convert_spoken_percentages(m.group(0))
            if converted != m.group(0):
                issues.append(
                    Issue(
                        "warn",
                        "spoken_percent",
                        i,
                        cue.start,
                        cue.end,
                        f"口播数字未规整：「{m.group(0)}」，建议写作「{converted}」",
                        "确认后统一数字写法；生成时可加 --normalize-numbers 按需规整",
                    )
                )

    issues.extend(check_glossary(cues, glossary_entries))

    all_text = " ".join(c.text or "" for c in cues)
    has_spoken = bool(SPOKEN_PERCENT_RE.search(all_text))
    has_digit = bool(DIGIT_PERCENT_RE.search(all_text))
    if has_spoken and has_digit:
        issues.append(
            Issue(
                "warn",
                "number_style_mixed",
                None,
                None,
                None,
                "全片百分比写法不统一：既有「百分之...」又有「...%」",
                "统一成一种写法，例如全部用阿拉伯数字百分比",
            )
        )
    return issues


def summarize(issues: Sequence[Issue]) -> tuple[int, int]:
    errors = sum(1 for x in issues if x.severity == "error")
    warnings = sum(1 for x in issues if x.severity == "warn")
    return errors, warnings


def count_infos(issues: Sequence[Issue]) -> int:
    return sum(1 for x in issues if x.severity == "info")


def format_report(
    meta: dict,
    issues: Sequence[Issue],
    *,
    cps_limit: float = 9.0,
    max_chars: float = 16.0,
) -> str:
    """生成中文质量报告文本。"""

    lines: list[str] = ["字幕质量报告", ""]
    for key, value in meta.items():
        if value is None or value == "":
            continue
        lines.append(f"{key}：{value}")
    lines.append(f"检查上限：每秒 {cps_limit:.1f} 字，单条加权长度 {max_chars:.1f}")
    lines.append("")
    if not issues:
        lines.append("未发现问题。")
        lines.append("")
    else:
        order = {"error": 0, "warn": 1, "info": 2}
        sorted_issues = sorted(
            issues,
            key=lambda x: (order.get(x.severity, 9), x.index if x.index is not None else 0),
        )
        for issue in sorted_issues:
            tag = "错误" if issue.severity == "error" else "警告" if issue.severity == "warn" else "提示"
            where = f"第 {issue.index} 条" if issue.index is not None else "整体"
            tc = ""
            if issue.start is not None and issue.end is not None:
                tc = f" {timecode(issue.start)} 至 {timecode(issue.end)}"
            lines.append(f"[{tag}] {where}{tc}")
            lines.append(f"  问题：{issue.problem}")
            if issue.suggestion:
                lines.append(f"  建议：{issue.suggestion}")
            lines.append("")
    errors, warnings = summarize(issues)
    infos = count_infos(issues)
    lines.append(f"汇总：错误 {errors} 条，警告 {warnings} 条，提示 {infos} 条")
    return "\n".join(lines) + "\n"
