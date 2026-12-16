#!/usr/bin/env python3
"""SpaceCut 口播脚本工具：估算、检查、生成交接文件、校验与提词稿预览。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence


DEFAULT_RATE = 4.0
OFFICIAL_RATE = 4.0
DEFAULT_MIN_CHARS = 8
DEFAULT_MAX_CHARS = 25
MAX_SENTENCES_PER_LINE = 1
MAX_ATTRIBUTIVE_CHARS = 16

CUE_IMAGE = "图片"
CUE_BREAK = "--"

KNOWN_THEMES = (
    "whiteboard",
    "notebook",
    "chalkboard",
    "blueprint",
    "kraft",
    "inkwash",
    "mg-cards",
    "mg-kinetic",
    "overlay",
)
COMMON_ASPECTS = ("3:4", "16:9")
DEFAULT_TITLE = "未命名口播"

REQUIRED_MAKE_FIELDS = (
    "aspect",
    "avatar",
    "kind",
    "optimize",
    "refSources",
    "script",
    "theme",
    "title",
    "voice",
)

PLACEHOLDER_RE = re.compile(r"\[待补[^\]]*\]")
ENGLISH_WORD_RE = re.compile(r"[A-Za-z\u00C0-\u024F]+(?:['\u2019][A-Za-z\u00C0-\u024F]+)*")
SENTENCE_END_RE = re.compile(r"[。！？!?；;]+")
TIME_RANGE_RE = re.compile(r"^\s*(\d+:\d{2}(?::\d{2})?)\s*-\s*(\d+:\d{2}(?::\d{2})?)\s*$")
ASPECT_RE = re.compile(r"^[1-9]\d*:[1-9]\d*$")
URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


class InputError(Exception):
    """输入或参数不合法，命令返回 2。"""


class RuntimeFailure(Exception):
    """运行期间的读写失败，命令返回 1。"""


class ReadbackError(Exception):
    """写入后的回读校验失败，需要回滚。"""


# ---------------------------------------------------------------------------
# 基础读写与文本工具
# ---------------------------------------------------------------------------


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_text_file(path: Path, label: str) -> str:
    if not path.exists():
        raise InputError(f"找不到{label}：{path}")
    if path.is_dir():
        raise InputError(f"{label}是目录，不是文件：{path}")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InputError(f"无法读取{label}：{path}（{exc.strerror or exc}）") from exc
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{label}不是有效的 UTF-8 文本：{path}") from exc


def atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.is_dir():
        raise OSError(f"目标路径是目录：{target}")
    mode = 0o644
    if target.exists():
        try:
            mode = target.stat().st_mode & 0o777
        except OSError:
            mode = 0o644
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_path, mode)
        except OSError:
            pass
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_text(target: Path, text: str) -> None:
    atomic_write_bytes(target, text.encode("utf-8"))


def _backup_path(target: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    candidate = target.with_name(f"{target.name}.bak-{stamp}")
    counter = 2
    while candidate.exists():
        candidate = target.with_name(f"{target.name}.bak-{stamp}-{counter}")
        counter += 1
    return candidate


def _backup_file(target: Path) -> Path:
    backup = _backup_path(target)
    original = target.read_bytes()
    atomic_write_bytes(backup, original)
    try:
        os.chmod(backup, target.stat().st_mode & 0o777)
    except OSError:
        pass
    return backup


def _restore_files(backups: dict[Path, Path | None]) -> list[str]:
    problems: list[str] = []
    for target, backup in backups.items():
        try:
            if backup is None:
                if target.exists():
                    if target.is_dir():
                        raise OSError("目标路径是目录")
                    target.unlink()
            else:
                atomic_write_bytes(target, backup.read_bytes())
        except OSError as exc:
            problems.append(f"{target}：{exc.strerror or exc}")
    return problems


def _read_raw_if_exists(path: Path, label: str) -> bytes | None:
    if not path.exists():
        return None
    if path.is_dir():
        raise InputError(f"{label}路径是目录，不是文件：{path}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise InputError(f"无法读取{label}：{path}（{exc.strerror or exc}）") from exc


def _line_count(text: str) -> int:
    clean = text.rstrip("\n")
    if not clean:
        return 0
    return len(clean.split("\n"))


def _existing_summary(old_bytes: bytes | None, new_text: str, kind: str) -> tuple[str, str | None]:
    if old_bytes is None:
        return "不存在（将新建）", None
    size = len(old_bytes)
    try:
        old_text = old_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return f"存在，{size} 字节，不是 UTF-8 文本，替换前会先备份", None
    same = normalize_newlines(old_text) == normalize_newlines(new_text)
    relation = "与改动后相同" if same else "与改动后不同"
    if kind == "script":
        chars, seconds = script_stats(old_text)
        return (
            f"存在，{_line_count(old_text)} 行，{chars} 字，约 {format_seconds(seconds)} 秒，{relation}",
            old_text,
        )
    try:
        parsed = json.loads(old_text)
        desc = f"JSON 对象，{len(parsed)} 个字段" if isinstance(parsed, dict) else "JSON 不是对象"
    except json.JSONDecodeError:
        desc = "JSON 无法解析"
    return f"存在，{size} 字节，{desc}，{relation}", old_text


def _plan_block(
    index: int,
    total: int,
    target: Path,
    kind: str,
    old_bytes: bytes | None,
    new_text: str,
    new_summary: str,
    impact: str,
) -> str:
    old_summary, old_text = _existing_summary(old_bytes, new_text, kind)
    parts = [f"[{index}/{total}] 文件：{target}", f"改动前：{old_summary}"]
    if old_text is not None:
        parts.append("改动前内容：")
        parts.append(old_text.rstrip("\n") if old_text.strip() else "（空）")
    parts.append(f"改动后：{new_summary}")
    parts.append("改动后内容：")
    parts.append(new_text.rstrip("\n") if new_text.strip() else "（空）")
    parts.append(f"影响：{impact}")
    return "\n".join(parts)


def _rollback_commands(backups: dict[Path, Path | None]) -> list[str]:
    commands: list[str] = []
    for target, backup in backups.items():
        if backup is not None:
            commands.append(f'cp "{backup}" "{target}"')
        else:
            commands.append(f'rm "{target}"')
    return commands


def format_seconds(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def strip_placeholders(text: str) -> str:
    return PLACEHOLDER_RE.sub("", text)


def _count_non_english(text: str) -> int:
    count = 0
    for ch in text:
        if ch.isspace():
            continue
        category = unicodedata.category(ch)
        if category[0] in ("P", "Z", "C", "M"):
            continue
        count += 1
    return count


def count_spoken(text: str) -> int:
    """按 SpaceCut 规则数字数：英文单词 2 字，忽略空白和标点。"""
    clean = strip_placeholders(text)
    total = 0
    pos = 0
    for match in ENGLISH_WORD_RE.finditer(clean):
        total += _count_non_english(clean[pos : match.start()])
        total += 2
        pos = match.end()
    total += _count_non_english(clean[pos:])
    return total


def _is_cue_line(line: str) -> bool:
    return line.strip() == CUE_IMAGE


def _is_break_line(line: str) -> bool:
    return line.strip() == CUE_BREAK


def split_segments(text: str) -> list[str]:
    """把口播稿拆成段落：优先用单独一行 --，否则用空行。"""
    lines = normalize_newlines(text).split("\n")
    explicit_break = any(_is_break_line(line) for line in lines)
    segments: list[str] = []
    current: list[str] = []

    def flush() -> None:
        nonlocal current
        if current:
            segments.append("\n".join(current))
            current = []

    for line in lines:
        stripped = line.strip()
        if explicit_break:
            if _is_break_line(stripped):
                flush()
            elif stripped and not _is_cue_line(stripped):
                current.append(stripped)
        else:
            if not stripped:
                flush()
            elif not _is_cue_line(stripped):
                current.append(stripped)
    flush()
    return segments


def script_stats(text: str, rate: float = DEFAULT_RATE) -> tuple[int, float]:
    segments = split_segments(text)
    total_chars = sum(count_spoken(segment) for segment in segments)
    return total_chars, total_chars / rate


# ---------------------------------------------------------------------------
# estimate
# ---------------------------------------------------------------------------


def cmd_estimate(args: argparse.Namespace) -> int:
    if not math.isfinite(args.rate) or args.rate <= 0:
        raise InputError("--rate 必须是大于 0 的数字。")
    if args.target is not None and (not math.isfinite(args.target) or args.target <= 0):
        raise InputError("--target 必须是大于 0 的秒数。")

    path = Path(args.script).expanduser()
    text = read_text_file(path, "口播稿")
    segments = split_segments(text)
    segment_chars = [count_spoken(segment) for segment in segments]
    total_chars = sum(segment_chars)
    official_seconds = total_chars / OFFICIAL_RATE
    configured_seconds = total_chars / args.rate

    print(f"文件：{path}")
    print(f"字数：{total_chars} 字")
    print(f"约读秒数：{format_seconds(official_seconds)} 秒（按 SpaceCut 规则，字数 / 4）")
    print(f"按 {format_seconds(args.rate)} 字/秒估算：{format_seconds(configured_seconds)} 秒")

    if segment_chars:
        print(f"分段统计（按 {format_seconds(args.rate)} 字/秒）：")
        for index, chars in enumerate(segment_chars, start=1):
            print(f"  第 {index} 段：{chars} 字，约 {format_seconds(chars / args.rate)} 秒")
    else:
        print("分段统计：无口播内容")

    if args.target is not None:
        difference = configured_seconds - args.target
        basis = f"按 {format_seconds(args.rate)} 字/秒估算"
        if abs(difference) < 0.005:
            print(f"目标比较：与目标一致（{basis}）")
        elif difference > 0:
            print(
                f"目标比较：超出目标 {format_seconds(difference)} 秒（{basis}，目标 {format_seconds(args.target)} 秒）"
            )
        else:
            print(
                f"目标比较：比目标少 {format_seconds(-difference)} 秒（{basis}，目标 {format_seconds(args.target)} 秒）"
            )
    return 0


# ---------------------------------------------------------------------------
# lint：风格约束、规则检测
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Constraints:
    min_chars: int = DEFAULT_MIN_CHARS
    max_chars: int = DEFAULT_MAX_CHARS
    max_sentences_per_line: int = MAX_SENTENCES_PER_LINE
    max_attributive_chars: int = MAX_ATTRIBUTIVE_CHARS


@dataclass
class Finding:
    line: int
    code: str
    label: str
    message: str
    suggestion: str

    def as_dict(self) -> dict[str, object]:
        return {
            "line": self.line,
            "rule": self.code,
            "label": self.label,
            "message": self.message,
            "suggestion": self.suggestion,
        }


_RANGE_RE = re.compile(
    r"每句(?:话)?[^\d\n]{0,12}?(\d+)\s*(?:到|至|~|～|\uFF0D|-)\s*(\d+)\s*(?:个)?字"
)
_MAX_RE = re.compile(
    r"每句(?:话)?[^\d\n]{0,12}?(?:不超过|不要超过|不能超过|最多|至多)\s*(\d+)\s*(?:个)?字"
)
_MIN_RE = re.compile(
    r"每句(?:话)?[^\d\n]{0,12}?(?:不少于|不要少于|不能少于|至少|最少)\s*(\d+)\s*(?:个)?字"
)


def parse_style_constraints(text: str) -> tuple[Constraints | None, str | None]:
    """从风格文件中读取句长数字约束；读不到或无效时返回 None 和原因。"""
    clean = normalize_newlines(text)
    minimum: int | None = None
    maximum: int | None = None
    found = False

    for match in _RANGE_RE.finditer(clean):
        low, high = int(match.group(1)), int(match.group(2))
        minimum, maximum, found = low, high, True
    for match in _MAX_RE.finditer(clean):
        maximum, found = int(match.group(1)), True
    for match in _MIN_RE.finditer(clean):
        minimum, found = int(match.group(1)), True

    if not found:
        return None, "未在风格文件中找到「每句 X 到 Y 个字」形式的句长约束，使用默认约束。"
    low = DEFAULT_MIN_CHARS if minimum is None else minimum
    high = DEFAULT_MAX_CHARS if maximum is None else maximum
    if low < 1 or high < 1 or low > high:
        return None, f"风格文件中的句长约束无效（{low} 到 {high}），使用默认约束。"
    return Constraints(min_chars=low, max_chars=high), None


def load_constraints(style_arg: str | None) -> tuple[Constraints, dict[str, object]]:
    default_constraints = Constraints()
    info: dict[str, object] = {"path": None, "used": False, "note": None}
    if not style_arg:
        return default_constraints, info

    style_path = Path(style_arg).expanduser()
    info["path"] = str(style_path)
    if not style_path.exists():
        info["note"] = f"风格文件不存在：{style_path}。使用默认约束。"
        return default_constraints, info
    if style_path.is_dir():
        info["note"] = f"风格文件路径是目录：{style_path}。使用默认约束。"
        return default_constraints, info
    try:
        text = style_path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        info["note"] = f"风格文件读取失败：{exc}。使用默认约束。"
        return default_constraints, info

    parsed, note = parse_style_constraints(text)
    if parsed is None:
        info["note"] = note
        return default_constraints, info
    info["used"] = True
    return parsed, info


def _shorten(text: str, limit: int = 28) -> str:
    clean = " ".join(text.strip().split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def split_sentences(line: str) -> list[str]:
    parts: list[str] = []
    start = 0
    for match in SENTENCE_END_RE.finditer(line):
        chunk = line[start : match.end()]
        if count_spoken(chunk) > 0:
            parts.append(chunk.strip())
        start = match.end()
    tail = line[start:]
    if count_spoken(tail) > 0:
        parts.append(tail.strip())
    return parts


CONNECTIVES: dict[str, str] = {
    "首先": "删掉，直接说第一点。",
    "其次": "删掉，直接说下一点。",
    "此外": "改成「还有」，或者直接说下一件事。",
    "然而": "改成「但是」，或者拆成两句。",
    "因此": "改成「所以」。",
    "从而": "改成「这样就能」。",
    "进而": "改成「然后」。",
    "综上所述": "删掉，直接说结论。",
    "综上": "删掉，直接说结论。",
    "总而言之": "删掉，直接说结论。",
    "由此可见": "删掉，直接说结论。",
    "值得注意的是": "删掉，直接说要注意什么。",
    "需要指出的是": "删掉，直接说重点。",
    "这意味着": "改成「也就是说」，或者直接说结果。",
    "换言之": "直接说结论。",
    "换句话说": "直接说结论。",
    "基于此": "改成「所以」或者「接下来」。",
    "与此同时": "改成「同时」，或者拆成两句。",
    "不仅如此": "删掉，直接说下一件事。",
    "除此之外": "删掉，直接说下一件事。",
}

CLICHE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"在当今[^，。！？!?]{0,10}?(?:时代|社会)"),
    re.compile(r"随着[^，。！？!?]{1,15}?的(?:发展|进步|普及|兴起|到来)"),
    re.compile(r"在这个?快节奏的?(?:时代|社会)"),
)
CLICHE_TERMS: tuple[str, ...] = (
    "众所周知",
    "不言而喻",
    "毫无疑问",
    "毋庸置疑",
    "不可否认",
    "值得一提的是",
    "需要注意的是",
    "话不多说",
    "干货满满",
    "建议收藏",
    "一键三连",
    "颠覆你的认知",
    "颠覆认知",
    "底层逻辑",
    "赋能",
    "抓手",
    "闭环",
    "天花板",
    "王炸",
    "YYDS",
    "yyds",
    "让我们一起",
    "接下来让我们",
    "带你全面了解",
)

DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]|-{2,}")
PAREN_RE = re.compile(r"[（()）]")
NOT_BUT_RE = re.compile(r"不是[^。！？!?；;\n]{0,60}?而是")
NOT_ONLY_RE = re.compile(r"不仅[^。！？!?；;\n]{0,40}?而且")
CLAUSE_SPLIT_RE = re.compile(r"[，,、；;]")


def _select_non_overlapping(
    matches: Iterable[tuple[int, int, str]],
) -> list[tuple[int, int, str]]:
    ordered = sorted(matches, key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, text in ordered:
        if start < last_end:
            continue
        selected.append((start, end, text))
        last_end = end
    return selected


def _find_terms(text: str, terms: Iterable[str]) -> list[tuple[int, int, str]]:
    candidates: list[tuple[int, int, str]] = []
    for term in terms:
        pos = 0
        while True:
            index = text.find(term, pos)
            if index < 0:
                break
            candidates.append((index, index + len(term), term))
            pos = index + 1
    return _select_non_overlapping(candidates)


def _find_cliches(text: str) -> list[str]:
    candidates: list[tuple[int, int, str]] = []
    for pattern in CLICHE_PATTERNS:
        for match in pattern.finditer(text):
            candidates.append((match.start(), match.end(), match.group(0)))
    for term in CLICHE_TERMS:
        pos = 0
        while True:
            index = text.find(term, pos)
            if index < 0:
                break
            candidates.append((index, index + len(term), term))
            pos = index + len(term)
    selected = _select_non_overlapping(candidates)
    return [item[2] for item in selected]


def _emoji_codepoints(text: str) -> list[int]:
    found: list[int] = []

    def add(cp: int) -> None:
        if cp not in found:
            found.append(cp)

    for ch in text:
        cp = ord(ch)
        if cp in (0x200D, 0xFE0F, 0x20E3):
            add(cp)
        elif 0x1F000 <= cp <= 0x1FAFF:
            add(cp)
        elif 0x2600 <= cp <= 0x27BF:
            add(cp)
        elif 0x2B00 <= cp <= 0x2BFF:
            add(cp)
        elif cp in (0x231A, 0x231B, 0x23F0, 0x23F3) or 0x23E9 <= cp <= 0x23EC or 0x23F8 <= cp <= 0x23FA:
            add(cp)
        elif cp in (0x3030, 0x303D, 0x3297, 0x3299):
            add(cp)
    return found


_PREFIX_LEAD_CHARS = set("它他她我你这那就都还也")


def _parallel_key(clause: str) -> tuple[str, ...] | None:
    clean = clause.strip(" \t\u3000，,。！？!?；;、")
    if count_spoken(clean) < 2:
        return None
    head = clean[:4]
    for marker in ("更", "越", "又", "也", "最"):
        pos = head.find(marker)
        if pos >= 0 and clean.count(marker) == 1:
            return ("marker",)
    prefix_source = clean
    if clean and clean[0] in _PREFIX_LEAD_CHARS and len(clean) >= 4:
        prefix_source = clean[1:]
    if count_spoken(clean) >= 4 and len(prefix_source) >= 2:
        return ("prefix", prefix_source[:2])
    return None


def _find_parallel(sentence: str) -> str | None:
    clauses = [part.strip() for part in CLAUSE_SPLIT_RE.split(sentence) if count_spoken(part) > 0]
    run: list[str] = []
    run_key: tuple[str, ...] | None = None
    for clause in clauses:
        key = _parallel_key(clause)
        if key is not None and key == run_key:
            run.append(clause)
            if len(run) >= 3:
                return "、".join(run[:3])
            continue
        if key is None:
            run = []
            run_key = None
            continue
        run = [clause]
        run_key = key
    return None


def _find_long_attributives(sentence: str, max_chars: int) -> list[tuple[str, int]]:
    results: list[tuple[str, int]] = []
    for clause in CLAUSE_SPLIT_RE.split(sentence):
        for match in re.finditer("的", clause):
            before = clause[: match.start()]
            length = count_spoken(before)
            if length > max_chars:
                results.append((before + "的", length))
    return results


def lint_text(text: str, constraints: Constraints) -> list[Finding]:
    findings: list[Finding] = []
    lines = normalize_newlines(text).split("\n")

    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped or _is_cue_line(stripped) or _is_break_line(stripped):
            continue
        line = raw_line.rstrip()

        sentences = split_sentences(line)
        for sentence in sentences:
            length = count_spoken(sentence)
            excerpt = _shorten(sentence)
            if length < constraints.min_chars:
                findings.append(
                    Finding(
                        line_no,
                        "sentence_too_short",
                        "句长不足",
                        f"本句 {length} 字，少于下限 {constraints.min_chars} 字：「{excerpt}」",
                        "补一个具体信息，或者并到相邻句子里。",
                    )
                )
            elif length > constraints.max_chars:
                findings.append(
                    Finding(
                        line_no,
                        "sentence_too_long",
                        "句长超限",
                        f"本句 {length} 字，超过上限 {constraints.max_chars} 字：「{excerpt}」",
                        "在逗号处拆成两句，每句只讲一件事。",
                    )
                )

        if len(sentences) > constraints.max_sentences_per_line:
            findings.append(
                Finding(
                    line_no,
                    "multiple_sentences",
                    "一行多句",
                    f"这一行有 {len(sentences)} 句，口播稿要求一句话一行：「{_shorten(line)}」",
                    "在句号后换行，一行只留一句。",
                )
            )

        for _, _, term in _find_terms(line, CONNECTIVES.keys()):
            findings.append(
                Finding(
                    line_no,
                    "written_connective",
                    "书面连接词",
                    f"使用了书面连接词「{term}」：「{_shorten(line)}」",
                    CONNECTIVES[term],
                )
            )

        for match in NOT_ONLY_RE.finditer(line):
            findings.append(
                Finding(
                    line_no,
                    "written_pattern",
                    "书面句式",
                    f"使用了「不仅……而且……」句式：「{_shorten(match.group(0))}」",
                    "拆成两句口语，先说前一件事，再说后一件事。例如「能……，还能……」。",
                )
            )

        if DASH_RE.search(line):
            findings.append(
                Finding(
                    line_no,
                    "dash",
                    "破折号",
                    f"出现了破折号或连续短横线：「{_shorten(line)}」",
                    "用句号拆成两句。补充说明另起一句，表示范围时直接说「到」。",
                )
            )

        if PAREN_RE.search(line):
            findings.append(
                Finding(
                    line_no,
                    "parentheses",
                    "括号补充",
                    f"使用括号补充说明：「{_shorten(line)}」",
                    "把括号里的内容改成一句完整的话，或者直接删掉。",
                )
            )

        for sentence in sentences:
            parallel = _find_parallel(sentence)
            if parallel:
                findings.append(
                    Finding(
                        line_no,
                        "parallel_triple",
                        "排比三连",
                        f"疑似排比三连：「{_shorten(parallel)}」",
                        "拆开排比，直接说主要有哪几点，或者只留最具体的一项。",
                    )
                )
                break

        cliches = _find_cliches(line)
        if cliches:
            quoted = "、".join(f"「{item}」" for item in cliches)
            findings.append(
                Finding(
                    line_no,
                    "cliche",
                    "套话",
                    f"发现套话 {quoted}：「{_shorten(line)}」",
                    "删掉铺垫，直接说事实、动作或结论。",
                )
            )

        emoji_points = _emoji_codepoints(line)
        if emoji_points:
            points = "、".join(f"U+{cp:04X}" for cp in emoji_points)
            findings.append(
                Finding(
                    line_no,
                    "emoji",
                    "emoji",
                    f"发现 {len(emoji_points)} 个表情符号字符（{points}）",
                    "删掉表情符号，需要强调就用短句或重音。",
                )
            )

        for match in NOT_BUT_RE.finditer(line):
            findings.append(
                Finding(
                    line_no,
                    "not_but",
                    "不是而是句式",
                    f"使用了「不是……而是……」句式：「{_shorten(match.group(0))}」",
                    "直接说肯定的版本，再补原因。例如把「不是 A 而是 B」改成「是 B，因为……」。",
                )
            )

        for sentence in sentences:
            long_modifiers = _find_long_attributives(sentence, constraints.max_attributive_chars)
            for phrase, length in long_modifiers:
                findings.append(
                    Finding(
                        line_no,
                        "long_attributive",
                        "过长定语",
                        f"定语有 {length} 字，超过上限 {constraints.max_attributive_chars} 字：「{_shorten(phrase, 36)}」",
                        "把定语拆成短句，先说这个东西是什么，再补一句它的作用。",
                    )
                )

    return findings


def cmd_lint(args: argparse.Namespace) -> int:
    path = Path(args.script).expanduser()
    text = read_text_file(path, "口播稿")
    constraints, style_info = load_constraints(args.style)
    findings = lint_text(text, constraints)

    if args.json:
        payload = {
            "file": str(path),
            "constraints": {
                "min_chars": constraints.min_chars,
                "max_chars": constraints.max_chars,
                "max_sentences_per_line": constraints.max_sentences_per_line,
                "max_attributive_chars": constraints.max_attributive_chars,
            },
            "style": style_info,
            "issue_count": len(findings),
            "issues": [finding.as_dict() for finding in findings],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if style_info["used"]:
            print(f"句长约束：每句 {constraints.min_chars} 到 {constraints.max_chars} 字（来自 {style_info['path']}）")
        else:
            print(f"句长约束：每句 {constraints.min_chars} 到 {constraints.max_chars} 字（默认）")
        if style_info["note"]:
            print(f"说明：{style_info['note']}")
        if not findings:
            print("没有发现问题。")
        else:
            for finding in findings:
                print(
                    f"第 {finding.line} 行 [{finding.label}] {finding.message} 改法：{finding.suggestion}"
                )
            print(f"共发现 {len(findings)} 个问题。")
    return 10 if findings else 0


# ---------------------------------------------------------------------------
# build：分镜表解析与交接文件生成
# ---------------------------------------------------------------------------


@dataclass
class Shot:
    line_no: int
    start_seconds: int
    end_seconds: int
    voice_lines: list[str]
    visual: str
    presentation: str
    transition: str
    wants_image: bool
    wants_break: bool
    screen_source: str | None = None
    subtitle: str | None = None
    broll_need: str | None = None


@dataclass
class Shotlist:
    title: str | None
    shots: list[Shot]


class ShotlistError(Exception):
    def __init__(self, line_no: int | None, message: str):
        self.line_no = line_no
        self.message = message
        prefix = f"第 {line_no} 行：" if line_no is not None else ""
        super().__init__(f"{prefix}{message}")


REQUIRED_COLUMNS = ("时间", "口播", "画面", "呈现方式", "转场")
EXTENDED_COLUMNS = ("画面来源", "字幕", "B-roll 需求")
OPTIONAL_COLUMNS = ("标记",) + EXTENDED_COLUMNS
SCREEN_SOURCE_LABELS = ("真人口播", "录屏", "B-roll", "截图")
HEADER_ALIASES = {
    "B-roll需求": "B-roll 需求",
    "Broll 需求": "B-roll 需求",
    "b-roll 需求": "B-roll 需求",
}
SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")
BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
MARKER_SPLIT_RE = re.compile(r"[+、,，;；/\s]+")
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")


def _split_table_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    cells: list[str] = []
    current: list[str] = []
    index = 0
    while index < len(text):
        ch = text[index]
        if ch == "\\" and index + 1 < len(text) and text[index + 1] == "|":
            current.append("|")
            index += 2
            continue
        if ch == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
        index += 1
    cells.append("".join(current).strip())
    return cells


def _is_separator_row(line: str) -> bool:
    if "|" not in line:
        return False
    cells = _split_table_row(line)
    return bool(cells) and all(SEPARATOR_CELL_RE.match(cell) for cell in cells)


def parse_timestamp(value: str) -> int:
    parts = value.strip().split(":")
    if len(parts) == 2:
        minutes_text, seconds_text = parts
        hours = 0
        if not minutes_text.isdigit() or len(seconds_text) != 2 or not seconds_text.isdigit():
            raise ValueError
        minutes = int(minutes_text)
        seconds = int(seconds_text)
        if seconds >= 60:
            raise ValueError
        return hours * 3600 + minutes * 60 + seconds
    if len(parts) == 3:
        hours_text, minutes_text, seconds_text = parts
        if (
            not hours_text.isdigit()
            or not minutes_text.isdigit()
            or not seconds_text.isdigit()
            or len(minutes_text) != 2
            or len(seconds_text) != 2
        ):
            raise ValueError
        hours, minutes, seconds = int(hours_text), int(minutes_text), int(seconds_text)
        if minutes >= 60 or seconds >= 60:
            raise ValueError
        return hours * 3600 + minutes * 60 + seconds
    raise ValueError


def _format_timestamp(seconds: int) -> str:
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _parse_markers(value: str, line_no: int) -> tuple[bool, bool]:
    if not value.strip():
        return False, False
    wants_image = False
    wants_break = False
    for token in MARKER_SPLIT_RE.split(value.strip()):
        if not token or token in ("无", "none", "None", "NONE"):
            continue
        if token in ("图片", "配图"):
            wants_image = True
        elif token in ("分段", "段落", "--"):
            wants_break = True
        else:
            raise ShotlistError(
                line_no,
                f"「标记」无法识别「{token}」，可用：图片、分段、图片+分段、无。",
            )
    return wants_image, wants_break


def parse_shotlist(text: str) -> Shotlist:
    lines = normalize_newlines(text).split("\n")
    header_index: int | None = None
    for index in range(len(lines) - 1):
        if "|" in lines[index] and _is_separator_row(lines[index + 1]):
            header_index = index
            break

    if header_index is None:
        pipe_line = next((i for i, line in enumerate(lines) if "|" in line), None)
        if pipe_line is not None:
            raise ShotlistError(pipe_line + 1, "找到表格行，但下一行不是分隔行（例如 | --- | --- |）。")
        raise ShotlistError(
            None,
            "未找到分镜表表头。需要 Markdown 表格，必需列：时间、口播、画面、呈现方式、转场；"
            "完整分镜请加：画面来源、字幕、B-roll 需求、标记。",
        )

    header_line_no = header_index + 1
    headers = [HEADER_ALIASES.get(name, name) for name in _split_table_row(lines[header_index])]
    if len(headers) != len(set(headers)):
        raise ShotlistError(header_line_no, "表头存在重复列。")
    allowed = set(REQUIRED_COLUMNS) | set(OPTIONAL_COLUMNS)
    unknown = [name for name in headers if name not in allowed]
    if unknown:
        raise ShotlistError(
            header_line_no,
            f"无法识别的列：{'、'.join(unknown)}。可用列：时间、口播、画面、呈现方式、转场、"
            "画面来源、字幕、B-roll 需求、标记。",
        )
    missing = [name for name in REQUIRED_COLUMNS if name not in headers]
    if missing:
        raise ShotlistError(header_line_no, f"缺少必需列：{'、'.join(missing)}。")
    present_extended = [name for name in EXTENDED_COLUMNS if name in headers]
    if present_extended and len(present_extended) != len(EXTENDED_COLUMNS):
        missing_extended = [name for name in EXTENDED_COLUMNS if name not in headers]
        raise ShotlistError(
            header_line_no,
            "扩展列需要同时出现：画面来源、字幕、B-roll 需求。"
            f"缺少：{'、'.join(missing_extended)}。",
        )

    separator_line_no = header_index + 2
    separator_cells = _split_table_row(lines[header_index + 1])
    if len(separator_cells) != len(headers):
        raise ShotlistError(
            separator_line_no,
            f"分隔行的列数是 {len(separator_cells)}，表头有 {len(headers)} 列。",
        )

    title: str | None = None
    for line in lines[:header_index]:
        heading = HEADING_RE.match(line)
        if heading:
            candidate = heading.group(1).strip()
            if candidate:
                title = candidate
                break

    column_index = {name: idx for idx, name in enumerate(headers)}
    extended = all(name in column_index for name in EXTENDED_COLUMNS)
    shots: list[Shot] = []
    data_index = header_index + 2
    while data_index < len(lines):
        raw = lines[data_index]
        line_no = data_index + 1
        if not raw.strip() or "|" not in raw:
            break
        cells = _split_table_row(raw)
        if len(cells) != len(headers):
            raise ShotlistError(
                line_no,
                f"列数不符，期望 {len(headers)} 列，实际 {len(cells)} 列。单元格里的竖线请写成 \\|。",
            )

        time_cell = cells[column_index["时间"]]
        voice_cell = cells[column_index["口播"]]
        visual = cells[column_index["画面"]]
        presentation = cells[column_index["呈现方式"]]
        transition = cells[column_index["转场"]]
        marker_cell = cells[column_index["标记"]] if "标记" in column_index else ""
        screen_source = cells[column_index["画面来源"]] if extended else None
        subtitle = cells[column_index["字幕"]] if extended else None
        broll_need = cells[column_index["B-roll 需求"]] if extended else None

        time_match = TIME_RANGE_RE.match(time_cell)
        if not time_match:
            raise ShotlistError(
                line_no,
                f"「时间」格式不对：「{time_cell or '空'}」。请写成 0:00-0:05 或 0:00:00-0:00:05。",
            )
        try:
            start = parse_timestamp(time_match.group(1))
            end = parse_timestamp(time_match.group(2))
        except ValueError as exc:
            raise ShotlistError(
                line_no,
                f"「时间」无法解析：「{time_cell}」。分钟和秒用两位数字，秒数要小于 60。",
            ) from exc
        if end <= start:
            raise ShotlistError(
                line_no,
                f"结束时间 {time_match.group(2)} 必须晚于开始时间 {time_match.group(1)}。",
            )
        if not shots:
            if start != 0:
                raise ShotlistError(
                    line_no,
                    f"首个镜头必须从 0:00 开始，当前从 {time_match.group(1)} 开始。",
                )
        else:
            previous = shots[-1]
            if start < previous.end_seconds:
                raise ShotlistError(
                    line_no,
                    f"开始时间 {time_match.group(1)} 早于上一镜头结束时间 {_format_timestamp(previous.end_seconds)}，时间不能重叠。",
                )
            if start > previous.end_seconds:
                gap = start - previous.end_seconds
                raise ShotlistError(
                    line_no,
                    f"开始时间 {time_match.group(1)} 晚于上一镜头结束时间 {_format_timestamp(previous.end_seconds)}，中间空了 {gap} 秒。",
                )

        if not voice_cell:
            raise ShotlistError(line_no, "「口播」不能为空。")
        raw_voice_lines = BR_RE.split(voice_cell)
        voice_lines: list[str] = []
        for part in raw_voice_lines:
            clean = part.strip()
            if not clean:
                raise ShotlistError(line_no, "「口播」中有空行，请删掉多余的 <br>。")
            if clean in (CUE_IMAGE, CUE_BREAK):
                raise ShotlistError(
                    line_no,
                    f"「口播」里不能直接写「{clean}」，配图和分段请用「标记」列。",
                )
            voice_lines.append(clean)

        for label, value in (("画面", visual), ("呈现方式", presentation), ("转场", transition)):
            if not value:
                raise ShotlistError(line_no, f"「{label}」不能为空。")
        if extended:
            for label, value in (
                ("画面来源", screen_source),
                ("字幕", subtitle),
                ("B-roll 需求", broll_need),
            ):
                if not value:
                    raise ShotlistError(
                        line_no,
                        f"「{label}」不能为空；不需要字幕或 B-roll 时写「无」。",
                    )

        wants_image, wants_break = _parse_markers(marker_cell, line_no)
        shots.append(
            Shot(
                line_no=line_no,
                start_seconds=start,
                end_seconds=end,
                voice_lines=voice_lines,
                visual=visual,
                presentation=presentation,
                transition=transition,
                wants_image=wants_image,
                wants_break=wants_break,
                screen_source=screen_source,
                subtitle=subtitle,
                broll_need=broll_need,
            )
        )
        data_index += 1

    if not shots:
        raise ShotlistError(header_line_no, "分镜表没有镜头行。")

    return Shotlist(title=title, shots=shots)


def _render_script(shots: Sequence[Shot]) -> str:
    output: list[str] = []
    for index, shot in enumerate(shots):
        output.extend(shot.voice_lines)
        if shot.wants_image:
            output.append(CUE_IMAGE)
        if shot.wants_break and index < len(shots) - 1:
            if not output or output[-1] != CUE_BREAK:
                output.append(CUE_BREAK)
    return "\n".join(output) + "\n"


def _build_ref_sources(urls: Sequence[str]) -> list[dict[str, str]]:
    unique: list[str] = []
    for raw in urls:
        url = raw.strip()
        if not url:
            raise InputError("--ref 不能是空字符串。")
        if not URL_RE.match(url):
            raise InputError(f"--ref 需要 http 或 https 开头的 URL：{raw}")
        if url not in unique:
            unique.append(url)

    used_ids: set[str] = set()
    sources: list[dict[str, str]] = []
    for url in unique:
        counter = 0
        while True:
            seed = url if counter == 0 else f"{url}#{counter}"
            digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:6]
            source_id = f"r{digest}"
            if source_id not in used_ids:
                break
            counter += 1
        used_ids.add(source_id)
        sources.append({"id": source_id, "kind": "url", "value": url})
    return sources


def _build_hints(shotlist: Shotlist, aspect: str, theme: str) -> list[str]:
    hints: list[str] = []
    if aspect not in COMMON_ASPECTS:
        hints.append(
            f"提示：aspect「{aspect}」不是常见取值 3:4 或 16:9，将按原值写入，请确认 SpaceCut 支持。"
        )
    if theme not in KNOWN_THEMES:
        hints.append(
            f"提示：theme「{theme}」不在已知取值内（{'、'.join(KNOWN_THEMES)}），"
            "将按原值写入，请确认当前 SpaceCut 版本支持。"
        )
    if shotlist.shots and shotlist.shots[0].screen_source is None:
        hints.append(
            "提示：分镜表未包含画面来源、字幕、B-roll 需求列；完整分镜请使用九列模板，"
            "方便下游直接取用字幕和 B-roll 需求。"
        )
    else:
        unknown: list[str] = []
        for shot in shotlist.shots:
            source = shot.screen_source or ""
            if source not in SCREEN_SOURCE_LABELS and source not in unknown:
                unknown.append(source)
        if unknown:
            quoted = "、".join(f"「{item}」" for item in unknown)
            hints.append(
                f"提示：画面来源 {quoted} 不在常用标签 真人口播、录屏、B-roll、截图 内，将按原值保留。"
            )
    return hints


def cmd_build(args: argparse.Namespace) -> int:
    shotlist_path = Path(args.shotlist).expanduser()
    text = read_text_file(shotlist_path, "分镜表")
    try:
        shotlist = parse_shotlist(text)
    except ShotlistError as exc:
        raise InputError(f"分镜表解析失败。{exc}") from exc

    if args.title is not None:
        title = args.title.strip()
        if not title:
            raise InputError("--title 不能为空。")
    else:
        title = shotlist.title or DEFAULT_TITLE

    aspect = (args.aspect or "").strip()
    if not aspect or not ASPECT_RE.match(aspect):
        raise InputError(f"--aspect 需要写成「宽:高」的整数比例，例如 3:4 或 16:9，当前为：{args.aspect!r}")
    theme = (args.theme or "").strip()
    if not theme:
        raise InputError("--theme 不能为空。")
    voice = (args.voice or "").strip()
    if not voice:
        raise InputError("--voice 不能为空。")

    ref_sources = _build_ref_sources(args.ref or [])
    out_dir = Path(args.out).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise InputError(f"输出路径不是目录：{out_dir}")

    script_content = _render_script(shotlist.shots)
    make_script = script_content.rstrip("\n")
    make_data = {
        "aspect": aspect,
        "avatar": False,
        "kind": "demo",
        "optimize": "agent",
        "refSources": ref_sources,
        "script": make_script,
        "theme": theme,
        "title": title,
        "voice": voice,
    }
    make_text = json.dumps(make_data, ensure_ascii=False, indent=2) + "\n"
    script_path = out_dir / "script.txt"
    make_path = out_dir / "make.json"

    script_chars, script_seconds = script_stats(script_content)
    script_summary = (
        f"{_line_count(script_content)} 行，{script_chars} 字，约 {format_seconds(script_seconds)} 秒，"
        "UTF-8，LF 换行"
    )
    make_summary = (
        f"JSON 对象，{len(make_data)} 个字段，{len(make_text.encode('utf-8'))} 字节，"
        "UTF-8，LF 换行；script 与 script.txt 一致"
    )
    impact_script = "新建或覆盖交接口播稿；不修改 SpaceCut 工程，也不写全局提词稿。文件已存在时先备份。"
    impact_make = "新建或覆盖交接元数据；script 字段与 script.txt 使用同一正文。文件已存在时先备份。"

    old_script = _read_raw_if_exists(script_path, "输出文件 script.txt")
    old_make = _read_raw_if_exists(make_path, "输出文件 make.json")
    hints = _build_hints(shotlist, aspect, theme)

    if not args.apply:
        print("写入方案（尚未写入任何文件）")
        print(f"目标目录：{out_dir}")
        print(
            _plan_block(
                1,
                2,
                script_path,
                "script",
                old_script,
                script_content,
                script_summary,
                impact_script,
            )
        )
        print(
            _plan_block(
                2,
                2,
                make_path,
                "json",
                old_make,
                make_text,
                make_summary,
                impact_make,
            )
        )
        print("确认方法：把方案给用户看，用户明确回复「确认执行」后，再运行同一命令并加 --apply。")
        print("未写入任何文件。")
        for hint in hints:
            print(hint)
        return 2

    backups: dict[Path, Path | None] = {}
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        for path in (script_path, make_path):
            backups[path] = _backup_file(path) if path.exists() else None
        atomic_write_text(script_path, script_content)
        atomic_write_text(make_path, make_text)

        read_script = script_path.read_bytes().decode("utf-8-sig")
        read_make_text = make_path.read_bytes().decode("utf-8-sig")
        if read_script != script_content:
            raise ReadbackError("script.txt 回读内容与预期不一致")
        if read_make_text != make_text:
            raise ReadbackError("make.json 回读内容与预期不一致")
        read_make = json.loads(read_make_text)
        if read_make != make_data:
            raise ReadbackError("make.json 回读结构与预期不一致")
        mismatch = _compare_scripts(read_script, read_make["script"])
        if mismatch:
            raise ReadbackError(f"script.txt 与 make.json 不一致：{mismatch}")
        if "\r" in read_script or not read_script.endswith("\n"):
            raise ReadbackError("script.txt 不是 UTF-8 的 LF 换行格式")
        read_chars, read_seconds = script_stats(read_script)
        read_lines = _line_count(read_script)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ReadbackError) as exc:
        problems = _restore_files(backups)
        if not backups:
            rollback_note = "尚未产生可回滚的写入。"
        elif not problems:
            rollback_note = "已回滚到改动前的状态。"
        else:
            rollback_note = f"回滚未完全成功：{'；'.join(problems)}"
        raise RuntimeFailure(f"写入交接文件失败：{exc}。{rollback_note}") from exc

    print("已写入交接文件：")
    print(f"- {script_path}")
    print(f"- {make_path}")
    print("备份：")
    if any(backup is not None for backup in backups.values()):
        for path, backup in backups.items():
            if backup is not None:
                print(f"- {backup}（{path.name} 原文件）")
    else:
        print("- 无（两个文件都是新建）")
    print(
        f"回读校验：通过（script.txt：{read_lines} 行，{read_chars} 字，"
        f"约 {format_seconds(read_seconds)} 秒，UTF-8，LF 换行，格式正常；"
        f"make.json：{len(read_make)} 个字段，合法 JSON，script 与 script.txt 一致）"
    )
    print("回滚方法：")
    for command in _rollback_commands(backups):
        print(f"  {command}")
    total_seconds = shotlist.shots[-1].end_seconds
    print(
        f"镜头：{len(shotlist.shots)} 个，分镜总时长：{total_seconds} 秒，"
        f"口播：{read_chars} 字，约 {format_seconds(read_seconds)} 秒（按 SpaceCut 规则）"
    )
    for hint in hints:
        print(hint)
    return 0


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


def _is_non_empty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _compare_scripts(script_text: str, make_script: str) -> str | None:
    left = normalize_newlines(script_text).rstrip("\n")
    right = normalize_newlines(make_script).rstrip("\n")
    if left == right:
        return None
    left_lines = left.split("\n")
    right_lines = right.split("\n")
    max_lines = max(len(left_lines), len(right_lines))
    for index in range(max_lines):
        a = left_lines[index] if index < len(left_lines) else None
        b = right_lines[index] if index < len(right_lines) else None
        if a != b:
            if a is None:
                return f"script.txt 比 make.json 多出第 {index + 1} 行。"
            if b is None:
                return f"make.json 比 script.txt 多出第 {index + 1} 行。"
            return f"第 {index + 1} 行内容不一致。"
    return "文本不一致。"


def cmd_validate(args: argparse.Namespace) -> int:
    directory = Path(args.dir).expanduser()
    if not directory.exists():
        raise InputError(f"找不到交接目录：{directory}")
    if not directory.is_dir():
        raise InputError(f"交接路径不是目录：{directory}")

    errors: list[str] = []
    warnings: list[str] = []
    script_path = directory / "script.txt"
    make_path = directory / "make.json"
    script_text: str | None = None
    make_data: object | None = None
    make_parsed = False

    if not script_path.is_file():
        errors.append(f"缺少文件：{script_path.name}")
    else:
        try:
            script_text = script_path.read_bytes().decode("utf-8-sig")
        except UnicodeDecodeError:
            errors.append("script.txt 不是有效的 UTF-8 文本。")
        except OSError as exc:
            errors.append(f"无法读取 script.txt：{exc.strerror or exc}")

    if not make_path.is_file():
        errors.append(f"缺少文件：{make_path.name}")
    else:
        try:
            raw = make_path.read_bytes().decode("utf-8-sig")
            make_data = json.loads(raw)
            make_parsed = True
        except UnicodeDecodeError:
            errors.append("make.json 不是有效的 UTF-8 文本。")
        except json.JSONDecodeError as exc:
            errors.append(f"make.json 不是合法 JSON：第 {exc.lineno} 行第 {exc.colno} 列，{exc.msg}。")
        except OSError as exc:
            errors.append(f"无法读取 make.json：{exc.strerror or exc}")

    if script_text is not None and not script_text.strip():
        errors.append("script.txt 没有口播内容。")

    if make_parsed and not isinstance(make_data, dict):
        errors.append("make.json 顶层必须是 JSON 对象。")
        make_data = None

    if isinstance(make_data, dict):
        data: dict[str, object] = make_data
        missing = [field for field in REQUIRED_MAKE_FIELDS if field not in data]
        if missing:
            errors.append(f"make.json 缺少字段：{'、'.join(missing)}。")
        extra = sorted(set(data) - set(REQUIRED_MAKE_FIELDS))
        if extra:
            warnings.append(f"make.json 含未约定字段：{'、'.join(extra)}。")

        if "aspect" in data:
            aspect = data["aspect"]
            if not _is_non_empty_str(aspect):
                errors.append("aspect 必须是非空字符串。")
            elif not ASPECT_RE.match(aspect.strip()):
                errors.append(f"aspect 必须是「宽:高」形式的整数比例，当前为：{aspect!r}。")
            elif aspect.strip() not in COMMON_ASPECTS:
                warnings.append(f"aspect「{aspect}」不是常见取值 3:4 或 16:9，请确认 SpaceCut 支持。")

        if "avatar" in data and not isinstance(data["avatar"], bool):
            errors.append("avatar 必须是 true 或 false。")

        for field in ("kind", "optimize", "voice"):
            if field in data and not _is_non_empty_str(data[field]):
                errors.append(f"{field} 必须是非空字符串。")

        if "theme" in data:
            theme = data["theme"]
            if not _is_non_empty_str(theme):
                errors.append("theme 必须是非空字符串。")
            elif theme.strip() not in KNOWN_THEMES:
                warnings.append(
                    f"theme「{theme}」不在已知取值内（{'、'.join(KNOWN_THEMES)}），"
                    "仍视为合法，请确认当前 SpaceCut 版本支持。"
                )

        if "title" in data and not _is_non_empty_str(data["title"]):
            errors.append("title 必须是非空字符串。")

        if "script" in data:
            make_script = data["script"]
            if not _is_non_empty_str(make_script):
                errors.append("script 必须是非空字符串。")
            elif script_text is not None and script_text.strip():
                difference = _compare_scripts(script_text, make_script)
                if difference:
                    errors.append(f"script.txt 与 make.json 的 script 不一致：{difference}")

        if "refSources" in data:
            sources = data["refSources"]
            if not isinstance(sources, list):
                errors.append("refSources 必须是数组。")
            else:
                seen_ids: set[str] = set()
                for index, item in enumerate(sources):
                    prefix = f"refSources[{index}]"
                    if not isinstance(item, dict):
                        errors.append(f"{prefix} 必须是对象。")
                        continue
                    for key in ("id", "kind", "value"):
                        if key not in item:
                            errors.append(f"{prefix} 缺少字段 {key}。")
                        elif not _is_non_empty_str(item[key]):
                            errors.append(f"{prefix}.{key} 必须是非空字符串。")
                    source_id = item.get("id")
                    if _is_non_empty_str(source_id):
                        if source_id in seen_ids:
                            errors.append(f"{prefix}.id 重复：{source_id}。")
                        seen_ids.add(source_id)
                    if item.get("kind") == "url" and _is_non_empty_str(item.get("value")):
                        value = item["value"].strip()
                        if not URL_RE.match(value):
                            errors.append(f"{prefix}.value 不是 http 或 https 开头的 URL：{value!r}。")

    if script_text is not None and "[待补" in script_text:
        warnings.append("script.txt 仍含 [待补] 占位，交接前需要补全事实并重新生成。")

    if errors:
        print(f"校验失败：{directory}")
        print("问题：")
        for error in errors:
            print(f"  - {error}")
        if warnings:
            print("提示：")
            for warning in warnings:
                print(f"  - {warning}")
        print(f"共 {len(errors)} 个问题，{len(warnings)} 条提示。")
        return 1

    print(f"校验通过：{directory}")
    if warnings:
        print("提示：")
        for warning in warnings:
            print(f"  - {warning}")
    return 0


# ---------------------------------------------------------------------------
# teleprompter
# ---------------------------------------------------------------------------


def default_teleprompter_path() -> Path:
    return Path.home() / "Movies" / "SpaceCut" / "脚本" / "当前脚本.md"


def _normalize_prompt_content(text: str) -> str:
    normalized = normalize_newlines(text)
    if not normalized.endswith("\n"):
        normalized += "\n"
    return normalized


def cmd_teleprompter(args: argparse.Namespace) -> int:
    source = Path(args.script).expanduser()
    raw = read_text_file(source, "口播稿")
    content = _normalize_prompt_content(raw)
    if not content.strip():
        raise InputError(f"口播稿为空，拒绝写入提词稿：{source}")

    target_explicit = args.target is not None
    if args.apply and not target_explicit:
        raise InputError(
            "--apply 必须同时用 --target 明确指定写入文件，不能使用默认目标。"
            "请先列出候选目标，让用户明确指定要写哪一个。"
        )
    if target_explicit:
        if not args.target.strip():
            raise InputError("--target 不能为空。")
        target = Path(args.target).expanduser()
    else:
        target = default_teleprompter_path()

    old_bytes = _read_raw_if_exists(target, "提词稿目标")
    content_chars, content_seconds = script_stats(content)
    content_summary = (
        f"{_line_count(content)} 行，{content_chars} 字，约 {format_seconds(content_seconds)} 秒，"
        "UTF-8，LF 换行，保证末尾有换行"
    )
    impact = (
        "写入用户明确指定的脚本文件；不修改 SpaceCut App 资源，不改工程内其他文件。"
        "如果目标是全局当前脚本.md，脚本窗口每秒检测刷新，录制时脚本窗口可见会另存到工程内 script.md。"
        "文件已存在时先备份。"
    )

    if not args.apply:
        print("写入方案（尚未写入任何文件）")
        print(f"来源文件：{source}")
        if not target_explicit:
            print(f"提示：未用 --target 指定目标，下面只读预览候选目标：{target}")
            print(
                "候选目标：全局脚本 ~/Movies/SpaceCut/脚本/当前脚本.md；"
                "风格文件 ~/Movies/SpaceCut/脚本/风格/<风格名>.md；"
                "工程内 script.md；AI 制作草稿目录 ~/Movies/SpaceCut/AI 制作/<时间>/ 下的 script.txt。"
            )
            print(
                "写入前必须先让用户明确指定写哪一个，不能默认选第一个。"
                "执行时 --apply 必须带 --target。"
                "风格文件只在用户明确要求修改风格时写，并按同样五步确认。"
            )
        print(_plan_block(1, 1, target, "script", old_bytes, content, content_summary, impact))
        print("确认方法：把方案给用户看，用户明确回复「确认执行」后，再运行同一命令，并加上 --target 和 --apply。")
        print("未写入任何文件。")
        return 2

    backups: dict[Path, Path | None] = {target: None}
    try:
        if old_bytes is not None:
            backups[target] = _backup_file(target)
        atomic_write_text(target, content)
        readback = target.read_bytes().decode("utf-8-sig")
        if readback != content:
            raise ReadbackError("目标文件回读内容与预期不一致")
        if "\r" in readback or not readback.endswith("\n") or not readback.strip():
            raise ReadbackError("目标文件不是 UTF-8 的 LF 换行格式，或内容为空")
        read_chars, read_seconds = script_stats(readback)
        read_lines = _line_count(readback)
    except (OSError, UnicodeDecodeError, ReadbackError) as exc:
        problems = _restore_files(backups)
        if old_bytes is None and not target.exists() and not problems:
            rollback_note = "尚未产生可回滚的写入。"
        elif not problems:
            rollback_note = "已回滚到改动前的状态。"
        else:
            rollback_note = f"回滚未完全成功：{'；'.join(problems)}"
        raise RuntimeFailure(f"写入提词稿失败：{exc}。{rollback_note}") from exc

    print(f"已写入：{target}")
    backup = backups[target]
    if backup is not None:
        print(f"原文件已备份：{backup}")
    else:
        print("原文件不存在，无需备份。")
    print(
        f"回读校验：通过（{read_lines} 行，{read_chars} 字，约 {format_seconds(read_seconds)} 秒，"
        "UTF-8，LF 换行，格式正常）"
    )
    print("回滚方法：")
    for command in _rollback_commands(backups):
        print(f"  {command}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="script_tool.py",
        description="SpaceCut 口播脚本工具：估算、检查、生成交接文件、校验与提词稿预览。",
    )
    sub = parser.add_subparsers(dest="command", metavar="子命令")

    p_estimate = sub.add_parser("estimate", help="估算字数、约读秒数和分段时长")
    p_estimate.add_argument("script", help="口播稿路径（.txt 或 .md）")
    p_estimate.add_argument("--rate", type=float, default=DEFAULT_RATE, help="自定义语速，字/秒，默认 4.0")
    p_estimate.add_argument("--target", type=float, default=None, help="目标时长，秒")
    p_estimate.set_defaults(func=cmd_estimate)

    p_lint = sub.add_parser("lint", help="检查句长、AI 腔和格式问题")
    p_lint.add_argument("script", help="口播稿路径（.txt 或 .md）")
    p_lint.add_argument("--style", default=None, help="风格文件路径，读取其中的句长数字约束")
    p_lint.add_argument("--json", action="store_true", help="输出 JSON")
    p_lint.set_defaults(func=cmd_lint)

    p_build = sub.add_parser("build", help="预览或写入交接文件（默认只出写入方案）")
    p_build.add_argument("shotlist", help="分镜表 Markdown 路径")
    p_build.add_argument("--out", required=True, help="交接文件输出目录")
    p_build.add_argument("--title", default=None, help="视频标题，默认取分镜表的一级标题")
    p_build.add_argument("--aspect", default="3:4", help="画幅，默认 3:4")
    p_build.add_argument("--theme", default="whiteboard", help="主题，默认 whiteboard")
    p_build.add_argument("--voice", default="Dylan", help="音色，默认 Dylan")
    p_build.add_argument("--ref", nargs="+", action="extend", default=[], metavar="URL", help="来源 URL，可重复或一次写多个")
    p_build.add_argument("--apply", action="store_true", help="用户确认后再加：真正写入，先备份并回读校验；不加只输出方案")
    p_build.set_defaults(func=cmd_build)

    p_validate = sub.add_parser("validate", help="检查交接文件是否齐全、合法且一致")
    p_validate.add_argument("dir", help="包含 script.txt 和 make.json 的目录")
    p_validate.set_defaults(func=cmd_validate)

    p_tele = sub.add_parser("teleprompter", help="预览或写入提词稿（默认只出写入方案）")
    p_tele.add_argument("script", help="要写入的口播稿路径")
    p_tele.add_argument("--apply", action="store_true", help="用户确认后再加：真正写入；必须同时用 --target 明确指定目标")
    p_tele.add_argument("--target", default=None, help="写入目标路径；--apply 时必填，预览时省略只读预览全局候选")
    p_tele.set_defaults(func=cmd_teleprompter)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except InputError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except RuntimeFailure as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
