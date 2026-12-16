#!/usr/bin/env python3
"""工程写入：备份、原子写、回读校验、回滚，以及导入音乐到工程 media。"""

from __future__ import annotations

import copy
import json
import math
import shlex
from datetime import datetime
from pathlib import Path
from typing import Any

import au_model as M

PLAN_KIND = "spacecut-audio-plan"
PLAN_VERSION = 1
IMPORT_KIND = "spacecut-audio-import-plan"


# ---------------------------------------------------------------------------
# 方案文件读取与目标校验
# ---------------------------------------------------------------------------


def load_plan(path: str | Path) -> dict:
    p = Path(path).expanduser()
    if not p.exists() or p.is_dir():
        raise M.AudioInputError(f"找不到方案文件：{p}")
    try:
        plain = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise M.AudioInputError(f"方案文件无法解析：{p}（{exc}）") from exc
    if not isinstance(plain, dict):
        raise M.AudioInputError(f"方案文件顶层不是对象：{p}")
    if plain.get("kind") != PLAN_KIND:
        raise M.AudioInputError(f"方案文件类型不是 {PLAN_KIND}：{p}")
    try:
        version = int(plain.get("version", 0))
    except (TypeError, ValueError) as exc:
        raise M.AudioInputError(f"方案版本无效：{p}") from exc
    if version != PLAN_VERSION:
        raise M.AudioInputError(f"方案版本不支持：{version}，当前只支持 {PLAN_VERSION}")
    if not isinstance(plain.get("target"), dict):
        raise M.AudioInputError("方案文件缺少 target 对象")
    return plain


def _check_plan_project(plan: dict, project_dir: Path) -> None:
    raw = plan.get("project")
    if isinstance(raw, str) and raw.strip():
        try:
            plan_p = Path(raw).expanduser().resolve()
        except OSError:
            return
        if plan_p != project_dir.resolve():
            raise M.AudioInputError(
                f"方案文件对应的工程是 {plan_p}，与 --project {project_dir.resolve()} 不一致；"
                "请对当前工程重新生成方案"
            )


def validate_target(target: Any, project_dir: Path, rules: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(target, dict):
        return ["方案缺少 target 对象"]
    music = target.get("music")
    audio = target.get("audio")
    tracks = target.get("tracks")
    if not music and not audio and not tracks:
        errors.append("方案没有任何可写入的字段")
        return errors
    mcfg = rules.get("music") or {}
    if music is not None:
        if not isinstance(music, dict):
            errors.append("target.music 不是对象")
        else:
            for k in music:
                if k not in M.MUSIC_KEYS:
                    errors.append(f"target.music 有不支持的字段：{k}")
            if "track" in music:
                track = music.get("track")
                if track is not None and not isinstance(track, str):
                    errors.append("music.track 必须是字符串或 null")
                elif isinstance(track, str) and track.strip() != "":
                    res = M.resolve_track(track, project_dir, rules)
                    if not res["ok"]:
                        errors.append(res.get("reason") or f"music.track 不可用：{track}")
            if "volume" in music:
                v = music.get("volume")
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                    errors.append("music.volume 必须是数字")
                else:
                    vmin = float(mcfg.get("volume_min", 0.0))
                    vmax = float(mcfg.get("volume_max", 1.0))
                    if float(v) < vmin or float(v) > vmax:
                        errors.append(f"music.volume={v} 超出范围 {vmin} 到 {vmax}")
            if "fade" in music and not isinstance(music.get("fade"), bool):
                errors.append("music.fade 必须是 true 或 false")
    if audio is not None:
        if not isinstance(audio, dict):
            errors.append("target.audio 不是对象")
        else:
            acfg = rules.get("audio") or {}
            gmin = float(acfg.get("gain_min", -60.0))
            gmax = float(acfg.get("gain_max", 20.0))
            pmin = float(acfg.get("part_gain_min", gmin))
            pmax = float(acfg.get("part_gain_max", gmax))
            for kind, edit in audio.items():
                if kind not in M.AUDIO_TRACK_KINDS:
                    errors.append(f"target.audio 有不支持的音轨：{kind}")
                    continue
                if not isinstance(edit, dict):
                    errors.append(f"target.audio.{kind} 不是对象")
                    continue
                for k in edit:
                    if k not in M.AUDIO_EDIT_KEYS:
                        errors.append(f"target.audio.{kind} 有不支持的字段：{k}")
                if "gain" in edit:
                    g = edit.get("gain")
                    if isinstance(g, bool) or not isinstance(g, (int, float)) or not math.isfinite(float(g)):
                        errors.append(f"audio.{kind}.gain 必须是数字")
                    elif float(g) < gmin or float(g) > gmax:
                        errors.append(f"audio.{kind}.gain={g} 超出范围 {gmin} 到 {gmax} dB")
                if "splits" in edit:
                    splits = edit.get("splits")
                    if not isinstance(splits, list):
                        errors.append(f"audio.{kind}.splits 必须是数组")
                    else:
                        for i, s in enumerate(splits):
                            if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(float(s)) or float(s) < 0:
                                errors.append(f"audio.{kind}.splits[{i}] 不是有效的非负时间")
                if "parts" in edit:
                    parts = edit.get("parts")
                    if not isinstance(parts, list):
                        errors.append(f"audio.{kind}.parts 必须是数组")
                    else:
                        for i, p in enumerate(parts):
                            if not isinstance(p, dict):
                                errors.append(f"audio.{kind}.parts[{i}] 不是对象")
                                continue
                            start = p.get("start")
                            end = p.get("end")
                            if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(float(start)) or float(start) < 0:
                                errors.append(f"audio.{kind}.parts[{i}].start 不是有效的非负时间")
                            if isinstance(end, bool) or not isinstance(end, (int, float)) or not math.isfinite(float(end)):
                                errors.append(f"audio.{kind}.parts[{i}].end 必须是数字")
                            elif not isinstance(start, bool) and isinstance(start, (int, float)) and float(end) <= float(start):
                                errors.append(f"audio.{kind}.parts[{i}] 的 end 必须大于 start")
                            pg = p.get("gain", 0.0)
                            if isinstance(pg, bool) or not isinstance(pg, (int, float)) or not math.isfinite(float(pg)):
                                errors.append(f"audio.{kind}.parts[{i}].gain 必须是数字")
                            elif float(pg) < pmin or float(pg) > pmax:
                                errors.append(f"audio.{kind}.parts[{i}].gain={pg} 超出范围 {pmin} 到 {pmax} dB")
                            for bkey in ("muted", "removed"):
                                if bkey in p and not isinstance(p.get(bkey), bool):
                                    errors.append(f"audio.{kind}.parts[{i}].{bkey} 必须是 true 或 false")
    if tracks is not None:
        if not isinstance(tracks, dict):
            errors.append("target.tracks 不是对象")
        else:
            allowed = (rules.get("track_switches") or {}).get("keys") or list(M.TRACK_KEYS)
            for k, v in tracks.items():
                if k not in allowed:
                    errors.append(f"target.tracks 有不支持的轨道：{k}")
                if not isinstance(v, bool):
                    errors.append(f"tracks.{k} 必须是 true 或 false")
    return errors


def _normalize_part(p: dict) -> dict:
    out = {
        "start": float(p["start"]),
        "end": float(p["end"]),
        "gain": float(p.get("gain", 0.0)),
        "muted": bool(p.get("muted", False)),
        "removed": bool(p.get("removed", False)),
    }
    return out


def merge_target(data: dict, target: dict) -> dict:
    """把方案 target 合并进工程数据副本，只改 music、audio、tracks。"""

    new = copy.deepcopy(data)
    if target.get("music") is not None:
        cur = new.get("music") if isinstance(new.get("music"), dict) else {}
        m = dict(cur)
        tm = target["music"]
        if "track" in tm:
            track = tm.get("track")
            m["track"] = None if track is None or str(track).strip() == "" else str(track)
        if "volume" in tm:
            m["volume"] = float(tm["volume"])
        if "fade" in tm:
            m["fade"] = bool(tm["fade"])
        new["music"] = m
    if target.get("audio") is not None:
        cur = new.get("audio") if isinstance(new.get("audio"), dict) else {}
        a = dict(cur)
        ta = target["audio"]
        for kind in M.AUDIO_TRACK_KINDS:
            if kind not in ta:
                continue
            existing = a.get(kind) if isinstance(a.get(kind), dict) else {}
            e = dict(existing)
            te = ta[kind]
            if "gain" in te:
                e["gain"] = float(te["gain"])
            if "splits" in te:
                e["splits"] = sorted(float(x) for x in te["splits"])
            if "parts" in te:
                e["parts"] = [_normalize_part(p) for p in te["parts"]]
            if "gain" not in e:
                e["gain"] = 0.0
            if "splits" not in e:
                e["splits"] = []
            if "parts" not in e:
                e["parts"] = []
            a[kind] = e
        new["audio"] = a
    if target.get("tracks") is not None:
        cur = new.get("tracks") if isinstance(new.get("tracks"), dict) else {}
        tr = dict(cur)
        for k, v in target["tracks"].items():
            tr[k] = bool(v)
        for k in M.TRACK_KEYS:
            tr.setdefault(k, True)
        new["tracks"] = tr
    return new


# ---------------------------------------------------------------------------
# 差异比较
# ---------------------------------------------------------------------------


def _view(data: dict) -> dict:
    music = M.read_music(data)
    audio = {}
    for kind in M.AUDIO_TRACK_KINDS:
        e = M.read_audio_edit(data, kind)
        audio[kind] = {"gain": e.get("gain"), "splits": e.get("splits"), "parts": e.get("parts")}
    return {"music": music, "audio": audio, "tracks": M.read_tracks(data)}


def _num_eq(a: Any, b: Any) -> tuple[bool, bool]:
    """返回 (是否相等, 是否都是数字)。"""

    an = not isinstance(a, bool) and isinstance(a, (int, float))
    bn = not isinstance(b, bool) and isinstance(b, (int, float))
    if not an or not bn:
        return (a == b, False)
    return (abs(float(a) - float(b)) <= 1e-9, True)


def diff_sections(before_data: dict, after_data: dict) -> list[dict]:
    """比较两个工程数据在 music、audio、tracks 上的语义差异。"""

    b = _view(before_data)
    a = _view(after_data)
    changes: list[dict] = []
    if b["music"].get("track") != a["music"].get("track"):
        changes.append({"field": "music.track", "before": b["music"].get("track"), "after": a["music"].get("track")})
    eq, both_num = _num_eq(b["music"].get("volume"), a["music"].get("volume"))
    if not eq:
        changes.append({"field": "music.volume", "before": b["music"].get("volume"), "after": a["music"].get("volume")})
    if b["music"].get("fade") != a["music"].get("fade"):
        changes.append({"field": "music.fade", "before": b["music"].get("fade"), "after": a["music"].get("fade")})
    for kind in M.AUDIO_TRACK_KINDS:
        eq, _ = _num_eq(b["audio"][kind].get("gain"), a["audio"][kind].get("gain"))
        if not eq:
            changes.append(
                {"field": f"audio.{kind}.gain", "before": b["audio"][kind].get("gain"), "after": a["audio"][kind].get("gain")}
            )
        if b["audio"][kind].get("splits") != a["audio"][kind].get("splits"):
            changes.append(
                {"field": f"audio.{kind}.splits", "before": b["audio"][kind].get("splits"), "after": a["audio"][kind].get("splits")}
            )
        if b["audio"][kind].get("parts") != a["audio"][kind].get("parts"):
            changes.append(
                {"field": f"audio.{kind}.parts", "before": b["audio"][kind].get("parts"), "after": a["audio"][kind].get("parts")}
            )
    for key in M.TRACK_KEYS:
        if b["tracks"].get(key) != a["tracks"].get(key):
            changes.append({"field": f"tracks.{key}", "before": b["tracks"].get(key), "after": a["tracks"].get(key)})
    return changes


def _attach_plan_meta(changes: list[dict], plan: dict) -> list[dict]:
    meta = {}
    for item in plan.get("changes") or []:
        if isinstance(item, dict) and item.get("field"):
            meta[str(item["field"])] = item
    out = []
    for c in changes:
        m = meta.get(c["field"], {})
        item = dict(c)
        if m.get("impact"):
            item["impact"] = m["impact"]
        if m.get("reason"):
            item["reason"] = m["reason"]
        out.append(item)
    return out


def _fmt_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "null"
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def format_changes_text(changes: list[dict]) -> list[str]:
    if not changes:
        return ["  无，当前工程已与方案一致"]
    lines = []
    for i, c in enumerate(changes, 1):
        text = f"  {i}. {c.get('field')}：{_fmt_value(c.get('before'))} 改为 {_fmt_value(c.get('after'))}"
        if c.get("impact"):
            text += f"；影响：{c['impact']}"
        if c.get("reason"):
            text += f"；理由：{c['reason']}"
        lines.append(text)
    return lines


# ---------------------------------------------------------------------------
# 校验与恢复
# ---------------------------------------------------------------------------


def verify_project_after_write(
    project_dir: Path,
    expected: dict,
    rules: dict,
    *,
    before_data: dict | None = None,
    target: dict | None = None,
) -> dict:
    pdir = project_dir
    try:
        read_data = M.load_project_json(pdir)
    except M.AudioInputError as exc:
        raise M.AudioVerifyError(f"回读校验失败：project.json 不合法（{exc}）") from exc
    checks: list[str] = ["project.json JSON 合法"]
    diffs = diff_sections(expected, read_data)
    if diffs:
        fields = "、".join(str(d.get("field")) for d in diffs)
        raise M.AudioVerifyError(f"回读校验失败：写入内容与方案不一致（{fields}）")
    checks.append("music、audio、tracks 回读与方案一致")
    check = M.validate_project_audio(read_data, pdir, rules)
    if check["errors"]:
        raise M.AudioVerifyError("回读校验失败：" + "；".join(check["errors"]))
    checks.append("字段范围合法：music.volume 在 0 到 1 内，audio 增益在 -60 到 20 dB 内")
    track = M.read_music(read_data).get("track")
    res = M.resolve_track(track, pdir, rules)
    if not res["ok"]:
        raise M.AudioVerifyError(f"回读校验失败：{res.get('reason') or track}")
    if res["kind"] == "imported":
        full = M.spacecut_track_path(track, pdir)
        if full is None or not full.exists():
            raise M.AudioVerifyError(f"回读校验失败：工程内找不到导入的音乐文件 {res.get('rel')}")
        checks.append(f"导入曲目文件存在：{res.get('rel')}")
    checks.append(f"music.track={track if track is not None else 'null'} 可按 SpaceCut 规则读取")
    if before_data is not None and target is not None:
        b = _view(before_data)
        a = _view(read_data)
        ta = target.get("audio") if isinstance(target.get("audio"), dict) else {}
        for kind in M.AUDIO_TRACK_KINDS:
            te = ta.get(kind) if isinstance(ta.get(kind), dict) else {}
            if "parts" not in te and b["audio"][kind].get("parts") != a["audio"][kind].get("parts"):
                raise M.AudioVerifyError(f"回读校验失败：audio.{kind}.parts 未被方案涉及却被改动")
            if "splits" not in te and b["audio"][kind].get("splits") != a["audio"][kind].get("splits"):
                raise M.AudioVerifyError(f"回读校验失败：audio.{kind}.splits 未被方案涉及却被改动")
        checks.append("未涉及的 audio parts 与 splits 保持原样")
    return {"ok": True, "checks": checks, "warnings": list(check["warnings"])}


def _restore_project_bytes(project_dir: Path, raw: bytes) -> None:
    pj = project_dir / "project.json"
    M.atomic_write_bytes(pj, raw)


def _rollback_hint(project_dir: Path, backup: Path | None) -> str | None:
    if backup is None:
        return None
    return (
        f"python3 scripts/audio_tool.py rollback --project {shlex.quote(str(project_dir))} "
        f"--backup {shlex.quote(str(backup))} --confirm"
    )


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------


def preview_apply(project_dir: str | Path, plan: dict, rules: dict) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    _check_plan_project(plan, pdir)
    data = M.load_project_json(pdir)
    target = plan.get("target")
    errors = validate_target(target, pdir, rules)
    if errors:
        raise M.AudioInputError("方案无效：" + "；".join(errors))
    merged = merge_target(data, target)
    changes = _attach_plan_meta(diff_sections(data, merged), plan)
    warnings = [str(w) for w in (plan.get("warnings") or [])]
    return {
        "mode": "apply",
        "confirmed": False,
        "project": str(pdir),
        "plan_project": plan.get("project"),
        "changes": changes,
        "warnings": warnings,
        "message": "未加 --confirm，只预览，未写入任何文件",
    }


def apply_plan(
    project_dir: str | Path,
    plan: dict,
    rules: dict,
    *,
    check_running: bool = True,
    force: bool = False,
) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    _check_plan_project(plan, pdir)
    data = M.load_project_json(pdir)
    target = plan.get("target")
    errors = validate_target(target, pdir, rules)
    if errors:
        raise M.AudioInputError("方案无效：" + "；".join(errors))
    merged = merge_target(data, target)
    changes = _attach_plan_meta(diff_sections(data, merged), plan)
    warnings = [str(w) for w in (plan.get("warnings") or [])]
    pj = pdir / "project.json"

    if not changes:
        check = M.validate_project_audio(data, pdir, rules)
        if check["errors"]:
            raise M.AudioVerifyError("工程当前声音字段有问题，方案没有覆盖：" + "；".join(check["errors"]))
        warnings.extend(check["warnings"])
        return {
            "mode": "apply",
            "confirmed": True,
            "project": str(pdir),
            "changed": False,
            "backup": None,
            "changes": [],
            "verification": {"ok": True, "checks": ["工程声音字段已与方案一致，无需写入", "字段范围合法"]},
            "warnings": _dedup(warnings),
            "rollback_hint": None,
            "message": "工程声音字段已与方案一致，未写入也未新建备份",
        }

    if check_running and not force and M.is_spacecut_running():
        raise M.AudioEnvError(
            "检测到 SpaceCut 正在运行，请先退出 App 再执行写入；确认风险后可加 --force 直接写 project.json"
        )

    backup: Path | None = None
    backup_raw: bytes | None = None
    try:
        backup = M.backup_project_json(pdir)
        backup_raw = backup.read_bytes()
        M.atomic_write_json(pj, merged)
        verification = verify_project_after_write(pdir, merged, rules, before_data=data, target=target)
    except M.AudioVerifyError as exc:
        if backup_raw is not None:
            try:
                _restore_project_bytes(pdir, backup_raw)
            except Exception:
                pass
            raise M.AudioVerifyError(f"{exc}；已从备份 {backup} 恢复 project.json") from exc
        raise
    warnings = _dedup(warnings + list(verification.pop("warnings", [])))
    if force:
        warnings = [w for w in warnings if "SpaceCut 正在运行" not in w]
    return {
        "mode": "apply",
        "confirmed": True,
        "project": str(pdir),
        "changed": True,
        "backup": str(backup),
        "changes": changes,
        "verification": verification,
        "warnings": warnings,
        "rollback_hint": _rollback_hint(pdir, backup),
        "message": f"已写入 {pj}",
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


# ---------------------------------------------------------------------------
# 导入音乐
# ---------------------------------------------------------------------------


def _validate_audio_file(src: Path, rules: dict) -> None:
    if not src.exists() or not src.is_file():
        raise M.AudioInputError(f"找不到音乐文件：{src}")
    allowed = [str(e).lower() for e in ((rules.get("import") or {}).get("allowed_ext") or [])]
    if allowed and src.suffix.lower() not in allowed:
        raise M.AudioInputError(
            f"不支持的音频扩展名 {src.suffix or '（空）'}；支持：{'、'.join(allowed)}"
        )
    try:
        size = src.stat().st_size
    except OSError as exc:
        raise M.AudioInputError(f"无法读取音乐文件：{src}（{exc}）") from exc
    if size <= 0:
        raise M.AudioInputError(f"音乐文件为空：{src}")


def build_import_plan(project_dir: str | Path, src_path: str | Path, data: dict, rules: dict) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    src = Path(src_path).expanduser()
    _validate_audio_file(src, rules)
    imp = rules.get("import") or {}
    media_dir = str(imp.get("media_dir") or "media")
    dst_name = M.import_file_name(src, rules)
    dst = pdir / media_dir / dst_name
    track_value = M.import_track_value(src, rules)
    size = src.stat().st_size
    if dst.exists() and not dst.is_file():
        raise M.AudioInputError(f"目标路径已存在且不是普通文件：{dst}")

    dst_exists = dst.exists() and dst.is_file()
    same_content = False
    if dst_exists:
        try:
            same_content = dst.stat().st_size == size and M.sha1_file(dst) == M.sha1_file(src)
        except OSError:
            same_content = False
    copy_needed = not same_content
    overwrite_existing = dst_exists and not same_content

    track_before = M.read_music(data).get("track")
    track_changed = track_before != track_value
    before_label = M.track_label(track_before, pdir, rules)
    after_label = f"{track_value}（导入曲目）"

    changes: list[dict] = []
    warnings: list[str] = []
    if copy_needed:
        if overwrite_existing:
            before_desc = "已存在，内容不同"
            impact = "执行时先把旧文件备份到数据目录 backups 目录再覆盖"
        else:
            before_desc = "不存在"
            impact = "SpaceCut 通过 track 的 file: 相对路径读取工程内音乐"
        changes.append(
            {
                "file": str(dst),
                "field": f"{media_dir}/{dst_name}（媒体文件）",
                "before": before_desc,
                "after": f"复制 {src.name}（{size} 字节）",
                "impact": impact,
                "reason": "SpaceCut 导入音乐的做法是复制进工程 media 并加 music- 前缀",
            }
        )
        if overwrite_existing:
            warnings.append(
                f"目标文件 {media_dir}/{dst_name} 已存在且内容不同，执行时会先把旧文件备份到数据目录 backups 目录再覆盖"
            )
    if track_changed:
        changes.append(
            {
                "file": "project.json",
                "field": "music.track",
                "before": before_label,
                "after": after_label,
                "before_value": track_before,
                "after_value": track_value,
                "impact": "SpaceCut 导出时改用导入的曲目作为背景音乐",
                "reason": "导入音乐后 track 写成 file:相对工程的路径",
            }
        )
    checks = M.validate_project_audio(data, pdir, rules)
    for w in checks["warnings"]:
        warnings.append(f"工程现有提示：{w}")
    for e in checks["errors"]:
        if e.startswith("曲目") or "配乐曲目" in e or e.startswith("music.track"):
            continue
        warnings.append(f"工程现有问题（导入不改动这些字段）：{e}")
    return {
        "kind": IMPORT_KIND,
        "version": 1,
        "project": str(pdir),
        "project_name": data.get("name"),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "source": str(src),
        "destination": str(dst),
        "destination_name": f"{media_dir}/{dst_name}",
        "track": track_value,
        "size": size,
        "copy_needed": copy_needed,
        "destination_exists": dst_exists,
        "overwrite_existing": overwrite_existing,
        "track_changed": track_changed,
        "changes": changes,
        "warnings": _dedup(warnings),
        "license_note": rules.get("license_note")
        or "只用有权使用的曲目；需署名的记入视频简介；不确定授权就不用，先问用户。",
    }


def format_import_plan_text(plan: dict) -> list[str]:
    lines: list[str] = []
    name = plan.get("project_name") or Path(str(plan.get("project", ""))).name
    lines.append(f"导入音乐方案：{name}（{plan.get('project')}）")
    lines.append(f"源文件：{plan.get('source')}（{plan.get('size')} 字节）")
    lines.append(f"目标文件：{plan.get('destination')}")
    lines.append(f"music.track 目标值：{plan.get('track')}")
    lines.append("改动清单：")
    lines.extend(format_changes_text(plan.get("changes") or []))
    if plan.get("warnings"):
        lines.append("警告：")
        for w in plan["warnings"]:
            lines.append(f"  - {w}")
    lines.append(f"授权提示：{plan.get('license_note')}")
    return lines


def execute_import(
    project_dir: str | Path,
    src_path: str | Path,
    rules: dict,
    *,
    data_dir: str | Path,
    check_running: bool = True,
    force: bool = False,
) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    src = Path(src_path).expanduser()
    data = M.load_project_json(pdir)
    plan = build_import_plan(pdir, src, data, rules)
    dst = Path(plan["destination"])
    track_value = plan["track"]
    warnings = list(plan["warnings"])
    copy_needed = bool(plan["copy_needed"])
    track_changed = bool(plan["track_changed"])
    pj = pdir / "project.json"

    if not copy_needed and not track_changed:
        check = M.validate_project_audio(data, pdir, rules)
        if check["errors"]:
            raise M.AudioVerifyError("工程当前声音字段有问题，导入没有覆盖：" + "；".join(check["errors"]))
        warnings.extend(check["warnings"])
        return {
            "mode": "import",
            "confirmed": True,
            "project": str(pdir),
            "changed": False,
            "copied": False,
            "track": track_value,
            "source": str(src),
            "destination": str(dst),
            "project_backup": None,
            "media_backup": None,
            "verification": {"ok": True, "checks": ["音乐文件已在工程 media 内且内容一致，music.track 已指向它，无需写入"]},
            "warnings": _dedup(warnings),
            "message": "无需重复导入",
        }

    if check_running and not force and M.is_spacecut_running():
        raise M.AudioEnvError(
            "检测到 SpaceCut 正在运行，请先退出 App 再执行导入；确认风险后可加 --force 直接写 project.json"
        )

    project_backup: Path | None = None
    project_backup_raw: bytes | None = None
    media_backup: Path | None = None
    media_newly_created = copy_needed and not dst.exists()
    dst_old_raw: bytes | None = None
    expected = data

    try:
        if copy_needed:
            if dst.exists() and dst.is_file():
                dst_old_raw = dst.read_bytes()
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                bdir = Path(data_dir).expanduser().resolve() / "backups"
                media_backup = bdir / f"{pdir.name}-{stamp}-{dst.name}"
                M.atomic_write_bytes(media_backup, dst_old_raw)
            M.atomic_copy_file(src, dst)

        if track_changed:
            project_backup = M.backup_project_json(pdir)
            project_backup_raw = project_backup.read_bytes()
            new_data = copy.deepcopy(data)
            cur_music = new_data.get("music") if isinstance(new_data.get("music"), dict) else {}
            m = dict(cur_music)
            m["track"] = track_value
            mcfg = rules.get("music") or {}
            if "volume" not in m:
                m["volume"] = float(mcfg.get("volume_default", 0.2))
            if "fade" not in m:
                m["fade"] = bool(mcfg.get("fade_default", True))
            new_data["music"] = m
            M.atomic_write_json(pj, new_data)
            expected = new_data

        checks: list[str] = []
        if not dst.exists() or not dst.is_file():
            raise M.AudioVerifyError(f"回读校验失败：导入后的音乐文件不存在：{dst}")
        if dst.stat().st_size != src.stat().st_size or M.sha1_file(dst) != M.sha1_file(src):
            raise M.AudioVerifyError("回读校验失败：工程内音乐文件与源文件内容不一致")
        checks.append(f"音乐文件已就位：{plan['destination_name']}（{src.stat().st_size} 字节，内容与源文件一致）")
        try:
            read_data = M.load_project_json(pdir)
        except M.AudioInputError as exc:
            raise M.AudioVerifyError(f"回读校验失败：{exc}") from exc
        checks.append("project.json JSON 合法")
        if track_changed and M.read_music(read_data).get("track") != track_value:
            raise M.AudioVerifyError("回读校验失败：music.track 与期望值不一致")
        if track_changed:
            checks.append(f"music.track={track_value} 回读一致")
        check = M.validate_project_audio(read_data, pdir, rules)
        if check["errors"]:
            raise M.AudioVerifyError("回读校验失败：" + "；".join(check["errors"]))
        checks.append("music.volume 在 0 到 1 内，曲目可按 SpaceCut 规则解析")
        res = M.resolve_track(track_value, pdir, rules)
        if not res["ok"]:
            raise M.AudioVerifyError(f"回读校验失败：SpaceCut 按 track 读不到导入文件（{res.get('reason')}）")
        full = M.spacecut_track_path(track_value, pdir)
        if full is None or not full.exists():
            raise M.AudioVerifyError("回读校验失败：track 解析出的工程内路径不存在")
        checks.append(f"SpaceCut 按 track={track_value} 解析到 {full}，文件存在")
        warnings.extend(check["warnings"])
    except M.AudioVerifyError as exc:
        if project_backup_raw is not None:
            try:
                _restore_project_bytes(pdir, project_backup_raw)
            except Exception:
                pass
        if copy_needed:
            try:
                if media_newly_created:
                    if dst.exists():
                        dst.unlink()
                elif dst_old_raw is not None:
                    M.atomic_write_bytes(dst, dst_old_raw)
            except Exception:
                pass
        raise M.AudioVerifyError(f"{exc}；已恢复写入前的 project.json 和工程 media 文件") from exc

    rollback_parts = []
    if project_backup:
        rollback_parts.append(_rollback_hint(pdir, project_backup))
    if media_backup:
        rollback_parts.append(f"媒体文件备份在 {media_backup}，需要时复制回 {dst}")
    return {
        "mode": "import",
        "confirmed": True,
        "project": str(pdir),
        "changed": True,
        "copied": copy_needed,
        "track": track_value,
        "source": str(src),
        "destination": str(dst),
        "project_backup": str(project_backup) if project_backup else None,
        "media_backup": str(media_backup) if media_backup else None,
        "verification": {"ok": True, "checks": checks},
        "warnings": _dedup(warnings),
        "rollback_hint": "；".join(p for p in rollback_parts if p) or None,
        "message": "导入完成",
    }


# ---------------------------------------------------------------------------
# 回滚
# ---------------------------------------------------------------------------


def _resolve_backup(project_dir: Path, backup_arg: str | Path) -> tuple[Path, bytes, dict]:
    p = Path(backup_arg).expanduser()
    if not p.exists():
        alt = project_dir / str(backup_arg)
        if alt.exists():
            p = alt
    if not p.exists() or p.is_dir():
        raise M.AudioInputError(f"找不到备份文件：{backup_arg}")
    try:
        raw = p.read_bytes()
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise M.AudioInputError(f"备份文件不是合法的 project.json：{p}（{exc}）") from exc
    if not isinstance(data, dict) or not any(k in data for k in ("media", "duration", "name", "version")):
        raise M.AudioInputError(f"备份文件不像 SpaceCut 工程的 project.json：{p}")
    return p.resolve(), raw, data


def preview_rollback(project_dir: str | Path, backup_arg: str | Path) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    backup_path, raw, backup_data = _resolve_backup(pdir, backup_arg)
    current = M.load_project_json(pdir)
    changes = diff_sections(current, backup_data)
    return {
        "mode": "rollback",
        "confirmed": False,
        "project": str(pdir),
        "backup": str(backup_path),
        "changes": changes,
        "same_content": current == backup_data,
        "message": "未加 --confirm，只预览，未写入任何文件",
    }


def rollback_project(
    project_dir: str | Path,
    backup_arg: str | Path,
    *,
    check_running: bool = True,
    force: bool = False,
) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    backup_path, raw, backup_data = _resolve_backup(pdir, backup_arg)
    current = M.load_project_json(pdir)
    pj = pdir / "project.json"
    if current == backup_data:
        return {
            "mode": "rollback",
            "confirmed": True,
            "project": str(pdir),
            "changed": False,
            "restored_from": str(backup_path),
            "safety_backup": None,
            "verification": {"ok": True, "checks": ["当前 project.json 与备份内容一致，无需回滚"]},
            "message": "内容一致，未写入",
            "rollback_hint": None,
        }
    if check_running and not force and M.is_spacecut_running():
        raise M.AudioEnvError(
            "检测到 SpaceCut 正在运行，请先退出 App 再执行回滚；确认风险后可加 --force 直接写 project.json"
        )
    safety = M.backup_project_json(pdir)
    safety_raw = safety.read_bytes()
    try:
        M.atomic_write_bytes(pj, raw)
        try:
            read_data = M.load_project_json(pdir)
        except M.AudioInputError as exc:
            raise M.AudioVerifyError(f"回滚后 project.json 无法解析：{exc}") from exc
        if read_data != backup_data:
            raise M.AudioVerifyError("回滚后内容与备份不一致")
    except M.AudioVerifyError as exc:
        try:
            _restore_project_bytes(pdir, safety_raw)
        except Exception:
            pass
        raise M.AudioVerifyError(f"{exc}；已恢复回滚前的 project.json（{safety}）") from exc
    return {
        "mode": "rollback",
        "confirmed": True,
        "project": str(pdir),
        "changed": True,
        "restored_from": str(backup_path),
        "safety_backup": str(safety),
        "verification": {"ok": True, "checks": ["project.json JSON 合法", "回滚后内容与备份一致"]},
        "message": f"已用备份恢复 {pj}",
        "note": "回滚只恢复 project.json，不会删除工程 media 里已导入的文件",
        "rollback_hint": _rollback_hint(pdir, safety),
    }
