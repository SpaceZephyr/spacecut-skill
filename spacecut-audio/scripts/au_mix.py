#!/usr/bin/env python3
"""成片混音与响度：对齐长度、响度归一、压音、淡入淡出，只动音轨不重编码画面。"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import au_model as M

DEFAULT_MIX_EXTS = (".mp4", ".mov", ".m4v", ".mkv")


def parse_filters_output(text: str) -> set[str]:
    names: set[str] = set()
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        if "->" in parts[2]:
            names.add(parts[1])
    return names


def detect_filters(timeout: float | None = None) -> dict:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise M.AudioEnvError("找不到 ffmpeg，请先安装 ffmpeg（需要 ffprobe）")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise M.AudioEnvError("找不到 ffprobe，请先安装 ffmpeg（含 ffprobe）")
    t = float(timeout if timeout is not None else 15.0)
    res = M.run_with_timeout([ffmpeg, "-hide_banner", "-filters"], t)
    if res["returncode"] != 0:
        raise M.AudioEnvError("ffmpeg 滤镜列表读取失败：" + M.tail_text(res["stderr"]))
    names = parse_filters_output(res["stdout"])
    return {"ffmpeg": ffmpeg, "ffprobe": ffprobe, "filters": names}


def missing_filters(filters: set[str] | None, rules: dict) -> list[str]:
    required = [str(x) for x in ((rules.get("mix") or {}).get("required_filters") or [])]
    if filters is None:
        return []
    return [name for name in required if name not in filters]


def ffmpeg_version(timeout: float = 10.0) -> str | None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        res = M.run_with_timeout([ffmpeg, "-hide_banner", "-version"], timeout)
    except M.AudioEnvError:
        return None
    if res["returncode"] != 0:
        return None
    first = res["stdout"].splitlines()[0] if res["stdout"].splitlines() else ""
    return first.strip() or None


def _to_float(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().lower()
    if not s:
        return None
    if s in ("-inf", "-infinity"):
        return float("-inf")
    if s in ("inf", "infinity"):
        return float("inf")
    try:
        return float(s)
    except ValueError:
        return None


def probe_media(path: str | Path, timeout: float | None = None) -> dict:
    p = Path(path).expanduser()
    if not p.exists() or not p.is_file():
        raise M.AudioInputError(f"找不到媒体文件：{p}")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise M.AudioEnvError("找不到 ffprobe，请先安装 ffmpeg（含 ffprobe）")
    t = float(timeout if timeout is not None else 30.0)
    res = M.run_with_timeout(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)],
        t,
    )
    if res["returncode"] != 0:
        raise M.AudioEnvError(f"ffprobe 读取失败：{p}（{M.tail_text(res['stderr'])}）")
    try:
        data = json.loads(res["stdout"])
    except json.JSONDecodeError as exc:
        raise M.AudioEnvError(f"ffprobe 输出无法解析：{p}") from exc
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    streams = data.get("streams") if isinstance(data.get("streams"), list) else []
    audio_streams = [s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"]
    video_streams = [s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"]
    duration = _to_float(fmt.get("duration"))
    if duration is None or duration <= 0:
        for s in streams:
            if not isinstance(s, dict):
                continue
            d = _to_float(s.get("duration"))
            if d is not None and d > 0:
                duration = d if duration is None else max(duration, d)
    a0 = audio_streams[0] if audio_streams else {}
    v0 = video_streams[0] if video_streams else {}
    return {
        "path": str(p.resolve()),
        "duration": duration,
        "has_audio": bool(audio_streams),
        "has_video": bool(video_streams),
        "audio_codec": a0.get("codec_name"),
        "audio_channels": a0.get("channels"),
        "video_codec": v0.get("codec_name"),
        "video_width": v0.get("width"),
        "video_height": v0.get("height"),
        "streams_count": len(streams),
        "size": _to_float(fmt.get("size")),
        "bit_rate": _to_float(fmt.get("bit_rate")),
    }


def parse_loudnorm_json(text: str) -> dict:
    candidates = re.findall(r"\{[^{}]*\}", text or "")
    chosen = None
    for block in candidates:
        if "input_i" in block:
            chosen = block
    if chosen is None:
        raise M.AudioEnvError("无法从 ffmpeg 输出解析响度 JSON")
    try:
        data = json.loads(chosen)
    except json.JSONDecodeError as exc:
        raise M.AudioEnvError(f"响度 JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise M.AudioEnvError("响度 JSON 不是对象")
    return data


def measure_loudness(
    path: str | Path,
    rules: dict,
    *,
    timeout: float | None = None,
    target_lufs: float | None = None,
    probe_timeout: float | None = None,
) -> dict:
    media_path = Path(path).expanduser()
    if not media_path.exists() or not media_path.is_file():
        raise M.AudioInputError(f"找不到媒体文件：{media_path}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise M.AudioEnvError("找不到 ffmpeg，请先安装 ffmpeg")
    lcfg = rules.get("loudness") or {}
    t = float(timeout if timeout is not None else lcfg.get("timeout", 60.0))
    target = float(target_lufs if target_lufs is not None else lcfg.get("target_lufs", -14.0))
    tp_target = float(lcfg.get("target_tp", -1.0))
    lra_target = float(lcfg.get("target_lra", 11.0))
    probe = probe_media(path, timeout=float(probe_timeout if probe_timeout is not None else min(t, 30.0)))
    if not probe["has_audio"]:
        raise M.AudioInputError(f"文件没有音轨，无法测响度：{path}")
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-nostats",
        "-i",
        str(Path(path).expanduser()),
        "-map",
        "0:a:0",
        "-af",
        f"loudnorm=I={target:.1f}:TP={tp_target:.1f}:LRA={lra_target:.1f}:print_format=json",
        "-f",
        "null",
        "-",
    ]
    res = M.run_with_timeout(cmd, t)
    if res["returncode"] != 0:
        raise M.AudioEnvError(f"响度测量失败：{M.tail_text(res['stderr'])}")
    raw = parse_loudnorm_json(res["stderr"])
    integrated = _to_float(raw.get("input_i"))
    true_peak = _to_float(raw.get("input_tp"))
    lra = _to_float(raw.get("input_lra"))
    thresh = _to_float(raw.get("input_thresh"))
    offset = _to_float(raw.get("target_offset"))
    tol = float(lcfg.get("tolerance_lu", 1.5))
    tp_tol = float(lcfg.get("true_peak_tolerance_db", 0.5))
    warnings: list[str] = []
    delta = None
    within = False
    if integrated is None or (isinstance(integrated, float) and math.isinf(integrated)):
        warnings.append("输入接近静音，响度无法按目标判断")
    else:
        delta = round(integrated - target, 2)
        within = abs(delta) <= tol
        if not within:
            warnings.append(
                f"整体响度 {integrated:.1f} LUFS 偏离目标 {target:.1f} LUFS 超过 {tol} LU"
            )
    if true_peak is not None and math.isfinite(true_peak) and true_peak > tp_target + tp_tol:
        warnings.append(f"真峰 {true_peak:.1f} dBTP 高于目标 {tp_target:.1f} dBTP")
    return {
        "path": str(Path(path).expanduser().resolve()),
        "integrated_lufs": integrated,
        "true_peak_db": true_peak,
        "lra": lra,
        "threshold": thresh,
        "target_offset": offset,
        "target_lufs": target,
        "delta_lu": delta,
        "tolerance_lu": tol,
        "within_tolerance": within,
        "warnings": warnings,
        "raw": raw,
    }


# ---------------------------------------------------------------------------
# 滤镜图
# ---------------------------------------------------------------------------


def _fmt_db(value: float) -> str:
    return f"{value:.2f}"


def build_filter_graph(
    *,
    duration: float,
    has_video_audio: bool,
    bgm: str | Path | None,
    voice: str | Path | None,
    rules: dict,
    bgm_db: float | None = None,
    fade_in: float | None = None,
    fade_out: float | None = None,
    duck: bool | None = None,
    target_lufs: float | None = None,
    loop_bgm: bool = True,
    missing: list[str] | None = None,
) -> dict:
    """生成混音滤镜图与参数，纯函数，便于单测。"""

    if not duration or duration <= 0 or not math.isfinite(float(duration)):
        raise M.AudioInputError(f"视频时长无效：{duration}")
    duration = float(duration)
    mcfg = rules.get("mix") or {}
    missing_set = set(str(x) for x in (missing or []))
    if "amix" in missing_set:
        raise M.AudioEnvError("ffmpeg 缺少 amix 滤镜，无法把多路音轨合在一起")
    warnings: list[str] = []
    degraded: list[str] = []

    has_bgm = bgm is not None
    has_voice = voice is not None
    fg_kind = "voice" if has_voice else ("video" if has_video_audio else None)
    if not has_bgm and fg_kind is None:
        raise M.AudioInputError("没有可混音的音频输入：没有 --bgm，视频也没有音轨；请加 --bgm 或 --voice")

    use_loudnorm = True
    if "loudnorm" in missing_set:
        use_loudnorm = False
        degraded.append("ffmpeg 缺少 loudnorm，已跳过响度归一，只用音量增益")
        warnings.append("ffmpeg 缺少 loudnorm，成片响度可能偏离目标，请升级 ffmpeg 后重做")
    use_sidechain = "sidechaincompress" not in missing_set
    use_afade = "afade" not in missing_set
    if not use_afade:
        degraded.append("ffmpeg 缺少 afade，已跳过首尾淡入淡出")
        warnings.append("ffmpeg 缺少 afade，首尾没有淡入淡出，可能出现硬切")

    target = float(target_lufs if target_lufs is not None else mcfg.get("target_lufs", -14.0))
    tp = float(mcfg.get("target_tp", -1.0))
    lra = float(mcfg.get("target_lra", 11.0))
    voice_lufs = float(mcfg.get("voice_lufs", -16.0))
    voice_tp = float(mcfg.get("voice_tp", -1.5))

    if has_bgm:
        if fg_kind is not None:
            lo, hi = mcfg.get("bgm_with_voice_db", [-26.0, -20.0])
        else:
            lo, hi = mcfg.get("bgm_no_voice_db", [-16.0, -12.0])
        default_db = (float(lo) + float(hi)) / 2.0
        eff_db = default_db if bgm_db is None else float(bgm_db)
    else:
        default_db = None
        eff_db = None

    requested_duck = bool(fg_kind is not None and has_bgm) if duck is None else bool(duck)
    eff_duck = requested_duck
    if requested_duck and (fg_kind is None or not has_bgm):
        eff_duck = False
        warnings.append("没有前景音或没有 BGM，已忽略压音")
    if eff_duck and not use_sidechain:
        eff_duck = False
        extra = float(mcfg.get("duck_fallback_extra_db", -4.0))
        if eff_db is not None:
            eff_db += extra
        degraded.append("ffmpeg 缺少 sidechaincompress，已跳过压音并把 BGM 再压低 4 dB")
        warnings.append("ffmpeg 缺少 sidechaincompress，人声与 BGM 之间没有动态压音")

    fi = float(mcfg.get("fade_in", 1.0) if fade_in is None else fade_in)
    fo = float(mcfg.get("fade_out", 1.0) if fade_out is None else fade_out)
    if fi < 0 or fo < 0:
        raise M.AudioInputError("淡入淡出时长不能为负数")
    if duration <= 0.5:
        fi = 0.0
        fo = 0.0
    else:
        fi = min(fi, duration / 3.0)
        fo = min(fo, duration / 3.0)
    if not use_afade:
        fi = 0.0
        fo = 0.0

    bgm_idx = 1 if has_bgm else None
    voice_idx = (2 if has_bgm else 1) if has_voice else None
    filters: list[str] = []

    if has_bgm:
        parts = ["aresample=48000", "aformat=channel_layouts=stereo"]
        if eff_db is not None:
            parts.append(f"volume={_fmt_db(eff_db)}dB")
        if fi > 0:
            parts.append(f"afade=t=in:st=0:d={fi:.3f}")
        if fo > 0:
            fo_start = max(0.0, duration - fo)
            parts.append(f"afade=t=out:st={fo_start:.3f}:d={fo:.3f}")
        parts.append("apad")
        parts.append(f"atrim=start=0:end={duration:.3f}")
        filters.append(f"[{bgm_idx}:a]" + ",".join(parts) + "[bg]")

    if fg_kind is not None:
        src = f"[{voice_idx}:a]" if fg_kind == "voice" else "[0:a]"
        parts = ["aresample=48000", "aformat=channel_layouts=stereo", "apad", f"atrim=start=0:end={duration:.3f}"]
        if use_loudnorm:
            parts.append(f"loudnorm=I={voice_lufs:.1f}:TP={voice_tp:.1f}:LRA={lra:.1f}")
        filters.append(src + ",".join(parts) + "[fg]")

    dc = mcfg.get("duck") or {}
    th = float(dc.get("threshold", 0.03))
    ratio = float(dc.get("ratio", 8.0))
    attack = float(dc.get("attack", 20.0))
    release = float(dc.get("release", 300.0))

    final_tail = f"atrim=start=0:end={duration:.3f}" + (
        f",loudnorm=I={target:.1f}:TP={tp:.1f}:LRA={lra:.1f}" if use_loudnorm else ""
    )
    if has_bgm and fg_kind is not None:
        if eff_duck:
            filters.append("[fg]asplit=2[fgmix][fgkey]")
            filters.append(
                f"[bg][fgkey]sidechaincompress=threshold={th:.6g}:ratio={ratio:.6g}:"
                f"attack={attack:.6g}:release={release:.6g}[bgd]"
            )
            filters.append(f"[fgmix][bgd]amix=inputs=2:normalize=0,{final_tail}[aout]")
        else:
            filters.append(f"[fg][bg]amix=inputs=2:normalize=0,{final_tail}[aout]")
    elif has_bgm:
        filters.append(f"[bg]{final_tail}[aout]")
    else:
        filters.append(f"[fg]{final_tail}[aout]")

    return {
        "filters": filters,
        "foreground": fg_kind,
        "bgm_index": bgm_idx,
        "voice_index": voice_idx,
        "bgm_db": eff_db,
        "bgm_db_default": default_db,
        "duck": eff_duck,
        "duck_requested": requested_duck,
        "fade_in": fi,
        "fade_out": fo,
        "use_loudnorm": use_loudnorm,
        "use_sidechain": use_sidechain,
        "target_lufs": target,
        "loop_bgm": loop_bgm,
        "warnings": warnings,
        "degraded": degraded,
        "has_bgm": has_bgm,
        "has_voice": has_voice,
    }


def build_ffmpeg_command(
    video: str | Path,
    out: str | Path,
    plan: dict,
    rules: dict,
) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise M.AudioEnvError("找不到 ffmpeg，请先安装 ffmpeg")
    cmd: list[str] = [ffmpeg, "-hide_banner", "-nostats", "-loglevel", "error", "-y"]
    cmd += ["-i", str(Path(video).expanduser())]
    if plan.get("has_bgm"):
        if plan.get("loop_bgm", True):
            cmd += ["-stream_loop", "-1"]
        cmd += ["-i", str(Path(plan["bgm_path"]).expanduser())]
    if plan.get("has_voice"):
        cmd += ["-i", str(Path(plan["voice_path"]).expanduser())]
    bitrate = str((rules.get("mix") or {}).get("audio_bitrate") or "192k")
    cmd += ["-filter_complex", ";".join(plan["filters"])]
    cmd += ["-map", "0:v:0", "-map", "[aout]"]
    cmd += ["-t", f"{float(plan['duration']):.3f}"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", bitrate]
    suffix = Path(out).suffix.lower()
    if suffix in (".mp4", ".m4v", ".mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += [str(out)]
    return cmd


# ---------------------------------------------------------------------------
# 成片混音
# ---------------------------------------------------------------------------


def mix_video(
    video: str | Path,
    out: str | Path,
    *,
    rules: dict,
    bgm: str | Path | None = None,
    voice: str | Path | None = None,
    bgm_db: float | None = None,
    fade_in: float | None = None,
    fade_out: float | None = None,
    duck: bool | None = None,
    target_lufs: float | None = None,
    loop_bgm: bool = True,
    overwrite: bool = False,
    timeout: float | None = None,
) -> dict:
    started = time.monotonic()
    mcfg = rules.get("mix") or {}
    t = float(timeout if timeout is not None else mcfg.get("timeout", 300.0))
    if t <= 0:
        raise M.AudioInputError("--timeout 必须是大于 0 的秒数")
    video_p = Path(video).expanduser()
    out_p = Path(out).expanduser()
    bgm_p = Path(bgm).expanduser() if bgm else None
    voice_p = Path(voice).expanduser() if voice else None

    if not video_p.exists() or not video_p.is_file():
        raise M.AudioInputError(f"找不到输入视频：{video_p}")
    if bgm_p is not None and (not bgm_p.exists() or not bgm_p.is_file()):
        raise M.AudioInputError(f"找不到 BGM 文件：{bgm_p}")
    if voice_p is not None and (not voice_p.exists() or not voice_p.is_file()):
        raise M.AudioInputError(f"找不到旁白文件：{voice_p}")
    if out_p.suffix.lower() not in DEFAULT_MIX_EXTS:
        raise M.AudioInputError(f"输出文件扩展名不支持：{out_p.suffix or '（空）'}；可用：{'、'.join(DEFAULT_MIX_EXTS)}")
    in_paths = {video_p.resolve()}
    if bgm_p is not None:
        in_paths.add(bgm_p.resolve())
    if voice_p is not None:
        in_paths.add(voice_p.resolve())
    if out_p.resolve() in in_paths:
        raise M.AudioInputError("输出文件不能覆盖输入文件，请换一个 --out 路径")
    if out_p.exists() and not overwrite:
        raise M.AudioInputError(f"输出文件已存在：{out_p}；请换一个 --out，或确认后加 --overwrite")
    out_p.parent.mkdir(parents=True, exist_ok=True)

    probe_timeout = float(mcfg.get("probe_timeout", 30.0))
    filter_timeout = float(mcfg.get("filter_timeout", 15.0))
    video_probe = probe_media(video_p, timeout=probe_timeout)
    if not video_probe["has_video"]:
        raise M.AudioInputError(f"输入文件没有画面流，无法作为成片混音：{video_p}")
    duration = video_probe["duration"]
    if duration is None or duration <= 0:
        raise M.AudioInputError(f"无法读取输入视频时长：{video_p}")
    bgm_probe = None
    if bgm_p is not None:
        bgm_probe = probe_media(bgm_p, timeout=probe_timeout)
        if not bgm_probe["has_audio"]:
            raise M.AudioInputError(f"BGM 文件没有音轨：{bgm_p}")
    voice_probe = None
    if voice_p is not None:
        voice_probe = probe_media(voice_p, timeout=probe_timeout)
        if not voice_probe["has_audio"]:
            raise M.AudioInputError(f"旁白文件没有音轨：{voice_p}")

    detected = detect_filters(filter_timeout)
    missing = missing_filters(detected["filters"], rules)
    graph = build_filter_graph(
        duration=duration,
        has_video_audio=bool(video_probe["has_audio"]),
        bgm=bgm_p,
        voice=voice_p,
        rules=rules,
        bgm_db=bgm_db,
        fade_in=fade_in,
        fade_out=fade_out,
        duck=duck,
        target_lufs=target_lufs,
        loop_bgm=loop_bgm,
        missing=missing,
    )
    graph["duration"] = duration
    graph["bgm_path"] = str(bgm_p) if bgm_p else None
    graph["voice_path"] = str(voice_p) if voice_p else None

    fd, tmp_name = tempfile.mkstemp(prefix=f".{out_p.stem}.tmp-", suffix=out_p.suffix, dir=str(out_p.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    cmd = build_ffmpeg_command(video_p, tmp_path, graph, rules)
    warnings = list(graph["warnings"])
    try:
        res = M.run_with_timeout(cmd, t)
        if res["returncode"] != 0:
            raise M.AudioEnvError(f"ffmpeg 混音失败：{M.tail_text(res['stderr'])}")
        if not tmp_path.exists() or tmp_path.stat().st_size <= 0:
            raise M.AudioEnvError("ffmpeg 没有产生有效的输出文件")
        os.replace(tmp_path, out_p)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    out_probe = probe_media(out_p, timeout=probe_timeout)
    if not out_probe["has_audio"]:
        raise M.AudioEnvError("混音输出缺少音轨，请检查 ffmpeg 输入")
    out_dur = out_probe.get("duration")
    if out_dur is None or (duration > 0 and abs(out_dur - duration) > 0.25):
        warnings.append(f"输出时长 {out_dur} 与输入时长 {duration:.3f} 差异超过 0.25 秒")
    if video_probe.get("video_codec") and out_probe.get("video_codec") != video_probe.get("video_codec"):
        warnings.append(
            f"输出视频编码 {out_probe.get('video_codec')} 与输入 {video_probe.get('video_codec')} 不一致"
        )

    loudness = None
    try:
        loudness = measure_loudness(
            out_p,
            rules,
            timeout=float((rules.get("loudness") or {}).get("timeout", 60.0)),
            target_lufs=float(target_lufs if target_lufs is not None else mcfg.get("target_lufs", -14.0)),
            probe_timeout=probe_timeout,
        )
        warnings.extend(loudness.get("warnings") or [])
    except Exception as exc:
        warnings.append(f"混音完成但响度测量失败：{exc}")

    return {
        "mode": "mix",
        "video": str(video_p.resolve()),
        "out": str(out_p.resolve()),
        "duration": out_dur,
        "input_duration": duration,
        "foreground": graph["foreground"],
        "bgm": str(bgm_p.resolve()) if bgm_p else None,
        "voice": str(voice_p.resolve()) if voice_p else None,
        "bgm_db": graph["bgm_db"],
        "duck": graph["duck"],
        "fade_in": graph["fade_in"],
        "fade_out": graph["fade_out"],
        "target_lufs": graph["target_lufs"],
        "video_copied": True,
        "input": {
            "video_codec": video_probe.get("video_codec"),
            "audio_codec": video_probe.get("audio_codec"),
            "has_audio": video_probe.get("has_audio"),
            "duration": duration,
        },
        "output": {
            "video_codec": out_probe.get("video_codec"),
            "audio_codec": out_probe.get("audio_codec"),
            "has_audio": out_probe.get("has_audio"),
            "duration": out_dur,
            "size": out_probe.get("size"),
            "streams_count": out_probe.get("streams_count"),
        },
        "loudness": loudness,
        "missing_filters": missing,
        "degraded": graph["degraded"],
        "warnings": _dedup(warnings),
        "elapsed": round(time.monotonic() - started, 2),
        "filter_complex": ";".join(graph["filters"]),
    }


def _dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = str(item)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out
