#!/usr/bin/env python3
"""SpaceCut B-roll 命令行工具：指南、状态、方案、质量门与写入（写入必须 --confirm）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from br_check import check_plan, format_check_report, load_plan
from br_model import (
    EXIT_ENV,
    EXIT_FAIL,
    EXIT_INPUT,
    EXIT_OK,
    EXIT_WARN,
    EnvError,
    GateError,
    InputError,
    LAYER_KEY,
    LAYER_SRC,
    LAYERS,
    get_guide,
    layout as project_layout,
    list_projects,
    load_project,
    load_rules,
    project_subtitles,
    resolve_data_dir,
    resolve_project,
    validate_spec,
)
from br_plan import build_plan, plan_summary, save_plan
from br_write import apply_write, build_change_list, format_changes


def _print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _add_common(p: argparse.ArgumentParser, project_required: bool = True) -> None:
    p.add_argument("--project", required=project_required, metavar="工程", help="SpaceCut 工程目录（.srproj）或 ~/Movies/SpaceCut 下的工程名")
    p.add_argument("--json", action="store_true", help="输出结构化 JSON")


# ---------------------------------------------------------------------------
# guide
# ---------------------------------------------------------------------------


def run_guide(args) -> int:
    rules = load_rules()
    pdir = resolve_project(args.project)
    project = load_project(pdir)
    if not project_subtitles(project):
        msg = "这条工程还没有字幕。先用 SpaceCut 转写生成字幕（--transcribe 或 MCP transcribe），B-roll 要按逐字稿时间排。"
        if args.json:
            _print_json({"error": "no_subtitles", "message": msg, "project": str(pdir), "layer": args.layer})
        else:
            print(f"错误：{msg}", file=sys.stderr)
        return EXIT_FAIL
    info = get_guide(pdir, layer=args.layer, spacecut_bin=args.spacecut_bin, rules=rules)
    payload = {
        "project": str(pdir),
        "project_name": project.get("name") or pdir.name,
        "layer": args.layer,
        "source": info["source"],
        "from_cli": info["from_cli"],
        "cli_error": info.get("cli_error"),
        "layout": info["layout"],
        "wanted": info["wanted"],
        "cues_count": len(info["cues"]),
        "busy": info["busy"],
        "allowed_forms": info["allowed_forms"],
        "text": info["text"],
    }
    if args.json:
        _print_json(payload)
        return EXIT_OK
    layer_name = "全屏 cover" if args.layer == "cover" else "点缀 overlay"
    print(f"工程: {pdir}（{payload['project_name']}）")
    print(f"层: {layer_name}")
    print(f"指南来源: {info['source']}")
    if not info["from_cli"] and info.get("cli_error"):
        print(f"说明: SpaceCut CLI 不可用，已按工程字段和源码契约在本地拼出指南（{info['cli_error']}）")
    print("")
    print(info["text"].rstrip())
    return EXIT_OK


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


def _layer_status(project: dict, layer: str, lite: bool = False) -> dict:
    key = LAYER_KEY[layer]
    src_rel = LAYER_SRC[layer]
    pdir = Path(project.get("_dir", "")) if project.get("_dir") else None
    spec = project.get(key)
    out: dict = {
        "key": key,
        "src_dir": src_rel,
        "exists": isinstance(spec, dict),
        "issues": [],
        "warnings": [],
    }
    if spec is None:
        out["spec"] = None
    else:
        out["spec"] = {k: v for k, v in spec.items() if k != "segments"}
        segs = spec.get("segments") if isinstance(spec.get("segments"), list) else []
        out["segment_count"] = len(segs)
        out["segments"] = [
            {"id": s.get("id"), "at": s.get("at"), "dur": s.get("dur"), "start": s.get("start"), "title": s.get("title", "")}
            for s in segs if isinstance(s, dict)
        ]
    if pdir is not None:
        status_path = pdir / src_rel / "status.json"
        if status_path.exists():
            try:
                out["render_status"] = json.loads(status_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                out["render_status"] = {"state": "unknown", "message": "status.json 无法解析"}
        else:
            out["render_status"] = None
        beats_user = pdir / src_rel / "beats.user.mjs"
        beats_wrap = pdir / src_rel / "beats.mjs"
        out["beats_user_exists"] = beats_user.exists()
        out["beats_wrapper_exists"] = beats_wrap.exists()
        out["beats_user_bytes"] = beats_user.stat().st_size if beats_user.exists() else 0
        if isinstance(spec, dict) and isinstance(spec.get("file"), str) and spec["file"]:
            fp = pdir / spec["file"]
            out["output_file"] = spec["file"]
            out["output_exists"] = fp.exists()
            out["output_bytes"] = fp.stat().st_size if fp.exists() else 0
    lay = project_layout(project)
    out["current_layout"] = lay
    if isinstance(spec, dict):
        cw, ch = spec.get("canvasW"), spec.get("canvasH")
        if cw and ch and (int(cw) != lay["w"] or int(ch) != lay["h"]):
            out["warnings"].append(f"渲染画布 {cw}x{ch} 与当前画布 {lay['w']}x{lay['h']} 不一致，SpaceCut 会提示重新渲染")
        elif spec.get("file") and not (cw and ch):
            out["warnings"].append("还没有记录渲染画布尺寸，渲染一次后 SpaceCut 会写回 canvasW 和 canvasH")
    return out


def run_status(args) -> int:
    pdir = resolve_project(args.project)
    project = load_project(pdir)
    project = dict(project)
    project["_dir"] = str(pdir)
    rules = load_rules()
    layers = [args.layer] if args.layer else list(LAYERS)
    payload: dict = {"project": str(pdir), "project_name": project.get("name") or pdir.name, "duration": project.get("duration"), "layers": {}}
    any_error = False
    any_warning = False
    if not project_subtitles(project):
        payload["subtitles"] = {"count": 0, "warning": "工程没有字幕，B-roll 需要先转写生成字幕"}
        any_warning = True
    else:
        payload["subtitles"] = {"count": len(project_subtitles(project))}
    for layer in layers:
        info = _layer_status(project, layer)
        spec = project.get(LAYER_KEY[layer])
        if spec is not None:
            issues = validate_spec(spec, layer, rules, label=LAYER_KEY[layer])
            for it in issues:
                if it["severity"] == "error":
                    info["issues"].append(it["message"])
                else:
                    info["warnings"].append(it["message"])
        if info["issues"]:
            any_error = True
        if info["warnings"]:
            any_warning = True
        rs = info.get("render_status")
        if isinstance(rs, dict) and rs.get("state") == "failed":
            any_warning = True
        payload["layers"][layer] = info
    payload["warnings_count"] = sum(len(x["warnings"]) for x in payload["layers"].values())
    payload["errors_count"] = sum(len(x["issues"]) for x in payload["layers"].values())
    if args.json:
        _print_json(payload)
    else:
        print(f"工程: {pdir}（{payload['project_name']}，{payload.get('duration')} 秒）")
        sub = payload["subtitles"]
        print(f"字幕: {sub['count']} 条" + (f"（{sub['warning']}）" if sub.get("warning") else ""))
        for layer in layers:
            info = payload["layers"][layer]
            print("")
            print(f"[{layer}] 配置: {'已创建' if info['exists'] else '未创建（使用 SpaceCut 默认值）'}")
            spec = info.get("spec") or {}
            if spec:
                print(f"  visible={spec.get('visible')} theme={spec.get('theme')} sfx={spec.get('sfx')} file={spec.get('file')}")
                print(f"  canvasW={spec.get('canvasW')} canvasH={spec.get('canvasH')} 段落数={info.get('segment_count', 0)}")
                refs = spec.get("refSources") or []
                print(f"  参考素材={len(refs)} 条" + (f"（{format_refs_brief(refs)}）" if refs else ""))
                forms = spec.get("forms")
                if forms is not None:
                    print(f"  forms={forms if forms else '空（全部四种形式）'}")
            rs = info.get("render_status")
            if rs:
                print(f"  渲染状态: {rs.get('state')}（{rs.get('message')}，{rs.get('updated', '')}）")
            else:
                print("  渲染状态: 还没有渲染记录")
            print(f"  beats.user.mjs: {'有，'+str(info.get('beats_user_bytes'))+' 字节' if info.get('beats_user_exists') else '没有'}；beats.mjs 包装: {'有' if info.get('beats_wrapper_exists') else '没有'}")
            if info.get("output_file"):
                print(f"  渲染结果: {info['output_file']}（{'存在，'+str(info.get('output_bytes'))+' 字节' if info.get('output_exists') else '文件不存在'}）")
            for w in info["warnings"]:
                print(f"  警告: {w}")
            for e in info["issues"]:
                print(f"  错误: {e}")
    if any_error:
        return EXIT_FAIL
    if any_warning:
        return EXIT_WARN
    return EXIT_OK


def format_refs_brief(refs: list) -> str:
    return "；".join(f"{r.get('id')} {r.get('kind')} {r.get('value')}" for r in refs if isinstance(r, dict))


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------


def run_plan(args) -> int:
    rules = load_rules()
    data_dir = resolve_data_dir(args.data_dir)
    plan = build_plan(
        project_dir=args.project,
        platform=args.platform,
        layer=args.layer,
        script=args.script,
        theme=args.theme,
        thesis=args.thesis,
        refs=args.refs,
        spacecut_bin=args.spacecut_bin,
        rules=rules,
    )
    plan_path = save_plan(plan, data_dir)
    gate_res = check_plan(plan, rules)
    if args.json:
        _print_json({"plan_path": str(plan_path), "plan": plan, "check": gate_res})
        return gate_res["exit_code"]
    print(plan_summary(plan))
    print("")
    print(format_check_report(gate_res))
    print("")
    print(f"方案已保存: {plan_path}")
    print("下一步: 把方案、改动清单和完整 beats 代码给用户看；用户明确说「确认执行」后运行:")
    print(f"  python3 scripts/broll_tool.py write --project {json.dumps(str(plan['project']['dir']), ensure_ascii=False)} --plan {json.dumps(str(plan_path), ensure_ascii=False)} --confirm")
    return gate_res["exit_code"]


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def run_check(args) -> int:
    rules = load_rules()
    plan = load_plan(args.plan)
    result = check_plan(plan, rules)
    if args.json:
        _print_json({"plan": str(Path(args.plan).expanduser()), "result": result})
    else:
        print(format_check_report(result))
    return result["exit_code"]


# ---------------------------------------------------------------------------
# write
# ---------------------------------------------------------------------------


def run_write(args) -> int:
    rules = load_rules()
    pdir = resolve_project(args.project)
    project = load_project(pdir)
    plan = load_plan(args.plan)
    ws = plan.get("write_spec") or {}
    code = ws.get("beats_code") or plan.get("beats_code") or ""
    if not args.confirm:
        try:
            changes = build_change_list(project, plan, pdir)
        except (InputError, KeyError) as exc:
            raise InputError(f"方案结构不完整：{exc}") from exc
        if args.json:
            _print_json({
                "confirmed": False,
                "written": False,
                "message": "未提供 --confirm，只输出改动方案，没有写入任何文件",
                "plan": str(Path(args.plan).expanduser()),
                "project": str(pdir),
                "changes": changes,
                "beats_code": code,
                "next_command": f"python3 scripts/broll_tool.py write --project {json.dumps(str(pdir), ensure_ascii=False)} --plan {json.dumps(str(Path(args.plan).expanduser()), ensure_ascii=False)} --confirm",
            })
            return EXIT_INPUT
        print("未提供 --confirm，只输出改动方案，没有写入任何文件。")
        print(f"工程: {pdir}（{project.get('name') or pdir.name}）")
        print(f"方案: {Path(args.plan).expanduser()}")
        print(format_changes(changes))
        print("完整 beats 代码:")
        print("```js")
        print(code)
        print("```")
        print("确认后执行:")
        print(f"  python3 scripts/broll_tool.py write --project {json.dumps(str(pdir), ensure_ascii=False)} --plan {json.dumps(str(Path(args.plan).expanduser()), ensure_ascii=False)} --confirm")
        return EXIT_INPUT
    result = apply_write(pdir, plan, rules, force=getattr(args, "force", False))
    if args.json:
        _print_json(result)
        return EXIT_WARN if result.get("warnings") else EXIT_OK
    if not result.get("changed", True):
        print(result.get("message", "没有需要写入的改动"))
        print(f"工程: {pdir}")
        print(f"beats.user.mjs: {result.get('beats_file')}")
        return EXIT_OK
    print(f"已写入工程: {pdir}")
    print(format_changes(result["changes"]))
    print("完整 beats 代码（已写入 beats.user.mjs）:")
    print("```js")
    print(code)
    print("```")
    print("备份:")
    for b in result["backups"]:
        print(f"  {b['target']} -> {b['backup']}")
    ver = result.get("verification") or {}
    print("写入后校验:")
    print(f"  project.json: {ver.get('project_json')}")
    print(f"  beats.user.mjs: {ver.get('beats_file')}")
    print(f"  JavaScript 语法: {ver.get('js_syntax')}")
    print("回滚方法:")
    for rb in result.get("rollback") or []:
        if rb.get("backup"):
            print(f"  {rb['command']}")
        else:
            print(f"  {rb['command']}  # 该文件写入前不存在")
    for w in result.get("warnings") or []:
        print(f"警告: {w}")
    print("下一步:")
    for step in result.get("next_steps") or []:
        print(f"  {step}")
    return EXIT_WARN if result.get("warnings") else EXIT_OK


# ---------------------------------------------------------------------------
# list-projects
# ---------------------------------------------------------------------------


def run_list_projects(args) -> int:
    items = list_projects()
    if args.json:
        _print_json({"projects": items})
        return EXIT_OK
    if not items:
        print("没有找到 .srproj 工程（默认在 ~/Movies/SpaceCut 下查找）")
        return EXIT_OK
    print("候选工程（请明确指定要改哪一个，不默认选第一个）:")
    for it in items:
        extra = f"{it.get('duration', 0):.1f} 秒，字幕 {it.get('cues', 0)} 条，全屏段 {it.get('broll_segments', 0)}，点缀段 {it.get('overlay_segments', 0)}"
        title = f"（{it.get('title')}）" if it.get("title") else ""
        err = f" 错误: {it['error']}" if it.get("error") else ""
        print(f"  {it['name']}{title}: {extra}{err}")
        print(f"    {it['dir']}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="broll_tool.py",
        description="SpaceCut B-roll：取指南、看状态、排 beats 方案、过质量门、确认后写入（渲染交给 SpaceCut）。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("guide", help="取 SpaceCut 的 B-roll 指南（只读）")
    _add_common(p)
    p.add_argument("--layer", choices=list(LAYERS), default="cover", help="cover 全屏（默认）或 overlay 点缀")
    p.add_argument("--spacecut-bin", help="SpaceCut 可执行文件路径，默认自动查找")
    p.add_argument("--data-dir", help="用户数据目录，默认 ~/.spacecut-skills（或 SPACECUT_SKILLS_HOME）")
    p.set_defaults(func=run_guide)

    p = sub.add_parser("status", help="当前 B-roll 配置与渲染状态（只读）")
    _add_common(p)
    p.add_argument("--layer", choices=list(LAYERS), help="只看一层；不写则两层都看")
    p.set_defaults(func=run_status)

    p = sub.add_parser("plan", help="按方法论生成运动论点、beat 图和 beats 代码（写成数据目录文件，不碰工程）")
    _add_common(p)
    p.add_argument("--platform", required=True, help="平台 ID：xiaohongshu、douyin、bilibili、wechat-channels")
    p.add_argument("--layer", choices=list(LAYERS), default="cover", help="cover 全屏（默认）或 overlay 点缀")
    p.add_argument("--script", help="脚本文件（可带时间标注；不写则用工程字幕）")
    p.add_argument("--theme", help="全屏层主题：whiteboard、notebook、chalkboard、blueprint、kraft、inkwash")
    p.add_argument("--thesis", help="自定义运动论点一句话（不写则按内容自动选择视觉隐喻）")
    p.add_argument("--refs", help="素材清单，用逗号分隔的链接或本地路径；不写则保持工程现有 refSources")
    p.add_argument("--spacecut-bin", help="SpaceCut 可执行文件路径")
    p.add_argument("--data-dir", help="用户数据目录")
    p.set_defaults(func=run_plan)

    p = sub.add_parser("check", help="质量门检查（只读）")
    p.add_argument("--plan", required=True, metavar="方案.json", help="plan 生成的方案文件")
    p.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p.set_defaults(func=run_check)

    p = sub.add_parser("write", help="把 beats、theme、refSources、forms 写进工程（必须 --confirm）")
    p.add_argument("--project", required=True, metavar="工程")
    p.add_argument("--plan", required=True, metavar="方案.json")
    p.add_argument("--confirm", action="store_true", help="用户明确确认后才加；不加只输出改动方案并以非零退出")
    p.add_argument("--force", action="store_true", help="SpaceCut 主 App 正在运行时仍强制写入；需自行承担被覆盖的风险")
    p.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p.set_defaults(func=run_write)

    p = sub.add_parser("list-projects", help="列出候选 SpaceCut 工程（只读）")
    p.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p.set_defaults(func=run_list_projects)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except InputError as exc:
        if getattr(args, "json", False):
            _print_json({"error": "input", "message": str(exc)})
        else:
            print(f"错误：{exc}", file=sys.stderr)
        return EXIT_INPUT
    except EnvError as exc:
        if getattr(args, "json", False):
            _print_json({"error": "environment", "message": str(exc)})
        else:
            print(f"环境不满足：{exc}", file=sys.stderr)
        return EXIT_ENV
    except GateError as exc:
        if getattr(args, "json", False):
            _print_json({"error": "gate", "message": str(exc)})
        else:
            print(f"未通过：{exc}", file=sys.stderr)
        return EXIT_FAIL
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
