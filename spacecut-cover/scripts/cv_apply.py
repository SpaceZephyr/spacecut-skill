"""写入封面：备份、幂等合并、原子写、写完读回校验、回滚。

只有显式 --confirm 才会写工程文件；没有 --confirm 只返回方案，不备份也不改文件。
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv_model
import cv_plan


BACKUP_PREFIX = "project"


def _now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


def _spacecut_running() -> bool:
    """检测 SpaceCut 主 App 是否在运行。

    同名命令行助手（--frame、--export、--mcp、--transcribe 等）不算主 App，
    只有无参数或仅带 -psn_ 的进程才算。找不到 pgrep 时按未运行处理。
    """
    pgrep = shutil.which("pgrep")
    if not pgrep:
        return False
    try:
        proc = subprocess.run([pgrep, "-x", "SpaceCut"], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, timeout=2)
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
        out = subprocess.run([ps, "-o", "command=", "-p", ",".join(pids)], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, timeout=2)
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


def atomic_write_bytes(path: Path, data: bytes, mode: Optional[int] = None) -> None:
    """同目录临时文件加 fsync 再 os.replace，任何一步失败都不破坏原文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-cover-", suffix=".json", dir=str(path.parent))
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(str(tmp_path), mode)
        os.replace(str(tmp_path), str(path))
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def serialize_project(project: Dict[str, Any]) -> bytes:
    text = json.dumps(project, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return text.encode("utf-8")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def make_backup(project_dir: Path, raw: bytes, data_dir: Path, prefix: str = BACKUP_PREFIX) -> Path:
    bdir = Path(data_dir) / "backups" / project_dir.name
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = _now_stamp()
    target = bdir / "{}-{}.json".format(prefix, stamp)
    n = 2
    while target.exists():
        target = bdir / "{}-{}-{}.json".format(prefix, stamp, n)
        n += 1
    atomic_write_bytes(target, raw, 0o600)
    return target.resolve()


def read_plan(plan_path: str) -> Dict[str, Any]:
    p = Path(plan_path).expanduser()
    if not p.is_file():
        raise cv_model.InputError("方案文件不存在: {}".format(p))
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise cv_model.InputError("方案文件不是合法 JSON: {}".format(exc))
    if not isinstance(data, dict):
        raise cv_model.InputError("方案文件顶层不是 JSON 对象")
    schema = data.get("schema")
    if schema != "spacecut-cover-plan/1":
        raise cv_model.InputError("方案文件 schema 不对，应为 spacecut-cover-plan/1")
    if not isinstance(data.get("cover"), dict):
        raise cv_model.InputError("方案文件缺少 cover 对象")
    return data


def cover_copy_issues(cover: Dict[str, Any], rules: Dict[str, Any]) -> List[Dict[str, str]]:
    """从 cover.texts 再查一次文案长度，防止有人手改方案里的字块绕过文案检查。"""
    issues: List[Dict[str, str]] = []
    tr = rules.get("text", {})
    texts = cover.get("texts")
    if not isinstance(texts, list):
        return issues
    main = None
    sub = None
    for t in texts:
        if not isinstance(t, dict):
            continue
        if t.get("slot") == 100 and main is None:
            main = t
        elif t.get("slot") == 101 and sub is None:
            sub = t
    if main is None and texts and isinstance(texts[0], dict):
        main = texts[0]
    if main is not None:
        text = str(main.get("text") or "")
        lines = [ln for ln in text.split("\n") if ln.strip()]
        chars = cv_model.count_copy_chars(text)
        lo = int(tr.get("title_min_chars", 6))
        hi = int(tr.get("title_max_chars", 14))
        if chars and chars < lo:
            issues.append({"path": "cover.texts[slot=100]", "severity": "error",
                           "message": "主标题 {} 字，少于下限 {} 字".format(chars, lo)})
        elif chars > hi:
            issues.append({"path": "cover.texts[slot=100]", "severity": "error",
                           "message": "主标题 {} 字，超过上限 {} 字".format(chars, hi)})
        max_lines = int(tr.get("title_max_lines", 3))
        if len(lines) > max_lines:
            issues.append({"path": "cover.texts[slot=100]", "severity": "error",
                           "message": "主标题 {} 行，超过上限 {} 行".format(len(lines), max_lines)})
    if sub is not None:
        sc = cv_model.count_copy_chars(str(sub.get("text") or ""))
        smax = int(tr.get("subtitle_max_chars", 22))
        if sc > smax:
            issues.append({"path": "cover.texts[slot=101]", "severity": "error",
                           "message": "副标题 {} 字，超过上限 {} 字".format(sc, smax)})
    return issues


def merge_texts(existing: Any, incoming: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 slot 和文案复用已有字块 id，重复应用不新增重复块；方案里的字块就是最终字块集合。"""
    existing_items: List[Dict[str, Any]] = []
    if isinstance(existing, list):
        for t in existing:
            if isinstance(t, dict) and isinstance(t.get("id"), str):
                existing_items.append(t)
    used_ids: set = set()
    resolved: List[Dict[str, Any]] = []
    remaining = list(existing_items)
    for item in incoming:
        new_item = json.loads(json.dumps(item))
        slot = new_item.get("slot")
        text = new_item.get("text")
        matched = None
        for old in remaining:
            if old.get("slot") == slot and old.get("text") == text:
                matched = old
                break
        if matched is None:
            for old in remaining:
                if old.get("id") == new_item.get("id"):
                    matched = old
                    break
        if matched is not None:
            new_item["id"] = matched["id"]
            try:
                remaining.remove(matched)
            except ValueError:
                pass
        if new_item.get("id") in used_ids:
            new_item["id"] = cv_model.deterministic_text_id(
                int(slot) if isinstance(slot, int) else 100,
                str(text), float(new_item.get("cx", 0.5)), float(new_item.get("cy", 0.5)), used_ids)
        used_ids.add(new_item.get("id"))
        resolved.append(new_item)
    return resolved


def _verify_written(project_dir: Path, expected_project: Dict[str, Any], original_without_cover: Dict[str, Any],
                    rules: Dict[str, Any]) -> Tuple[bool, List[str]]:
    messages: List[str] = []
    try:
        raw = (project_dir / "project.json").read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, ["写回后 project.json 无法解析: {}".format(exc)]
    if not isinstance(data, dict):
        return False, ["写回后 project.json 顶层不是对象"]
    cover = data.get("cover")
    if _canonical(cover) != _canonical(expected_project.get("cover")):
        return False, ["写回后 cover 内容与方案不一致"]
    now_without_cover = {k: v for k, v in data.items() if k != "cover"}
    if _canonical(now_without_cover) != _canonical(original_without_cover):
        return False, ["写回后 cover 以外的字段发生了变化"]
    issues = cv_model.validate_cover(cover, rules, data)
    errors = [x for x in issues if x["severity"] == "error"]
    warnings = [x for x in issues if x["severity"] == "warning"]
    if errors:
        for e in errors:
            messages.append("校验失败 [{}]: {}".format(e["path"], e["message"]))
        return False, messages
    for w in warnings:
        messages.append("提醒 [{}]: {}".format(w["path"], w["message"]))
    messages.append("读回校验通过：JSON 合法，字段在范围内，cover 以外的字段未变")
    return True, messages


def apply_plan(project_dir: Path, plan_path: str, data_dir: Path, rules: Dict[str, Any],
               confirm: bool = False, force: bool = False) -> Dict[str, Any]:
    project, raw = cv_model.load_project(project_dir)
    plan = read_plan(plan_path)
    issues: List[Dict[str, str]] = []

    # 方案与工程对得上
    plan_dir = (plan.get("project") or {}).get("directory")
    if not isinstance(plan_dir, str) or os.path.realpath(plan_dir) != os.path.realpath(str(project_dir)):
        issues.append({"path": "plan.project.directory", "severity": "error",
                       "message": "方案指向的工程 {} 与 --project {} 不一致".format(plan_dir, project_dir)})
    expected_ctx = (plan.get("project") or {}).get("context_sha256")
    actual_ctx = cv_model.project_context_sha256(project)
    if expected_ctx and expected_ctx != actual_ctx:
        issues.append({"path": "plan.project.context_sha256", "severity": "error",
                       "message": "工程除封面外的内容在出方案后发生了变化，请重新运行 plan 生成新方案"})

    cover = plan["cover"]
    issues.extend(cv_model.validate_cover(cover, rules, project))
    issues.extend(cover_copy_issues(cover, rules))
    # 去重
    seen = set()
    uniq: List[Dict[str, str]] = []
    for it in issues:
        key = (it.get("path"), it.get("severity"), it.get("message"))
        if key not in seen:
            seen.add(key)
            uniq.append(it)
    issues = uniq
    errors = [x for x in issues if x["severity"] == "error"]
    warnings = [x for x in issues if x["severity"] == "warning"]

    if errors:
        return {
            "written": False,
            "exit_code": 20,
            "issues": issues,
            "backup": None,
            "changes": [],
            "messages": ["方案有必须修的问题，未写入任何文件。"],
            "project_dir": str(project_dir),
            "plan": plan,
        }

    merged_cover = json.loads(json.dumps(cover))
    merged_cover["texts"] = merge_texts((project.get("cover") or {}).get("texts"), cover.get("texts") or [])
    changes = cv_plan.build_changes(project.get("cover"), merged_cover)

    tool_path = str(Path(__file__).resolve().parent / "cover_tool.py")
    if not confirm:
        return {
            "written": False,
            "exit_code": 2,
            "issues": issues,
            "backup": None,
            "changes": changes,
            "messages": [
                "未带 --confirm：只展示方案，未写入，未备份。",
                "确认执行请运行：python3 {} apply --project {} --plan {} --confirm".format(
                    tool_path, project_dir, plan_path),
            ],
            "project_dir": str(project_dir),
            "plan": plan,
            "planned_cover": merged_cover,
        }

    if _spacecut_running():
        if not force:
            return {
                "written": False,
                "exit_code": 3,
                "issues": issues,
                "backup": None,
                "changes": changes,
                "messages": [
                    "SpaceCut 主 App 正在运行：它内存里的工程状态可能在自动保存时覆盖刚写入的封面。",
                    "请先退出 App，或在确认风险后加 --force 重新执行。",
                ],
                "project_dir": str(project_dir),
                "plan": plan,
                "planned_cover": merged_cover,
            }
        forced_note = {"path": "project.json", "severity": "warning",
                       "message": "已加 --force 在 SpaceCut 运行时写入，App 内存里的工程状态可能覆盖刚写入的封面"}
        issues.append(forced_note)
        warnings.append(forced_note)

    # 备份原文件
    backup_path = make_backup(project_dir, raw, data_dir)
    mode = stat.S_IMODE((project_dir / "project.json").stat().st_mode)
    new_project = json.loads(json.dumps(project))
    new_project["cover"] = merged_cover
    original_without_cover = {k: v for k, v in project.items() if k != "cover"}
    same_as_before = _canonical(project.get("cover")) == _canonical(merged_cover)

    new_raw = serialize_project(new_project)
    try:
        atomic_write_bytes(project_dir / "project.json", new_raw, mode)
    except OSError as exc:
        return {
            "written": False,
            "exit_code": 20,
            "issues": issues,
            "backup": str(backup_path),
            "changes": changes,
            "messages": ["写入失败，原文件未改动: {}".format(exc)],
            "project_dir": str(project_dir),
            "plan": plan,
        }

    ok, verify_msgs = _verify_written(project_dir, new_project, original_without_cover, rules)
    if not ok:
        # 校验没过，自动用备份还原
        try:
            atomic_write_bytes(project_dir / "project.json", raw, mode)
            restored = True
        except OSError:
            restored = False
        verify_msgs.append("已用备份自动还原原项目" if restored else "自动还原失败，请手动用备份恢复: {}".format(backup_path))
        return {
            "written": False,
            "exit_code": 20,
            "issues": issues,
            "backup": str(backup_path),
            "changes": changes,
            "messages": verify_msgs,
            "project_dir": str(project_dir),
            "plan": plan,
        }

    messages = ["已写入 project.json 的 cover 字段（先备份、原子写、写完读回校验）。"]
    if same_as_before:
        messages.append("封面内容与现有配置一致，重复应用幂等，未新增重复字块。")
    messages.extend(verify_msgs)
    messages.append("备份路径: {}".format(backup_path))
    messages.append("回滚方法一：python3 {} rollback --project {} --backup {} --confirm".format(
        tool_path, project_dir, backup_path))
    messages.append("回滚方法二：把备份文件复制回 {}/project.json".format(project_dir))
    return {
        "written": True,
        "exit_code": 10 if warnings else 0,
        "issues": issues,
        "backup": str(backup_path),
        "changes": changes,
        "messages": messages,
        "project_dir": str(project_dir),
        "plan": plan,
        "cover": merged_cover,
    }


def rollback(project_dir: Path, backup_path: str, data_dir: Path, rules: Dict[str, Any],
             confirm: bool = False, force: bool = False) -> Dict[str, Any]:
    bp = Path(backup_path).expanduser()
    if not bp.is_file():
        raise cv_model.InputError("备份文件不存在: {}".format(bp))
    try:
        backup_raw = bp.read_bytes()
        backup_data = json.loads(backup_raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise cv_model.InputError("备份文件不是合法 project.json: {}".format(exc))
    if not isinstance(backup_data, dict) or "duration" not in backup_data or "media" not in backup_data:
        raise cv_model.InputError("备份文件缺少 duration 或 media，不像是 SpaceCut 工程备份")

    project, current_raw = cv_model.load_project(project_dir)
    issues: List[Dict[str, str]] = []
    if backup_data.get("cover") is not None:
        issues.extend(cv_model.validate_cover(backup_data.get("cover"), rules, backup_data))
    errors = [x for x in issues if x["severity"] == "error"]
    warnings = [x for x in issues if x["severity"] == "warning"]

    if errors:
        return {
            "written": False,
            "exit_code": 20,
            "issues": issues,
            "backup": None,
            "messages": ["备份里的 cover 校验不通过，未恢复。"],
            "project_dir": str(project_dir),
        }
    if not confirm:
        return {
            "written": False,
            "exit_code": 2,
            "issues": issues,
            "backup": str(bp),
            "messages": [
                "未带 --confirm：只展示回滚目标，未恢复任何文件。",
                "确认回滚请运行：python3 {} rollback --project {} --backup {} --confirm".format(
                    str(Path(__file__).resolve().parent / "cover_tool.py"), project_dir, bp),
            ],
            "project_dir": str(project_dir),
            "before_cover": cv_model.summarize_cover(project.get("cover")),
            "after_cover": cv_model.summarize_cover(backup_data.get("cover")),
        }

    if _spacecut_running():
        if not force:
            return {
                "written": False,
                "exit_code": 3,
                "issues": issues,
                "backup": str(bp),
                "messages": [
                    "SpaceCut 主 App 正在运行：它内存里的工程状态可能在自动保存时覆盖刚恢复的内容。",
                    "请先退出 App，或在确认风险后加 --force 重新执行。",
                ],
                "project_dir": str(project_dir),
                "before_cover": cv_model.summarize_cover(project.get("cover")),
                "after_cover": cv_model.summarize_cover(backup_data.get("cover")),
            }
        forced_note = {"path": "project.json", "severity": "warning",
                       "message": "已加 --force 在 SpaceCut 运行时恢复，App 内存里的工程状态可能覆盖刚恢复的内容"}
        issues.append(forced_note)
        warnings.append(forced_note)

    safety = make_backup(project_dir, current_raw, data_dir, prefix="pre-rollback")
    mode = stat.S_IMODE((project_dir / "project.json").stat().st_mode)
    try:
        atomic_write_bytes(project_dir / "project.json", backup_raw, mode)
        check = json.loads((project_dir / "project.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        try:
            atomic_write_bytes(project_dir / "project.json", current_raw, mode)
        except OSError:
            pass
        return {
            "written": False,
            "exit_code": 20,
            "issues": issues,
            "backup": str(safety),
            "messages": ["回滚写入失败，已尝试保持当前状态: {}".format(exc)],
            "project_dir": str(project_dir),
        }
    if _canonical(check) != _canonical(backup_data):
        try:
            atomic_write_bytes(project_dir / "project.json", current_raw, mode)
        except OSError:
            pass
        return {
            "written": False,
            "exit_code": 20,
            "issues": issues,
            "backup": str(safety),
            "messages": ["回滚后读回内容与备份不一致，已恢复回滚前状态"],
            "project_dir": str(project_dir),
        }
    messages = ["已恢复备份到 project.json 并读回校验通过。"]
    messages.append("恢复前的当前状态另存为: {}".format(safety))
    messages.append("备份来源: {}".format(bp.resolve()))
    return {
        "written": True,
        "exit_code": 10 if warnings else 0,
        "issues": issues,
        "backup": str(safety),
        "messages": messages,
        "project_dir": str(project_dir),
        "restored_cover": cv_model.summarize_cover(check.get("cover")),
    }
