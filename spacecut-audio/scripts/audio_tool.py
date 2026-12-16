#!/usr/bin/env python3
"""SpaceCut 配乐配音命令行：检查、方案、确认写入、导入、混音、旁白与响度。

写入类子命令（apply、import、rollback）都必须显式加 --confirm 才会落盘；
不加 --confirm 时只输出方案或预览，并以非零退出码结束，不修改任何文件。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Sequence

sys.dont_write_bytecode = True

import au_apply as A
import au_mix as X
import au_model as M
import au_plan as P
import au_tts as T

EXIT_OK = 0
EXIT_WARN = 10
EXIT_MUST_FIX = 20
EXIT_INPUT = 2
EXIT_ENV = 3

EXIT_HELP = (
    "退出码：0 成功；10 成功但有警告；20 有必须修的问题或写入后校验失败；"
    "2 参数或输入错误（含写操作缺少 --confirm）；3 环境不满足或外部命令失败、超时。"
)


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-dir",
        default=argparse.SUPPRESS,
        metavar="目录",
        help="用户数据目录，默认 ~/.spacecut-skills（也可用环境变量 SPACECUT_SKILLS_HOME）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="以 JSON 输出结果",
    )


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    add_common(common)
    parser = argparse.ArgumentParser(
        prog="audio_tool.py",
        description=(
            "SpaceCut 配乐配音工具：列出自带曲目、查看工程声音配置、生成配乐方案、"
            "确认后原子写入并校验、导入音乐到工程 media、对成片混音、生成旁白与测响度。"
            "所有会改工程文件的动作都必须加 --confirm。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
        epilog=(
            "常用流程：\n"
            "  1. 定位：  python3 scripts/audio_tool.py projects\n"
            "  2. 只读：  python3 scripts/audio_tool.py status --project <工程>\n"
            "  3. 方案：  python3 scripts/audio_tool.py plan --project <工程> --mood 干货\n"
            "  4. 确认写：python3 scripts/audio_tool.py apply --project <工程> --plan <方案.json> --confirm\n"
            "  5. 导入：  python3 scripts/audio_tool.py import --project <工程> --file <音乐> --confirm\n"
            "  6. 混音：  python3 scripts/audio_tool.py mix --video <成片> --bgm <音乐> --out <输出>\n"
            "  7. 旁白：  python3 scripts/audio_tool.py tts --text <文本或文件> --out <音频>\n"
            "  8. 响度：  python3 scripts/audio_tool.py loudness <文件>\n"
            + EXIT_HELP
        ),
    )
    sub = parser.add_subparsers(dest="command", metavar="子命令")

    p_tracks = sub.add_parser("tracks", help="列出自带曲目和适用场景（只读）", parents=[common])
    p_tracks.set_defaults(func=cmd_tracks)

    p_projects = sub.add_parser("projects", help="列出候选 SpaceCut 工程和成片，供用户明确指定（只读）", parents=[common])
    p_projects.add_argument("--root", metavar="目录", help="SpaceCut 工程根目录，默认 ~/Movies/SpaceCut")
    p_projects.set_defaults(func=cmd_projects)

    p_status = sub.add_parser("status", help="查看当前配乐、音轨和轨道开关（只读）", parents=[common])
    p_status.add_argument("--project", metavar="工程目录", help="SpaceCut 工程目录（.srproj），必须明确指定")
    p_status.set_defaults(func=cmd_status)

    p_plan = sub.add_parser("plan", help="给出配乐方案并写成方案文件，不碰工程", parents=[common])
    p_plan.add_argument("--project", metavar="工程目录", help="SpaceCut 工程目录（.srproj）")
    p_plan.add_argument("--mood", metavar="情绪", help="干货、产品、生活、观点、盘点；省略时按干货")
    p_plan.add_argument("--track", metavar="曲目", help="强制指定自带曲目 id 或已导入的 file: 曲目")
    p_plan.add_argument("--volume", type=float, metavar="0到1", help="强制指定 music.volume，范围 0 到 1")
    p_plan.add_argument("--tidy-tracks", action="store_true", help="顺带整理轨道开关：关掉没有素材来源的空轨道和已落到静音下限的轨道；默认不动轨道开关")
    g_voice = p_plan.add_mutually_exclusive_group()
    g_voice.add_argument("--voice", action="store_true", help="按有旁白处理，BGM 垫底目标 -23 dB")
    g_voice.add_argument("--no-voice", action="store_true", help="按无旁白处理，BGM 目标 -14 dB")
    p_plan.add_argument("--out", metavar="方案.json", help="方案文件路径，默认放在数据目录 plans 目录下")
    p_plan.set_defaults(func=cmd_plan)

    p_apply = sub.add_parser("apply", help="按方案写 music、audio、tracks；必须加 --confirm", parents=[common])
    p_apply.add_argument("--project", metavar="工程目录", help="SpaceCut 工程目录（.srproj）")
    p_apply.add_argument("--plan", required=True, metavar="方案.json", help="plan 子命令生成的方案文件")
    p_apply.add_argument("--confirm", action="store_true", help="用户已明确回复「确认执行」时才加；不加只预览并返回非零")
    p_apply.add_argument("--force", action="store_true", help="SpaceCut 正在运行时仍强制写入，需自行承担被覆盖风险")
    p_apply.set_defaults(func=cmd_apply)

    p_import = sub.add_parser("import", help="把音乐复制进工程 media 并写 music.track；必须加 --confirm", parents=[common])
    p_import.add_argument("--project", metavar="工程目录", help="SpaceCut 工程目录（.srproj）")
    p_import.add_argument("--file", required=True, metavar="音乐文件", help="要导入的音乐文件，复制后文件名加 music- 前缀")
    p_import.add_argument("--confirm", action="store_true", help="用户已明确回复「确认执行」时才加；不加只出方案并返回非零")
    p_import.add_argument("--force", action="store_true", help="SpaceCut 正在运行时仍强制写入，需自行承担被覆盖风险")
    p_import.set_defaults(func=cmd_import)

    p_rollback = sub.add_parser("rollback", help="用备份恢复 project.json；必须加 --confirm", parents=[common])
    p_rollback.add_argument("--project", metavar="工程目录", help="SpaceCut 工程目录（.srproj）")
    p_rollback.add_argument("--backup", required=True, metavar="备份文件", help="project.json.bak-时间戳 备份文件路径")
    p_rollback.add_argument("--confirm", action="store_true", help="用户已明确回复「确认执行」时才加；不加只预览并返回非零")
    p_rollback.add_argument("--force", action="store_true", help="SpaceCut 正在运行时仍强制写入，需自行承担被覆盖风险")
    p_rollback.set_defaults(func=cmd_rollback)

    p_mix = sub.add_parser("mix", help="对导出成片混音：对齐长度、响度归一、压音、淡入淡出，不重编码画面", parents=[common])
    p_mix.add_argument("--video", required=True, metavar="成片", help="输入成片（mp4、mov、m4v、mkv）")
    p_mix.add_argument("--out", required=True, metavar="输出", help="输出文件，必须是新文件或加 --overwrite")
    p_mix.add_argument("--bgm", metavar="文件", help="背景音乐文件；太短循环、太长裁切到视频时长")
    p_mix.add_argument("--voice", metavar="文件", help="旁白音频；有则作为前景音，视频自带音轨不再参与混音")
    p_mix.add_argument("--bgm-db", type=float, metavar="dB", help="BGM 增益，省略时按有无人声自动取中值（有旁白 -23，无旁白 -14）")
    p_mix.add_argument("--fade-in", type=float, metavar="秒", help="BGM 淡入时长，默认 1.0 秒")
    p_mix.add_argument("--fade-out", type=float, metavar="秒", help="BGM 淡出时长，默认 1.0 秒")
    g_duck = p_mix.add_mutually_exclusive_group()
    g_duck.add_argument("--duck", action="store_true", help="强制开启压音（人声一响 BGM 下沉）")
    g_duck.add_argument("--no-duck", action="store_true", help="关闭压音")
    p_mix.add_argument("--target-lufs", type=float, metavar="LUFS", help="输出目标响度，默认 -14 LUFS")
    p_mix.add_argument("--no-loop", action="store_true", help="BGM 不循环，太短时后面用静音补齐")
    p_mix.add_argument("--overwrite", action="store_true", help="输出文件已存在时确认覆盖")
    p_mix.add_argument("--timeout", type=float, metavar="秒", help="ffmpeg 混音硬超时，默认 300 秒")
    p_mix.set_defaults(func=cmd_mix)

    p_tts = sub.add_parser("tts", help="生成旁白音频，后端可插拔并带硬超时", parents=[common])
    g_text = p_tts.add_mutually_exclusive_group(required=True)
    g_text.add_argument("--text", metavar="文本或文件", help="口播文本；如果值指向已有文件则按 UTF-8 读取该文件")
    g_text.add_argument("--text-file", metavar="文件", help="从 UTF-8 文本文件读取口播稿")
    p_tts.add_argument("--out", required=True, metavar="音频", help="输出音频路径，扩展名支持 mp3、m4a、wav、aiff、flac、ogg")
    p_tts.add_argument("--backend", default="auto", metavar="后端", help="auto、clone、edge、say，默认 auto")
    p_tts.add_argument("--voice", metavar="音色", help="edge 音色名（默认 zh-CN-YunxiNeural）或 say 音色名（默认 Tingting）")
    p_tts.add_argument("--rate", metavar="语速", help="edge 语速，默认 +8%%")
    p_tts.add_argument("--timeout", type=float, metavar="秒", help="每段生成的硬超时，默认 120 秒")
    p_tts.add_argument("--chunk-chars", type=int, metavar="N", help="长稿每段最多字符数，默认 120")
    p_tts.add_argument("--clone-cmd", metavar="命令模板", help="克隆音色命令模板，含 {out} 和 {text_file} 或 {text} 占位符")
    p_tts.add_argument("--overwrite", action="store_true", help="输出文件已存在时确认覆盖")
    p_tts.set_defaults(func=cmd_tts)

    p_loud = sub.add_parser("loudness", help="测量文件整体响度和真峰（只读）", parents=[common])
    p_loud.add_argument("file", metavar="文件", help="要测量的音频或视频文件")
    p_loud.add_argument("--target", type=float, metavar="LUFS", help="目标响度，默认 -14 LUFS")
    p_loud.add_argument("--timeout", type=float, metavar="秒", help="测量硬超时，默认 60 秒")
    p_loud.set_defaults(func=cmd_loudness)

    p_doc = sub.add_parser("doctor", help="检查 ffmpeg 滤镜、配音后端与运行环境（只读）", parents=[common])
    p_doc.add_argument("--timeout", type=float, default=15.0, metavar="秒", help="环境探测硬超时，默认 15 秒")
    p_doc.set_defaults(func=cmd_doctor)

    return parser


# ---------------------------------------------------------------------------
# 通用
# ---------------------------------------------------------------------------


def resolve_data_dir(args: argparse.Namespace) -> Path:
    raw = getattr(args, "data_dir", None) or os.environ.get("SPACECUT_SKILLS_HOME") or "~/.spacecut-skills"
    p = Path(raw).expanduser().resolve()
    skill_dir = Path(__file__).resolve().parent.parent
    if p == skill_dir or skill_dir in p.parents:
        raise M.AudioInputError("数据目录不能放在 Skill 目录里，请改用 --data-dir 或 SPACECUT_SKILLS_HOME 指定其他目录")
    return p


def _json_mode(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def emit(args: argparse.Namespace, payload: dict, lines: list[str]) -> int:
    code = int(payload.get("exit_code", EXIT_OK))
    if _json_mode(args):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for line in lines:
            print(line)
    return code


def _load_rules() -> dict:
    return M.load_rules()


def _resolve_project(args: argparse.Namespace) -> Path:
    return M.resolve_project(args.project)


# ---------------------------------------------------------------------------
# 只读子命令
# ---------------------------------------------------------------------------


def cmd_tracks(args: argparse.Namespace) -> int:
    rules = _load_rules()
    rows = M.builtin_tracks(rules)
    lines = ["SpaceCut 自带曲目（project.json 的 music.track 直接写曲目 id）："]
    for t in rows:
        lines.append(f"  {t['id']}  {t['name']}：{t['desc']}")
        lines.append(f"    适用场景：{'、'.join(t['scenes']) or '通用'}")
    note = str(rules.get("license_note"))
    lines.append(f"授权提示：{note}")
    lines.append("以上为只读列表，未修改任何文件")
    payload = {"mode": "tracks", "tracks": rows, "license_note": note, "exit_code": EXIT_OK}
    return emit(args, payload, lines)


def cmd_projects(args: argparse.Namespace) -> int:
    projects = M.list_projects(args.root)
    videos = M.list_videos(args.root)
    root = str(M.spacecut_root(args.root))
    lines = [f"候选 SpaceCut 工程（根目录 {root}，最近修改在前，必须明确指定一个）："]
    if not projects:
        lines.append("  未找到 .srproj 工程；可用 --root 指定其他根目录")
    for p in projects:
        extra = f"；错误：{p['error']}" if p.get("error") else ""
        pm = f"；配乐：{p.get('music_track') or '无'}"
        dur = f"；时长：{p['duration']} 秒" if p.get("duration") is not None else ""
        lines.append(f"  {p['path']}")
        lines.append(f"    名称：{p.get('name')}；修改：{p.get('modified')}{dur}{pm}{extra}")
    lines.append("")
    lines.append("候选成片（混音 --video 用，最近修改在前）：")
    if not videos:
        lines.append("  未在 SpaceCut 根目录、工程顶层和 ~/Documents/SpaceCut 找到 mp4 或 mov；可用 --video 直接指定路径")
    for v in videos:
        lines.append(f"  {v['path']}（{v['size']} 字节，修改：{v['modified']}）")
    lines.append("本命令不自动选择，请把要改的工程或成片给用户确认后再继续。")
    payload = {"mode": "projects", "root": root, "projects": projects, "videos": videos, "exit_code": EXIT_OK}
    return emit(args, payload, lines)


def format_status_text(summary: dict) -> list[str]:
    lines: list[str] = []
    lines.append(f"工程：{summary.get('name')}（{summary.get('project')}）")
    if summary.get("duration") is not None:
        lines.append(f"时长：{summary.get('duration')} 秒")
    m = summary["music"]
    info = m.get("track_info") or {}
    if m.get("track") is None:
        track_text = "null（不放配乐）"
    else:
        track_text = f"{m.get('track')}（{info.get('name')}）"
        if not info.get("ok"):
            track_text += f" [不可用：{info.get('reason')}]"
    eff = m.get("effective_db")
    eff_text = "无法计算" if eff is None else f"约 {eff:.1f} dB"
    fade = m.get("fade")
    fade_text = "true（开头 1 秒淡入，结尾 2 秒淡出）" if fade is True else str(fade)
    lines.append(f"配乐：{track_text}，music.volume={m.get('volume')}（{eff_text}），fade={fade_text}")
    lines.append("音轨：")
    for kind, label in (("mic", "麦克风"), ("system", "系统声音")):
        a = summary["audio"][kind]
        sw = summary["tracks"].get(kind)
        lines.append(
            f"  {kind}（{label}）：gain={a['gain']} dB，单独片段 {a['parts_count']} 段"
            f"（静音 {a['muted_count']}，删除 {a['removed_count']}），分割点 {len(a['splits'])} 个，"
            f"轨道开关={'开' if sw else '关'}"
        )
        for i, p in enumerate(a.get("parts") or [], 1):
            if isinstance(p, dict):
                lines.append(
                    f"    part {i}：start={p.get('start')}，end={p.get('end')}，gain={p.get('gain', 0)}，"
                    f"muted={p.get('muted', False)}，removed={p.get('removed', False)}"
                )
    lines.append("轨道开关：" + "，".join(f"{k}={'开' if summary['tracks'].get(k) else '关'}" for k in M.TRACK_KEYS))
    lines.append("人声源：检测到" if summary.get("has_voice") else "人声源：未检测到")
    if summary.get("errors"):
        lines.append("必须修的问题：")
        for e in summary["errors"]:
            lines.append(f"  - {e}")
    if summary.get("warnings"):
        lines.append("警告：")
        for w in summary["warnings"]:
            lines.append(f"  - {w}")
    lines.append("以上为只读检查，未修改任何文件")
    return lines


def cmd_status(args: argparse.Namespace) -> int:
    rules = _load_rules()
    pdir = _resolve_project(args)
    data = M.load_project_json(pdir)
    summary = M.project_audio_summary(pdir, data, rules)
    if summary["errors"]:
        code = EXIT_MUST_FIX
    elif summary["warnings"]:
        code = EXIT_WARN
    else:
        code = EXIT_OK
    payload = {"mode": "status", "summary": summary, "exit_code": code}
    return emit(args, payload, format_status_text(summary))


def cmd_plan(args: argparse.Namespace) -> int:
    rules = _load_rules()
    pdir = _resolve_project(args)
    data = M.load_project_json(pdir)
    voice_mode = "yes" if getattr(args, "voice", False) else "no" if getattr(args, "no_voice", False) else "auto"
    plan = P.build_plan(
        pdir,
        data,
        rules,
        mood=args.mood,
        voice_mode=voice_mode,
        track=args.track,
        volume=args.volume,
        tidy_tracks=getattr(args, "tidy_tracks", False),
    )
    data_dir = resolve_data_dir(args)
    plan_path = P.write_plan_file(plan, data_dir, out_path=args.out)
    warnings = plan.get("warnings") or []
    code = EXIT_WARN if warnings else EXIT_OK
    payload = {"mode": "plan", "plan_path": str(plan_path), "plan": plan, "exit_code": code}
    lines = P.format_plan_text(plan, str(plan_path), rules=rules)
    lines.append("本命令只写方案文件，不修改工程。")
    return emit(args, payload, lines)


# ---------------------------------------------------------------------------
# 写入子命令
# ---------------------------------------------------------------------------


def cmd_apply(args: argparse.Namespace) -> int:
    rules = _load_rules()
    pdir = _resolve_project(args)
    plan = A.load_plan(args.plan)
    if not args.confirm:
        preview = A.preview_apply(pdir, plan, rules)
        preview["exit_code"] = EXIT_INPUT
        lines = [f"写入方案预览：{pdir}", f"方案文件：{args.plan}", "改动清单："]
        lines.extend(A.format_changes_text(preview.get("changes") or []))
        if preview.get("warnings"):
            lines.append("警告：")
            for w in preview["warnings"]:
                lines.append(f"  - {w}")
        lines.append("未加 --confirm，未写入任何文件；请把以上改动给用户确认后，再运行同一命令并追加 --confirm。")
        return emit(args, preview, lines)
    result = A.apply_plan(pdir, plan, rules, force=args.force)
    code = EXIT_WARN if result.get("warnings") else EXIT_OK
    result["exit_code"] = code
    lines = [str(result.get("message"))]
    if result.get("changed"):
        lines.append("改动清单：")
        lines.extend(A.format_changes_text(result.get("changes") or []))
        lines.append("回读校验：通过")
        for c in (result.get("verification") or {}).get("checks") or []:
            lines.append(f"  - {c}")
        lines.append(f"备份：{result.get('backup')}")
        lines.append(f"回滚方法：{result.get('rollback_hint')}")
    else:
        for c in (result.get("verification") or {}).get("checks") or []:
            lines.append(f"  - {c}")
        lines.append("没有新建备份，也没有写入任何文件。")
    if result.get("warnings"):
        lines.append("警告：")
        for w in result["warnings"]:
            lines.append(f"  - {w}")
    return emit(args, result, lines)


def cmd_import(args: argparse.Namespace) -> int:
    rules = _load_rules()
    pdir = _resolve_project(args)
    src = Path(args.file).expanduser()
    if not args.confirm:
        data = M.load_project_json(pdir)
        plan = A.build_import_plan(pdir, src, data, rules)
        payload = {"mode": "import", "confirmed": False, "plan": plan, "exit_code": EXIT_INPUT}
        lines = A.format_import_plan_text(plan)
        lines.append("未加 --confirm，未写入任何文件；请把以上改动给用户确认后，再运行同一命令并追加 --confirm。")
        return emit(args, payload, lines)
    data_dir = resolve_data_dir(args)
    result = A.execute_import(pdir, src, rules, data_dir=data_dir, force=args.force)
    code = EXIT_WARN if result.get("warnings") else EXIT_OK
    result["exit_code"] = code
    lines = [str(result.get("message"))]
    if result.get("changed"):
        lines.append(f"目标文件：{result.get('destination')}")
        lines.append(f"music.track：{result.get('track')}")
        lines.append("回读校验：通过")
        for c in (result.get("verification") or {}).get("checks") or []:
            lines.append(f"  - {c}")
        lines.append(f"project.json 备份：{result.get('project_backup') or '无（只复制文件）'}")
        if result.get("media_backup"):
            lines.append(f"旧媒体文件备份：{result.get('media_backup')}")
        if result.get("rollback_hint"):
            lines.append(f"回滚方法：{result.get('rollback_hint')}")
    else:
        for c in (result.get("verification") or {}).get("checks") or []:
            lines.append(f"  - {c}")
        lines.append("没有新建备份，也没有写入任何文件。")
    if result.get("warnings"):
        lines.append("警告：")
        for w in result["warnings"]:
            lines.append(f"  - {w}")
    lines.append(f"授权提示：{rules.get('license_note')}")
    return emit(args, result, lines)


def cmd_rollback(args: argparse.Namespace) -> int:
    rules = _load_rules()
    pdir = _resolve_project(args)
    if not args.confirm:
        preview = A.preview_rollback(pdir, args.backup)
        preview["exit_code"] = EXIT_INPUT
        lines = [
            f"回滚预览：用备份 {preview.get('backup')} 恢复 {preview.get('project')}",
            "声音字段改动（当前值改为备份值）：",
        ]
        lines.extend(A.format_changes_text(preview.get("changes") or []))
        if preview.get("same_content"):
            lines.append("当前 project.json 与备份内容一致，执行时不会写入")
        lines.append("未加 --confirm，未写入任何文件；请把以上改动给用户确认后，再运行同一命令并追加 --confirm。")
        return emit(args, preview, lines)
    result = A.rollback_project(pdir, args.backup, force=args.force)
    code = EXIT_OK
    result["exit_code"] = code
    lines = [str(result.get("message"))]
    if result.get("changed"):
        lines.append(f"使用备份：{result.get('restored_from')}")
        for c in (result.get("verification") or {}).get("checks") or []:
            lines.append(f"  - {c}")
        lines.append(f"回滚前状态已另存：{result.get('safety_backup')}")
        if result.get("note"):
            lines.append(str(result.get("note")))
        if result.get("rollback_hint"):
            lines.append(f"如需撤销本次回滚：{result.get('rollback_hint')}")
    else:
        for c in (result.get("verification") or {}).get("checks") or []:
            lines.append(f"  - {c}")
        lines.append("没有写入，也没有新建备份。")
    return emit(args, result, lines)


# ---------------------------------------------------------------------------
# 混音、旁白、响度、环境
# ---------------------------------------------------------------------------


def cmd_mix(args: argparse.Namespace) -> int:
    rules = _load_rules()
    duck = True if getattr(args, "duck", False) else False if getattr(args, "no_duck", False) else None
    result = X.mix_video(
        args.video,
        args.out,
        rules=rules,
        bgm=args.bgm,
        voice=args.voice,
        bgm_db=args.bgm_db,
        fade_in=args.fade_in,
        fade_out=args.fade_out,
        duck=duck,
        target_lufs=args.target_lufs,
        loop_bgm=not bool(args.no_loop),
        overwrite=bool(args.overwrite),
        timeout=args.timeout,
    )
    code = EXIT_WARN if result.get("warnings") else EXIT_OK
    result["exit_code"] = code
    fg_label = {"voice": "旁白文件", "video": "视频自带音轨", None: "无"}.get(result.get("foreground"), str(result.get("foreground")))
    lines = [
        "混音完成：",
        f"  输出：{result.get('out')}",
        f"  时长：{result.get('duration')} 秒（输入 {result.get('input_duration')} 秒）",
        f"  前景音：{fg_label}",
        f"  BGM：{result.get('bgm') or '无'}；增益：{result.get('bgm_db')} dB；压音：{'开' if result.get('duck') else '关'}",
        f"  淡入淡出：{result.get('fade_in')} 秒 / {result.get('fade_out')} 秒",
        f"  画面：-c:v copy 未重编码（{result['input'].get('video_codec')} 改为 {result['output'].get('video_codec')}）",
        f"  音轨：{result['output'].get('audio_codec')}，存在={result['output'].get('has_audio')}，流总数={result['output'].get('streams_count')}",
    ]
    loud = result.get("loudness") or {}
    if loud:
        tp = loud.get("true_peak_db")
        tp_text = f"{tp:.1f} dBTP" if isinstance(tp, (int, float)) else "无法读取"
        lines.append(
            f"  响度：{loud.get('integrated_lufs')} LUFS，真峰 {tp_text}，"
            f"目标 {loud.get('target_lufs')} LUFS，偏差 {loud.get('delta_lu')} LU，"
            f"{'在容差内' if loud.get('within_tolerance') else '超出容差'}"
        )
    if result.get("degraded"):
        lines.append("降级项：")
        for d in result["degraded"]:
            lines.append(f"  - {d}")
    if result.get("warnings"):
        lines.append("警告：")
        for w in result["warnings"]:
            lines.append(f"  - {w}")
    lines.append("只写 --out 指定的新文件，未修改工程。")
    return emit(args, result, lines)


def _read_tts_text(args: argparse.Namespace) -> str:
    if args.text_file:
        p = Path(args.text_file).expanduser()
        if not p.exists() or p.is_dir():
            raise M.AudioInputError(f"找不到文本文件：{p}")
        try:
            return p.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise M.AudioInputError(f"文本文件不是 UTF-8：{p}") from exc
        except OSError as exc:
            raise M.AudioInputError(f"无法读取文本文件：{p}（{exc}）") from exc
    val = args.text
    if val is None:
        raise M.AudioInputError("需要 --text 或 --text-file")
    try:
        p = Path(val).expanduser()
        if "\n" not in val and len(val) < 2048 and p.exists() and p.is_file():
            return p.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        pass
    return val


def cmd_tts(args: argparse.Namespace) -> int:
    rules = _load_rules()
    text = _read_tts_text(args)
    if not text or not text.strip():
        raise M.AudioInputError("文本为空，无法生成旁白")
    data_dir = resolve_data_dir(args)
    result = T.synthesize(
        text,
        args.out,
        rules=rules,
        data_dir=data_dir,
        backend=args.backend,
        voice=args.voice,
        rate=args.rate,
        timeout=args.timeout,
        max_chars=args.chunk_chars,
        clone_cmd=args.clone_cmd,
        overwrite=bool(args.overwrite),
    )
    code = EXIT_WARN if result.get("warnings") else EXIT_OK
    result["exit_code"] = code
    dur = f"{result['duration']} 秒" if result.get("duration") is not None else "未测出（缺少 ffprobe）"
    lines = [
        "旁白生成完成：",
        f"  输出：{result.get('out')}",
        f"  后端：{result.get('backend')}（请求：{result.get('backend_requested')}）",
        f"  音色：{result.get('voice') or '默认'}；语速：{result.get('rate') or '默认'}",
        f"  分段：{result.get('chunks')} 段，每段最多 {result.get('chunk_chars')} 字，原文 {result.get('text_chars')} 字",
        f"  时长：{dur}；拼接方式：{result.get('assemble')}；每段硬超时 {result.get('timeout_per_chunk')} 秒",
        "注意：旁白音频不能当字幕时间轴，字幕需要基于旁白重新转写对齐，交给字幕 Skill 处理。",
    ]
    if result.get("warnings"):
        lines.append("警告：")
        for w in result["warnings"]:
            lines.append(f"  - {w}")
    return emit(args, result, lines)


def cmd_loudness(args: argparse.Namespace) -> int:
    rules = _load_rules()
    result = X.measure_loudness(
        Path(args.file).expanduser(),
        rules,
        timeout=args.timeout,
        target_lufs=args.target,
    )
    code = EXIT_WARN if result.get("warnings") else EXIT_OK
    result["mode"] = "loudness"
    result["exit_code"] = code
    tp = result.get("true_peak_db")
    tp_text = f"{tp:.1f} dBTP" if isinstance(tp, (int, float)) else "无法读取"
    lines = [
        f"文件：{result.get('path')}",
        f"整体响度：{result.get('integrated_lufs')} LUFS（目标 {result.get('target_lufs')} LUFS，偏差 {result.get('delta_lu')} LU，容差 {result.get('tolerance_lu')} LU）",
        f"真峰：{tp_text}；响度范围 LRA：{result.get('lra')} LU；阈值：{result.get('threshold')}",
        "结论：在容差内" if result.get("within_tolerance") else "结论：偏离目标或无法判断",
    ]
    if result.get("warnings"):
        lines.append("警告：")
        for w in result["warnings"]:
            lines.append(f"  - {w}")
    lines.append("以上为只读测量，未修改任何文件")
    return emit(args, result, lines)


def cmd_doctor(args: argparse.Namespace) -> int:
    rules = _load_rules()
    timeout = float(args.timeout or 15.0)
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {}
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    info["ffmpeg"] = ffmpeg
    info["ffprobe"] = ffprobe
    if not ffmpeg or not ffprobe:
        errors.append("缺少 ffmpeg 或 ffprobe：混音、响度测量和音频拼接不可用")
    else:
        info["ffmpeg_version"] = X.ffmpeg_version(min(timeout, 10.0))
        try:
            det = X.detect_filters(min(timeout, 10.0))
            missing = X.missing_filters(det["filters"], rules)
            info["missing_filters"] = missing
            if "amix" in missing:
                errors.append("ffmpeg 缺少 amix 滤镜，无法混音")
            for name in missing:
                if name != "amix":
                    warnings.append(f"ffmpeg 缺少 {name} 滤镜，混音会走降级方案（见 references/mixing-recipes.md）")
        except M.AudioEnvError as exc:
            errors.append(f"ffmpeg 滤镜探测失败：{exc}")
    tts = T.available_backends(rules)
    info["tts"] = {
        "clone": tts["clone"],
        "edge": tts["edge"],
        "say": tts["say"],
        "uvx": bool(tts["uvx"]),
        "say_bin": bool(tts["say_bin"]),
    }
    if not (tts["clone"] or tts["edge"] or tts["say"]):
        warnings.append("没有可用配音后端：未配置克隆音色命令，找不到 uvx 和 say")
    info["yt_dlp"] = shutil.which("yt-dlp")
    if not info["yt_dlp"]:
        warnings.append("找不到 yt-dlp：需要从视频平台下载授权曲目时请先安装 yt-dlp，或让用户提供本地文件")
    info["clone_env"] = T.clone_env_name(rules)
    info["clone_configured"] = tts["clone"]
    try:
        data_dir = resolve_data_dir(args)
        parent = data_dir
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        writable = os.access(parent, os.W_OK)
        info["data_dir"] = str(data_dir)
        info["data_dir_writable"] = writable
        if not writable:
            warnings.append(f"数据目录 {data_dir} 的上级目录不可写，方案和临时文件无法保存")
    except M.AudioInputError as exc:
        errors.append(str(exc))
    code = EXIT_ENV if errors else EXIT_WARN if warnings else EXIT_OK
    payload = {"mode": "doctor", "info": info, "errors": errors, "warnings": warnings, "exit_code": code}
    lines = ["环境检查："]
    lines.append(f"  ffmpeg：{info.get('ffmpeg') or '缺失'}；版本：{info.get('ffmpeg_version') or '未知'}")
    lines.append(f"  ffprobe：{info.get('ffprobe') or '缺失'}")
    missing = info.get("missing_filters")
    lines.append(f"  关键滤镜：{'齐全' if missing == [] else ('缺失：' + '、'.join(missing) if missing is not None else '未探测')}")
    lines.append(
        "  配音后端："
        f"clone={'可用' if tts['clone'] else '未配置'}，"
        f"edge={'可用' if tts['edge'] else '缺少 uvx'}，"
        f"say={'可用' if tts['say'] else '缺少 say'}"
    )
    lines.append(f"  yt-dlp：{info.get('yt_dlp') or '缺失'}")
    lines.append(f"  {info.get('clone_env')}：{'已配置' if info.get('clone_configured') else '未配置'}")
    if info.get("data_dir"):
        lines.append(f"  数据目录：{info.get('data_dir')}（{'可写' if info.get('data_dir_writable') else '不可写'}）")
    if errors:
        lines.append("错误：")
        for e in errors:
            lines.append(f"  - {e}")
    if warnings:
        lines.append("警告：")
        for w in warnings:
            lines.append(f"  - {w}")
    lines.append("以上为只读检查，未修改任何文件")
    return emit(args, payload, lines)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_INPUT
    try:
        return args.func(args)
    except M.AudioInputError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        if _json_mode(args):
            print(json.dumps({"error": str(exc), "exit_code": EXIT_INPUT}, ensure_ascii=False, indent=2))
        return EXIT_INPUT
    except M.AudioEnvError as exc:
        print(f"环境错误：{exc}", file=sys.stderr)
        if _json_mode(args):
            print(json.dumps({"error": str(exc), "exit_code": EXIT_ENV}, ensure_ascii=False, indent=2))
        return EXIT_ENV
    except M.AudioVerifyError as exc:
        print(f"校验失败：{exc}", file=sys.stderr)
        if _json_mode(args):
            print(json.dumps({"error": str(exc), "exit_code": EXIT_MUST_FIX}, ensure_ascii=False, indent=2))
        return EXIT_MUST_FIX
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
