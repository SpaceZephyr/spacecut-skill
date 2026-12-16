#!/usr/bin/env python3
"""SpaceCut 封面命令行。

只通过工程文件 project.json 的 cover 字段和 SpaceCut 已有 CLI 读写，不改源码和 App 资源。
写入前必须看清方案并显式带 --confirm；只读检查只给结论，不改文件。

退出码：0 成功；10 成功但有警告；20 有必须修的问题或停在待确认方案；2 参数或输入错误；3 环境不满足。
"""

from __future__ import annotations

import sys

# 不往 Skill 目录写运行时缓存
sys.dont_write_bytecode = True

import argparse
import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import cv_apply  # noqa: E402
import cv_check  # noqa: E402
import cv_model  # noqa: E402
import cv_plan  # noqa: E402
import cv_timemap  # noqa: E402

EXIT_PASS = 0
EXIT_WARN = 10
EXIT_BLOCK = 20
EXIT_USAGE = 2
EXIT_ENV = 3


def _data_dir(args: argparse.Namespace) -> Path:
    return cv_model.resolve_data_dir(getattr(args, "data_dir", None))


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _short(value: Any, limit: int = 110) -> str:
    if value is None:
        return "无"
    text = value if isinstance(value, str) else _compact(value)
    if text == "":
        return "空"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def format_changes(changes: List[Dict[str, Any]]) -> str:
    lines = ["改动清单（字段 | 文件 | 改动前 | 改动后 | 影响）:"]
    for ch in changes:
        lines.append("  [{}] {} | 改动前: {} | 改动后: {} | 影响: {}".format(
            ch.get("field"), ch.get("file"), _short(ch.get("before")), _short(ch.get("after")), ch.get("impact")))
    return "\n".join(lines)


def print_issues(issues: List[Dict[str, str]]) -> None:
    errs = [x for x in issues if x.get("severity") == "error"]
    warns = [x for x in issues if x.get("severity") == "warning"]
    if errs:
        print("必须修的问题:")
        for e in errs:
            print("  [{}] {}".format(e.get("path"), e.get("message")))
    if warns:
        print("提醒:")
        for w in warns:
            print("  [{}] {}".format(w.get("path"), w.get("message")))


# MARK: - 子命令


def cmd_templates(args: argparse.Namespace) -> int:
    items = cv_model.list_templates()
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return EXIT_PASS
    print("SpaceCut 封面模板（共 20 个，分四组）:")
    for group in cv_model.TEMPLATE_GROUPS:
        print("")
        print("{}组:".format(group))
        for item in items:
            if item["group"] == group:
                print("  {:10s} {}: {}".format(item["id"], item["name"], item["suitable"]))
    return EXIT_PASS


def cmd_fonts(args: argparse.Namespace) -> int:
    items = cv_model.list_fonts()
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return EXIT_PASS
    print("SpaceCut 封面字体（共 8 个）:")
    for f in items:
        print("  {:8s} {}: {}；{}".format(f["id"], f["name"], f["desc"], f["suitable"]))
    print("")
    print("提示: script 只适合英文点缀，中文主标题优先 hei、smiley、song；用 --font 可锁定主字体。")
    return EXIT_PASS


def cmd_projects(args: argparse.Namespace) -> int:
    items = cv_model.candidate_projects(args.root)
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return EXIT_PASS
    if not items:
        print("没有在 {} 下找到 *.srproj 工程目录。".format(args.root or "~/Movies/SpaceCut"))
        return EXIT_PASS
    print("候选工程目录（只读列出，不替你选）：")
    for it in items:
        if it.get("valid"):
            print("  {} | 画布 {} | 时长 {:.1f}s | 封面 {}".format(
                it["directory"], it.get("aspect"), float(it.get("duration") or 0),
                "已设置" if it.get("has_cover") else "未设置"))
        else:
            print("  {} | 无法读取: {}".format(it["directory"], it.get("error")))
    print("")
    print("请明确指定要改哪一个，后续命令都用 --project <上面列出的某个目录>；工具不会默认选第一个。")
    return EXIT_PASS


def cmd_status(args: argparse.Namespace) -> int:
    rules = cv_model.load_rules()
    project_dir = cv_model.resolve_project_dir(args.project)
    project, raw = cv_model.load_project(project_dir)
    ci = cv_model.canvas_info(project, rules)
    tm = cv_timemap.TimeMap(project)
    cover = project.get("cover")
    issues = cv_model.validate_cover(cover, rules, project) if cover is not None else []
    code = cv_model.exit_level(issues)
    if args.json:
        out = {
            "project": {"directory": str(project_dir), "name": project.get("name") or project_dir.name},
            "canvas": ci,
            "timemap": tm.describe(),
            "cover": cover,
            "cover_summary": cv_model.summarize_cover(cover),
            "issues": issues,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return code
    print("工程: {} ({})".format(project.get("name") or project_dir.name, project_dir))
    print("project.json 大小: {} 字节".format(len(raw)))
    print("画布: aspect={}，比例 {:.4f}，像素 {}×{}".format(ci["aspect"], ci["ratio"], ci["pixels"][0], ci["pixels"][1]))
    print("时间轴: 源时长 {:.3f}s，剪掉 {} 段，倍速 {}，成片时长 {:.3f}s".format(
        tm.duration, len(tm.cuts), tm.speed, tm.output_duration))
    print("")
    if cover is None:
        print("当前封面: 未设置（project.json 没有 cover 字段或为 null）")
        print("下一步: 用 plan 生成封面方案。")
        print("本命令只读，没有修改任何文件。")
        return EXIT_PASS
    summary = cv_model.summarize_cover(cover) or {}
    out_time = tm.source_to_output(float(cover.get("time") or 0)) if isinstance(cover.get("time"), (int, float)) else 0
    print("当前封面:")
    print("  取帧时间: 源时间 {}s，对应成片时间 {:.3f}s".format(cover.get("time"), out_time))
    print("  图片: {}".format(cover.get("image") or "空（使用工程帧画面）"))
    print("  ratio: {}（画布比例 {:.4f}，{}）".format(
        cover.get("ratio"), ci["ratio"],
        "一致" if abs(float(cover.get("ratio") or 0) - ci["ratio"]) <= 0.005 else "不一致"))
    tpl = cover.get("template") or ""
    tpl_name = cv_model.TEMPLATE_BY_ID.get(tpl, {}).get("name", "")
    print("  模板: {}（{}）".format(tpl or "空", tpl_name or "未指定"))
    print("  压暗: {}；边框: {}".format(cover.get("shade") or "无", cover.get("border") or "无"))
    print("  字块: {} 块".format(summary.get("text_count", 0)))
    for i, t in enumerate(cover.get("texts") or []):
        if not isinstance(t, dict):
            continue
        print("    [{}] slot={} id={} 字体={} 字号={} 位置=({},{}) 对齐={} 文案={}".format(
            i, t.get("slot"), t.get("id"), t.get("font"), t.get("size"),
            t.get("cx"), t.get("cy"), t.get("align"), str(t.get("text") or "").replace("\n", " / ")))
    print("")
    if issues:
        print_issues(issues)
    else:
        print("封面字段校验: 通过")
    print("本命令只读，没有修改任何文件。")
    return code


def _read_script_arg(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    p = Path(value).expanduser()
    if p.is_file():
        try:
            return p.read_text(encoding="utf-8")
        except OSError as exc:
            raise cv_model.InputError("无法读取脚本文件: {}".format(exc))
    return value


def cmd_plan(args: argparse.Namespace) -> int:
    rules = cv_model.load_rules()
    project_dir = cv_model.resolve_project_dir(args.project)
    project, _raw = cv_model.load_project(project_dir)
    data_dir = _data_dir(args)
    script_text = _read_script_arg(args.script)
    plan, issues = cv_plan.generate_plan(
        project_dir=project_dir,
        project=project,
        rules=rules,
        platform_id=args.platform,
        ratio=args.ratio,
        title=args.title,
        script=script_text,
        subtitle=args.subtitle,
        time_value=args.time,
        template_id=args.template,
        font_id=args.font,
        app_path=args.app,
    )
    out_path = Path(args.out).expanduser() if args.out else (data_dir / "plans" / "{}-{}.json".format(
        args.platform, project_dir.name))
    out_text = json.dumps(plan, ensure_ascii=False, indent=2) + "\n"
    try:
        cv_apply.atomic_write_bytes(out_path, out_text.encode("utf-8"), 0o644)
    except OSError as exc:
        raise cv_model.InputError("无法写入方案文件 {}: {}".format(out_path, exc))
    plan["apply"]["command"] = plan["apply"]["command"].replace("<方案.json>", str(out_path))
    # 方案文件里的 apply 命令也更新成最终路径
    try:
        cv_apply.atomic_write_bytes(out_path, (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o644)
    except OSError:
        pass
    code = cv_model.exit_level(issues)
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return code
    print(cv_plan.format_plan(plan))
    print("")
    print("方案文件: {}".format(out_path.resolve()))
    print("本次 plan 只写了方案文件，没有修改工程 {}。".format(project_dir))
    return code


def cmd_apply(args: argparse.Namespace) -> int:
    rules = cv_model.load_rules()
    project_dir = cv_model.resolve_project_dir(args.project)
    data_dir = _data_dir(args)
    res = cv_apply.apply_plan(project_dir, args.plan, data_dir, rules, confirm=args.confirm,
                                force=getattr(args, "force", False))
    if args.json:
        out = {k: v for k, v in res.items() if k not in ("plan", "planned_cover")}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return res["exit_code"]
    if not args.confirm:
        print("SpaceCut 封面写入：待确认（未写入，未备份）")
        print("=" * 36)
        print("工程: {} ({})".format((res.get("plan") or {}).get("project", {}).get("name"), project_dir))
        print("方案: {}".format(args.plan))
        if res.get("changes"):
            print("")
            print(format_changes(res["changes"]))
        print("")
        if res.get("issues"):
            print_issues(res["issues"])
            print("")
        for msg in res.get("messages", []):
            print(msg)
        return res["exit_code"]
    print("SpaceCut 封面写入：执行结果")
    print("=" * 36)
    print("工程: {}".format(project_dir))
    for msg in res.get("messages", []):
        print(msg)
    if res.get("issues"):
        print("")
        print_issues(res["issues"])
    if res.get("written"):
        print("")
        print("完成。备份文件保留在数据目录，确认无误后可自行清理。")
    return res["exit_code"]


def cmd_rollback(args: argparse.Namespace) -> int:
    rules = cv_model.load_rules()
    project_dir = cv_model.resolve_project_dir(args.project)
    data_dir = _data_dir(args)
    res = cv_apply.rollback(project_dir, args.backup, data_dir, rules, confirm=args.confirm,
                             force=getattr(args, "force", False))
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return res["exit_code"]
    if not res.get("written"):
        print("SpaceCut 封面回滚：未执行")
        print("=" * 36)
        if res.get("before_cover") is not None or res.get("after_cover") is not None:
            print("当前封面: {}".format(_short(res.get("before_cover"))))
            print("备份封面: {}".format(_short(res.get("after_cover"))))
            print("")
        if res.get("issues"):
            print_issues(res["issues"])
        for msg in res.get("messages", []):
            print(msg)
        return res["exit_code"]
    print("SpaceCut 封面回滚：已完成")
    print("=" * 36)
    for msg in res.get("messages", []):
        print(msg)
    print("当前封面: {}".format(_short(res.get("restored_cover"))))
    return res["exit_code"]


def cmd_check(args: argparse.Namespace) -> int:
    rules = cv_model.load_rules()
    data_dir = _data_dir(args)
    res = cv_check.check_image(args.image, args.title, rules, data_dir, no_swift=args.no_swift)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(cv_check.format_check(res))
    return int(res["exit_code"])


def cmd_frame(args: argparse.Namespace) -> int:
    rules = cv_model.load_rules()
    project_dir = cv_model.resolve_project_dir(args.project)
    project, _raw = cv_model.load_project(project_dir)
    tm = cv_timemap.TimeMap(project)
    duration = tm.duration
    t = args.source_time
    if t < 0 or (duration > 0 and t > duration + 0.001):
        raise cv_model.InputError("--source-time={} 超出源时长范围 0 到 {:.3f} 秒".format(t, duration))
    out_time = round(tm.source_to_output(t), 3)
    app = args.app or rules.get("defaults", {}).get("spacecut_app", "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut")
    out_path = Path(args.out).expanduser().resolve()
    cmd = cv_timemap.frame_command(str(project_dir), out_time, str(out_path), app)
    print("源时间 {:.3f}s -> 成片时间 {:.3f}s（倍速 {}，剪掉 {} 段）".format(t, out_time, tm.speed, len(tm.cuts)))
    if tm.in_cut(t):
        print("提醒: 源时间 {:.3f}s 落在剪切区间内，成片时间已吸附到剪切点；封面本身仍可取这一帧。".format(t))
    print("命令: {}".format(" ".join(shlex.quote(x) for x in cmd)))
    if args.dry_run:
        print("--dry-run：只打印换算和命令，没有调用 SpaceCut。")
        return EXIT_PASS
    if not (os.path.isfile(app) and os.access(app, os.X_OK)):
        raise cv_model.EnvError("找不到 SpaceCut 命令行程序: {}".format(app))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=300, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise cv_model.EnvError("SpaceCut 抓帧超时")
    except OSError as exc:
        raise cv_model.EnvError("无法运行 SpaceCut: {}".format(exc))
    if cp.stdout:
        print(cp.stdout.strip())
    if cp.stderr:
        print(cp.stderr.strip(), file=sys.stderr)
    if cp.returncode != 0 or not out_path.is_file():
        raise cv_model.EnvError("SpaceCut 抓帧失败，返回码 {}".format(cp.returncode))
    return EXIT_PASS


# MARK: - 参数


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cover_tool.py",
        description="SpaceCut 封面工具：列出模板字体、读工程封面状态、生成方案、确认后备份原子写入、只读检查封面可读性。",
        epilog="退出码: 0 成功；10 成功但有警告；20 有必须修的问题或停在待确认方案；2 参数或输入错误；3 环境不满足。",
    )
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("templates", help="列出 20 个封面模板和适用场景")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_templates)

    sp = sub.add_parser("fonts", help="列出 8 个封面字体和适用场景")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_fonts)

    sp = sub.add_parser("projects", help="只读列出候选工程目录，帮助定位要改哪一个")
    sp.add_argument("--root", help="工程根目录，默认 ~/Movies/SpaceCut")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_projects)

    sp = sub.add_parser("status", help="读出工程当前封面配置和画布比例，只读")
    sp.add_argument("--project", required=True, help="SpaceCut 工程目录（.srproj）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("plan", help="生成封面方案 JSON，不修改工程")
    sp.add_argument("--project", required=True, help="SpaceCut 工程目录（.srproj）")
    sp.add_argument("--platform", required=True,
                    choices=["xiaohongshu", "douyin", "bilibili", "wechat-channels", "youtube", "wechat-official"],
                    help="目标平台 ID")
    sp.add_argument("--ratio", help="平台比例，例如 3:4、9:16、16:10；默认用平台推荐比例")
    sp.add_argument("--title", help="主标题，可用 | 或 / 手动分行，最多 3 行")
    sp.add_argument("--script", help="脚本文件路径或一段文本；没有 --title 时从首句提炼标题")
    sp.add_argument("--subtitle", help="副标题，最多 22 字；不填时按脚本第二句提炼或省略")
    sp.add_argument("--time", type=float, help="封面取帧的源时间（秒），默认取成片前段代表帧")
    sp.add_argument("--template", help="指定模板 id（默认按内容自动匹配并轮换）")
    sp.add_argument("--font", help="指定主字体 id（默认跟模板）")
    sp.add_argument("--app", help="SpaceCut 可执行文件路径，用于方案里的抓帧命令")
    sp.add_argument("--out", help="方案 JSON 输出路径，默认写到数据目录 plans/ 下")
    sp.add_argument("--data-dir", help="数据目录，默认 ~/.spacecut-skills，或 SPACECUT_SKILLS_HOME")
    sp.add_argument("--json", action="store_true", help="标准输出打印方案 JSON")
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("apply", help="把方案写入 project.json.cover；必须带 --confirm 才写")
    sp.add_argument("--project", required=True, help="SpaceCut 工程目录（.srproj）")
    sp.add_argument("--plan", required=True, help="plan 生成的方案 JSON")
    sp.add_argument("--confirm", action="store_true", help="用户明确确认执行后加上；不带时只展示方案并以非零退出")
    sp.add_argument("--force", action="store_true", help="SpaceCut 主 App 正在运行时仍强制写入；需自行承担被覆盖的风险")
    sp.add_argument("--data-dir", help="数据目录，默认 ~/.spacecut-skills，或 SPACECUT_SKILLS_HOME")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_apply)

    sp = sub.add_parser("rollback", help="把备份的 project.json 恢复回工程；必须带 --confirm 才写")
    sp.add_argument("--project", required=True, help="SpaceCut 工程目录（.srproj）")
    sp.add_argument("--backup", required=True, help="apply 时生成的备份文件路径")
    sp.add_argument("--confirm", action="store_true")
    sp.add_argument("--force", action="store_true", help="SpaceCut 主 App 正在运行时仍强制恢复；需自行承担被覆盖的风险")
    sp.add_argument("--data-dir", help="数据目录，默认 ~/.spacecut-skills，或 SPACECUT_SKILLS_HOME")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_rollback)

    sp = sub.add_parser("check", help="封面可读性检查，只读不改文件")
    sp.add_argument("image", help="封面图片路径")
    sp.add_argument("--title", help="预期主标题，用于逐字校对和缩略图可读判断")
    sp.add_argument("--no-swift", action="store_true", help="禁用 Swift 探针（会以退出码 3 结束）")
    sp.add_argument("--data-dir", help="数据目录，默认 ~/.spacecut-skills，或 SPACECUT_SKILLS_HOME")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("frame", help="按源时间换算成片时间并调用 SpaceCut --frame 抓帧")
    sp.add_argument("--project", required=True, help="SpaceCut 工程目录（.srproj）")
    sp.add_argument("--source-time", required=True, type=float, help="源时间（秒），即 cover.time 语义")
    sp.add_argument("--out", required=True, help="输出 PNG 路径")
    sp.add_argument("--dry-run", action="store_true", help="只打印换算和命令，不调用 SpaceCut")
    sp.add_argument("--app", help="SpaceCut 可执行文件路径")
    sp.add_argument("--data-dir", help="数据目录")
    sp.set_defaults(func=cmd_frame)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    try:
        return int(args.func(args))
    except cv_model.InputError as exc:
        print("错误: {}".format(exc), file=sys.stderr)
        return EXIT_USAGE
    except cv_model.EnvError as exc:
        print("环境不满足: {}".format(exc), file=sys.stderr)
        return EXIT_ENV
    except BrokenPipeError:
        return EXIT_PASS


if __name__ == "__main__":
    raise SystemExit(main())
