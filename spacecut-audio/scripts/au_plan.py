#!/usr/bin/env python3
"""配乐方案：先定情绪再找曲，换算音量，给出轨道开关建议，写成方案文件。"""

from __future__ import annotations

import json
import math
import re
import shlex
from datetime import datetime
from pathlib import Path
from typing import Any

import au_model as M

DEFAULT_MOOD = "干货"
PLAN_KIND = "spacecut-audio-plan"
PLAN_VERSION = 1


def available_moods(rules: dict) -> list[str]:
    return [str(k) for k in (rules.get("moods") or {}).keys()]


def resolve_mood(name: str | None, rules: dict) -> tuple[str, bool]:
    """返回规范情绪名与是否使用了默认值。"""

    raw = (name or "").strip()
    moods = rules.get("moods") or {}
    if not raw:
        if DEFAULT_MOOD in moods:
            return DEFAULT_MOOD, True
        return next(iter(moods.keys())), True
    if raw in moods:
        return raw, False
    for canonical, spec in moods.items():
        if not isinstance(spec, dict):
            continue
        aliases = [str(a) for a in (spec.get("aliases") or [])]
        if raw in aliases:
            return canonical, False
    options = "、".join(available_moods(rules))
    raise M.AudioInputError(f"未知情绪「{raw}」，可选：{options}")


def mood_track(mood: str, rules: dict) -> str:
    spec = (rules.get("moods") or {}).get(mood) or {}
    track = spec.get("track")
    if not isinstance(track, str) or not M.is_builtin_track(track, rules):
        raise M.AudioEnvError(f"规则里情绪「{mood}」对应的曲目无效：{track}")
    return track


def choose_track(project_dir: Path, rules: dict, mood: str, override: str | None) -> tuple[str, str]:
    """返回曲目值与来源说明。"""

    if override is not None and str(override).strip() != "":
        raw = str(override).strip()
        res = M.resolve_track(raw, project_dir, rules)
        if not res["ok"]:
            raise M.AudioInputError(f"指定的曲目不可用：{res.get('reason') or raw}")
        return raw, "用户指定曲目"
    return mood_track(mood, rules), "情绪对应曲目"


def plan_volume(has_voice: bool, rules: dict, override: float | None) -> dict:
    vspec = rules.get("volume") or {}
    mcfg = rules.get("music") or {}
    vmin = float(mcfg.get("volume_min", 0.0))
    vmax = float(mcfg.get("volume_max", 1.0))
    if override is not None:
        try:
            vol = float(override)
        except (TypeError, ValueError) as exc:
            raise M.AudioInputError("音量必须是 0 到 1 之间的数字") from exc
        if not math.isfinite(vol) or vol < vmin or vol > vmax:
            raise M.AudioInputError(f"音量 {override} 超出范围 {vmin} 到 {vmax}")
        eff = M.compute_effective_music_db(vol, rules)
        return {
            "volume": round(vol, 3),
            "target_db": round(eff, 2) if eff is not None and not math.isinf(eff) else None,
            "range_db": [float(vmin), float(vmax)],
            "has_voice": has_voice,
            "mode": "手动指定",
        }
    if has_voice:
        lo, hi = vspec.get("with_voice_db", [-26.0, -20.0])
        target_db = float(vspec.get("with_voice_target_db", -23.0))
    else:
        lo, hi = vspec.get("no_voice_db", [-16.0, -12.0])
        target_db = float(vspec.get("no_voice_target_db", -14.0))
    vol = M.volume_for_db(target_db, rules)
    eff = M.compute_effective_music_db(vol, rules)
    return {
        "volume": vol,
        "target_db": target_db,
        "effective_db": round(eff, 2) if eff is not None and not math.isinf(eff) else None,
        "range_db": [float(lo), float(hi)],
        "has_voice": has_voice,
        "mode": "按有无人声自动换算",
    }


def _normalize_gain(raw: Any, rules: dict, label: str, warnings: list[str]) -> float:
    acfg = rules.get("audio") or {}
    lo = float(acfg.get("gain_min", -60.0))
    hi = float(acfg.get("gain_max", 20.0))
    try:
        g = float(raw)
    except (TypeError, ValueError):
        warnings.append(f"工程现有 {label} 不是数字，方案将设为 {lo} dB")
        return lo
    if not math.isfinite(g):
        warnings.append(f"工程现有 {label} 不是有限数字，方案将设为 {lo} dB")
        return lo
    if g < lo:
        warnings.append(f"工程现有 {label}={g} dB 低于下限，方案将规整为 {lo} dB")
        return lo
    if g > hi:
        warnings.append(f"工程现有 {label}={g} dB 高于上限，方案将规整为 {hi} dB")
        return hi
    return g


def _track_suggestions(data: dict, rules: dict, audio: dict, tidy: bool = False) -> tuple[dict, list[dict]]:
    """
    轨道开关建议。默认不动轨道开关，只有显式要求整理轨道（tidy=True）时才提出：
    1. 工程没有人声或系统声素材来源，对应轨道却开着，建议关掉空轨道。
    2. 某条音轨的整轨音量已经落在静音下限，对应轨道开着，建议关掉。
    """

    media = data.get("media")
    m = media if isinstance(media, dict) else {}
    current = M.read_tracks(data)
    new = dict(current)
    suggestions: list[dict] = []
    if not tidy:
        return new, suggestions
    silence = float((rules.get("audio") or {}).get("gain_min", -60.0))
    for kind, label in (("mic", "麦克风"), ("system", "系统声音")):
        source = m.get(kind)
        has_source = isinstance(source, str) and source.strip() != ""
        if not has_source and new.get(kind, True):
            new[kind] = False
            suggestions.append(
                {
                    "field": f"tracks.{kind}",
                    "from": True,
                    "to": False,
                    "reason": f"工程没有{label}素材来源，关掉空的{label}轨道",
                    "impact": "时间轴上关掉空轨道，不进画面不出声，已有内容不删除",
                }
            )
            continue
        gain = audio[kind]["gain"]
        if isinstance(gain, (int, float)) and gain <= silence + 0.01 and new.get(kind, True):
            new[kind] = False
            suggestions.append(
                {
                    "field": f"tracks.{kind}",
                    "from": True,
                    "to": False,
                    "reason": f"{label}音轨整轨音量已在静音下限 {silence} dB，关掉轨道避免空响",
                    "impact": "时间轴上关掉静音轨道，不进画面不出声，已有内容不删除",
                }
            )
    return new, suggestions


def _same_number(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) <= 1e-9
    except (TypeError, ValueError):
        return a == b


def current_values(data: dict, rules: dict) -> dict:
    music = M.read_music(data)
    audio = {}
    for kind in M.AUDIO_TRACK_KINDS:
        edit = M.read_audio_edit(data, kind)
        audio[kind] = {
            "gain": edit.get("gain"),
            "splits": edit.get("splits"),
            "parts": edit.get("parts"),
        }
    return {"music": music, "audio": audio, "tracks": M.read_tracks(data)}


def build_plan(
    project_dir: str | Path,
    data: dict,
    rules: dict,
    *,
    mood: str | None = None,
    voice_mode: str = "auto",
    track: str | None = None,
    volume: float | None = None,
    tidy_tracks: bool = False,
) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    warnings: list[str] = []
    reasons: list[str] = []

    if voice_mode not in ("auto", "yes", "no"):
        raise M.AudioInputError("voice_mode 只能是 auto、yes 或 no")
    if voice_mode == "yes":
        has_voice = True
        reasons.append("按用户指定视为有人声旁白")
    elif voice_mode == "no":
        has_voice = False
        reasons.append("按用户指定视为没有人声旁白")
    else:
        has_voice = M.has_voice_source(data)
        reasons.append("检测到人声轨，按有旁白处理" if has_voice else "未检测到人声轨，按无旁白处理")

    mood_resolved, used_default = resolve_mood(mood, rules)
    if used_default and not (mood or "").strip():
        reasons.append(f"未指定情绪，按默认「{mood_resolved}」出方案")

    track_id, track_source = choose_track(pdir, rules, mood_resolved, track)
    mood_spec = (rules.get("moods") or {}).get(mood_resolved) or {}
    track_spec = (rules.get("tracks") or {}).get(track_id) or {}
    if track_source == "用户指定曲目":
        info = M.resolve_track(track_id, pdir, rules)
        reasons.append(f"用户指定曲目 {M.track_label(track_id, pdir, rules)}")
        if info.get("desc"):
            reasons.append(f"曲目说明：{info['desc']}")
    else:
        alt = [str(x) for x in (mood_spec.get("alt_tracks") or [])]
        alt_text = f"；备选：{'、'.join(alt)}" if alt else ""
        reasons.append(
            f"情绪「{mood_resolved}」：{mood_spec.get('reason', '')}。"
            f"选用 {track_id}（{track_spec.get('name', track_id)}）：{track_spec.get('desc', '')}{alt_text}"
        )

    vol_info = plan_volume(has_voice, rules, volume)
    target_volume = float(vol_info["volume"])
    eff = M.compute_effective_music_db(target_volume, rules)
    if vol_info["mode"] == "手动指定":
        reasons.append(f"用户指定 music.volume={target_volume}，按 SpaceCut 公式约 {eff:.1f} dB")
    elif has_voice:
        lo, hi = vol_info["range_db"]
        reasons.append(
            f"有旁白时 BGM 垫底目标 {lo:.0f} 到 {hi:.0f} dB，取中值 {vol_info['target_db']:.0f} dB；"
            f"按 SpaceCut 公式反推 music.volume={target_volume}（实际约 {eff:.1f} dB，人声系数按 1.0 估算）"
        )
    else:
        lo, hi = vol_info["range_db"]
        reasons.append(
            f"无旁白时 BGM 目标 {lo:.0f} 到 {hi:.0f} dB，取中值 {vol_info['target_db']:.0f} dB；"
            f"按 SpaceCut 公式反推 music.volume={target_volume}（实际约 {eff:.1f} dB）"
        )
    formula_note = (rules.get("music") or {}).get("formula_note")
    if formula_note:
        reasons.append(str(formula_note))

    target_music = {"track": track_id, "volume": target_volume, "fade": True}

    audio_current: dict = {}
    target_audio: dict = {}
    for kind in M.AUDIO_TRACK_KINDS:
        edit = M.read_audio_edit(data, kind)
        audio_current[kind] = {
            "gain": edit.get("gain"),
            "splits": edit.get("splits"),
            "parts": edit.get("parts"),
        }
        target_audio[kind] = {"gain": _normalize_gain(edit.get("gain", 0.0), rules, f"audio.{kind}.gain", warnings)}

    target_tracks, suggestions = _track_suggestions(data, rules, audio_current, tidy=tidy_tracks)
    for s in suggestions:
        reasons.append(f"{s['reason']}（{s['field']} 改为 false）")
    target_tracks = {k: bool(target_tracks.get(k, True)) for k in M.TRACK_KEYS}

    changes: list[dict] = []
    music_now = M.read_music(data)
    before_label = M.track_label(music_now.get("track"), pdir, rules)
    after_label = M.track_label(track_id, pdir, rules)
    if music_now.get("track") != track_id:
        changes.append(
            {
                "file": "project.json",
                "field": "music.track",
                "before": before_label,
                "after": after_label,
                "before_value": music_now.get("track"),
                "after_value": track_id,
                "impact": f"SpaceCut 导出时改用「{track_spec.get('name', track_id)}」作为背景音乐",
                "reason": f"情绪「{mood_resolved}」首选 {track_id}" if track_source != "用户指定曲目" else "用户指定曲目",
            }
        )
    if not _same_number(music_now.get("volume"), target_volume):
        eff_before = M.compute_effective_music_db(music_now.get("volume"), rules)
        bdesc = "无效值" if eff_before is None else (
            "静音" if math.isinf(eff_before) else f"约 {eff_before:.1f} dB"
        )
        changes.append(
            {
                "file": "project.json",
                "field": "music.volume",
                "before": f"{music_now.get('volume')}（{bdesc}）",
                "after": f"{target_volume}（约 {eff:.1f} dB）",
                "before_value": music_now.get("volume"),
                "after_value": target_volume,
                "impact": "调整背景音乐在成片里的响度，不改变音乐文件本身",
                "reason": f"目标 {vol_info.get('target_db')} dB，按 SpaceCut 平方公式换算",
            }
        )
    if music_now.get("fade") is not True:
        changes.append(
            {
                "file": "project.json",
                "field": "music.fade",
                "before": "true" if music_now.get("fade") is True else "false",
                "after": "true",
                "before_value": music_now.get("fade"),
                "after_value": True,
                "impact": "开头 1 秒淡入、结尾 2 秒淡出，避免硬切",
                "reason": "首尾淡入淡出，避免硬切",
            }
        )
    for kind in M.AUDIO_TRACK_KINDS:
        raw_gain = audio_current[kind].get("gain")
        new_gain = target_audio[kind]["gain"]
        before_num, before_ok = M._finite_number(raw_gain)
        if (not before_ok) or not _same_number(before_num, new_gain):
            changes.append(
                {
                    "file": "project.json",
                    "field": f"audio.{kind}.gain",
                    "before": f"{raw_gain} dB",
                    "after": f"{new_gain} dB",
                    "before_value": raw_gain,
                    "after_value": new_gain,
                    "impact": "整条音轨的增益，单位 dB，范围 -60 到 20",
                    "reason": "把工程现有值规整到 SpaceCut 允许范围",
                }
            )
    for key in M.TRACK_KEYS:
        old = M.read_tracks(data).get(key)
        new = target_tracks[key]
        if old != new:
            sug = next((s for s in suggestions if s["field"] == f"tracks.{key}"), None)
            changes.append(
                {
                    "file": "project.json",
                    "field": f"tracks.{key}",
                    "before": "true" if old else "false",
                    "after": "true" if new else "false",
                    "before_value": old,
                    "after_value": new,
                    "impact": sug["impact"] if sug else "时间轴上的轨道开关",
                    "reason": sug["reason"] if sug else "轨道开关建议",
                }
            )

    checks = M.validate_project_audio(data, pdir, rules)
    for e in checks["errors"]:
        fixed = (
            e.startswith("music.")
            or e.startswith("配乐曲目")
            or e.startswith("audio.mic.gain")
            or e.startswith("audio.system.gain")
        )
        if not fixed:
            warnings.append(f"工程现有问题（本次方案不处理）：{e}")
    for w in checks["warnings"]:
        warnings.append(f"工程现有提示：{w}")
    if M.is_spacecut_running():
        warnings.append("检测到 SpaceCut 正在运行，执行 apply 前建议先退出 App，或执行时加 --force 并自行承担被覆盖的风险")

    plan = {
        "kind": PLAN_KIND,
        "version": PLAN_VERSION,
        "project": str(pdir),
        "project_name": data.get("name"),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "mood": mood_resolved,
        "mood_requested": mood or DEFAULT_MOOD,
        "has_voice": has_voice,
        "voice_mode": voice_mode,
        "track_source": track_source,
        "volume_mode": vol_info["mode"],
        "tidy_tracks": bool(tidy_tracks),
        "target_db": vol_info.get("target_db"),
        "target": {
            "music": target_music,
            "audio": target_audio,
            "tracks": target_tracks,
        },
        "changes": changes,
        "reasons": reasons,
        "warnings": warnings,
        "license_note": rules.get("license_note")
        or "只用有权使用的曲目；需署名的记入视频简介；不确定授权就不用，先问用户。",
    }
    return plan


def _safe_name(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z._-]+", "-", name).strip("-._")
    return s or "project"


def write_plan_file(plan: dict, data_dir: str | Path, *, out_path: str | Path | None = None) -> Path:
    if out_path:
        target = Path(out_path).expanduser().resolve()
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        proj_name = Path(str(plan.get("project") or "")).name
        base = _safe_name(proj_name or str(plan.get("project_name") or "project"))
        target = Path(data_dir).expanduser().resolve() / "plans" / f"{base}-{stamp}.json"
        n = 2
        while target.exists():
            target = target.with_name(f"{base}-{stamp}-{n}.json")
            n += 1
    M.atomic_write_json(target, plan)
    return target


def apply_command_hint(plan_path: str | Path, project: str | Path | None = None) -> str:
    proj = shlex.quote(str(project)) if project else "<工程目录>"
    return (
        f"确认方法：把方案给用户看，用户明确回复「确认执行」后，运行 "
        f"python3 scripts/audio_tool.py apply --project {proj} --plan {shlex.quote(str(plan_path))} --confirm"
    )


def format_plan_text(plan: dict, plan_path: str | Path | None = None, rules: dict | None = None) -> list[str]:
    rules = rules or M.load_rules()
    lines: list[str] = []
    name = plan.get("project_name") or Path(str(plan.get("project", ""))).name
    lines.append(f"配乐方案：{name}（{plan.get('project')}）")
    lines.append(f"情绪：{plan.get('mood')}；人声：{'有旁白' if plan.get('has_voice') else '无旁白'}")
    target = plan.get("target") or {}
    music = target.get("music") or {}
    track = music.get("track")
    info = M.resolve_track(track, str(plan.get("project", "")), rules)
    lines.append(f"曲目：{info.get('track') or 'null'}（{info.get('name')}）")
    vol = music.get("volume")
    eff = M.compute_effective_music_db(vol, rules)
    eff_text = "无效值" if eff is None else ("静音" if math.isinf(eff) else f"约 {eff:.1f} dB")
    lines.append(f"音量：music.volume={vol}（{eff_text}）")
    lines.append(f"淡入淡出：{'开' if music.get('fade') else '关'}")
    tracks = target.get("tracks") or {}
    lines.append("轨道开关：" + "，".join(f"{k}={'开' if v else '关'}" for k, v in tracks.items()))
    lines.append("理由：")
    for r in plan.get("reasons") or []:
        lines.append(f"  - {r}")
    changes = plan.get("changes") or []
    lines.append("改动清单（project.json）：")
    if not changes:
        lines.append("  无，当前工程已与方案一致")
    else:
        for i, c in enumerate(changes, 1):
            lines.append(
                f"  {i}. {c.get('field')}：{c.get('before')} 改为 {c.get('after')}；"
                f"影响：{c.get('impact')}"
                + (f"；理由：{c.get('reason')}" if c.get("reason") else "")
            )
    warnings = plan.get("warnings") or []
    if warnings:
        lines.append("警告：")
        for w in warnings:
            lines.append(f"  - {w}")
    lines.append(f"授权提示：{plan.get('license_note')}")
    if plan_path:
        lines.append(f"方案文件：{plan_path}（本命令只写方案文件，不修改工程）")
        lines.append(apply_command_hint(plan_path, plan.get("project")))
    return lines
