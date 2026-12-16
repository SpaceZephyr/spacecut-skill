"""测试工厂与公共辅助，不依赖真实工程、ffmpeg、SpaceCut App。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cv_model  # noqa: E402


def make_project(tmp_path: Path, name: str = "demo", duration: float = 20.0,
                 cuts=None, speed: float = 1.0, aspect: str = "3:4",
                 screen=(1920, 1080), cover=None, extra=None) -> Path:
    d = Path(tmp_path) / "{}.srproj".format(name)
    d.mkdir(parents=True, exist_ok=True)
    data = {
        "version": 1,
        "name": name,
        "created": "2026-12-16T00:00:00Z",
        "duration": duration,
        "media": {"screen": "media/screen.mov", "mic": "media/mic.m4a",
                  "screenWidth": int(screen[0]), "screenHeight": int(screen[1])},
        "cuts": list(cuts or []),
        "splits": [],
        "speed": speed,
        "canvas": {"aspect": aspect, "background": "grad:aurora", "fit": "fit",
                   "padding": 0.0, "radius": 0.018},
        "camera": {"visible": True, "cx": 0.795, "cy": 0.845, "size": 0.34},
        "subtitles": {"visible": True, "cues": [], "size": 0.036, "color": "#FFE14A"},
    }
    if cover is not None:
        data["cover"] = cover
    if extra:
        data.update(extra)
    (d / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


def write_plan(path: Path, project_dir: Path, project: dict, rules: dict, **kwargs) -> tuple:
    import cv_plan
    plan, issues = cv_plan.generate_plan(Path(project_dir), project, rules, **kwargs)
    Path(path).write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return plan, issues


def line(text: str, conf: float = 0.9, box=(0.15, 0.15, 0.7, 0.1)) -> dict:
    return {"text": text, "conf": conf, "box": list(box)}


def probe(lines=None, thumb_lines=None, width: int = 1080, height: int = 1440,
          tw: int = 200, th: int = 267) -> dict:
    return {
        "file": "cover.png",
        "width": width,
        "height": height,
        "lines": list(lines or []),
        "thumbnail": {"width": tw, "height": th, "lines": list(thumb_lines or [])},
        "error": None,
    }


def rules() -> dict:
    return cv_model.load_rules()
