#!/usr/bin/env python3
"""SpaceCut B-roll 工程模型：工程读写、画布布局、BrollSpec 校验、指南获取与文本清洗。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
RULES_PATH = SCRIPTS_DIR / "rules" / "broll_rules.json"
DEFAULT_SPACECUT_BIN = "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut"

EXIT_OK = 0
EXIT_WARN = 10
EXIT_FAIL = 20
EXIT_INPUT = 2
EXIT_ENV = 3

LAYERS = ("cover", "overlay")
LAYER_SRC = {"cover": "broll-src", "overlay": "overlay-src"}
LAYER_KEY = {"cover": "broll", "overlay": "overlay"}
LAYER_BEATS_FILE = {
    "cover": "broll-src/beats.user.mjs",
    "overlay": "overlay-src/beats.user.mjs",
}

# 与 SpaceCut Broll.themeInfo / Broll.forms / Refs 保持一致的固定枚举
REF_KINDS = ("folder", "file", "url")

EMOJI_RE = re.compile(
    "["
    "\U0001f000-\U0001faff"
    "\U00002600-\U000027bf"
    "\U00002b00-\U00002bff"
    "\U0000fe0f"
    "\U0000200d"
    "\U00002190-\U000021ff"
    "\U00002300-\U000023ff"
    "\U000025a0-\U000025ff"
    "\U00002900-\U0000297f"
    "]"
)
DASH_RE = re.compile(r"[\u2014\u2013]")


class InputError(Exception):
    """参数或输入错误，退出码 2。"""


class EnvError(Exception):
    """环境不满足，退出码 3。"""


class GateError(Exception):
    """质量门或写入校验失败，退出码 20。"""


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def load_rules() -> dict:
    try:
        data = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EnvError(f"规则文件无法读取：{RULES_PATH}（{exc}）") from exc
    return data


def resolve_data_dir(arg: str | None = None) -> Path:
    raw = arg or os.environ.get("SPACECUT_SKILLS_HOME") or "~/.spacecut-skills"
    path = Path(raw).expanduser().resolve()
    skill = SKILL_DIR.resolve()
    if path == skill or skill in path.parents:
        raise InputError("数据目录不能放在 Skill 目录里，请改用 --data-dir 或 SPACECUT_SKILLS_HOME")
    return path


def spacecut_root(root: str | Path | None = None) -> Path:
    if root:
        return Path(root).expanduser()
    env = os.environ.get("SPACECUT_ROOT")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Movies" / "SpaceCut"


def resolve_project(project_arg: str | Path | None) -> Path:
    """显式指定工程目录，或在 ~/Movies/SpaceCut 下按文件夹名定位。不默认选第一个。"""

    if not project_arg:
        raise InputError("必须明确指定工程目录，不默认选第一个；可用 --list-projects 查看候选工程")
    raw = str(project_arg).strip()
    if not raw:
        raise InputError("工程路径为空")
    p = Path(raw).expanduser()
    base = spacecut_root()
    cands = [p, base / raw, base / (raw + ".srproj")]
    for cand in cands:
        if cand.exists():
            if cand.is_file():
                if cand.name == "project.json":
                    return cand.parent.resolve()
                raise InputError(f"工程路径是文件，不是目录：{cand}")
            if (cand / "project.json").exists() or cand.suffix == ".srproj":
                return cand.resolve()
            raise EnvError(f"目录里没有 project.json，不是 SpaceCut 工程：{cand}")
    raise EnvError(f"找不到工程：{project_arg}")


def list_projects(root: str | Path | None = None) -> list[dict]:
    base = spacecut_root(root)
    out: list[dict] = []
    if not base.exists():
        return out
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.suffix != ".srproj":
            continue
        pj = d / "project.json"
        if not pj.exists():
            continue
        item = {"dir": str(d.resolve()), "name": d.name}
        try:
            data = json.loads(pj.read_text(encoding="utf-8-sig"))
            item["title"] = data.get("name", "")
            item["duration"] = data.get("duration")
            item["cues"] = len((data.get("subtitles") or {}).get("cues") or [])
            broll = data.get("broll") or {}
            item["broll_segments"] = len(broll.get("segments") or [])
            overlay = data.get("overlay") or {}
            item["overlay_segments"] = len(overlay.get("segments") or [])
        except (OSError, json.JSONDecodeError):
            item["error"] = "project.json 无法解析"
        out.append(item)
    return out


def project_json_path(project_dir: str | Path) -> Path:
    return Path(project_dir).expanduser().resolve() / "project.json"


def load_project(project_dir: str | Path) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    if not pdir.exists() or not pdir.is_dir():
        raise EnvError(f"工程目录不存在：{pdir}")
    pj = pdir / "project.json"
    if not pj.exists():
        raise EnvError(f"工程缺少 project.json：{pdir}")
    try:
        data = json.loads(pj.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"project.json 无法解析：{pj}（{exc}）") from exc
    if not isinstance(data, dict):
        raise InputError(f"project.json 顶层不是对象：{pj}")
    return data


# ---------------------------------------------------------------------------
# 原子写与备份
# ---------------------------------------------------------------------------


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = None
    if target.exists():
        try:
            mode = target.stat().st_mode & 0o777
        except OSError:
            mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_name, mode if mode is not None else 0o644)
        except OSError:
            pass
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def atomic_write_text(path: str | Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: str | Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text)


def backup_file(path: str | Path) -> Path:
    """同目录备份，文件名带时间戳，重复时追加序号。"""

    target = Path(path)
    if not target.exists() or target.is_dir():
        raise EnvError(f"找不到要备份的文件：{target}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    cand = target.with_name(f"{target.name}.bak-{stamp}")
    n = 2
    while cand.exists():
        cand = target.with_name(f"{target.name}.bak-{stamp}-{n}")
        n += 1
    atomic_write_bytes(cand, target.read_bytes())
    return cand


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_hash(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(raw)


# ---------------------------------------------------------------------------
# 文本清洗与检查
# ---------------------------------------------------------------------------


def has_emoji(text: str) -> bool:
    return bool(EMOJI_RE.search(text or ""))


def has_forbidden_dash(text: str) -> bool:
    return bool(DASH_RE.search(text or ""))


def sanitize_text(text: str) -> str:
    """去掉 emoji 与破折号，保留中文原名和英文缩写。"""

    if not text:
        return ""
    s = EMOJI_RE.sub("", str(text))
    s = re.sub(r"\s*[\u2014\u2013]+\s*", "，", s)
    s = re.sub(r"，{2,}", "，", s)
    s = re.sub(r"^[，\s]+", "", s)
    s = re.sub(r"[ \t]+", " ", s).strip()
    return s


def clip_text(text: str, max_chars: int) -> str:
    s = sanitize_text(text)
    if max_chars <= 0:
        return ""
    if len(s) <= max_chars:
        return s
    return s[:max_chars]


def project_subtitles(project: dict) -> list[dict]:
    cues = ((project.get("subtitles") or {}).get("cues")) or []
    out = []
    for c in cues:
        if not isinstance(c, dict):
            continue
        try:
            start = float(c.get("start"))
            end = float(c.get("end"))
        except (TypeError, ValueError):
            continue
        text = sanitize_text(str(c.get("text") or ""))
        if text:
            out.append({"start": max(0.0, start), "end": max(start, end), "text": text})
    out.sort(key=lambda c: c["start"])
    return out


# ---------------------------------------------------------------------------
# 画布与人像窗布局，严格按 SpaceCut Broll.layout 与 Compositor.canvasSize 复刻
# ---------------------------------------------------------------------------


def _even(v: float) -> float:
    return round(v / 2.0) * 2.0


def canvas_size(project: dict) -> tuple[float, float]:
    canvas = project.get("canvas") or {}
    aspect = canvas.get("aspect") or "3:4"
    media = project.get("media") or {}
    sw = float(media.get("screenWidth") or 1920)
    sh = float(media.get("screenHeight") or 1080)
    # 裁剪框未设置时按完整画面计算（默认 crop 为空）
    if aspect == "3:4":
        return 1620.0, 2160.0
    if aspect == "9:16":
        return 1080.0, 1920.0
    if aspect == "16:9":
        return (2560.0, 1440.0) if sw >= 2400 else (1920.0, 1080.0)
    if aspect == "1:1":
        return 1440.0, 1440.0
    if aspect == "4:3":
        return 1920.0, 1440.0
    if aspect == "4:5":
        return 1440.0, 1800.0
    w, h = sw, sh
    m = max(w, h)
    if m > 3840:
        w *= 3840.0 / m
        h *= 3840.0 / m
    if isinstance(canvas.get("crop"), dict) and min(w, h) < 1080:
        k = min(1080.0 / min(w, h), 3840.0 / max(w, h))
        w *= k
        h *= k
    return _even(w), _even(h)


def camera_visible(project: dict) -> bool:
    camera = project.get("camera") or {}
    return bool(camera.get("visible", True))


def has_camera(project: dict) -> bool:
    media = project.get("media") or {}
    return bool(media.get("camera"))


def camera_rect_topleft(project: dict) -> dict | None:
    if not (has_camera(project) and camera_visible(project)):
        return None
    camera = project.get("camera") or {}
    cw, ch = canvas_size(project)
    size = float(camera.get("size", 0.34))
    cx = float(camera.get("cx", 0.795))
    cy = float(camera.get("cy", 0.845))
    side = size * cw
    return {
        "x": cx * cw - side / 2.0,
        "y": cy * ch - side / 2.0,
        "w": side,
        "h": side,
    }


def layout(project: dict) -> dict:
    """复刻 Broll.layout：卡片内部坐标宽度固定 1400，高度按画布和人像窗推算。"""

    cw, ch = canvas_size(project)
    top = round(ch * 0.07)
    bottom = ch * 0.9
    rect = camera_rect_topleft(project)
    if rect is not None:
        mid_y = rect["y"] + rect["h"] / 2.0
        if mid_y > ch / 2.0:
            bottom = rect["y"] - ch * 0.025
    avail_w = cw - cw * 0.04
    k = avail_w / 1400.0
    sh = max(400.0, float(int((bottom - top) / k)))
    scale = round(k * 1000.0) / 1000.0
    return {
        "w": int(cw),
        "h": int(ch),
        "safeW": 1400,
        "safeH": int(sh),
        "scale": scale,
        "top": int(top),
    }


def layer_defaults(layer: str, theme: str, ref_sources: list[dict] | None = None) -> dict:
    if layer == "overlay":
        return {
            "visible": True,
            "theme": "overlay",
            "segments": [],
            "sfx": False,
            "refSources": list(ref_sources or []),
            "forms": [],
        }
    return {
        "visible": True,
        "theme": theme or "notebook",
        "segments": [],
        "sfx": True,
        "refSources": list(ref_sources or []),
    }


# ---------------------------------------------------------------------------
# BrollSpec 字段校验
# ---------------------------------------------------------------------------


def validate_spec(spec: Any, layer: str, rules: dict, label: str | None = None) -> list[dict]:
    """校验 BrollSpec（对照 SpaceCut Model/Project.swift 的 BrollSpec 与 BrollSegment）。"""

    name = label or LAYER_KEY[layer]
    issues: list[dict] = []

    def bad(field: str, msg: str, severity: str = "error") -> None:
        issues.append({"field": f"{name}.{field}" if field else name, "message": msg, "severity": severity})

    if spec is None:
        bad("", "配置为空（点缀层尚未创建时允许为空对象）", "warning")
        return issues
    if not isinstance(spec, dict):
        bad("", "配置不是对象", "error")
        return issues

    if "visible" in spec and not isinstance(spec["visible"], bool):
        bad("visible", "visible 必须是布尔值")
    theme = spec.get("theme")
    if layer == "overlay":
        if theme != "overlay":
            bad("theme", f"点缀层 theme 必须是 overlay，当前为 {theme!r}")
    else:
        allowed = rules.get("cover_themes") or []
        if theme is not None and theme not in allowed:
            bad("theme", f"theme 取值必须是 {'、'.join(allowed)} 之一，当前为 {theme!r}")
    if "file" in spec and spec["file"] is not None and not isinstance(spec["file"], str):
        bad("file", "file 必须是字符串或 null")
    if "segments" in spec:
        segs = spec["segments"]
        if not isinstance(segs, list):
            bad("segments", "segments 必须是数组")
        else:
            seen = set()
            for i, seg in enumerate(segs):
                if not isinstance(seg, dict):
                    bad(f"segments[{i}]", "段落必须是对象")
                    continue
                sid = seg.get("id")
                if not isinstance(sid, str) or not sid:
                    bad(f"segments[{i}].id", "id 必须是非空字符串")
                elif sid in seen:
                    bad(f"segments[{i}].id", f"id 重复：{sid}")
                else:
                    seen.add(sid)
                for k in ("at", "dur", "start"):
                    v = seg.get(k)
                    if not isinstance(v, (int, float)) or isinstance(v, bool):
                        bad(f"segments[{i}].{k}", f"{k} 必须是数字")
                if isinstance(seg.get("dur"), (int, float)) and seg["dur"] < 0:
                    bad(f"segments[{i}].dur", "dur 不能为负数")
    for k in ("canvasW", "canvasH"):
        if k in spec and spec[k] is not None and (not isinstance(spec[k], int) or isinstance(spec[k], bool) or spec[k] <= 0):
            bad(k, f"{k} 必须是正整数或 null")
    if "sfx" in spec and not isinstance(spec["sfx"], bool):
        bad("sfx", "sfx 必须是布尔值")
    if "refSources" in spec:
        srcs = spec["refSources"]
        if not isinstance(srcs, list):
            bad("refSources", "refSources 必须是数组")
        else:
            for i, s in enumerate(srcs):
                if not isinstance(s, dict):
                    bad(f"refSources[{i}]", "素材项必须是对象")
                    continue
                if not isinstance(s.get("id"), str) or not s.get("id"):
                    bad(f"refSources[{i}].id", "素材 id 必须是非空字符串")
                if s.get("kind") not in REF_KINDS:
                    bad(f"refSources[{i}].kind", f"kind 必须是 {'、'.join(REF_KINDS)} 之一")
                if not isinstance(s.get("value"), str) or not s.get("value").strip():
                    bad(f"refSources[{i}].value", "value 必须是非空字符串")
    if "forms" in spec:
        forms = spec["forms"]
        allowed_forms = rules.get("overlay_forms") or []
        if not isinstance(forms, list) or any(not isinstance(f, str) for f in forms):
            bad("forms", "forms 必须是字符串数组")
        else:
            for f in forms:
                if f not in allowed_forms:
                    bad("forms", f"forms 取值只能是 {'、'.join(allowed_forms)}，当前包含 {f!r}")
    return issues


# ---------------------------------------------------------------------------
# SpaceCut B-roll 指南
# ---------------------------------------------------------------------------


def find_spacecut_bin(explicit: str | Path | None = None) -> str | None:
    if explicit:
        p = Path(explicit).expanduser()
        if not p.exists():
            raise InputError(f"SpaceCut 可执行文件不存在：{p}")
        return str(p)
    env = os.environ.get("SPACECUT_BIN")
    if env:
        p = Path(env).expanduser()
        if p.exists():
            return str(p)
    p = Path(DEFAULT_SPACECUT_BIN)
    if p.exists():
        return str(p)
    return shutil.which("SpaceCut")


def parse_guide(text: str) -> dict:
    """从 Broll.guide 产出的文本里解析布局、段数建议、逐字稿和点缀层约束。"""

    out: dict[str, Any] = {
        "card_w": None,
        "card_h": None,
        "top": None,
        "wanted": None,
        "cues": [],
        "busy": [],
        "allowed_forms": [],
        "theme_name": None,
        "is_overlay": "点缀" in (text.splitlines()[0] if text.splitlines() else ""),
    }
    m = re.search(r"宽\s*(\d+)、高\s*(\d+)，左上角\s*\(0,0\)，顶部约\s*(\d+)px", text)
    if m:
        out["card_w"] = int(m.group(1))
        out["card_h"] = int(m.group(2))
        out["top"] = int(m.group(3))
    m = re.search(r"整条视频\s*([\d.]+)\s*秒，做\s*(\d+)\s*(?:段|处)左右", text)
    if m:
        out["wanted"] = int(m.group(2))
    m = re.search(r"风格：([^（）()\n]+)", text)
    if m:
        out["theme_name"] = m.group(1).strip()
    m = re.search(r"这条视频只用这几种形式：(.+)", text)
    if m:
        out["allowed_forms"] = re.findall(r"\b(headline|chip|icons|sticker)\b", m.group(1))
    m = re.search(r"已经有全屏 B-roll 的时间段（点缀不要和它们重叠）：(.+)", text)
    if m and "没有" not in m.group(1):
        for a, b in re.findall(r"([\d.]+)\s*[\u2013\-\u007e到~至]\s*([\d.]+)", m.group(1)):
            try:
                out["busy"].append([float(a), float(b)])
            except ValueError:
                pass
    # 逐字稿区只认 "[开始-结束] 文本" 形式
    idx = text.find("## 逐字稿")
    body = text[idx:] if idx >= 0 else text
    for line in body.splitlines():
        m = re.match(r"^\s*\[(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\]\s*(.+?)\s*$", line)
        if m:
            out["cues"].append({
                "start": float(m.group(1)),
                "end": float(m.group(2)),
                "text": sanitize_text(m.group(3)),
            })
    out["cues"].sort(key=lambda c: c["start"])
    return out


def _local_guide(project: dict, layer: str, rules: dict) -> str:
    """没有 SpaceCut CLI 时，按源码约定的字段与格式在本地拼一份说明。"""

    duration = float(project.get("duration") or 0.0)
    cues = project_subtitles(project)
    transcript = "\n".join(f"[{c['start']:.1f}-{c['end']:.1f}] {c['text']}" for c in cues)
    if layer == "overlay":
        spec = project.get("overlay") or {}
        picked = spec.get("forms") or []
        forms = [f for f in rules["overlay_forms"] if not picked or f in picked]
        wanted = max(3, min(16, int(round(duration / 60.0 * 6))))
        broll = project.get("broll") or {}
        busy = "没有"
        if broll.get("visible"):
            segs = broll.get("segments") or []
            if segs:
                busy = "、".join(f"{s['at']:.1f}到{s['at'] + s['dur']:.1f}" for s in segs)
        return (
            "# 任务：给口播录屏写「点缀」B-roll 的 beats 数组\n"
            "点缀层是透明的，叠在原画面和人像上面，原画面一直露着。位置由引擎自动排开人像窗和字幕，你只写内容和时间。\n"
            f"这条视频只用这几种形式：{'、'.join(f'{f}（{_form_name(f)}）' for f in forms)}。\n"
            f"时间一律用逐字稿里的源时间（秒）。整条视频 {duration:.0f} 秒，做 {wanted} 处左右。\n"
            f"已经有全屏 B-roll 的时间段（点缀不要和它们重叠）：{busy}\n"
            "## 输出格式\n"
            "只输出一个 JavaScript 数组字面量：[ { id, at, dur, form, ... }, ... ]\n"
            "不要 export、不要 import、不要代码围栏、不要解释。\n"
            "## 四种形式\n"
            "headline 大字：lines 1 到 3 行，每行不超过 12 字，hl 高亮词，pos 取 bottom 或 top；\n"
            "chip 顶部标签：text 不超过 10 字，可带 step 和 of 显示进度；\n"
            "icons 漂浮图标：icons 2 到 6 个，从画面两边弹出；\n"
            "sticker 贴纸：text 不超过 8 字，可带 sub，rot 倾斜角度。\n"
            "## 规则\n"
            "- 点缀是点到为止：一分钟 4 到 8 处，挑最该强调的地方，不要每句都配\n"
            "- 段和段不能重叠；dur 一般 2 到 5 秒；同一种形式不要连着用三次\n"
            "- 不用 emoji；数字、名称只写口播里说过的\n"
            "## 逐字稿（源时间）\n"
            f"{transcript}\n"
        )
    theme = (project.get("broll") or {}).get("theme") or "notebook"
    info = rules["themes"].get(theme, rules["themes"]["notebook"])
    lay = layout(project)
    wanted = max(3, min(14, int(round(duration / 22.0))))
    return (
        f"# 任务：给口播录屏写 B-roll 的 beats 数组（手绘风格：{info['name']}）\n"
        "画面是全屏版式：B-roll 的底色盖满整个画面，人像窗和字幕由 App 叠在最上层（不需要挖洞，也不用管人像位置）。\n"
        f"风格：{info['name']}（{info['desc']}）。每张卡的坐标系是卡片内部像素：宽 {lay['safeW']}、高 {lay['safeH']}，左上角 (0,0)，顶部约 220px 是标题区。\n"
        f"时间一律用逐字稿里的源时间（秒）。整条视频 {duration:.0f} 秒，做 {wanted} 段左右，不是每句话都配。\n"
        "## 规则\n"
        "- 一张纸只讲一件事，内容区 3 到 7 个元素；画面跟着嘴走：元素出现时刻写成 \"@秒数\"（逐字稿时间）\n"
        "- 每段从讲到这个概念开始，停到这段话讲完；内容出齐后至少再停 3 秒；讲解拉长就用 focus 逐项点亮\n"
        "- 相邻两段间隔至少 0.2 秒，不重叠；只画口播里说过的事实，数字照原话\n"
        "- 逐字稿是语音识别结果，同音错字在画面上写正确的词；拿不准的专有名词不写\n"
        "- 不写 sfx 字段（App 自己加音效）；不用 emoji\n"
        "## 输出格式\n"
        "只输出一个 JavaScript 数组字面量：[ { id, at, dur, kicker, title, draw: (d) => [...] }, ... ]\n"
        "不要 export、不要 import、不要代码围栏、不要解释。\n"
        "## 组件摘要\n"
        "d.text(x, y, 字, { size, align, w, color, fx, lh })，d.box(x, y, w, h, { label, labelSize, fill })，\n"
        "d.ellipse(cx, cy, w, h, { label, fill })，d.line(点列, { color, w })，d.arrow([x1,y1], [x2,y2], { bend, head, color })，\n"
        "d.icon(名字, cx, cy, { size, label, labelSize })（名字见 SpaceCut 设置里的 B-roll skill 文档），\n"
        "d.circle(cx, cy, w, h)，d.under(x, y, w)，d.mark(x, y, w)，d.check(x, y)，d.cross(x, y)，\n"
        "d.note(x, y, 字, { w, rot })，d.img(路径, x, y, w, { rot, tape, caption })，d.stamp(x, y, 字)，\n"
        "d.count(x, y, from, to, { size, prefix, suffix, align, w })，d.bar(x, y, w, h, { pct, fillD })，\n"
        "d.focus(亮项, 同组, { t, dim })，d.reset(同组, { t })，d.hide(id, { t })。\n"
        "## 逐字稿（源时间）\n"
        f"{transcript}\n"
    )


def _form_name(form: str) -> str:
    return {"headline": "大字", "chip": "顶部标签", "icons": "漂浮图标", "sticker": "贴纸"}.get(form, form)


def get_guide(
    project_dir: str | Path,
    layer: str = "cover",
    spacecut_bin: str | Path | None = None,
    rules: dict | None = None,
) -> dict:
    """优先取 SpaceCut CLI 的 --broll-guide；CLI 不可用或失败时退回本地指南。"""

    if layer not in LAYERS:
        raise InputError(f"layer 只能是 cover 或 overlay，当前为 {layer!r}")
    rules = rules or load_rules()
    pdir = resolve_project(project_dir)
    project = load_project(pdir)
    bins = find_spacecut_bin(spacecut_bin)
    result: dict[str, Any] = {
        "project_dir": str(pdir),
        "layer": layer,
        "source": "",
        "from_cli": False,
        "text": "",
        "layout": layout(project),
        "cues": project_subtitles(project),
        "wanted": None,
        "busy": [],
        "allowed_forms": [],
        "cli_error": None,
    }
    if bins:
        cmd = [bins, "--broll-guide", str(pdir)]
        if layer == "overlay":
            cmd.append("--overlay")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            if proc.returncode == 0 and proc.stdout.strip():
                text = proc.stdout
                parsed = parse_guide(text)
                result["text"] = text
                result["source"] = "SpaceCut CLI --broll-guide"
                result["from_cli"] = True
                result["wanted"] = parsed["wanted"]
                result["cues"] = parsed["cues"] or result["cues"]
                result["busy"] = parsed["busy"]
                result["allowed_forms"] = parsed["allowed_forms"]
                if parsed["card_w"]:
                    result["layout"]["safeW"] = parsed["card_w"]
                if parsed["card_h"]:
                    result["layout"]["safeH"] = parsed["card_h"]
                if parsed["top"] is not None:
                    result["layout"]["top"] = parsed["top"]
                return result
            err = (proc.stderr or proc.stdout or "").strip().splitlines()
            result["cli_error"] = (err[-1] if err else f"退出码 {proc.returncode}")[:300]
        except (OSError, subprocess.SubprocessError) as exc:
            result["cli_error"] = str(exc)[:300]
    else:
        result["cli_error"] = "本机没有找到 SpaceCut 可执行文件"
    result["text"] = _local_guide(project, layer, rules)
    result["source"] = "本地回退（工程字段加源码契约）"
    if layer == "overlay":
        spec = project.get("overlay") or {}
        picked = spec.get("forms") or []
        result["allowed_forms"] = [f for f in rules["overlay_forms"] if not picked or f in picked]
        duration = float(project.get("duration") or 0.0)
        result["wanted"] = max(3, min(16, int(round(duration / 60.0 * 6))))
        broll = project.get("broll") or {}
        if broll.get("visible"):
            result["busy"] = [[float(s["at"]), float(s["at"]) + float(s["dur"])] for s in (broll.get("segments") or []) if isinstance(s, dict) and isinstance(s.get("at"), (int, float)) and isinstance(s.get("dur"), (int, float))]
    else:
        duration = float(project.get("duration") or 0.0)
        result["wanted"] = max(3, min(14, int(round(duration / 22.0))))
    return result


def guide_supports_set_broll_source(layer: str) -> str:
    """说明无 MCP 时 SpaceCut 源码约定的写入位置（对照 Broll.writeBeats 与 EditorModel）。"""

    return f"{LAYER_SRC[layer]}/beats.user.mjs"
