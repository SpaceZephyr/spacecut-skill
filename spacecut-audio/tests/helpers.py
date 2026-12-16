#!/usr/bin/env python3
"""测试公共工具：加载脚本模块，构造合成工程，调用命令行入口。"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import au_apply as A  # noqa: E402
import au_mix as X  # noqa: E402
import au_model as M  # noqa: E402
import au_plan as P  # noqa: E402
import au_tts as T  # noqa: E402
import audio_tool as CLI  # noqa: E402

RULES = M.load_rules()


def make_project(
    root: Path,
    *,
    name: str = "2026-01-02-030405.srproj",
    with_audio: bool = True,
    music: dict | None = None,
    media: dict | None = None,
    duration: float = 12.0,
    voice: bool = True,
    create_media_files: bool = True,
) -> Path:
    pdir = root / name
    (pdir / "media").mkdir(parents=True, exist_ok=True)
    media_spec: dict = {"screen": "media/screen.mov", "screenWidth": 1920, "screenHeight": 1080}
    if voice:
        media_spec["mic"] = "media/mic.m4a"
    if media:
        media_spec.update(media)
    data = {
        "version": 1,
        "name": "合成测试工程",
        "duration": duration,
        "media": media_spec,
        "music": music if music is not None else {"track": "calm", "volume": 0.2, "fade": True},
    }
    if with_audio:
        data["audio"] = {
            "mic": {"gain": 0.0, "splits": [], "parts": []},
            "system": {"gain": 0.0, "splits": [], "parts": []},
        }
        data["tracks"] = {"screen": True, "zoom": True, "camera": True, "mic": True, "system": True}
    if create_media_files:
        if media_spec.get("screen"):
            (pdir / "media" / "screen.mov").write_bytes(b"fake screen")
        if media_spec.get("mic"):
            (pdir / "media" / "mic.m4a").write_bytes(b"fake mic")
    (pdir / "project.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return pdir


def read_project(pdir: Path) -> dict:
    return json.loads((pdir / "project.json").read_text(encoding="utf-8"))


def write_project(pdir: Path, data: dict) -> None:
    (pdir / "project.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def build_plan(pdir: Path, **kwargs) -> dict:
    data = M.load_project_json(pdir)
    return P.build_plan(pdir, data, RULES, **kwargs)


def write_plan(plan: dict, data_dir: Path) -> Path:
    return P.write_plan_file(plan, data_dir)


def call_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = CLI.main(argv)
    return code, out.getvalue(), err.getvalue()
