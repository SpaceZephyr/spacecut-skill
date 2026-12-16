#!/usr/bin/env python3
"""SpaceCut B-roll 写入：备份、原子写、回读校验与回滚信息。"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from br_check import check_plan
from br_model import (
    EnvError,
    GateError,
    InputError,
    LAYER_BEATS_FILE,
    LAYER_KEY,
    LAYERS,
    atomic_write_json,
    atomic_write_text,
    backup_file,
    canonical_hash,
    layer_defaults,
    load_project,
    resolve_project,
    validate_spec,
)
from br_plan import wrap_beats_user


def compute_plan_hash(plan: dict) -> str:
    return canonical_hash({k: v for k, v in plan.items() if k != "plan_hash"})


def plan_hash_matches(plan: dict) -> bool:
    stored = plan.get("plan_hash")
    if not isinstance(stored, str) or not stored:
        return False
    try:
        return stored == compute_plan_hash(plan)
    except (TypeError, ValueError):
        return False


def _fmt_refs(refs: Any) -> str:
    if not refs:
        return "空"
    parts = []
    for r in refs:
        if isinstance(r, dict):
            parts.append(f"{r.get('id')} {r.get('kind')} {r.get('value')}")
    return "、".join(parts) if parts else str(refs)


def _describe_file(path: Path) -> str:
    if not path.exists():
        return "不存在"
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return f"已存在，{size} 字节"


def build_change_list(project: dict, plan: dict, project_dir: Path) -> list[dict]:
    """逐条列出文件、字段、改动前、改动后、影响。"""

    layer = plan.get("layer")
    if layer not in LAYERS:
        raise InputError(f"方案 layer 非法：{layer!r}")
    ws = plan.get("write_spec") or {}
    theme = ws.get("theme")
    refs = ws.get("refSources") or []
    forms = ws.get("forms") or []
    broll = project.get("broll") if isinstance(project.get("broll"), dict) else {}
    overlay = project.get("overlay") if isinstance(project.get("overlay"), dict) else {}
    changes: list[dict] = []

    if layer == "cover":
        before_theme = broll.get("theme") if broll else None
        impact = "SpaceCut 构建和渲染改用该主题的手绘纸面；需要重新渲染后才在成片里生效"
        changes.append({
            "file": "project.json",
            "field": "broll.theme",
            "before": before_theme,
            "after": theme,
            "changed": before_theme != theme or not broll,
            "impact": impact,
        })
    else:
        before_theme = overlay.get("theme") if overlay else None
        changes.append({
            "file": "project.json",
            "field": "overlay.theme",
            "before": before_theme,
            "after": "overlay",
            "changed": before_theme != "overlay" or not overlay,
            "impact": "点缀层固定使用 overlay 主题；缺少 overlay 对象时会按 SpaceCut 默认值创建",
        })
        before_forms = overlay.get("forms") if overlay else None
        changes.append({
            "file": "project.json",
            "field": "overlay.forms",
            "before": before_forms if before_forms is not None else [],
            "after": forms,
            "changed": (before_forms or []) != forms,
            "impact": "点缀层只启用这些形式；空数组表示四种形式全部可用",
        })

    before_refs = broll.get("refSources") if broll else []
    changes.append({
        "file": "project.json",
        "field": "broll.refSources",
        "before": before_refs if before_refs is not None else [],
        "after": refs,
        "changed": (before_refs or []) != refs,
        "impact": "SpaceCut 的 B-roll 指南、素材整理和点缀指南都读这里；本地路径或链接需要由 SpaceCut 整理后才会进入指南",
    })

    beats_rel = LAYER_BEATS_FILE[layer]
    beats_path = project_dir / beats_rel
    ws_code = ws.get("beats_code") or plan.get("beats_code") or ""
    user_mjs = wrap_beats_user(ws_code)
    beats_count = len(plan.get("beats") or [])
    changes.append({
        "file": beats_rel,
        "field": "文件内容（beats.user.mjs）",
        "before": _describe_file(beats_path),
        "after": f"export default {{ beats: [...] }}，{len(user_mjs.encode('utf-8'))} 字节，{beats_count} 段",
        "changed": True,
        "impact": "SpaceCut 渲染时读取它生成 beats.mjs；本命令只写 beats 代码和工程字段，不构建也不渲染",
        "beats_code": ws_code,
    })
    return changes


def _strip_for_compare(data: dict, layer: str) -> dict:
    """去掉本次允许改动的字段，用于校验其它字段原样保留；缺失的层按 SpaceCut 默认值补齐。"""

    d = copy.deepcopy(data)
    broll = d.get("broll")
    if not isinstance(broll, dict):
        broll = {"visible": True, "theme": "notebook", "segments": [], "sfx": True, "refSources": []}
    broll.pop("theme", None)
    broll.pop("refSources", None)
    d["broll"] = broll
    overlay = d.get("overlay")
    if not isinstance(overlay, dict):
        overlay = {"visible": True, "theme": "overlay", "segments": [], "sfx": False, "refSources": [], "forms": []}
    overlay.pop("theme", None)
    overlay.pop("forms", None)
    d["overlay"] = overlay
    return d


def _node_syntax_check(path: Path) -> tuple[bool | None, str]:
    node = shutil.which("node")
    if not node:
        return None, "本机没有 node，跳过 JavaScript 语法检查"
    try:
        proc = subprocess.run([node, "--check", str(path)], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"node 语法检查执行失败：{exc}"
    if proc.returncode == 0:
        return True, "node --check 通过"
    return False, (proc.stderr or proc.stdout or "").strip()[:400]


def _spacecut_running() -> bool:
    """检测 SpaceCut 主 App 是否在运行。

    同名命令行助手（--frame、--export、--mcp、--transcribe、--render-broll 等）不算主 App，
    只有无参数或仅带 -psn_ 的进程才算。找不到 pgrep 时按未运行处理。
    """
    pgrep = shutil.which("pgrep")
    if not pgrep:
        return False
    try:
        proc = subprocess.run([pgrep, "-x", "SpaceCut"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False
    pids = [x.strip() for x in (proc.stdout or "").split() if x.strip().isdigit()]
    if not pids:
        return True
    ps = shutil.which("ps")
    if not ps:
        return True
    try:
        out = subprocess.run([ps, "-o", "command=", "-p", ",".join(pids)], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return True
    lines = [ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return True
    for cmd in lines:
        parts = cmd.split()
        if len(parts) <= 1 or all(x.startswith("-psn_") for x in parts[1:]):
            return True
    return False


def _restore(backups: list[dict], newly_created: list[Path]) -> None:
    for b in backups:
        try:
            atomic_write_text(b["target"], Path(b["backup"]).read_text(encoding="utf-8"))
        except OSError:
            pass
    for p in newly_created:
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


def apply_write(project_dir: str | Path, plan: dict, rules: dict, force: bool = False) -> dict:
    layer = plan.get("layer")
    if layer not in LAYERS:
        raise InputError(f"方案 layer 非法：{layer!r}")
    if not plan_hash_matches(plan):
        raise GateError("方案哈希不匹配：方案文件在生成后被改动或损坏，请重新 plan 并 check 后再写")
    gate_res = check_plan(plan, rules)
    if gate_res["errors"]:
        first = "；".join(e["message"] for e in gate_res["errors"][:3])
        raise GateError(f"质量门未通过，拒绝写入：{first}")

    pdir = resolve_project(project_dir)
    project = load_project(pdir)
    ws = plan.get("write_spec") or {}
    theme = ws.get("theme")
    refs = ws.get("refSources") or []
    forms = ws.get("forms") or []
    pseudo = {"theme": theme, "refSources": refs, "forms": forms if layer == "overlay" else []}
    spec_issues = [x for x in validate_spec(pseudo, layer, rules, label="write_spec") if x["severity"] == "error"]
    if spec_issues:
        raise GateError("写入字段不合法：" + "；".join(x["message"] for x in spec_issues))

    ws_code = ws.get("beats_code") or plan.get("beats_code")
    if not isinstance(ws_code, str) or not ws_code.strip():
        raise GateError("方案缺少 beats_code")
    beats_text = wrap_beats_user(ws_code)
    beats_rel = LAYER_BEATS_FILE[layer]
    if ws.get("beats_file") and ws.get("beats_file") != beats_rel:
        raise InputError(f"方案里的 beats_file 与源码约定不一致：{ws.get('beats_file')!r}，应为 {beats_rel}")
    beats_path = pdir / beats_rel
    pj_path = pdir / "project.json"

    new_data = copy.deepcopy(project)
    if layer == "cover":
        broll = new_data.get("broll")
        if not isinstance(broll, dict):
            broll = layer_defaults("cover", theme, refs)
            new_data["broll"] = broll
        broll["theme"] = theme
        broll["refSources"] = copy.deepcopy(refs)
    else:
        overlay = new_data.get("overlay")
        if not isinstance(overlay, dict):
            overlay = layer_defaults("overlay", "overlay", [])
            new_data["overlay"] = overlay
        overlay["theme"] = "overlay"
        overlay["forms"] = list(forms)
        broll = new_data.get("broll")
        if not isinstance(broll, dict):
            broll = layer_defaults("cover", "notebook", refs)
            new_data["broll"] = broll
        broll["refSources"] = copy.deepcopy(refs)

    if new_data == project and beats_path.exists() and beats_path.read_text(encoding="utf-8", errors="replace") == beats_text:
        return {
            "ok": True,
            "changed": False,
            "message": "工程文件和 beats.user.mjs 已经与方案一致，没有需要写入的改动",
            "project_dir": str(pdir),
            "changes": build_change_list(project, plan, pdir),
            "backups": [],
            "beats_file": str(beats_path),
            "verification": {"project_json": "一致", "beats_file": "一致"},
            "warnings": [],
            "rollback": [],
        }

    changes = build_change_list(project, plan, pdir)
    backups: list[dict] = []
    newly_created: list[Path] = []
    warnings: list[str] = []
    if _spacecut_running():
        if not force:
            raise EnvError(
                "SpaceCut 主 App 正在运行：它内存里的工程状态可能在自动保存时覆盖刚写入的字段。"
                "请先退出 App，或在确认风险后加 --force 写入。"
            )
        warnings.append("已加 --force 在 SpaceCut 运行时写入：App 内存里的工程状态可能在自动保存时覆盖刚写入的字段")

    # 1. 先备份
    pj_backup = backup_file(pj_path)
    backups.append({"target": str(pj_path), "backup": str(pj_backup)})
    if beats_path.exists():
        b_backup = backup_file(beats_path)
        backups.append({"target": str(beats_path), "backup": str(b_backup)})
    else:
        newly_created.append(beats_path)

    # 2. 原子写
    try:
        atomic_write_json(pj_path, new_data)
        atomic_write_text(beats_path, beats_text)
    except OSError as exc:
        _restore(backups, newly_created)
        raise GateError(f"写入失败，已从备份恢复：{exc}") from exc

    # 3. 回读校验
    verify: dict[str, Any] = {}
    try:
        after = json.loads(pj_path.read_text(encoding="utf-8-sig"))
        if not isinstance(after, dict):
            raise ValueError("project.json 顶层不是对象")
        if layer == "cover":
            b = after.get("broll") or {}
            if b.get("theme") != theme:
                raise ValueError(f"broll.theme 回读为 {b.get('theme')!r}，应为 {theme!r}")
            if (b.get("refSources") or []) != refs:
                raise ValueError("broll.refSources 回读不一致")
        else:
            o = after.get("overlay") or {}
            if o.get("theme") != "overlay":
                raise ValueError(f"overlay.theme 回读为 {o.get('theme')!r}，应为 'overlay'")
            if (o.get("forms") or []) != list(forms):
                raise ValueError("overlay.forms 回读不一致")
            b = after.get("broll") or {}
            if (b.get("refSources") or []) != refs:
                raise ValueError("broll.refSources 回读不一致")
        if _strip_for_compare(project, layer) != _strip_for_compare(after, layer):
            raise ValueError("本次改动范围之外的工程字段发生了变化")
        if (project.get("subtitles") or {}) != (after.get("subtitles") or {}):
            raise ValueError("subtitles 被意外改动")
        verify["project_json"] = "JSON 合法，目标字段一致，其它字段未变"
        beats_after = beats_path.read_text(encoding="utf-8")
        if beats_after != beats_text:
            raise ValueError("beats.user.mjs 回读内容与写入内容不一致")
        if "export default" not in beats_after or "beats" not in beats_after:
            raise ValueError("beats.user.mjs 缺少 export default / beats")
        verify["beats_file"] = f"内容一致，{len(beats_after.encode('utf-8'))} 字节"
        verify["beats_bytes"] = len(beats_after.encode("utf-8"))
        js_ok, js_msg = _node_syntax_check(beats_path)
        verify["js_syntax"] = js_msg
        verify["js_syntax_ok"] = js_ok
        if js_ok is False:
            raise ValueError(f"beats.user.mjs 语法检查失败：{js_msg}")
        verify["spec_issues"] = []
    except Exception as exc:  # noqa: BLE001 校验失败统一回滚
        _restore(backups, newly_created)
        raise GateError(f"写入后校验失败，已从备份恢复：{exc}") from exc

    rollback = []
    for b in backups:
        rollback.append({
            "target": b["target"],
            "backup": b["backup"],
            "command": f"cp -p {json.dumps(b['backup'], ensure_ascii=False)} {json.dumps(b['target'], ensure_ascii=False)}",
        })
    for p in newly_created:
        rollback.append({
            "target": str(p),
            "backup": None,
            "command": f"rm -f {json.dumps(str(p), ensure_ascii=False)}",
        })
    return {
        "ok": True,
        "changed": True,
        "project_dir": str(pdir),
        "changes": changes,
        "backups": [{"target": b["target"], "backup": b["backup"]} for b in backups],
        "beats_file": str(beats_path),
        "beats_bytes": verify.get("beats_bytes"),
        "beats_count": len(plan.get("beats") or []),
        "verification": verify,
        "warnings": warnings,
        "rollback": rollback,
        "next_steps": [
            "用 SpaceCut 渲染这一层：SpaceCut --render-broll <工程目录>" + (" --overlay" if layer == "overlay" else ""),
            "有 MCP 时也可以调用 render_broll（layer = %s）再用 broll_status 查进度" % layer,
            "本 Skill 不自己渲染成片，渲染由 SpaceCut 完成",
        ],
    }


def format_value(v: Any) -> str:
    if v is None:
        return "（无）"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        if not v:
            return "空"
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def format_changes(changes: list[dict]) -> str:
    lines = ["改动清单:"]
    for i, ch in enumerate(changes, 1):
        flag = "" if ch.get("changed") else "（无变化）"
        lines.append(f"  {i}. 文件: {ch['file']} | 字段: {ch['field']} | 改动前: {format_value(ch['before'])} | 改动后: {format_value(ch['after'])} | 影响: {ch['impact']}{flag}")
    return "\n".join(lines)
