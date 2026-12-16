#!/usr/bin/env python3
"""SpaceCut 音频工程模型：字段默认值与范围、曲目解析、导入规则、读写与备份。

本文件只依赖 Python 标准库，不读写 Skill 目录，运行时数据由调用方传入数据目录。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

RULES_PATH = Path(__file__).resolve().parent / "rules" / "audio_rules.json"

MUSIC_KEYS = ("track", "volume", "fade")
TRACK_KEYS = ("screen", "zoom", "camera", "mic", "system")
AUDIO_TRACK_KINDS = ("mic", "system")
AUDIO_EDIT_KEYS = ("gain", "splits", "parts")
DEFAULT_SPACECUT_ROOT = Path.home() / "Movies" / "SpaceCut"
DEFAULT_EXPORT_ROOT = Path.home() / "Documents" / "SpaceCut"

VIDEO_EXTS = (".mp4", ".mov", ".m4v")


class AudioInputError(Exception):
    """参数或输入错误，命令行返回 2。"""


class AudioEnvError(Exception):
    """环境不满足或外部命令失败，命令行返回 3。"""


class AudioVerifyError(Exception):
    """写入后的回读校验失败，命令行返回 20。"""


# ---------------------------------------------------------------------------
# 规则与曲目
# ---------------------------------------------------------------------------


def load_rules(path: str | Path | None = None) -> dict:
    target = Path(path).expanduser() if path else RULES_PATH
    if not target.exists():
        raise AudioEnvError(f"找不到规则文件：{target}")
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AudioEnvError(f"规则文件无法解析：{target}（{exc}）") from exc
    if not isinstance(data, dict):
        raise AudioEnvError(f"规则文件顶层不是对象：{target}")
    return data


def builtin_tracks(rules: dict) -> list[dict]:
    tracks = rules.get("tracks") or {}
    out: list[dict] = []
    for track_id, spec in tracks.items():
        if not isinstance(spec, dict):
            continue
        out.append(
            {
                "id": track_id,
                "name": str(spec.get("name") or track_id),
                "desc": str(spec.get("desc") or ""),
                "scenes": [str(s) for s in (spec.get("scenes") or [])],
            }
        )
    return out


def track_ids(rules: dict) -> list[str]:
    return [t["id"] for t in builtin_tracks(rules)]


def is_builtin_track(track: Any, rules: dict) -> bool:
    return isinstance(track, str) and track in (rules.get("tracks") or {})


def import_file_name(src: str | Path, rules: dict | None = None) -> str:
    """按 SpaceCut 的导入规则生成文件名：music- 加原文件名。"""

    prefix = "music-"
    if rules:
        prefix = str((rules.get("import") or {}).get("prefix") or "music-")
    name = Path(str(src)).name.replace("/", "_")
    if not name:
        raise AudioInputError(f"音乐文件名无效：{src}")
    return prefix + name


def import_track_value(src: str | Path, rules: dict | None = None) -> str:
    prefix = "music-"
    media_dir = "media"
    if rules:
        prefix = str((rules.get("import") or {}).get("prefix") or "music-")
        media_dir = str((rules.get("import") or {}).get("media_dir") or "media")
    name = Path(str(src)).name.replace("/", "_")
    if not name:
        raise AudioInputError(f"音乐文件名无效：{src}")
    return f"file:{media_dir}/{prefix}{name}"


def imported_rel_path(track: Any) -> str | None:
    if not isinstance(track, str) or not track.startswith("file:"):
        return None
    rel = track[5:].strip()
    return rel or None


def spacecut_track_path(track: Any, project_dir: str | Path) -> Path | None:
    """按 SpaceCut Music.url 的取值规则得到导入曲目的完整路径。"""

    rel = imported_rel_path(track)
    if rel is None:
        return None
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        return None
    return Path(project_dir).expanduser().resolve() / p


def resolve_track(track: Any, project_dir: str | Path, rules: dict) -> dict:
    """解析曲目：none、builtin、imported、unknown，并给出是否可用。"""

    if track is None or (isinstance(track, str) and track.strip() == ""):
        return {"kind": "none", "ok": True, "track": None, "name": "不放配乐", "desc": "", "path": None}
    if is_builtin_track(track, rules):
        spec = (rules.get("tracks") or {}).get(track) or {}
        return {
            "kind": "builtin",
            "ok": True,
            "track": track,
            "name": str(spec.get("name") or track),
            "desc": str(spec.get("desc") or ""),
            "path": None,
        }
    rel = imported_rel_path(track)
    if rel is not None:
        full = spacecut_track_path(track, project_dir)
        if full is None:
            return {
                "kind": "imported",
                "ok": False,
                "track": track,
                "name": "导入曲目路径不安全",
                "desc": "",
                "path": None,
                "rel": rel,
                "reason": "导入曲目路径必须是工程内的相对路径，不能是绝对路径或包含 ..",
            }
        ok = full.exists() and full.is_file()
        display = Path(rel).name.replace("music-", "")
        return {
            "kind": "imported",
            "ok": ok,
            "track": track,
            "name": display,
            "desc": "工程内导入的音乐文件",
            "path": str(full),
            "rel": rel,
            "reason": "" if ok else f"工程内找不到导入的音乐文件：{rel}",
        }
    return {
        "kind": "unknown",
        "ok": False,
        "track": track,
        "name": "未知曲目",
        "desc": "",
        "path": None,
        "reason": f"未知曲目「{track}」：既不是自带曲目，也不是 file: 开头的导入曲目",
    }


# ---------------------------------------------------------------------------
# 字段读取（带 SpaceCut 默认值）
# ---------------------------------------------------------------------------


def read_music(data: dict) -> dict:
    raw = data.get("music")
    m = raw if isinstance(raw, dict) else {}
    track = m.get("track", None)
    if isinstance(track, str) and track.strip() == "":
        track = None
    volume = m.get("volume", 0.2)
    fade = m.get("fade", True)
    return {"track": track, "volume": volume, "fade": fade}


def read_audio_edit(data: dict, kind: str) -> dict:
    audio = data.get("audio")
    a = audio if isinstance(audio, dict) else {}
    edit = a.get(kind)
    e = edit if isinstance(edit, dict) else {}
    gain = e.get("gain", 0.0)
    splits = e.get("splits", [])
    parts = e.get("parts", [])
    return {
        "gain": gain,
        "splits": splits if isinstance(splits, list) else [],
        "parts": parts if isinstance(parts, list) else [],
    }


def read_tracks(data: dict) -> dict:
    raw = data.get("tracks")
    t = raw if isinstance(raw, dict) else {}
    out: dict = {}
    for key in TRACK_KEYS:
        val = t.get(key, True)
        out[key] = val if isinstance(val, bool) else True
    return out


def _finite_number(value: Any) -> tuple[float | None, bool]:
    if isinstance(value, bool):
        return None, False
    if isinstance(value, (int, float)):
        f = float(value)
        return (f, math.isfinite(f))
    return None, False


def compute_effective_music_db(volume: Any, rules: dict) -> float | None:
    """按 SpaceCut 的公式换算 music.volume 在成片里的实际衰减。"""

    v, ok = _finite_number(volume)
    if not ok or v is None:
        return None
    if v <= 0:
        return float("-inf")
    factor = float((rules.get("music") or {}).get("spacecut_gain_factor", 1.2))
    return 40.0 * math.log10(v) + 20.0 * math.log10(factor)


def volume_for_db(db: float, rules: dict) -> float:
    """把目标衰减 dB 换算成 music.volume，按公式反推并保留三位小数。"""

    factor = float((rules.get("music") or {}).get("spacecut_gain_factor", 1.2))
    if factor <= 0:
        raise AudioEnvError("规则里的 spacecut_gain_factor 必须大于 0")
    linear = 10.0 ** (float(db) / 20.0) / factor
    if linear <= 0:
        return 0.0
    vol = math.sqrt(linear)
    vol = min(1.0, max(0.0, vol))
    return round(vol, 3)


def has_voice_source(data: dict) -> bool:
    """工程是否有人声轨来源：有麦克风素材、轨道没关、且音量没落到静音下限。"""

    media = data.get("media")
    m = media if isinstance(media, dict) else {}
    mic_src = m.get("mic")
    if not isinstance(mic_src, str) or not mic_src.strip():
        return False
    if read_tracks(data).get("mic") is False:
        return False
    edit = read_audio_edit(data, "mic")
    gain = _finite_number(edit.get("gain", 0.0))[0]
    if gain is not None and gain <= -60.0 + 0.01:
        return False
    return True


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def validate_music(music: Any, rules: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(music, dict):
        return ["music 不是对象"]
    track = music.get("track")
    if track is not None and not isinstance(track, str):
        errors.append("music.track 必须是字符串或 null")
    vol, ok = _finite_number(music.get("volume"))
    mcfg = rules.get("music") or {}
    vmin = float(mcfg.get("volume_min", 0.0))
    vmax = float(mcfg.get("volume_max", 1.0))
    if not ok or vol is None:
        errors.append("music.volume 必须是数字")
    elif vol < vmin or vol > vmax:
        errors.append(f"music.volume={vol} 超出范围 {vmin} 到 {vmax}")
    if not isinstance(music.get("fade"), bool):
        errors.append("music.fade 必须是 true 或 false")
    return errors


def validate_audio_edit(edit: Any, rules: dict, label: str = "audio") -> list[str]:
    errors: list[str] = []
    if not isinstance(edit, dict):
        return [f"{label} 不是对象"]
    acfg = rules.get("audio") or {}
    gmin = float(acfg.get("gain_min", -60.0))
    gmax = float(acfg.get("gain_max", 20.0))
    pmin = float(acfg.get("part_gain_min", gmin))
    pmax = float(acfg.get("part_gain_max", gmax))
    gain, ok = _finite_number(edit.get("gain", 0.0))
    if not ok or gain is None:
        errors.append(f"{label}.gain 必须是数字")
    elif gain < gmin or gain > gmax:
        errors.append(f"{label}.gain={gain} 超出范围 {gmin} 到 {gmax} dB")
    splits = edit.get("splits", [])
    if not isinstance(splits, list):
        errors.append(f"{label}.splits 必须是数组")
    else:
        for i, s in enumerate(splits):
            sv, sok = _finite_number(s)
            if not sok or sv is None or sv < 0:
                errors.append(f"{label}.splits[{i}] 不是有效的非负时间")
    parts = edit.get("parts", [])
    if not isinstance(parts, list):
        errors.append(f"{label}.parts 必须是数组")
    else:
        for i, p in enumerate(parts):
            if not isinstance(p, dict):
                errors.append(f"{label}.parts[{i}] 不是对象")
                continue
            start, sok = _finite_number(p.get("start"))
            end, eok = _finite_number(p.get("end"))
            if not sok or start is None or start < 0:
                errors.append(f"{label}.parts[{i}].start 不是有效的非负时间")
            if not eok or end is None:
                errors.append(f"{label}.parts[{i}].end 必须是数字")
            elif sok and start is not None and end <= start:
                errors.append(f"{label}.parts[{i}] 的 end 必须大于 start")
            pgain, gok = _finite_number(p.get("gain", 0.0))
            if not gok or pgain is None:
                errors.append(f"{label}.parts[{i}].gain 必须是数字")
            elif pgain < pmin or pgain > pmax:
                errors.append(f"{label}.parts[{i}].gain={pgain} 超出范围 {pmin} 到 {pmax} dB")
            if "muted" in p and not isinstance(p.get("muted"), bool):
                errors.append(f"{label}.parts[{i}].muted 必须是 true 或 false")
            if "removed" in p and not isinstance(p.get("removed"), bool):
                errors.append(f"{label}.parts[{i}].removed 必须是 true 或 false")
    return errors


def validate_tracks(tracks: Any, rules: dict) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(tracks, dict):
        return ["tracks 不是对象"], []
    keys = (rules.get("track_switches") or {}).get("keys") or list(TRACK_KEYS)
    for key in keys:
        if key in tracks and not isinstance(tracks.get(key), bool):
            errors.append(f"tracks.{key} 必须是 true 或 false")
    for key in tracks:
        if key not in keys:
            warnings.append(f"tracks 里有未知轨道开关：{key}")
    return errors, warnings


def _media_file_status(project_dir: Path, media: dict, key: str) -> tuple[bool, str]:
    val = media.get(key)
    if not isinstance(val, str) or not val.strip():
        return False, ""
    p = Path(val).expanduser()
    if not p.is_absolute():
        p = project_dir / p
    if p.exists() and p.is_file():
        return True, str(p)
    return False, str(p)


def validate_project_audio(data: dict, project_dir: str | Path, rules: dict) -> dict:
    """校验工程里与声音有关的字段，返回 errors 与 warnings 两类消息。"""

    errors: list[str] = []
    warnings: list[str] = []
    pdir = Path(project_dir).expanduser().resolve()

    raw_music = data.get("music")
    if raw_music is not None and not isinstance(raw_music, dict):
        errors.append("music 不是对象")
    music = read_music(data)
    errors.extend(validate_music(music, rules))
    res = resolve_track(music.get("track"), pdir, rules)
    if not res["ok"]:
        errors.append(res.get("reason") or f"配乐曲目不可用：{music.get('track')}")

    raw_audio = data.get("audio")
    if raw_audio is not None and not isinstance(raw_audio, dict):
        errors.append("audio 不是对象")
    else:
        a = raw_audio if isinstance(raw_audio, dict) else {}
        for kind in AUDIO_TRACK_KINDS:
            if kind in a and not isinstance(a.get(kind), dict):
                errors.append(f"audio.{kind} 不是对象")
            else:
                errors.extend(validate_audio_edit(read_audio_edit(data, kind), rules, f"audio.{kind}"))
    raw_tracks = data.get("tracks")
    if raw_tracks is not None and not isinstance(raw_tracks, dict):
        errors.append("tracks 不是对象")
    else:
        e, w = validate_tracks(raw_tracks if isinstance(raw_tracks, dict) else {}, rules)
        errors.extend(e)
        warnings.extend(w)

    media = data.get("media")
    m = media if isinstance(media, dict) else {}
    for key in AUDIO_TRACK_KINDS:
        ok, path = _media_file_status(pdir, m, key)
        if path and not ok:
            warnings.append(f"找不到 {key} 素材文件：{path}")
    return {"errors": errors, "warnings": warnings}


def project_audio_summary(project_dir: str | Path, data: dict, rules: dict) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    music = read_music(data)
    track_info = resolve_track(music.get("track"), pdir, rules)
    vol, vol_ok = _finite_number(music.get("volume"))
    eff = compute_effective_music_db(music.get("volume"), rules)
    audio_out: dict = {}
    for kind in AUDIO_TRACK_KINDS:
        edit = read_audio_edit(data, kind)
        gain, gain_ok = _finite_number(edit.get("gain"))
        parts = edit.get("parts") or []
        muted_count = sum(1 for p in parts if isinstance(p, dict) and p.get("muted"))
        removed_count = sum(1 for p in parts if isinstance(p, dict) and p.get("removed"))
        audio_out[kind] = {
            "gain": gain if gain_ok else edit.get("gain"),
            "gain_ok": gain_ok,
            "splits": edit.get("splits") or [],
            "parts": parts,
            "parts_count": len(parts),
            "muted_count": muted_count,
            "removed_count": removed_count,
        }
    checks = validate_project_audio(data, pdir, rules)
    return {
        "project": str(pdir),
        "name": data.get("name"),
        "duration": data.get("duration"),
        "music": {
            "track": music.get("track"),
            "track_info": track_info,
            "track_label": track_label(music.get("track"), pdir, rules),
            "volume": music.get("volume"),
            "volume_ok": vol_ok,
            "volume_in_range": bool(
                vol_ok
                and vol is not None
                and float((rules.get("music") or {}).get("volume_min", 0.0))
                <= vol
                <= float((rules.get("music") or {}).get("volume_max", 1.0))
            ),
            "effective_db": None if eff is None or math.isinf(eff) else round(eff, 2),
            "fade": music.get("fade"),
        },
        "audio": audio_out,
        "tracks": read_tracks(data),
        "has_voice": has_voice_source(data),
        "errors": checks["errors"],
        "warnings": checks["warnings"],
    }


def track_label(track: Any, project_dir: str | Path, rules: dict) -> str:
    if track is None or (isinstance(track, str) and track.strip() == ""):
        return "null（不放配乐）"
    if is_builtin_track(track, rules):
        spec = (rules.get("tracks") or {}).get(track) or {}
        return f"{track}（{spec.get('name') or track}）"
    res = resolve_track(track, project_dir, rules)
    if res["kind"] == "imported":
        suffix = "" if res["ok"] else "，文件缺失"
        return f"{track}（导入曲目{suffix}）"
    return f"{track}（未知曲目）"


# ---------------------------------------------------------------------------
# 工程定位、读写、备份与原子写
# ---------------------------------------------------------------------------


def spacecut_root(root: str | Path | None = None) -> Path:
    if root:
        return Path(root).expanduser()
    env = os.environ.get("SPACECUT_ROOT")
    if env:
        return Path(env).expanduser()
    return DEFAULT_SPACECUT_ROOT


def resolve_project(project_arg: str | Path | None = None, root: str | Path | None = None) -> Path:
    if not project_arg:
        raise AudioInputError(
            "必须用 --project 明确指定工程目录，不默认选第一个；可先运行 projects 查看候选工程和成片"
        )
    raw = str(project_arg)
    base = spacecut_root(root)
    p = Path(raw).expanduser()
    candidates = [p, base / raw, base / (raw + ".srproj")]
    for cand in candidates:
        if cand.exists():
            if cand.is_file():
                if cand.name == "project.json":
                    return cand.parent.resolve()
                raise AudioInputError(f"工程路径是文件，不是目录：{cand}")
            if (cand / "project.json").exists() or cand.suffix == ".srproj":
                return cand.resolve()
    raise AudioInputError(f"找不到工程：{project_arg}")


def load_project_json(project_dir: str | Path) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    if not pdir.exists() or not pdir.is_dir():
        raise AudioInputError(f"工程目录不存在：{pdir}")
    pj = pdir / "project.json"
    if not pj.exists():
        raise AudioInputError(f"工程缺少 project.json：{pdir}")
    try:
        raw = pj.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise AudioInputError(f"project.json 无法解析：{pj}（{exc}）") from exc
    if not isinstance(data, dict):
        raise AudioInputError(f"project.json 顶层不是对象：{pj}")
    return data


def list_projects(root: str | Path | None = None) -> list[dict]:
    base = spacecut_root(root)
    items: list[dict] = []
    if not base.exists() or not base.is_dir():
        return items
    dirs = [p for p in base.iterdir() if p.is_dir() and p.suffix == ".srproj"]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for pdir in dirs:
        entry: dict = {"path": str(pdir), "name": pdir.name, "modified": None, "duration": None, "music_track": None}
        try:
            entry["modified"] = datetime.fromtimestamp(pdir.stat().st_mtime).isoformat(timespec="seconds")
        except OSError:
            pass
        pj = pdir / "project.json"
        if pj.exists():
            try:
                data = load_project_json(pdir)
                entry["name"] = data.get("name") or pdir.name
                entry["duration"] = data.get("duration")
                entry["music_track"] = read_music(data).get("track")
                media = data.get("media") if isinstance(data.get("media"), dict) else {}
                entry["has_mic"] = bool(media.get("mic"))
                entry["has_system"] = bool(media.get("system"))
            except AudioInputError as exc:
                entry["error"] = str(exc)
        else:
            entry["error"] = "缺少 project.json"
        items.append(entry)
    return items


def list_videos(
    root: str | Path | None = None,
    limit: int = 30,
    export_root: str | Path | None = DEFAULT_EXPORT_ROOT,
) -> list[dict]:
    """列出可能作为混音输入的成片：SpaceCut 根目录、默认导出目录以及工程目录顶层。"""

    base = spacecut_root(root)
    dirs: list[Path] = []
    scan = [base]
    if export_root is not None:
        scan.insert(1, Path(export_root).expanduser())
    for d in scan:
        if d.exists() and d.is_dir() and d not in dirs:
            dirs.append(d)
    if base.exists() and base.is_dir():
        for p in base.iterdir():
            if p.is_dir() and p.suffix == ".srproj" and p not in dirs:
                dirs.append(p)
    found: list[dict] = []
    seen: set[str] = set()
    for d in dirs:
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for f in entries:
            if not f.is_file() or f.suffix.lower() not in VIDEO_EXTS:
                continue
            key = str(f.resolve())
            if key in seen:
                continue
            seen.add(key)
            try:
                st = f.stat()
                found.append(
                    {
                        "path": key,
                        "name": f.name,
                        "size": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    }
                )
            except OSError:
                continue
    found.sort(key=lambda x: x.get("modified") or "", reverse=True)
    return found[:limit]


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing_mode = None
    if target.exists():
        try:
            existing_mode = target.stat().st_mode & 0o777
        except OSError:
            existing_mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_name, existing_mode if existing_mode is not None else 0o644)
        except OSError:
            pass
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def atomic_write_json(path: str | Path, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_copy_file(src: str | Path, dst: str | Path) -> None:
    src_path = Path(src)
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst_path.name}.tmp-", dir=str(dst_path.parent))
    try:
        with os.fdopen(fd, "wb") as out_fh, open(src_path, "rb") as in_fh:
            shutil.copyfileobj(in_fh, out_fh, length=1024 * 1024)
            out_fh.flush()
            os.fsync(out_fh.fileno())
        try:
            os.chmod(tmp_name, 0o644)
        except OSError:
            pass
        os.replace(tmp_name, dst_path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def backup_file_with_timestamp(path: str | Path) -> Path:
    target = Path(path)
    if not target.exists() or target.is_dir():
        raise AudioInputError(f"找不到要备份的文件：{target}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = target.with_name(f"{target.name}.bak-{stamp}")
    n = 2
    while candidate.exists():
        candidate = target.with_name(f"{target.name}.bak-{stamp}-{n}")
        n += 1
    try:
        raw = target.read_bytes()
    except OSError as exc:
        raise AudioEnvError(f"无法读取文件进行备份：{target}（{exc}）") from exc
    atomic_write_bytes(candidate, raw)
    return candidate


def backup_project_json(project_dir: str | Path) -> Path:
    pdir = Path(project_dir).expanduser().resolve()
    pj = pdir / "project.json"
    if not pj.exists():
        raise AudioInputError(f"找不到 project.json，无法备份：{pj}")
    return backup_file_with_timestamp(pj)


def sha1_file(path: str | Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def is_spacecut_running() -> bool:
    pgrep = shutil.which("pgrep")
    if not pgrep:
        return False
    try:
        res = run_with_timeout([pgrep, "-x", "SpaceCut"], timeout=3.0)
        return res["returncode"] == 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 外部命令硬超时
# ---------------------------------------------------------------------------


def _kill_process(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_with_timeout(
    cmd: Sequence[str | os.PathLike],
    timeout: float,
    *,
    cwd: str | Path | None = None,
    input_text: str | None = None,
) -> dict:
    """运行外部命令并施加硬超时，超时后连同子进程一起结束。"""

    if timeout is None or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise AudioInputError("超时时间必须是大于 0 的秒数")
    argv = [str(c) for c in cmd]
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd else None,
            start_new_session=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise AudioEnvError(f"找不到命令：{argv[0]}") from exc
    except OSError as exc:
        raise AudioEnvError(f"无法启动命令 {argv[0]}：{exc}") from exc
    try:
        out, err = proc.communicate(input=input_text, timeout=float(timeout))
    except subprocess.TimeoutExpired:
        _kill_process(proc)
        try:
            proc.communicate(timeout=2)
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        raise AudioEnvError(f"命令超时（{timeout} 秒）：{argv[0]}")
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream and not stream.closed:
                stream.close()
        except OSError:
            pass
    elapsed = round(time.monotonic() - started, 3)
    return {
        "returncode": proc.returncode,
        "stdout": out or "",
        "stderr": err or "",
        "cmd": argv,
        "elapsed": elapsed,
    }


def tail_text(text: str, limit: int = 400) -> str:
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    return "…" + s[-limit:]
