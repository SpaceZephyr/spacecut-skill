#!/usr/bin/env python3
"""spacecut-edit 命令行：SpaceCut 剪辑（读工程、识别删除候选、出方案、确认后写入、恢复）。

退出码：0 成功；10 成功但有警告；20 有必须修的问题；2 参数或输入错误；3 环境不满足。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ed_apply import apply_plan, atomic_write_json, restore_cuts  # noqa: E402
from ed_detect import detect  # noqa: E402
from ed_model import (  # noqa: E402
    EXIT_ENV,
    EXIT_OK,
    EXIT_PROBLEM,
    EXIT_USAGE,
    EXIT_WARN,
    EditError,
    app_running,
    build_time_map,
    load_project,
    load_rules,
    load_words,
    manual_cuts,
    normalize_cuts,
    parse_words,
    load_analysis,
    r3,
    resolve_data_dir,
    subtitle_info,
)
from ed_plan import build_plan, render_candidates_text, render_plan_text  # noqa: E402


def _out_json(data: dict[str, Any]) -> None:
    clean = {k: v for k, v in data.items() if k != "lines"}
    print(json.dumps(clean, ensure_ascii=False, indent=2))


def _data_out_dir(data_dir: Path) -> Path:
    d = data_dir / "spacecut-edit" / "out"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_json_file(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, data)


# ---------------------------------------------------------------------------
# projects（定位候选工程，只读）
# ---------------------------------------------------------------------------


def run_projects(args: argparse.Namespace) -> int:
    import os

    raw = args.root or os.environ.get("SPACECUT_ROOT") or "~/Movies/SpaceCut"
    root = Path(raw).expanduser()
    if not root.exists() or not root.is_dir():
        raise EditError(f"找不到工程根目录：{root}", EXIT_ENV)
    rows = []
    for d in sorted(root.iterdir(), key=lambda p: p.name):
        if not d.is_dir() or not d.name.endswith(".srproj"):
            continue
        row: dict[str, Any] = {"dir": str(d), "name": d.name, "readable": False}
        try:
            p = load_project(str(d))
            cuts = normalize_cuts(p.cuts, p.duration)
            tm = build_time_map(cuts, p.duration, p.speed)
            row.update({
                "readable": True,
                "name": p.name,
                "duration": r3(p.duration),
                "speed": r3(p.speed),
                "cuts_count": len(cuts),
                "output_duration": r3(tm.output_duration),
                "has_analysis": (d / "autocut" / "analysis.json").exists(),
                "auto_cuts_count": len(p.auto_cuts),
            })
        except EditError as exc:
            row["error"] = str(exc)
        rows.append(row)
    data = {"root": str(root.resolve()), "count": len(rows), "projects": rows}
    if args.json:
        _out_json(data)
    else:
        lines = ["候选工程列表（只读，请明确指定要改哪一个，不要默认选第一个）", f"根目录：{root}"]
        if not rows:
            lines.append("这个目录下没有 .srproj 工程。")
        for i, r in enumerate(rows, start=1):
            if r.get("readable"):
                lines.append(
                    f"{i}. {r['dir']}（{r['name']}）｜时长 {r['duration']} 秒，剪切 {r['cuts_count']} 段，"
                    f"成片 {r['output_duration']} 秒，自动剪记录 {r['auto_cuts_count']} 条，"
                    f"逐字稿 {'有' if r['has_analysis'] else '无'}"
                )
            else:
                lines.append(f"{i}. {r['dir']}｜不可读：{r.get('error', '')}")
        print("\n".join(lines))
    return EXIT_OK


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


def run_status(args: argparse.Namespace) -> int:
    project = load_project(args.project)
    cuts = normalize_cuts(project.cuts, project.duration)
    tm = build_time_map(cuts, project.duration, project.speed)
    removed = sum(c["end"] - c["start"] for c in cuts)
    sub = subtitle_info(project)
    applied = [it for it in project.auto_cuts if it.get("applied") is True]
    restored = [it for it in project.auto_cuts if it.get("applied") is not True]
    by_kind: dict[str, int] = {}
    for it in project.auto_cuts:
        k = str(it.get("kind", "other"))
        by_kind[k] = by_kind.get(k, 0) + 1
    man = manual_cuts(project)

    analysis_info: dict[str, Any] | None = None
    analysis_err = ""
    try:
        analysis = load_analysis(project.dir)
        if analysis is not None:
            try:
                rules = load_rules(args.rules)
                word_count = len(parse_words(analysis, rules))
            except EditError:
                word_count = sum(len(p.get("words", []) or []) for p in analysis.get("phrases", []) or [] if isinstance(p, dict))
            phrases = analysis.get("phrases") if isinstance(analysis.get("phrases"), list) else []
            analysis_info = {
                "present": True,
                "path": str(project.dir / "autocut" / "analysis.json"),
                "phrases": len(phrases),
                "words": word_count,
                "version": analysis.get("version"),
                "duration": analysis.get("duration"),
                "word_time_semantics": "words[].t 是词开始时间（源时间，秒）；words[].p 是词后标点",
            }
        else:
            analysis_info = {"present": False, "path": str(project.dir / "autocut" / "analysis.json")}
    except EditError as exc:
        analysis_err = str(exc)
        analysis_info = {"present": True, "error": analysis_err}

    data = {
        "project": {
            "dir": str(project.dir.resolve()),
            "project_json": str(project.json_path.resolve()),
            "name": project.name,
            "sha256": project.sha256,
        },
        "duration": r3(project.duration),
        "speed": r3(project.speed),
        "cuts": {
            "count": len(cuts),
            "removed_seconds": r3(removed),
            "ranges": cuts,
        },
        "edited_duration": r3(tm.edited_duration),
        "output_duration": r3(tm.output_duration),
        "auto_cuts": {
            "total": len(project.auto_cuts),
            "applied": len(applied),
            "restored": len(restored),
            "by_kind": by_kind,
        },
        "manual_cuts": {"count": len(man), "ranges": man},
        "subtitles": sub,
        "analysis": analysis_info,
        "app_running": app_running(),
    }
    lines = [
        "工程状态（只读）",
        f"工程：{project.dir}（{project.name}）",
        f"录制总时长：{project.duration:.2f} 秒；倍速：{project.speed}",
        f"剪切：{len(cuts)} 段，共剪掉 {removed:.2f} 秒；剪后 {tm.edited_duration:.2f} 秒；成片 {tm.output_duration:.2f} 秒",
        f"自动剪记录：{len(project.auto_cuts)} 条（已生效 {len(applied)}，已恢复 {len(restored)}）"
        + (
            "；按类型：" + "，".join(f"{k} {v}" for k, v in sorted(by_kind.items()))
            if by_kind
            else ""
        ),
        f"手动剪：{len(man)} 段",
        f"字幕：{sub['cue_count']} 条，fromWords={str(sub['fromWords']).lower()}；{sub['notice']}",
    ]
    if analysis_info and analysis_info.get("present") and not analysis_info.get("error"):
        lines.append(
            f"逐字稿：autocut/analysis.json（{analysis_info.get('phrases', 0)} 段，{analysis_info.get('words', 0)} 个词）；"
            "词时间语义：words[].t 是词开始时间，words[].p 是词后标点"
        )
    elif analysis_info and analysis_info.get("error"):
        lines.append(f"逐字稿：autocut/analysis.json 解析失败：{analysis_info.get('error')}")
    else:
        lines.append("逐字稿：工程没有 autocut/analysis.json")
    if data["app_running"]:
        lines.append("提醒：SpaceCut 正在运行。直接改 project.json 可能被 App 覆盖，写入前请先退出 App。")
    code = EXIT_OK
    if args.json:
        _out_json(data)
    else:
        print("\n".join(lines))
    return code


# ---------------------------------------------------------------------------
# candidates
# ---------------------------------------------------------------------------


def run_candidates(args: argparse.Namespace) -> int:
    # 默认输出中文审核表并落一份候选 JSON；--json 且没给 --out 时只打印 JSON，不落文件
    data_dir = resolve_data_dir(args.data_dir) if (args.out or not args.json) else None
    project = load_project(args.project)
    rules = load_rules(args.rules)
    words, analysis = load_words(project.dir, rules)
    det = detect(words, rules, duration=project.duration, keep_first=bool(args.keep_first))
    cands = det.candidates

    data = {
        "project": {"dir": str(project.dir.resolve()), "name": project.name, "duration": r3(project.duration)},
        "words": len(words),
        "count": len(cands),
        "risk_summary": {
            "low": sum(1 for c in cands if c.risk == "low"),
            "high": sum(1 for c in cands if c.risk == "high"),
        },
        "candidates": [c.public() for c in cands],
        "not_listed": det.notes,
        "subtitles": subtitle_info(project),
        "read_only": True,
    }

    json_path: Path | None = None
    if args.out:
        json_path = Path(args.out).expanduser()
        _write_json_file(json_path, data)
    elif data_dir is not None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        json_path = _data_out_dir(data_dir) / f"{project.dir.name}-candidates-{stamp}.json"
        _write_json_file(json_path, data)
    if json_path:
        data["json_file"] = str(json_path)

    if args.json:
        _out_json(data)
    else:
        lines = render_candidates_text(project, words, cands, det.notes)
        if json_path:
            lines.append("")
            lines.append(f"候选 JSON：{json_path}")
        print("\n".join(lines))
    return EXIT_OK


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------


def run_plan(args: argparse.Namespace) -> int:
    data_dir = resolve_data_dir(args.data_dir)
    project = load_project(args.project)
    rules = load_rules(args.rules)
    words, analysis = load_words(project.dir, rules)
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()] if args.kinds else None
    plan = build_plan(
        project,
        words,
        rules,
        only=args.only,
        kinds=kinds,
        keep_first=bool(args.keep_first),
    )
    if args.out:
        plan_path = Path(args.out).expanduser()
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        plan_path = _data_out_dir(data_dir) / f"{project.dir.name}-plan-{plan['plan_id']}-{stamp}.json"
    plan["plan_file"] = str(plan_path)
    _write_json_file(plan_path, plan)

    if args.json:
        _out_json(plan)
    else:
        lines = render_plan_text(plan, str(plan_path))
        lines.append("")
        lines.append("本命令只生成方案文件，不改工程。")
        print("\n".join(lines))
    return EXIT_OK


# ---------------------------------------------------------------------------
# apply / restore
# ---------------------------------------------------------------------------


def run_apply(args: argparse.Namespace) -> int:
    res = apply_plan(
        args.project,
        args.plan,
        confirm=bool(args.confirm),
        allow_high_risk=bool(args.allow_high_risk),
        force=bool(args.force),
    )
    if args.json:
        _out_json(res)
    else:
        print("\n".join(res.get("lines", [])))
    return int(res.get("exit_code", EXIT_OK))


def run_restore(args: argparse.Namespace) -> int:
    ids = [x.strip() for x in args.ids.split(",") if x.strip()] if args.ids else []
    res = restore_cuts(
        args.project,
        ids=ids,
        all_flag=bool(args.all),
        confirm=bool(args.confirm),
        force=bool(args.force),
    )
    if args.json:
        _out_json(res)
    else:
        print("\n".join(res.get("lines", [])))
    return int(res.get("exit_code", EXIT_OK))


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="edit_tool.py",
        description="SpaceCut 剪辑：识别口误、停顿、重复和残句，删前保后，确认后写工程剪切。写入前必须确认。",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_rules(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--rules", metavar="规则文件", help="候选识别规则 JSON，默认 scripts/rules/detect_rules.json")

    def add_data(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--data-dir", metavar="目录", help="用户数据目录，默认 ~/.spacecut-skills（也可用环境变量 SPACECUT_SKILLS_HOME）")

    # projects
    sp = sub.add_parser("projects", help="列出候选工程目录，由用户明确指定要改哪一个（只读）")
    sp.add_argument("--root", metavar="目录", help="工程根目录，默认 ~/Movies/SpaceCut（也可用环境变量 SPACECUT_ROOT）")
    sp.add_argument("--json", action="store_true", help="输出 JSON")
    sp.set_defaults(func=run_projects)

    # status
    sp = sub.add_parser("status", help="查看当前剪切、倍速、成片时长、自动剪记录和字幕状态（只读）")
    sp.add_argument("--project", required=True, metavar="工程", help="工程目录或其中的 project.json")
    sp.add_argument("--json", action="store_true", help="输出 JSON")
    add_rules(sp)
    sp.set_defaults(func=run_status)

    # candidates
    sp = sub.add_parser("candidates", help="从词级时间识别删除候选，输出 JSON 和中文审核表（只读）")
    sp.add_argument("--project", required=True, metavar="工程", help="工程目录或其中的 project.json")
    sp.add_argument("--json", action="store_true", help="输出 JSON")
    sp.add_argument("--out", metavar="JSON 文件", help="候选 JSON 输出路径，默认写到数据目录 spacecut-edit/out/")
    sp.add_argument("--keep-first", action="store_true", help="删后保前（用户明确说前面更顺时用）")
    add_data(sp)
    add_rules(sp)
    sp.set_defaults(func=run_candidates)

    # plan
    sp = sub.add_parser("plan", help="生成剪切方案文件，不碰工程")
    sp.add_argument("--project", required=True, metavar="工程", help="工程目录或其中的 project.json")
    sp.add_argument("--only", choices=["low", "high"], help="只保留低风险或高风险候选")
    sp.add_argument("--kinds", metavar="类型", help="按候选类型筛选，逗号分隔：silence,filler,filler_run,stutter,dup_phrase,truncated,rephrase（也接受 SpaceCut 的 kind：repeat,slip）")
    sp.add_argument("--keep-first", action="store_true", help="删后保前（用户明确说前面更顺时用）")
    sp.add_argument("--out", metavar="方案文件", help="方案 JSON 输出路径，默认写到数据目录 spacecut-edit/out/")
    sp.add_argument("--json", action="store_true", help="输出 JSON")
    add_data(sp)
    add_rules(sp)
    sp.set_defaults(func=run_plan)

    # apply
    sp = sub.add_parser("apply", help="把方案写进 project.json（需要 --confirm；高风险还需要 --allow-high-risk）")
    sp.add_argument("--project", required=True, metavar="工程", help="工程目录或其中的 project.json")
    sp.add_argument("--plan", required=True, metavar="方案文件", help="plan 子命令生成的方案 JSON")
    sp.add_argument("--confirm", action="store_true", help="显式确认写入；没有这个参数时只输出方案并以非零退出码结束")
    sp.add_argument("--allow-high-risk", action="store_true", help="确认允许删除高风险项（整句删除、长片段重复），必须逐条复核后使用")
    sp.add_argument("--force", action="store_true", help="SpaceCut 正在运行时仍强制写入（风险自负）")
    sp.add_argument("--json", action="store_true", help="输出 JSON")
    sp.set_defaults(func=run_apply)

    # restore
    sp = sub.add_parser("restore", help="把自动剪记录标成已恢复，并从 cuts 减去对应区间（需要 --confirm）")
    sp.add_argument("--project", required=True, metavar="工程", help="工程目录或其中的 project.json")
    sp.add_argument("--ids", metavar="编号", help="要恢复的自动剪记录编号，逗号分隔，例如 c1,s2")
    sp.add_argument("--all", action="store_true", help="恢复全部已生效的自动剪记录")
    sp.add_argument("--confirm", action="store_true", help="显式确认写入；没有这个参数时只输出方案并以非零退出码结束")
    sp.add_argument("--force", action="store_true", help="SpaceCut 正在运行时仍强制写入（风险自负）")
    sp.add_argument("--json", action="store_true", help="输出 JSON")
    sp.set_defaults(func=run_restore)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except EditError as exc:
        lines = [str(exc)] + list(exc.details)
        if getattr(args, "json", False):
            print(json.dumps({"error": str(exc), "exit_code": exc.code}, ensure_ascii=False))
        else:
            print("\n".join(lines), file=sys.stderr)
        return exc.code
    except BrokenPipeError:
        return EXIT_OK
    except Exception as exc:  # 防御：未预期错误也要给出明确退出码
        if getattr(args, "json", False):
            print(json.dumps({"error": f"{type(exc).__name__}: {exc}", "exit_code": EXIT_PROBLEM}, ensure_ascii=False))
        else:
            print(f"执行出错：{type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_PROBLEM


if __name__ == "__main__":
    sys.exit(main())
