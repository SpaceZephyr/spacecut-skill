#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SpaceCut 脚本检测命令行。

只读：读标题、正文、话题、口播脚本或 SpaceCut 工程，输出结论。不改任何工程文件。
只有显式给了 --out 才写报告文件。

退出码：0 通过，10 有警告，20 有硬拦截，2 参数或输入错误，3 环境不满足。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from sc_engine import (  # noqa: E402
    COOP_VALUES,
    DEFAULT_CPS,
    PLATFORMS,
    RulesError,
    ScriptChecker,
    load_profile,
    load_rules,
)
from sc_inputs import (  # noqa: E402
    InputError,
    build_document,
    clean_script_lines,
    estimate_lines,
    load_script_file,
    parse_tags,
    read_project,
    read_text,
)
from sc_report import render, render_json, render_rule_detail, render_rules  # noqa: E402

EXIT_PASS = 0
EXIT_WARN = 10
EXIT_BLOCK = 20
EXIT_USAGE = 2
EXIT_ENV = 3


def data_dir(args: argparse.Namespace) -> Path:
    if args.data_dir:
        return Path(args.data_dir).expanduser()
    env = os.environ.get("SPACECUT_SKILLS_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".spacecut-skills"


def atomic_write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="script_check.py",
        description="口播脚本、标题、正文和话题的发前文字检测。只读，不改工程文件。",
    )
    p.add_argument("--platform", choices=PLATFORMS, help="目标平台")
    p.add_argument("--title", default="", help="标题")
    p.add_argument("--desc", default="", help="正文")
    p.add_argument("--desc-file", help="正文文件")
    p.add_argument("--tags", default="", help="话题，逗号或 # 分隔")
    p.add_argument("--script", help="口播脚本文件：.md .txt .srt .vtt .json")
    p.add_argument("--script-text", help="直接给一段口播文本，按每秒 4.0 字估时间")
    p.add_argument("--project", help="SpaceCut 工程目录")
    p.add_argument("--source", choices=("script", "analysis", "subtitles"), default="script",
                   help="配合 --project：script.md、autocut/analysis.json 或 project.json 字幕")
    p.add_argument("--coop", choices=COOP_VALUES, help="是否商单：none 自费无合作，reported 已报备，unreported 有合作未报备")
    p.add_argument("--profile", help="profile.json 路径，默认 <数据目录>/profile.json")
    p.add_argument("--rules", help="规则包路径，默认用自带规则包")
    p.add_argument("--data-dir", help="数据目录，默认 ~/.spacecut-skills，或 SPACECUT_SKILLS_HOME")
    p.add_argument("--cps", type=float, default=DEFAULT_CPS, help="纯文本估时用的每秒字数，默认 4.0")
    p.add_argument("--baseline", action="append", default=[], metavar="词表=每分钟次数",
                   help="覆盖密度基线，例如 --baseline ops=3.0，可重复")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--out", help="把报告写到这个文件")
    p.add_argument("--list-rules", action="store_true", help="列出规则")
    p.add_argument("--explain", metavar="规则ID", help="看一条规则的完整定义")
    p.add_argument("--doctor", action="store_true", help="检查环境")
    return p


def resolve_rules_path(args: argparse.Namespace) -> Path:
    if args.rules:
        return Path(args.rules).expanduser()
    return HERE / "rules" / "script_rules.json"


def resolve_profile_path(args: argparse.Namespace) -> Path:
    if args.profile:
        return Path(args.profile).expanduser()
    return data_dir(args) / "profile.json"


def apply_baselines(profile: dict, items: list) -> None:
    for item in items:
        if "=" not in item:
            raise InputError("--baseline 写法是 词表=每分钟次数，例如 ops=3.0")
        key, value = item.split("=", 1)
        try:
            num = float(value)
        except ValueError:
            raise InputError("--baseline 的值必须是数字：%s" % item)
        profile.setdefault("baselines", {}).setdefault(key.strip(), {})["per_min"] = num


def cmd_doctor(args: argparse.Namespace) -> int:
    lines = []
    ok = True
    if sys.version_info < (3, 10):
        lines.append("Python 版本过低：%s，需要 3.10 以上" % ".".join(str(x) for x in sys.version_info[:3]))
        ok = False
    else:
        lines.append("Python：%s" % ".".join(str(x) for x in sys.version_info[:3]))
    rules_path = resolve_rules_path(args)
    try:
        pack = load_rules(rules_path)
        lines.append("规则包：%s（%d 条，版本 %s）" % (rules_path, len(pack["rules"]), pack.get("version")))
    except RulesError as exc:
        lines.append("规则包有问题：%s" % exc)
        ok = False
    profile_path = resolve_profile_path(args)
    if profile_path.exists():
        lines.append("profile：%s（已存在）" % profile_path)
    else:
        lines.append("profile：%s（还没有，相关规则会自动跳过）" % profile_path)
    lines.append("数据目录：%s" % data_dir(args))
    lines.append("结论：%s" % ("环境可用" if ok else "环境不满足"))
    print("\n".join(lines))
    return EXIT_PASS if ok else EXIT_ENV


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.doctor:
            return cmd_doctor(args)

        rules_path = resolve_rules_path(args)
        pack = load_rules(rules_path)

        if args.list_rules:
            print(render_rules(pack["rules"]), end="")
            return EXIT_PASS
        if args.explain:
            for rule in pack["rules"]:
                if rule["id"] == args.explain:
                    print(render_rule_detail(rule), end="")
                    return EXIT_PASS
            print("没有这条规则：%s" % args.explain, file=sys.stderr)
            return EXIT_USAGE

        if not args.platform:
            print("需要 --platform，可用值：%s" % "、".join(PLATFORMS), file=sys.stderr)
            return EXIT_USAGE

        profile = load_profile(resolve_profile_path(args))
        apply_baselines(profile, args.baseline)

        desc = args.desc
        if args.desc_file:
            desc = read_text(Path(args.desc_file).expanduser())
        tags = parse_tags(args.tags)

        script_lines = []
        time_source = "none"
        duration = None
        notes = []
        if args.script:
            script_lines, time_source = load_script_file(Path(args.script).expanduser(), args.cps)
            notes.append("脚本来源：%s" % args.script)
        elif args.script_text:
            script_lines = estimate_lines(clean_script_lines(args.script_text), args.cps)
            time_source = "estimate"
        elif args.project:
            script_lines, time_source, duration, notes = read_project(
                Path(args.project).expanduser(), args.source, args.cps)
            if not script_lines:
                raise InputError(
                    "工程里没有可用的口播文本：%s（script.md、字幕和 analysis.json 都没有内容）" % args.project)

        if not (args.title.strip() or desc.strip() or tags or script_lines):
            print("没有任何输入。至少给 --title、--desc、--tags、--script、--script-text 或 --project 之一。",
                  file=sys.stderr)
            return EXIT_USAGE

        doc = build_document(
            platform=args.platform,
            title=args.title,
            desc=desc,
            tags=tags,
            script_lines=script_lines,
            time_source=time_source,
            duration=duration,
            coop=args.coop,
            notes=notes,
        )
        checker = ScriptChecker(pack, profile=profile, cps=args.cps)
        result = checker.check(doc)
    except (RulesError, InputError) as exc:
        print("输入有问题：%s" % exc, file=sys.stderr)
        return EXIT_USAGE
    except OSError as exc:
        print("读文件失败：%s" % exc, file=sys.stderr)
        return EXIT_ENV

    text = render_json(result) if args.json else render(result)
    if args.out:
        atomic_write(Path(args.out).expanduser(), text)
        print("报告已写入 %s" % args.out, file=sys.stderr)
    else:
        print(text, end="")
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
