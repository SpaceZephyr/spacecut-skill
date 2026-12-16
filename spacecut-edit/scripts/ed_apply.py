#!/usr/bin/env python3
"""写入：备份、原子写、回读校验、回滚；apply 与 restore 两条写流程。

所有写入都要显式确认（confirm=True）。没有确认时只输出方案，以退出码 2 结束，不碰文件。
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from ed_model import (
    EXIT_ENV,
    EXIT_OK,
    EXIT_PROBLEM,
    EXIT_USAGE,
    EXIT_WARN,
    EditError,
    app_running,
    build_time_map,
    is_canonical_cuts,
    load_project,
    normalize_cuts,
    r3,
    resolve_project_dir,
    subtitle_info,
    subtract_range,
)
from ed_plan import PLAN_SCHEMA, render_plan_text


# ---------------------------------------------------------------------------
# 原子写与备份
# ---------------------------------------------------------------------------


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """同目录临时文件 + os.replace，写坏不会留下半个 project.json。"""
    path = Path(path)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".tmp-", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def atomic_write_json(path: Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
    atomic_write_bytes(path, (text + "\n").encode("utf-8"))


def backup_file(path: Path) -> Path:
    """备份成 <文件名>.bak-YYYYMMDD-HHMMSS，同秒冲突追加序号。"""
    path = Path(path)
    ts = time.strftime("%Y%m%d-%H%M%S")
    cand = path.with_name(f"{path.name}.bak-{ts}")
    n = 2
    while cand.exists():
        cand = path.with_name(f"{path.name}.bak-{ts}-{n}")
        n += 1
    shutil.copy2(path, cand)
    return cand


def _ranges_equal(a: list[dict[str, Any]], b: list[dict[str, Any]], tol: float = 0.002) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        try:
            if abs(float(x["start"]) - float(y["start"])) > tol or abs(float(x["end"]) - float(y["end"])) > tol:
                return False
        except (KeyError, TypeError, ValueError):
            return False
    return True


def _range_covered(r: dict[str, Any], cuts: list[dict[str, Any]], tol: float = 0.002) -> bool:
    rs, re_ = float(r["start"]), float(r["end"])
    for c in cuts:
        try:
            cs, ce = float(c["start"]), float(c["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if cs - tol <= rs and ce + tol >= re_:
            return True
    return False


# ---------------------------------------------------------------------------
# 回读校验
# ---------------------------------------------------------------------------


def validate_apply_result(project_arg: str, plan: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    try:
        p = load_project(project_arg)
    except EditError as exc:
        return [f"回读 project.json 失败：{exc}"]
    duration = p.duration
    cuts = p.data.get("cuts") if isinstance(p.data.get("cuts"), list) else []

    # 1. cuts 合法、排序合并、与方案一致
    if not is_canonical_cuts(cuts, duration):
        errors.append("cuts 不是排序合并的规范区间（或越界、长度过小）")
    merged = plan.get("merged_cuts", [])
    if not _ranges_equal(cuts, merged):
        errors.append(f"cuts 与方案不一致：实际 {len(cuts)} 段，方案 {len(merged)} 段")

    # 2. 基础字段未被改动
    base = plan.get("base", {})
    if abs(float(p.data.get("duration", 0)) - float(base.get("duration", 0))) > 0.0005:
        errors.append("duration 被意外改动")
    if abs(float(p.data.get("speed", 1)) - float(base.get("speed", 1))) > 0.0005:
        errors.append("speed 被意外改动")

    # 3. autoCuts 已追加
    auto = p.data.get("autoCuts") if isinstance(p.data.get("autoCuts"), list) else []
    add = plan.get("auto_cuts_to_add", [])
    expected_total = int(base.get("autoCuts_count", 0)) + len(add)
    if len(auto) != expected_total:
        errors.append(f"autoCuts 数量不符：实际 {len(auto)}，应为 {expected_total}")
    by_id = {str(it.get("id")): it for it in auto if isinstance(it, dict)}
    for item in add:
        got = by_id.get(str(item.get("id")))
        if not got:
            errors.append(f"autoCuts 缺少新增记录 {item.get('id')}")
            continue
        if got.get("kind") != item.get("kind"):
            errors.append(f"autoCuts[{item.get('id')}].kind 不一致")
        if got.get("applied") is not True:
            errors.append(f"autoCuts[{item.get('id')}].applied 不是 true")
        if not _ranges_equal(got.get("ranges", []), item.get("ranges", [])):
            errors.append(f"autoCuts[{item.get('id')}].ranges 不一致")

    # 4. splits 不落在剪切内
    splits = p.data.get("splits") if isinstance(p.data.get("splits"), list) else []
    for s in splits:
        try:
            sv = float(s)
        except (TypeError, ValueError):
            continue
        if any(float(c["start"]) + 0.01 < sv < float(c["end"]) - 0.01 for c in cuts):
            errors.append(f"splits 里还有落在剪切内的分割点 {sv:.2f}")
            break

    # 5. 成片时长重算与方案一致
    tm = build_time_map(cuts, duration, p.speed)
    exp = plan.get("expected", {})
    if abs(tm.edited_duration - float(exp.get("edited_duration", 0))) > 0.02:
        errors.append(f"剪后时长不符：实际 {tm.edited_duration:.3f}，方案 {exp.get('edited_duration')}")
    if abs(tm.output_duration - float(exp.get("output_duration", 0))) > 0.02:
        errors.append(f"成片时长不符：实际 {tm.output_duration:.3f}，方案 {exp.get('output_duration')}")
    return errors


def validate_restore_result(project_arg: str, expected_cuts: list[dict[str, Any]], restored_ids: list[str], expected_output: float) -> list[str]:
    errors: list[str] = []
    try:
        p = load_project(project_arg)
    except EditError as exc:
        return [f"回读 project.json 失败：{exc}"]
    cuts = p.data.get("cuts") if isinstance(p.data.get("cuts"), list) else []
    if not is_canonical_cuts(cuts, p.duration):
        errors.append("cuts 不是排序合并的规范区间")
    if not _ranges_equal(cuts, expected_cuts):
        errors.append("cuts 与恢复计算的结果不一致")
    by_id = {str(it.get("id")): it for it in p.auto_cuts}
    for rid in restored_ids:
        got = by_id.get(rid)
        if not got:
            errors.append(f"autoCuts 缺少记录 {rid}")
        elif got.get("applied") is not False:
            errors.append(f"autoCuts[{rid}].applied 没有变成 false")
    tm = build_time_map(cuts, p.duration, p.speed)
    if abs(tm.output_duration - expected_output) > 0.02:
        errors.append(f"成片时长不符：实际 {tm.output_duration:.3f}，应为 {expected_output:.3f}")
    return errors


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------


def _result(code: int, lines: list[str], data: dict[str, Any]) -> dict[str, Any]:
    data = dict(data)
    data["exit_code"] = code
    data["lines"] = lines
    return data


def _load_plan_file(plan_path: str) -> tuple[Path, dict[str, Any]]:
    p = Path(plan_path).expanduser()
    if not p.exists():
        raise EditError(f"找不到方案文件：{p}", EXIT_USAGE)
    try:
        raw = p.read_text(encoding="utf-8")
        plan = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EditError(f"方案文件不是合法 JSON：{exc}", EXIT_USAGE)
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
        raise EditError("方案文件格式不对（schema 不匹配），请用 plan 子命令重新生成。", EXIT_USAGE)
    for key in ("project", "base", "changes", "auto_cuts_to_add", "merged_cuts", "expected", "risk_summary"):
        if key not in plan:
            raise EditError(f"方案文件缺少字段：{key}", EXIT_USAGE)
    return p, plan


def _plan_already_applied(project: Any, plan: dict[str, Any]) -> bool:
    changes = plan.get("changes", [])
    if not changes:
        return False
    for ch in changes:
        for r in ch.get("new_ranges", []):
            if not _range_covered(r, project.cuts):
                return False
    by_id = {str(it.get("id")): it for it in project.auto_cuts}
    for item in plan.get("auto_cuts_to_add", []):
        got = by_id.get(str(item.get("id")))
        if not got:
            return False
        if got.get("kind") != item.get("kind") or got.get("applied") is not True:
            return False
        if not _ranges_equal(got.get("ranges", []), item.get("ranges", [])):
            return False
    return True


def _check_high_risk_lines(plan: dict[str, Any]) -> list[str]:
    lines = ["存在高风险删除，必须逐条复核："]
    for it in plan.get("risk_summary", {}).get("high_items", []):
        lines.append(
            f"  - {it.get('id', '')} {float(it.get('start', 0)):.2f} 到 {float(it.get('end', 0)):.2f} "
            f"{it.get('type_name', '')}「{it.get('text', '')}」；{it.get('reason', '')}；{it.get('keep_ref', '')}"
        )
    lines.append("复核后如确认删除，请在 apply 时加 --allow-high-risk。未加该参数时不写入。")
    return lines


def apply_plan(
    project_arg: str,
    plan_path: str,
    confirm: bool = False,
    allow_high_risk: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """按方案写入 project.json。没有 confirm 时只显示方案并以退出码 2 结束。"""
    try:
        ppath, plan = _load_plan_file(plan_path)
        project = load_project(project_arg)
    except EditError as exc:
        lines = [str(exc)] + list(exc.details)
        return _result(exc.code, lines, {"error": str(exc)})

    plan_dir = Path(str(plan.get("project", {}).get("dir", "")))
    try:
        same_project = plan_dir.resolve() == project.dir.resolve()
    except OSError:
        same_project = False
    if not same_project:
        msg = f"方案文件对应的工程（{plan_dir}）与 --project 指定的工程（{project.dir}）不一致。"
        return _result(EXIT_USAGE, [msg], {"error": msg, "written": False})

    if not confirm:
        lines = render_plan_text(plan, str(ppath), header="剪切改动方案（未确认，不写入）")
        lines.append("未加 --confirm，本次只显示方案，不写入工程。")
        if plan.get("risk_summary", {}).get("high", 0) > 0:
            lines.append("方案含高风险项：确认写入时还需要加 --allow-high-risk。")
        return _result(EXIT_USAGE, lines, {"plan": plan, "plan_file": str(ppath), "written": False, "needs_confirm": True})

    base_sha = str(plan.get("project", {}).get("base_sha256", ""))
    if project.sha256 != base_sha:
        if _plan_already_applied(project, plan):
            lines = [
                "方案已应用，无需重复写入。",
                f"工程：{project.dir}",
                f"方案编号：{plan.get('plan_id', '')}",
            ]
            return _result(EXIT_OK, lines, {
                "plan_id": plan.get("plan_id"),
                "written": False,
                "idempotent": True,
                "output_duration": r3(build_time_map(normalize_cuts(project.cuts, project.duration), project.duration, project.speed).output_duration),
            })
        msg = "工程在出方案后已经变化（project.json 内容与方案基线不一致），请重新生成方案后再写入。"
        return _result(EXIT_USAGE, [msg], {"error": msg, "written": False})

    if not plan.get("changes"):
        lines = ["方案没有需要写入的改动，未写入工程。"]
        return _result(EXIT_OK, lines, {"plan_id": plan.get("plan_id"), "written": False, "idempotent": True})

    if int(plan.get("risk_summary", {}).get("high", 0)) > 0 and not allow_high_risk:
        lines = _check_high_risk_lines(plan)
        return _result(EXIT_USAGE, lines, {
            "plan_id": plan.get("plan_id"),
            "written": False,
            "high_risk_count": plan.get("risk_summary", {}).get("high", 0),
            "needs_allow_high_risk": True,
        })

    if plan.get("clear_all_risk"):
        msg = "写入后剩余内容不足 0.2 秒，SpaceCut 读入时会清空全部 cuts，已拒绝写入。请缩小删除范围。"
        return _result(EXIT_PROBLEM, [msg], {"plan_id": plan.get("plan_id"), "written": False, "clear_all_risk": True})

    running_before = app_running()
    if running_before and not force:
        msg = (
            "检测到 SpaceCut 正在运行，直接改 project.json 可能被 App 覆盖。"
            "请先退出 SpaceCut App 再写入，或在用户明确同意后加 --force。"
        )
        return _result(EXIT_ENV, [msg], {"plan_id": plan.get("plan_id"), "written": False, "app_running": True})

    # 备份并修改
    backup = backup_file(project.json_path)
    new_data = copy.deepcopy(project.data)
    new_data["cuts"] = [{"start": float(c["start"]), "end": float(c["end"])} for c in plan["merged_cuts"]]
    existing_auto = project.data.get("autoCuts") if isinstance(project.data.get("autoCuts"), list) else []
    new_auto = [
        {
            "id": item["id"],
            "kind": item["kind"],
            "ranges": [{"start": float(r["start"]), "end": float(r["end"])} for r in item["ranges"]],
            "text": item.get("text", ""),
            "reason": item.get("reason", ""),
            "applied": True,
        }
        for item in plan["auto_cuts_to_add"]
    ]
    new_data["autoCuts"] = list(existing_auto) + new_auto
    raw_splits = project.data.get("splits") if isinstance(project.data.get("splits"), list) else []
    kept_splits = []
    for s in raw_splits:
        try:
            sv = float(s)
        except (TypeError, ValueError):
            kept_splits.append(s)
            continue
        if any(float(c["start"]) + 0.01 < sv < float(c["end"]) - 0.01 for c in new_data["cuts"]):
            continue
        kept_splits.append(s)
    if len(kept_splits) != len(raw_splits):
        new_data["splits"] = kept_splits

    try:
        atomic_write_json(project.json_path, new_data)
    except OSError as exc:
        return _result(EXIT_ENV, [f"写入 project.json 失败：{exc}", f"备份仍在：{backup}"], {"error": str(exc), "backup": str(backup), "written": False})

    errors = validate_apply_result(str(project.dir), plan)
    if errors:
        # 校验失败，从备份原子恢复
        try:
            atomic_write_bytes(project.json_path, backup.read_bytes())
            rolled = f"已从备份恢复：{backup}"
        except OSError as exc:
            rolled = f"从备份恢复失败（{exc}），请手动执行：cp \"{backup}\" \"{project.json_path}\""
        lines = ["写入后校验失败，已回滚。"] + [f"  - {e}" for e in errors] + [rolled, f"备份：{backup}"]
        return _result(EXIT_PROBLEM, lines, {"plan_id": plan.get("plan_id"), "written": False, "errors": errors, "backup": str(backup), "rolled_back": True})

    tm_before = build_time_map(normalize_cuts(project.cuts, project.duration), project.duration, project.speed)
    exp = plan.get("expected", {})
    sub = subtitle_info(project)
    warnings: list[str] = []
    if not sub["fromWords"]:
        warnings.append("字幕为手动固定版本（fromWords=false），本次剪切后字幕不会自动重排，需要重新对齐。")
    if running_before and force:
        warnings.append("写入时检测到 SpaceCut 正在运行，已按 --force 写入；如 App 还开着请重新打开工程确认。")

    lines = [
        "已写入并校验通过。",
        f"工程：{project.dir}（{project.name}）",
        f"方案编号：{plan.get('plan_id', '')}",
        f"cuts：{len(project.cuts)} 段 → {len(new_data['cuts'])} 段（已排序、已合并）；autoCuts：{len(existing_auto)} 条 → {len(new_data['autoCuts'])} 条",
        f"成片时长：{tm_before.output_duration:.2f} 秒 → {float(exp.get('output_duration', 0)):.2f} 秒（剪后 {float(exp.get('edited_duration', 0)):.2f} 秒，倍速 {project.speed}）",
        f"校验：JSON 合法；cuts 排序合并且与方案一致；autoCuts 已追加 {len(new_auto)} 条；成片时长重算一致",
        sub["notice"],
        f"备份：{backup}",
        f"回滚方法：cp \"{backup}\" \"{project.json_path}\"",
    ]
    for w in warnings:
        lines.append(f"警告：{w}")
    code = EXIT_WARN if warnings else EXIT_OK
    return _result(code, lines, {
        "plan_id": plan.get("plan_id"),
        "written": True,
        "idempotent": False,
        "backup": str(backup),
        "rollback": f'cp "{backup}" "{project.json_path}"',
        "cuts_before": len(project.cuts),
        "cuts_after": len(new_data["cuts"]),
        "auto_cuts_before": len(existing_auto),
        "auto_cuts_after": len(new_data["autoCuts"]),
        "output_duration_before": r3(tm_before.output_duration),
        "output_duration_after": float(exp.get("output_duration", 0)),
        "edited_duration_after": float(exp.get("edited_duration", 0)),
        "validation": "passed",
        "warnings": warnings,
        "subtitles": sub,
    })


# ---------------------------------------------------------------------------
# restore
# ---------------------------------------------------------------------------


def restore_cuts(
    project_arg: str,
    ids: list[str] | None = None,
    all_flag: bool = False,
    confirm: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """把自动剪记录标成已恢复（applied=false），并从 cuts 里减去对应区间。"""
    try:
        project = load_project(project_arg)
    except EditError as exc:
        return _result(exc.code, [str(exc)] + list(exc.details), {"error": str(exc)})

    ids = list(ids or [])
    if all_flag and ids:
        msg = "同时给了 --ids 和 --all，只能选一种。"
        return _result(EXIT_USAGE, [msg], {"error": msg})
    if not all_flag and not ids:
        msg = "需要提供 --ids <自动剪记录编号> 或 --all。"
        return _result(EXIT_USAGE, [msg], {"error": msg})

    by_id = {str(it.get("id")): it for it in project.auto_cuts}
    if not all_flag:
        unknown = [i for i in ids if i not in by_id]
        if unknown:
            valid = sorted(by_id.keys(), key=lambda x: (x[:1], int(x[1:]) if x[1:].isdigit() else 0))
            msg = f"找不到自动剪记录：{'、'.join(unknown)}。现有编号：{'、'.join(valid) if valid else '无'}"
            return _result(EXIT_USAGE, [msg], {"error": msg})

    selected_ids = [str(it.get("id")) for it in project.auto_cuts if all_flag or str(it.get("id")) in ids]
    targets = [it for it in project.auto_cuts if str(it.get("id")) in selected_ids and it.get("applied") is True]
    target_ids = [str(it.get("id")) for it in targets]

    if not targets:
        lines = ["没有需要恢复的自动剪记录（指定记录都已恢复）。未写入工程。"]
        return _result(EXIT_OK, lines, {"written": False, "idempotent": True, "restored_ids": []})

    before_cuts = normalize_cuts(project.cuts, project.duration)
    before_tm = build_time_map(before_cuts, project.duration, project.speed)
    new_cuts_raw = [{"start": c["start"], "end": c["end"]} for c in before_cuts]
    for it in targets:
        for r in it.get("ranges", []) or []:
            try:
                new_cuts_raw = subtract_range(new_cuts_raw, float(r["start"]), float(r["end"]))
            except (KeyError, TypeError, ValueError):
                continue
    new_cuts = normalize_cuts(new_cuts_raw, project.duration)
    after_tm = build_time_map(new_cuts, project.duration, project.speed)
    sub = subtitle_info(project)

    preview_lines = ["恢复自动剪记录（未确认，不写入）"]
    preview_lines.append(f"工程：{project.dir}（{project.name}）")
    preview_lines.append(f"当前：{len(before_cuts)} 段剪切，成片 {before_tm.output_duration:.2f} 秒")
    preview_lines.append("逐条改动方案（文件、字段、改动前、改动后、影响）：")
    for i, it in enumerate(targets, start=1):
        ranges = it.get("ranges", []) or []
        restored_len = sum(max(0.0, float(r["end"]) - float(r["start"])) for r in ranges if isinstance(r, dict) and "start" in r and "end" in r)
        preview_lines.append(
            f"{i}. 记录 {it.get('id')}（kind={it.get('kind', '')}，内容「{it.get('text', '')}」）："
            f"文件 project.json · 字段 autoCuts[id={it.get('id')}].applied · 改动前 true · 改动后 false"
        )
        preview_lines.append(
            f"   文件 project.json · 字段 cuts · 改动前 已剪掉 {len(ranges)} 段共 {restored_len:.2f} 秒 · "
            f"改动后 从 cuts 减去这些区间 · 影响：成片时长增加约 {restored_len / project.speed:.2f} 秒；{sub['notice']}"
        )
    preview_lines.append(
        f"合并后的 cuts：{len(before_cuts)} 段 → {len(new_cuts)} 段；成片时长 {before_tm.output_duration:.2f} 秒 → {after_tm.output_duration:.2f} 秒"
    )

    if not confirm:
        preview_lines.append("未加 --confirm，本次只显示方案，不写入工程。")
        return _result(EXIT_USAGE, preview_lines, {
            "written": False,
            "needs_confirm": True,
            "restore_ids": target_ids,
            "expected_output_duration": r3(after_tm.output_duration),
        })

    running_before = app_running()
    if running_before and not force:
        msg = (
            "检测到 SpaceCut 正在运行，直接改 project.json 可能被 App 覆盖。"
            "请先退出 SpaceCut App 再写入，或在用户明确同意后加 --force。"
        )
        return _result(EXIT_ENV, [msg], {"written": False, "app_running": True})

    backup = backup_file(project.json_path)
    new_data = copy.deepcopy(project.data)
    new_data["cuts"] = new_cuts
    new_auto: list[Any] = []
    target_set = set(target_ids)
    for it in project.auto_cuts:
        it2 = copy.deepcopy(it)
        if str(it2.get("id")) in target_set and it2.get("applied") is True:
            it2["applied"] = False
        new_auto.append(it2)
    new_data["autoCuts"] = new_auto
    try:
        atomic_write_json(project.json_path, new_data)
    except OSError as exc:
        return _result(EXIT_ENV, [f"写入 project.json 失败：{exc}", f"备份仍在：{backup}"], {"error": str(exc), "written": False})

    errors = validate_restore_result(str(project.dir), new_cuts, target_ids, after_tm.output_duration)
    if errors:
        try:
            atomic_write_bytes(project.json_path, backup.read_bytes())
            rolled = f"已从备份恢复：{backup}"
        except OSError as exc:
            rolled = f"从备份恢复失败（{exc}），请手动执行：cp \"{backup}\" \"{project.json_path}\""
        lines = ["写入后校验失败，已回滚。"] + [f"  - {e}" for e in errors] + [rolled, f"备份：{backup}"]
        return _result(EXIT_PROBLEM, lines, {"written": False, "errors": errors, "backup": str(backup), "rolled_back": True})

    warnings: list[str] = []
    if not sub["fromWords"]:
        warnings.append("字幕为手动固定版本（fromWords=false），恢复剪切后字幕不会自动重排，需要重新对齐。")
    if running_before and force:
        warnings.append("写入时检测到 SpaceCut 正在运行，已按 --force 写入。")
    lines = [
        "已恢复并校验通过。",
        f"工程：{project.dir}（{project.name}）",
        f"已恢复记录：{'、'.join(target_ids)}（applied 置为 false，对应区间已从 cuts 减去）",
        f"cuts：{len(before_cuts)} 段 → {len(new_cuts)} 段（已排序、已合并）",
        f"成片时长：{before_tm.output_duration:.2f} 秒 → {after_tm.output_duration:.2f} 秒（剪后 {after_tm.edited_duration:.2f} 秒，倍速 {project.speed}）",
        "校验：JSON 合法；cuts 排序合并且与恢复计算一致；applied 已置 false；成片时长重算一致",
        sub["notice"],
        f"备份：{backup}",
        f"回滚方法：cp \"{backup}\" \"{project.json_path}\"",
    ]
    for w in warnings:
        lines.append(f"警告：{w}")
    code = EXIT_WARN if warnings else EXIT_OK
    return _result(code, lines, {
        "written": True,
        "idempotent": False,
        "restored_ids": target_ids,
        "backup": str(backup),
        "rollback": f'cp "{backup}" "{project.json_path}"',
        "cuts_before": len(before_cuts),
        "cuts_after": len(new_cuts),
        "output_duration_before": r3(before_tm.output_duration),
        "output_duration_after": r3(after_tm.output_duration),
        "edited_duration_after": r3(after_tm.edited_duration),
        "validation": "passed",
        "warnings": warnings,
        "subtitles": sub,
    })
