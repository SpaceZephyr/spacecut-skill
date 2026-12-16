#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输入解析：把命令行给的文本、脚本文件或 SpaceCut 工程变成引擎能吃的 Document。

支持的口播脚本来源：
  .md / .txt   纯文本，按每秒 4.0 字估时间
  .srt / .vtt  字幕文件，用真实时间
  .json        SpaceCut 的 autocut/analysis.json，或 project.json，或裸的 cues 数组
  工程目录      <工程>/script.md、autocut/analysis.json、project.json 的 subtitles.cues
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sc_engine import DEFAULT_CPS, Document, Line, estimate_seconds

TIME_SOURCE_LABEL = {
    "none": "没有脚本",
    "estimate": "按每秒 4.0 字估算",
    "srt": "字幕文件真实时间",
    "vtt": "字幕文件真实时间",
    "analysis": "SpaceCut 词级时间",
    "cues": "SpaceCut 字幕时间",
}

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^\s*#{1,6}\s")
_TABLE = re.compile(r"^\s*\|")
_LIST = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)、]\s+)")
_QUOTE = re.compile(r"^\s*>\s?")
_TIME = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})"
)


class InputError(Exception):
    pass


# --------------------------------------------------------------------------- #
# 文本清洗
# --------------------------------------------------------------------------- #

def clean_script_lines(text: str) -> List[str]:
    """把 Markdown / 纯文本口播稿变成逐句文本，跳过不是台词的行。"""
    out: List[str] = []
    in_fence = False
    for raw in text.splitlines():
        line = raw.strip()
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not line:
            continue
        if line.startswith("<!--") or line.startswith("//"):
            continue
        if line == "图片" or line == "--" or line.startswith("-- "):
            continue
        if _HEADING.match(line) or _TABLE.match(line):
            continue
        line = _QUOTE.sub("", line)
        line = _LIST.sub("", line).strip()
        if not line:
            continue
        if not re.search(r"[0-9A-Za-z\u2e80-\u9fff]", line):
            continue
        out.append(line)
    return out


def estimate_lines(texts: List[str], cps: float = DEFAULT_CPS) -> List[Line]:
    lines: List[Line] = []
    t = 0.0
    for i, txt in enumerate(texts, start=1):
        dur = estimate_seconds(txt, cps)
        lines.append(Line("script", i, txt, t, t + dur))
        t += dur
    return lines


# --------------------------------------------------------------------------- #
# 字幕与工程
# --------------------------------------------------------------------------- #

def _to_seconds(h: Optional[str], m: str, s: str, ms: str) -> float:
    hours = int(h) if h else 0
    return hours * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_subtitles(text: str) -> List[Line]:
    """解析 SRT 或 VTT。"""
    lines: List[Line] = []
    block: List[str] = []

    def flush() -> None:
        nonlocal block
        if not block:
            return
        idx = len(lines) + 1
        time_line = None
        text_lines: List[str] = []
        for item in block:
            if time_line is None and _TIME.search(item):
                time_line = item
            elif time_line is not None:
                text_lines.append(item)
        if time_line:
            m = _TIME.search(time_line)
            start = _to_seconds(m.group(1), m.group(2), m.group(3), m.group(4))
            end = _to_seconds(m.group(5), m.group(6), m.group(7), m.group(8))
            body = _join_cjk(text_lines)
            if body:
                lines.append(Line("script", idx, body, start, end))
        block = []

    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.upper().startswith("WEBVTT") or stripped.startswith("NOTE"):
            continue
        if not stripped:
            flush()
            continue
        block.append(stripped)
    flush()
    return lines


def _join_cjk(parts: List[str]) -> str:
    out = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if out and re.search(r"[0-9A-Za-z]$", out) and re.match(r"[0-9A-Za-z]", part):
            out += " "
        out += part
    return out


def parse_analysis(data: Dict[str, Any]) -> List[Line]:
    """SpaceCut autocut/analysis.json：phrases 里带词级时间。"""
    phrases = data.get("phrases")
    if not isinstance(phrases, list):
        raise InputError("analysis.json 里没有 phrases 数组")
    lines: List[Line] = []
    for i, ph in enumerate(phrases, start=1):
        words = ph.get("words") or []
        text = ph.get("text")
        if not text:
            text = "".join(str(w.get("text", "")) for w in words)
        text = str(text).strip()
        if not text:
            continue
        start = ph.get("start")
        end = ph.get("end")
        if start is None and words:
            start = words[0].get("t")
        if end is None and words:
            end = words[-1].get("t")
            if end is not None:
                end = float(end) + 0.2
        lines.append(Line("script", i, text,
                          float(start) if start is not None else None,
                          float(end) if end is not None else None))
    return lines


def parse_cues(data: Any) -> List[Line]:
    cues = data
    if isinstance(data, dict):
        cues = (data.get("subtitles") or {}).get("cues")
        if cues is None:
            cues = data.get("cues")
    if not isinstance(cues, list):
        raise InputError("找不到 cues 数组")
    lines: List[Line] = []
    for i, cue in enumerate(cues, start=1):
        text = str(cue.get("text", "")).strip()
        if not text:
            continue
        start = cue.get("start")
        end = cue.get("end")
        lines.append(Line("script", i, text,
                          float(start) if start is not None else None,
                          float(end) if end is not None else None))
    return lines


def load_script_file(path: Path, cps: float = DEFAULT_CPS) -> Tuple[List[Line], str]:
    p = Path(path)
    if not p.exists():
        raise InputError("找不到脚本文件：%s" % p)
    suffix = p.suffix.lower()
    raw = p.read_text(encoding="utf-8-sig")
    if suffix in (".srt", ".vtt"):
        return parse_subtitles(raw), ("srt" if suffix == ".srt" else "vtt")
    if suffix == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InputError("脚本 JSON 不合法：%s（%s）" % (p, exc))
        if isinstance(data, dict) and "phrases" in data:
            return parse_analysis(data), "analysis"
        return parse_cues(data), "cues"
    return estimate_lines(clean_script_lines(raw), cps), "estimate"


def read_project(path: Path, source: str = "script",
                 cps: float = DEFAULT_CPS) -> Tuple[List[Line], str, Optional[float], List[str]]:
    """从 SpaceCut 工程目录取口播脚本。

    source=script     优先 <工程>/script.md，没有就用 project.json 的字幕
    source=analysis   autocut/analysis.json 的词级时间
    source=subtitles  project.json 的 subtitles.cues
    """
    d = Path(path)
    if not d.is_dir():
        raise InputError("工程目录不存在：%s" % d)
    notes: List[str] = []
    duration: Optional[float] = None
    project_file = d / "project.json"
    project: Dict[str, Any] = {}
    if project_file.exists():
        try:
            project = json.loads(project_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise InputError("project.json 不合法：%s（%s）" % (project_file, exc))
        if isinstance(project.get("duration"), (int, float)):
            duration = float(project["duration"])
    else:
        notes.append("工程目录里没有 project.json：%s" % d)

    if source == "analysis":
        f = d / "autocut" / "analysis.json"
        if not f.exists():
            raise InputError("工程里没有 autocut/analysis.json：%s" % f)
        data = json.loads(f.read_text(encoding="utf-8"))
        lines = parse_analysis(data)
        if duration is None and isinstance(data.get("duration"), (int, float)):
            duration = float(data["duration"])
        return lines, "analysis", duration, notes

    if source == "subtitles":
        if not project:
            raise InputError("工程里没有 project.json，取不到字幕：%s" % d)
        return parse_cues(project), "cues", duration, notes

    script_file = d / "script.md"
    if script_file.exists():
        lines, kind = load_script_file(script_file, cps)
        notes.append("脚本来源：%s" % script_file)
        return lines, kind, duration, notes
    if project:
        notes.append("工程里没有 script.md，改用 project.json 的字幕")
        return parse_cues(project), "cues", duration, notes
    raise InputError("工程里既没有 script.md 也没有 project.json：%s" % d)


# --------------------------------------------------------------------------- #
# 文本类输入
# --------------------------------------------------------------------------- #

def parse_tags(raw: str) -> List[str]:
    if not raw:
        return []
    parts = [p.strip() for p in re.split(r"[,，、#]+", raw) if p.strip()]
    if len(parts) == 1 and re.search(r"\s", parts[0]):
        parts = [p.strip() for p in re.split(r"\s+", parts[0]) if p.strip()]
    return parts


def read_text(path: Path) -> str:
    p = Path(path)
    if not p.exists():
        raise InputError("找不到文件：%s" % p)
    return p.read_text(encoding="utf-8-sig")


def build_document(
    platform: str,
    title: str = "",
    desc: str = "",
    tags: Optional[List[str]] = None,
    script_lines: Optional[List[Line]] = None,
    time_source: str = "none",
    duration: Optional[float] = None,
    coop: Optional[str] = None,
    notes: Optional[List[str]] = None,
) -> Document:
    return Document(
        platform=platform,
        title=title.strip(),
        desc=desc,
        tags=list(tags or []),
        script=list(script_lines or []),
        coop=coop,
        time_source=time_source,
        duration=duration,
        notes=list(notes or []),
    )
