#!/usr/bin/env python3
"""字幕输出：SRT、ASS，以及 ffmpeg 能力检测与软字幕封装。"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Sequence

from sub_segment import Cue

DEFAULT_FONT = "PingFang SC"
DEFAULT_SIZE_RATIO = 0.036
COLOR_RE = re.compile(r"^#([0-9A-Fa-f]{6})$")


def srt_time(t: float) -> str:
    ms = max(0, int(round(float(t) * 1000)))
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    frac = ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{frac:03d}"


def render_srt(cues: Sequence[Cue]) -> str:
    """生成 UTF-8 无 BOM 的 SRT 文本，序号从 1，时间使用逗号毫秒。"""

    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        blocks.append(
            f"{idx}\n{srt_time(cue.start)} --> {srt_time(cue.end)}\n{cue.text}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def ass_time(t: float) -> str:
    cs = max(0, int(round(float(t) * 100)))
    h = cs // 360000
    m = (cs % 360000) // 6000
    s = (cs % 6000) // 100
    frac = cs % 100
    return f"{h}:{m:02d}:{s:02d}.{frac:02d}"


def ass_escape(text: str) -> str:
    out = text.replace("\\", "＼")
    out = out.replace("{", "｛").replace("}", "｝")
    out = out.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N")
    return out


def ass_color(value: str, default: str = "#FFFFFF") -> str:
    """把 #RRGGBB 转成 ASS 的 &HAABBGGRR 格式。"""

    raw = value if isinstance(value, str) else ""
    m = COLOR_RE.match(raw.strip())
    if not m:
        m = COLOR_RE.match(default)
    hex6 = m.group(1).upper() if m else "FFFFFF"
    rr = hex6[0:2]
    gg = hex6[2:4]
    bb = hex6[4:6]
    return f"&H00{bb}{gg}{rr}"


def aspect_resolution(aspect: str | None, media: dict | None = None) -> tuple[int, int]:
    """按 canvas.aspect 推算 ASS 画幅；source 时用素材分辨率，缺省 1920x1080。"""

    media = media or {}
    text = str(aspect or "").strip()
    if text and text != "source" and re.fullmatch(r"[1-9]\d*:[1-9]\d*", text):
        w_s, h_s = text.split(":")
        w = int(w_s)
        h = int(h_s)
        if w >= h:
            height = 1080
            width = int(round(height * w / h))
        else:
            width = 1080
            height = int(round(width * h / w))
        return width, height
    try:
        sw = int(media.get("screenWidth") or 0)
        sh = int(media.get("screenHeight") or 0)
    except (TypeError, ValueError):
        sw, sh = 0, 0
    if sw > 0 and sh > 0:
        # 控制在合理范围，避免过大画布
        scale = min(1.0, 1920.0 / max(sw, sh))
        if scale < 1.0:
            sw = int(round(sw * scale))
            sh = int(round(sh * scale))
        return sw, sh
    return 1920, 1080


def render_ass(
    cues: Sequence[Cue],
    *,
    width: int = 1920,
    height: int = 1080,
    font: str = DEFAULT_FONT,
    size_ratio: float = DEFAULT_SIZE_RATIO,
    color: str = "#FFFFFF",
    stroke: str = "#000000",
    position: str = "bottom",
) -> str:
    """生成 ASS 字幕文本，样式名 Default，字体可在 Style 行修改。"""

    font_size = max(12, int(round(width * float(size_ratio or DEFAULT_SIZE_RATIO))))
    primary = ass_color(color, "#FFFFFF")
    outline = ass_color(stroke, "#000000")
    back = "&H64000000"
    alignment = 8 if str(position).lower() == "top" else 2
    margin_v = max(20, int(round(height * 0.07)))
    if height > width:
        # 竖屏安全区：字幕底部压在画面下方五分之一以上，避开平台界面
        margin_v = max(margin_v, int(round(height * 0.20)))
    margin_h = max(20, int(round(width * 0.04)))

    header = [
        "[Script Info]",
        "; 由 spacecut-subtitle 生成",
        "; 字体可在 [V4+ Styles] 的 Style 行的 Fontname 列修改",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        (
            f"Style: Default,{font},{font_size},{primary},&H000000FF,{outline},{back},"
            f"-1,0,0,0,100,100,0,0,1,3,0,{alignment},{margin_h},{margin_h},{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    lines = list(header)
    for cue in cues:
        text = ass_escape(cue.text)
        lines.append(
            f"Dialogue: 0,{ass_time(cue.start)},{ass_time(cue.end)},Default,,0,0,0,,{text}"
        )
    return "\n".join(lines) + "\n"


def write_text_atomic(path: Path, text: str) -> None:
    """原子写文本，UTF-8 无 BOM。"""

    import os
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    existing_mode = None
    if path.exists():
        try:
            existing_mode = path.stat().st_mode & 0o777
        except OSError:
            existing_mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_name, existing_mode if existing_mode is not None else 0o644)
        except OSError:
            pass
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def detect_ffmpeg() -> dict:
    """检测 ffmpeg、ffprobe、libass 字幕滤镜、drawbox 和 mov_text 编码器。"""

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    info = {
        "ffmpeg": ffmpeg or "",
        "ffprobe": ffprobe or "",
        "libass": False,
        "drawbox": False,
        "mov_text": False,
        "version": "",
    }
    if not ffmpeg:
        return info
    import subprocess

    try:
        ver = subprocess.run(
            [ffmpeg, "-hide_banner", "-version"], capture_output=True, text=True, timeout=8
        )
        first = (ver.stdout or "").splitlines()[:1]
        info["version"] = first[0].strip() if first else ""
    except Exception:
        pass
    try:
        filt = subprocess.run(
            [ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=8
        )
        for line in (filt.stdout or "").splitlines():
            if re.search(r"\bdrawbox\b", line):
                info["drawbox"] = True
            if re.search(r"\b(subtitles|ass)\s+[VY]", line):
                info["libass"] = True
    except Exception:
        pass
    try:
        enc = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=8
        )
        for line in (enc.stdout or "").splitlines():
            if re.search(r"\bmov_text\b", line):
                info["mov_text"] = True
    except Exception:
        pass
    return info


def ffprobe_streams(path: str | Path, timeout: float = 15.0) -> dict | None:
    """读取视频/音频流的简要信息，用于封装后回读校验。"""

    import json
    import subprocess

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        res = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(Path(path).expanduser()),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except Exception:
        return None
    if res.returncode != 0:
        return None
    try:
        data = json.loads(res.stdout or "{}")
    except json.JSONDecodeError:
        return None
    streams = data.get("streams")
    return data if isinstance(streams, list) else None


def soft_mux_srt(video: str | Path, srt: str | Path, out: str | Path, timeout: float = 120.0) -> dict:
    """把 SRT 作为 mov_text 软字幕封装进 MP4，不重新编码视频。"""

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "message": "未找到 ffmpeg，无法封装软字幕"}
    out_path = Path(out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(Path(video).expanduser()),
        "-i",
        str(Path(srt).expanduser()),
        "-map",
        "0",
        "-map",
        "1:0",
        "-c",
        "copy",
        "-c:s",
        "mov_text",
        "-metadata:s:s:0",
        "language=chi",
        str(out_path),
    ]
    import subprocess

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": f"ffmpeg 封装超时（{timeout} 秒）"}
    except OSError as exc:
        return {"ok": False, "message": f"无法运行 ffmpeg：{exc}"}
    if res.returncode != 0:
        tail = (res.stderr or "").strip().splitlines()[-1:] or [""]
        return {"ok": False, "message": f"软字幕封装失败：{tail[0][:200]}"}
    return {"ok": True, "message": f"已封装软字幕（mov_text）：{out_path}", "path": str(out_path)}


def burn_srt(video: str | Path, srt: str | Path, out: str | Path, timeout: float = 600.0) -> dict:
    """用 libass 烧录字幕；本机 ffmpeg 缺少 libass 时返回失败并提示换软字幕。"""

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "message": "未找到 ffmpeg，无法烧录字幕"}
    info = detect_ffmpeg()
    if not info["libass"]:
        return {
            "ok": False,
            "message": "本机 ffmpeg 缺少 libass（没有 subtitles 或 ass 滤镜），无法烧录字幕；请改用软字幕封装或使用 SpaceCut 导出烧录",
        }
    out_path = Path(out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path = str(Path(srt).expanduser().resolve())
    escaped = srt_path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(Path(video).expanduser()),
        "-vf",
        f"subtitles='{escaped}'",
        "-c:a",
        "copy",
        str(out_path),
    ]
    import subprocess

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": f"ffmpeg 烧录超时（{timeout} 秒）"}
    except OSError as exc:
        return {"ok": False, "message": f"无法运行 ffmpeg：{exc}"}
    if res.returncode != 0:
        tail = (res.stderr or "").strip().splitlines()[-1:] or [""]
        return {"ok": False, "message": f"烧录字幕失败：{tail[0][:200]}"}
    return {"ok": True, "message": f"已烧录字幕：{out_path}", "path": str(out_path)}
