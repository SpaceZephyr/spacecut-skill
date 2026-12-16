#!/usr/bin/env python3
"""测试辅助：合成词级数据、临时工程目录。不依赖真实工程和 SpaceCut App。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import ed_model  # noqa: E402


def tmp_dir() -> Path:
    """临时目录；设置 SPACECUT_EDIT_TMP 时放到指定目录下，便于统一清理。"""
    base = os.environ.get("SPACECUT_EDIT_TMP")
    if base:
        Path(base).mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="case-", dir=base))
    return Path(tempfile.mkdtemp(prefix="spacecut-edit-test-"))


def cleanup_dir(p: Path) -> None:
    shutil.rmtree(p, ignore_errors=True)


def W(t: float, text: str, p: str = "") -> dict:
    d: dict = {"t": float(t), "text": text}
    if p:
        d["p"] = p
    return d


def P(start: float, end: float, words: list[dict], pid: str = "p1") -> dict:
    return {"id": pid, "start": float(start), "end": float(end), "words": words}


def make_words(phrases: list[dict], rules: dict | None = None):
    rules = rules or ed_model.load_rules()
    analysis = {"version": 2, "duration": 0.0, "phrases": phrases}
    return ed_model.parse_words(analysis, rules), rules


def seq_phrase(tokens: list[str], start: float = 0.0, step: float = 0.2, puncts: dict[int, str] | None = None,
               phrase_end: float | None = None, pid: str = "p1",
               extra_gaps: dict[int, float] | None = None) -> dict:
    """把一串词均匀排开成短语。extra_gaps[i] 表示在第 i 个词前额外加停顿。"""
    puncts = puncts or {}
    extra_gaps = extra_gaps or {}
    t = float(start)
    words = []
    for i, tok in enumerate(tokens):
        if i > 0:
            t += extra_gaps.get(i, 0.0)
        words.append(W(round(t, 4), tok, puncts.get(i, "")))
        t += step
    end = phrase_end if phrase_end is not None else round(t - (step - 0.18), 4)
    return P(start, end, words, pid)


def write_project(root: Path, project: dict, analysis: dict | None) -> Path:
    """在 root 下创建工程目录与 project.json / autocut/analysis.json。"""
    pdir = root / "demo.srproj"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "project.json").write_text(json.dumps(project, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    if analysis is not None:
        (pdir / "autocut").mkdir(parents=True, exist_ok=True)
        (pdir / "autocut" / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
    return pdir


def base_project(duration: float = 10.0, speed: float = 1.0, cuts: list[dict] | None = None,
                 auto_cuts: list[dict] | None = None, from_words: bool = True,
                 splits: list[float] | None = None, cues: list[dict] | None = None) -> dict:
    return {
        "version": 1,
        "name": "测试工程",
        "created": "2026-12-16T00:00:00Z",
        "duration": duration,
        "media": {"screen": "media/screen.mov", "mic": "media/mic.m4a", "screenWidth": 1920, "screenHeight": 1080},
        "cuts": cuts or [],
        "splits": splits or [],
        "speed": speed,
        "subtitles": {
            "visible": True,
            "cues": cues or [{"id": "aaaaaaaa", "start": 0.5, "end": 1.5, "text": "测试字幕"}],
            "fromWords": from_words,
            "size": 0.036,
            "color": "#FFE14A",
            "stroke": "#141414",
            "effect": "stroke",
            "color2": "",
            "position": "bottom",
            "cx": 0.5,
            "cy": 0.88,
        },
        "autoCuts": auto_cuts or [],
        "keepMe": {"note": "写入时必须原样保留"},
    }
