#!/usr/bin/env python3
"""单元测试辅助：构造临时工程与可控的 SpaceCut 假可执行文件，不依赖真实工程和 App。"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SKILL = TESTS.parent
SCRIPTS = SKILL / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import br_model as M


def make_stub_fail(tmp: Path) -> Path:
    """假 SpaceCut：存在但退出 1，强迫 guide 走本地回退。"""

    p = tmp / "fake-spacecut-fail"
    p.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


def make_stub_guide(tmp: Path, guide_text: str) -> Path:
    p = tmp / "fake-spacecut-guide"
    body = "#!/bin/sh\ncat <<'EOF_GUIDE'\n" + guide_text + "\nEOF_GUIDE\n"
    p.write_text(body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


def default_cues() -> list[dict]:
    return [
        {"id": "AAA00001", "start": 4.3, "end": 6.88, "text": "优化一下现在的见面风"},
        {"id": "AAA00002", "start": 8.19, "end": 10.23, "text": "改成notion的设计形式"},
        {"id": "AAA00003", "start": 10.46, "end": 12.71, "text": "并且推送到github仓库"},
    ]


def long_cues() -> list[dict]:
    """约 55 秒的工程，10 个意群，供全屏多层规划使用。"""

    texts = [
        "第一步先把整个流程拆开",
        "很多人卡在工具连接这一步",
        "现在用统一入口把任务路由出去",
        "数据增长三倍效率也更高",
        "对比以前手动搬运的做法",
        "最关键的是自动化脚本准时运行",
        "结果每周省下五个小时",
        "注意权限和隐私风险要锁住",
        "最后把方案发布到仓库",
        "这套方法可以反复复用",
    ]
    cues = []
    for i, t in enumerate(texts):
        start = 2.0 + i * 5.0
        cues.append({"id": f"BBB{i:05d}", "start": start, "end": start + 3.4, "text": t})
    return cues


def make_project(
    root: Path,
    name: str = "2026-01-01-000000.srproj",
    *,
    duration: float = 14.0,
    cues: list[dict] | None = None,
    aspect: str = "3:4",
    with_camera: bool = True,
    broll: dict | None = None,
    overlay: dict | None = None,
    title: str = "测试口播工程",
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    pdir = root / name
    pdir.mkdir(parents=True, exist_ok=True)
    media = {"mic": "media/mic.m4a", "screen": None, "screenWidth": 1920, "screenHeight": 1080}
    if with_camera:
        media["camera"] = "media/camera.mov"
    data = {
        "autoCuts": [],
        "broll": broll if broll is not None else {"visible": True, "theme": "notebook", "segments": [], "sfx": True, "refSources": []},
        "canvas": {"aspect": aspect, "background": "grad:aurora", "fit": "fit", "padding": 0, "radius": 0.018},
        "created": "2026-01-01T00:00:00Z",
        "cuts": [{"start": 0, "end": duration}],
        "duration": duration,
        "faceSegments": [],
        "media": media,
        "name": title,
        "speed": 1,
        "splits": [],
        "subtitles": {
            "color": "#FFE14A",
            "cues": list(default_cues() if cues is None else cues),
            "fromWords": True,
            "position": "bottom",
            "size": 0.036,
            "stroke": "#141414",
            "visible": True,
        },
        "version": 1,
    }
    if overlay is not None:
        data["overlay"] = overlay
    (pdir / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return pdir


def build_plan_for(
    pdir: Path,
    tmp: Path,
    *,
    platform: str = "bilibili",
    layer: str = "cover",
    stub: Path | None = None,
    **kwargs,
) -> dict:
    stub = stub or make_stub_fail(tmp)
    return build_plan_fn(pdir, platform=platform, layer=layer, spacecut_bin=str(stub), **kwargs)


def build_plan_fn(pdir: Path, **kwargs) -> dict:
    import br_plan as P
    return P.build_plan(project_dir=str(pdir), **kwargs)


def env_for_cli(stub: Path, data_dir: Path, extra: dict | None = None) -> dict:
    env = dict(os.environ)
    env["SPACECUT_BIN"] = str(stub)
    env["SPACECUT_SKILLS_HOME"] = str(data_dir)
    env.pop("SPACECUT_ROOT", None)
    if extra:
        env.update(extra)
    return env
