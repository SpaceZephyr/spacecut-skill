#!/usr/bin/env python3
"""SpaceCut 字幕工具：时间源探测、断句、SRT/ASS 输出、质量检查与工程写回。

所有会改文件的动作默认只输出改动方案，不写任何文件；用户明确回复「确认执行」后，
再用同一命令加 --confirm <方案编号> 执行。执行时先备份、原子写、写完回读校验。
检查类命令（--check、--doctor、--list-projects）只输出结论，不改任何文件。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Sequence

import sub_check as C
import sub_render as R
import sub_segment as G
import sub_sources as S
import sub_spacecut as SC

EXIT_OK = 0
EXIT_WARN = 10
EXIT_MUST_FIX = 20
EXIT_INPUT = 2
EXIT_ENV = 3


class InputError(Exception):
    """参数或输入错误，退出码 2。"""


class EnvError(Exception):
    """环境不满足或外部命令失败，退出码 3。"""


class VerificationError(Exception):
    """写入后回读校验失败，退出码 20。"""


# ---------------------------------------------------------------------------
# 命令行参数
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="subtitle.py",
        description=(
            "SpaceCut 字幕工具。读取工程或外部时间源，按呼吸和语义断句，生成 SRT 与 ASS，"
            "检查字幕质量并可在确认后写回 project.json 或通过 SpaceCut MCP 写回。"
            "所有写入动作先输出改动方案，必须由用户确认后加 --confirm <方案编号> 才执行。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "常用流程：\n"
            "  1. 列出工程：python3 scripts/subtitle.py --list-projects\n"
            "  2. 做方案：  python3 scripts/subtitle.py --project <工程目录> --write-back\n"
            "  3. 确认执行：python3 scripts/subtitle.py --project <工程目录> --write-back --confirm <方案编号>\n"
            "  4. 只检查：  python3 scripts/subtitle.py --project <工程目录> --check\n"
            "  5. 环境检测：python3 scripts/subtitle.py --doctor\n"
            "退出码：0 成功；10 成功但有质量警告；20 有必须修复的问题；2 参数或输入错误；3 环境不满足。"
        ),
    )
    parser.add_argument("--project", metavar="工程目录", help="SpaceCut 工程目录（.srproj），必须明确指定，不默认选第一个")
    parser.add_argument("--video", metavar="文件", help="视频或音频文件：用于纯文本估算时长、本机 ASR 或成片封装")
    parser.add_argument("--srt-in", metavar="文件", help="已有 SRT 或 VTT 字幕文件作为时间源")
    parser.add_argument("--text", metavar="文本", help="纯文本口播稿，按每秒 4.0 字估算时间")
    parser.add_argument("--text-file", metavar="文件", help="从 UTF-8 文本文件读取口播稿")
    parser.add_argument("--out-dir", metavar="目录", help="SRT/ASS/质量报告输出目录，默认在数据目录 out/<名称> 下")
    parser.add_argument("--write-back", action="store_true", help="请求写回 SpaceCut 工程字幕（先出方案，确认后执行）")
    parser.add_argument("--via", choices=["json", "mcp"], default="json", help="写回方式：json 直接改 project.json，mcp 调用 SpaceCut MCP（默认 json）")
    parser.add_argument("--max-chars", type=float, default=None, metavar="N", help="每条字幕加权长度上限，默认 16（汉字算 1，ASCII 算 0.5）")
    parser.add_argument("--cps", type=float, default=None, metavar="N", help="每秒字符数上限，默认 9")
    parser.add_argument("--check", action="store_true", help="只做质量检查，在对话里给结论，不生成文件也不写回")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument("--data-dir", metavar="目录", help="用户数据目录，默认 ~/.spacecut-skills（也可用环境变量 SPACECUT_SKILLS_HOME）")
    parser.add_argument("--doctor", action="store_true", help="检查环境：SpaceCut、MCP、ffmpeg、libass、mov_text、本机 ASR 冒烟测试")
    parser.add_argument("--list-projects", action="store_true", help="列出候选 SpaceCut 工程，供用户明确指定目标")
    parser.add_argument("--transcribe-project", action="store_true", help="调用 SpaceCut 自己的转写生成词级时间（先出方案，确认后执行）")
    parser.add_argument("--confirm", metavar="方案编号", help="用户已明确回复「确认执行」时，填写方案里的方案编号；缺少或不匹配不会写入")
    parser.add_argument("--force", action="store_true", help="确认后仍允许在 SpaceCut 运行时直接写 project.json（有被 App 覆盖的风险）")
    parser.add_argument("--glossary", metavar="文件", help="术语表 JSON 路径，默认读取数据目录 glossary.json")
    parser.add_argument("--normalize-numbers", action="store_true", help="按需把口播里的「百分之八十七」规整为「87%%」，改动会列入方案")
    parser.add_argument("--mux-out", metavar="输出.mp4", help="确认后把 SRT 封装进视频：默认 mov_text 软字幕，加 --burn 尝试烧录")
    parser.add_argument("--burn", action="store_true", help="配合 --mux-out 尝试烧录字幕；ffmpeg 缺少 libass 时自动改用软字幕")
    parser.add_argument("--font", default=R.DEFAULT_FONT, metavar="字体名", help="ASS 字幕字体名，默认 PingFang SC，可改成其他系统字体")
    parser.add_argument("--transcribe-timeout", type=float, default=60.0, metavar="秒", help="SpaceCut 转写超时秒数，默认 60")
    parser.add_argument("--asr-timeout", type=float, default=20.0, metavar="秒", help="本机 ASR 降级超时秒数，默认 20")
    parser.add_argument("--doctor-timeout", type=float, default=15.0, metavar="秒", help="doctor 的 ASR 冒烟测试超时秒数，默认 15")
    return parser


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def resolve_data_dir(arg: str | None) -> Path:
    raw = arg or os.environ.get("SPACECUT_SKILLS_HOME") or "~/.spacecut-skills"
    p = Path(raw).expanduser().resolve()
    skill_dir = Path(__file__).resolve().parent.parent
    if p == skill_dir or skill_dir in p.parents:
        raise InputError("数据目录不能放在 Skill 目录里，请改用 --data-dir 或 SPACECUT_SKILLS_HOME 指定其他目录")
    return p


def load_rules_for_args(args: argparse.Namespace) -> dict:
    rules = G.load_rules()
    if args.max_chars is not None:
        rules["max_chars"] = float(args.max_chars)
    if args.cps is not None:
        rules["cps_limit"] = float(args.cps)
    return rules


def file_sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def text_sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def short_text(text: str, limit: int = 24) -> str:
    s = str(text)
    return s if len(s) <= limit else s[:limit] + "…"


def summarize_dict_cues(cues: Any) -> str:
    if not isinstance(cues, list) or not cues:
        return "0 条"

    def one(item: Any) -> str:
        if not isinstance(item, dict):
            return "无效条目"
        text = short_text(item.get("text", ""))
        return f"「{text}」{item.get('start', '?')} 至 {item.get('end', '?')}"

    return f"{len(cues)} 条；首条 {one(cues[0])}；末条 {one(cues[-1])}"


def summarize_cues(cues: Sequence[G.Cue]) -> str:
    if not cues:
        return "0 条"
    return summarize_dict_cues(
        [{"text": c.text, "start": c.start, "end": c.end} for c in cues]
    )


def describe_existing(path: Path, kind: str = "file") -> str:
    if not path.exists():
        return "不存在"
    if path.is_dir():
        return "是目录"
    size = path.stat().st_size
    try:
        if kind == "srt":
            cues = S.parse_srt(path.read_text(encoding="utf-8-sig"))
            return f"现有 {len(cues)} 条字幕，{size} 字节；首条 {short_text(cues[0].text)}；末条 {short_text(cues[-1].text)}"
        if kind == "ass":
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            n = sum(1 for ln in text.splitlines() if ln.startswith("Dialogue:"))
            return f"现有 {n} 条 Dialogue，{size} 字节"
        if kind == "video":
            info = R.ffprobe_streams(path)
            if info:
                streams = info.get("streams", [])
                kinds = [str(s.get("codec_type", "?")) for s in streams if isinstance(s, dict)]
                subs = [s for s in streams if isinstance(s, dict) and s.get("codec_type") == "subtitle"]
                sub_desc = f"，含字幕流 {len(subs)} 条" if subs else "，无字幕流"
                return f"现有视频 {size} 字节，流：{'、'.join(kinds)}{sub_desc}"
            return f"现有文件 {size} 字节"
    except Exception:
        return f"现有文件 {size} 字节（无法预览内容）"
    return f"现有文件 {size} 字节"


def load_glossary_entries(args: argparse.Namespace, data_dir: Path) -> tuple[list[dict], str | None]:
    if args.glossary:
        gpath = Path(args.glossary).expanduser()
        if not gpath.exists():
            raise InputError(f"找不到术语表文件：{gpath}")
        try:
            return C.load_glossary(gpath), str(gpath)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
    default = data_dir / "glossary.json"
    if default.exists():
        try:
            return C.load_glossary(default), str(default)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
    return [], None


# ---------------------------------------------------------------------------
# 工程上下文与时间源
# ---------------------------------------------------------------------------


def require_explicit_project(args: argparse.Namespace) -> Path:
    if not args.project:
        raise InputError(
            "必须用 --project 明确指定工程目录，不默认选第一个；可先运行 --list-projects 查看候选工程"
        )
    try:
        return SC.resolve_project(args.project)
    except SC.SpaceCutError as exc:
        raise InputError(str(exc)) from exc


def load_project_context(project_dir: Path) -> dict:
    try:
        return SC.load_project_json(project_dir)
    except SC.SpaceCutError as exc:
        raise InputError(str(exc)) from exc


def project_cues_from_data(project_data: dict) -> list[G.Cue]:
    subs = project_data.get("subtitles")
    if not isinstance(subs, dict):
        return []
    raw = subs.get("cues")
    if not isinstance(raw, list):
        return []
    cues: list[G.Cue] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        text = str(item.get("text", "") or "")
        cues.append(G.Cue(start=round(start, 3), end=round(end, 3), text=text))
    return cues


def read_text_input(args: argparse.Namespace) -> str | None:
    if args.text is not None and args.text_file:
        raise InputError("--text 和 --text-file 不能同时使用")
    if args.text is not None:
        return args.text
    if args.text_file:
        p = Path(args.text_file).expanduser()
        if not p.exists() or p.is_dir():
            raise InputError(f"找不到文本文件：{p}")
        try:
            return p.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise InputError(f"文本文件不是 UTF-8：{p}") from exc
        except OSError as exc:
            raise InputError(f"无法读取文本文件：{p}（{exc}）") from exc
    return None


def audio_candidates(args: argparse.Namespace, project_dir: Path | None, project_data: dict | None) -> list[Path]:
    cands: list[Path] = []
    if args.video:
        vp = Path(args.video).expanduser()
        if vp.exists():
            cands.append(vp)
    if project_dir and isinstance(project_data, dict):
        media = project_data.get("media")
        if isinstance(media, dict):
            for key in ("mic", "screen"):
                val = media.get(key)
                if isinstance(val, str) and val.strip():
                    p = Path(val).expanduser()
                    if not p.is_absolute():
                        p = project_dir / p
                    if p.exists() and p not in cands:
                        cands.append(p)
        for rel in ("media/mic.m4a", "media/screen.mov"):
            p = project_dir / rel
            if p.exists() and p not in cands:
                cands.append(p)
    return cands


def resolve_source(
    args: argparse.Namespace,
    rules: dict,
    data_dir: Path,
    project_dir: Path | None,
    project_data: dict | None,
    *,
    check_mode: bool = False,
) -> S.SubtitleSource:
    video = Path(args.video).expanduser() if args.video else None
    if video is not None and not video.exists():
        raise InputError(f"找不到视频或音频文件：{video}")
    duration_default: float | None = None
    if isinstance(project_data, dict):
        try:
            if project_data.get("duration") is not None:
                duration_default = float(project_data.get("duration"))
        except (TypeError, ValueError):
            duration_default = None
    if duration_default is None and video is not None:
        duration_default = S.probe_video_duration(video)

    if check_mode:
        if args.srt_in:
            cues, ext = S.parse_cues_file(args.srt_in)
            return S.SubtitleSource("cues", ext, f"已有字幕文件（{ext.upper()}）", cues=cues, duration=duration_default)
        text = read_text_input(args)
        if text is not None:
            words = S.words_from_text(text, rules)
            if not words:
                raise InputError("文本为空或没有可读文字")
            return S.SubtitleSource(
                "words",
                "text",
                "纯文本估算（每秒 4.0 字）",
                words=words,
                duration=duration_default,
            )
        if project_dir is not None and project_data is not None:
            cues = project_cues_from_data(project_data)
            if not cues:
                raise InputError("工程里没有字幕条目可检查")
            return S.SubtitleSource(
                "cues",
                "project.cues",
                "SpaceCut 工程现有字幕（project.json）",
                cues=cues,
                duration=duration_default,
            )
        raise InputError("--check 需要 --project、--srt-in 或 --text 指定检查对象")

    # 明确给出的外部输入优先
    if args.srt_in:
        cues, ext = S.parse_cues_file(args.srt_in)
        return S.SubtitleSource("cues", ext, f"已有字幕文件（{ext.upper()}）", cues=cues, duration=duration_default)

    text = read_text_input(args)
    if text is not None:
        words = S.words_from_text(text, rules)
        if not words:
            raise InputError("文本为空或没有可读文字")
        notes: list[str] = []
        if video is None:
            notes.append("未提供 --video，时间从 0 开始按每秒 4.0 字估算")
        return S.SubtitleSource(
            "words",
            "text",
            "纯文本估算（每秒 4.0 字）",
            words=words,
            duration=duration_default,
            notes=notes,
        )

    if project_dir is not None and project_data is not None:
        notes = []
        degraded = []
        duration = duration_default
        analysis = None
        try:
            analysis = SC.load_analysis_json(project_dir)
        except SC.SpaceCutError as exc:
            notes.append(f"analysis.json 无法解析：{exc}")
        if analysis is not None:
            try:
                words, analysis_dur = S.parse_analysis(analysis, rules)
            except S.SourceError as exc:
                words, analysis_dur = [], None
                notes.append(f"analysis.json 解析失败：{exc}")
            if analysis_dur and duration is None:
                duration = analysis_dur
            if words:
                return S.SubtitleSource(
                    "words",
                    "analysis.json",
                    "SpaceCut analysis.json（词级源时间）",
                    words=words,
                    duration=duration,
                    notes=notes,
                )
            if analysis_dur and duration is None:
                duration = analysis_dur
        existing = project_cues_from_data(project_data)
        if existing:
            notes.append("未找到可用的 autocut/analysis.json；可先运行 --transcribe-project 生成词级时间后重试")
            return S.SubtitleSource(
                "cues",
                "project.cues",
                "SpaceCut 工程现有字幕（project.json）",
                cues=existing,
                duration=duration,
                notes=notes,
                degraded=degraded,
            )
        audios = audio_candidates(args, project_dir, project_data)
        if audios:
            provider = os.environ.get("SPACECUT_SUBTITLE_ASR", "auto")
            res = S.transcribe_with_asr(audios[0], args.asr_timeout, data_dir, provider=provider)
            if res.ok:
                kind = "words" if res.words else "cues"
                degraded.append("本机 ASR 降级结果：准确率先天有限，请建立术语表并逐条校对")
                notes.append(f"已尝试本机 ASR：{res.message}")
                return S.SubtitleSource(
                    kind,
                    "asr:whisper",
                    "本机 ASR 降级（whisper，带硬超时）",
                    words=res.words,
                    cues=res.cues,
                    duration=duration,
                    notes=notes,
                    degraded=degraded,
                )
            degraded.append(f"本机 ASR 不可用：{res.message}")
            notes.append(f"本机 ASR 不可用：{res.message}")
        raise EnvError(
            "没有可用时间源：工程缺少可用的 autocut/analysis.json 与字幕。"
            "可先运行 --transcribe-project 生成词级时间，或提供 --srt-in / --text / --video"
        )

    if video is not None:
        provider = os.environ.get("SPACECUT_SUBTITLE_ASR", "auto")
        res = S.transcribe_with_asr(video, args.asr_timeout, data_dir, provider=provider)
        if res.ok:
            kind = "words" if res.words else "cues"
            return S.SubtitleSource(
                kind,
                "asr:whisper",
                "本机 ASR 降级（whisper，带硬超时）",
                words=res.words,
                cues=res.cues,
                duration=S.probe_video_duration(video),
                degraded=["本机 ASR 降级结果：准确率有限，请建立术语表并逐条校对"],
                notes=[f"已尝试本机 ASR：{res.message}"],
            )
        raise EnvError(f"没有可用时间源，本机 ASR 也不可用：{res.message}。可提供 --srt-in 或 --text")

    raise InputError("请用 --project、--srt-in、--text 或 --video 指定输入；可用 --list-projects 查看候选工程")


# ---------------------------------------------------------------------------
# 样式与画幅
# ---------------------------------------------------------------------------


def render_info(project_data: dict | None, video: Path | None) -> dict:
    width, height = 1920, 1080
    size_ratio = R.DEFAULT_SIZE_RATIO
    color = "#FFFFFF"
    stroke = "#000000"
    position = "bottom"
    if isinstance(project_data, dict):
        canvas = project_data.get("canvas") if isinstance(project_data.get("canvas"), dict) else {}
        media = project_data.get("media") if isinstance(project_data.get("media"), dict) else {}
        width, height = R.aspect_resolution(canvas.get("aspect"), media)
        subs = project_data.get("subtitles") if isinstance(project_data.get("subtitles"), dict) else {}
        try:
            size_ratio = float(subs.get("size", R.DEFAULT_SIZE_RATIO)) or R.DEFAULT_SIZE_RATIO
        except (TypeError, ValueError):
            size_ratio = R.DEFAULT_SIZE_RATIO
        color = str(subs.get("color") or "#FFFFFF")
        stroke = str(subs.get("stroke") or "#000000")
        position = str(subs.get("position") or "bottom")
    elif video is not None:
        size = S.probe_video_size(video)
        if size:
            w, h = size
            width, height = R.aspect_resolution(f"{w}:{h}")
    return {
        "width": width,
        "height": height,
        "vertical": height > width,
        "size_ratio": size_ratio,
        "color": color,
        "stroke": stroke,
        "position": position,
    }


# ---------------------------------------------------------------------------
# 检查模式
# ---------------------------------------------------------------------------


def run_check(args: argparse.Namespace, data_dir: Path) -> int:
    rules = load_rules_for_args(args)
    project_dir = require_explicit_project(args) if args.project else None
    project_data = load_project_context(project_dir) if project_dir else None
    source = resolve_source(args, rules, data_dir, project_dir, project_data, check_mode=True)
    if source.kind == "words":
        cues = G.segment_words(source.words, rules)
    else:
        cues = list(source.cues)
    ri = render_info(project_data, Path(args.video).expanduser() if args.video else None)
    glossary_entries, glossary_path = load_glossary_entries(args, data_dir)
    issues = C.check_cues(
        cues,
        cps_limit=float(rules["cps_limit"]),
        max_chars=float(rules["max_chars"]),
        min_duration=float(rules["min_duration"]),
        max_duration=float(rules["max_duration"]),
        min_gap=float(rules["min_gap"]),
        duration=source.duration,
        vertical=ri["vertical"],
        position=ri["position"],
    )
    issues.extend(C.check_proofreading(cues, glossary_entries))
    errors, warnings = C.summarize(issues)
    infos = C.count_infos(issues)
    status = EXIT_MUST_FIX if errors else EXIT_WARN if warnings else EXIT_OK
    meta = {
        "工程": str(project_dir) if project_dir else "",
        "视频": args.video or "",
        "时间源": source.label,
        "字幕条数": len(cues),
        "画幅": f"{ri['width']}x{ri['height']}" + ("（竖屏）" if ri["vertical"] else ""),
        "术语表": glossary_path or "未提供",
    }
    report_text = C.format_report(
        meta, issues, cps_limit=float(rules["cps_limit"]), max_chars=float(rules["max_chars"])
    )
    if args.json:
        payload = {
            "mode": "check",
            "meta": meta,
            "source": {"name": source.name, "label": source.label, "degraded": source.degraded, "notes": source.notes},
            "issues": [x.to_dict() for x in issues],
            "errors": errors,
            "warnings": warnings,
            "infos": infos,
            "exit_code": status,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(report_text, end="")
    return status


# ---------------------------------------------------------------------------
# 改动方案
# ---------------------------------------------------------------------------


def make_entry(file: str, field: str, before: str, after: str, impact: str) -> dict:
    return {"file": file, "field": field, "before": before, "after": after, "impact": impact}


def file_before_desc(path: Path, kind: str) -> str:
    return describe_existing(path, kind)


def output_impact(path: Path) -> str:
    if path.exists():
        return "覆盖原文件：写前自动备份为 <文件名>.bak-时间戳，原子写，写后回读校验；可用备份文件回滚"
    return "新建文件：原子写，写后回读校验；回滚时删除新文件"


def format_plan_text(plan: dict) -> str:
    lines = ["改动方案（尚未执行，未写入任何文件）", f"方案编号：{plan['token']}", ""]
    if plan.get("summary"):
        lines.append(plan["summary"])
        lines.append("")
    lines.append("拟改动：")
    entries = plan.get("entries") or []
    if not entries:
        lines.append("（没有需要写入的文件）")
    for i, e in enumerate(entries, 1):
        lines.append(f"{i}. 文件：{e['file']}")
        lines.append(f"   字段：{e['field']}")
        lines.append(f"   改动前：{e['before']}")
        lines.append(f"   改动后：{e['after']}")
        lines.append(f"   影响：{e['impact']}")
    notes = plan.get("notes") or []
    degraded = plan.get("degraded") or []
    if notes or degraded:
        lines.append("")
        lines.append("注意事项：")
        for n in notes:
            lines.append(f"- {n}")
        for d in degraded:
            lines.append(f"- 降级：{d}")
    quality = plan.get("quality")
    if quality:
        lines.append("")
        lines.append(
            f"质量检查：错误 {quality['errors']} 条，警告 {quality['warnings']} 条，提示 {quality['infos']} 条"
        )
        if quality["errors"]:
            lines.append("存在必须修复的错误，确认后也不会写入文件；请先修复上述问题。")
    lines.append("")
    if quality and quality["errors"]:
        lines.append("请按质量报告修复错误后重新生成方案。")
    else:
        lines.append(f"确认执行方式：用户明确回复「确认执行」后，运行同一条命令并追加：--confirm {plan['token']}")
    lines.append("执行时会先备份（文件名带时间戳）、原子写、写完回读校验，并给出备份路径与回滚方法。")
    return "\n".join(lines) + "\n"


def show_plan(plan: dict, args: argparse.Namespace, report_text: str | None = None) -> None:
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print(format_plan_text(plan), end="")
        if report_text:
            print("")
            print("------ 质量与校对报告 ------")
            print(report_text, end="")


# ---------------------------------------------------------------------------
# 写入与回读校验
# ---------------------------------------------------------------------------


def _restore_backup(path: Path, backup: Path | None) -> None:
    if backup and backup.exists():
        SC.atomic_write_bytes(path, backup.read_bytes())
    else:
        if path.exists() and path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def verify_srt_text(path: Path, cues: Sequence[G.Cue]) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise VerificationError(f"SRT 含 BOM：{path}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VerificationError(f"SRT 不是 UTF-8：{path}") from exc
    try:
        parsed = S.parse_srt(text)
    except S.SourceError as exc:
        raise VerificationError(f"SRT 回读解析失败：{exc}") from exc
    if len(parsed) != len(cues):
        raise VerificationError(f"SRT 回读条数不一致：期望 {len(cues)}，实际 {len(parsed)}")
    if cues:
        for label, p, c in (("首条", parsed[0], cues[0]), ("末条", parsed[-1], cues[-1])):
            if p.text.strip() != c.text.strip():
                raise VerificationError(f"SRT 回读{label}文字不一致")
            if abs(p.start - c.start) > 0.002 or abs(p.end - c.end) > 0.002:
                raise VerificationError(f"SRT 回读{label}时间不一致")
    return f"SRT 共 {len(parsed)} 条，UTF-8 无 BOM"


def verify_ass_text(path: Path, cues: Sequence[G.Cue], width: int, height: int) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise VerificationError(f"ASS 含 BOM：{path}")
    text = raw.decode("utf-8")
    for section in ("[Script Info]", "[V4+ Styles]", "[Events]"):
        if section not in text:
            raise VerificationError(f"ASS 缺少 {section} 段落")
    if "Style: Default," not in text:
        raise VerificationError("ASS 缺少 Default 样式")
    if f"PlayResX: {width}" not in text or f"PlayResY: {height}" not in text:
        raise VerificationError("ASS 画幅与预期不一致")
    dialogues = [ln for ln in text.splitlines() if ln.startswith("Dialogue:")]
    if len(dialogues) != len(cues):
        raise VerificationError(f"ASS 回读条数不一致：期望 {len(cues)}，实际 {len(dialogues)}")
    if cues:
        first_time = R.ass_time(cues[0].start)
        last_time = R.ass_time(cues[-1].start)
        if first_time not in dialogues[0] or last_time not in dialogues[-1]:
            raise VerificationError("ASS 回读首末条时间不一致")
    return f"ASS 共 {len(dialogues)} 条，画幅 {width}x{height}"


def verify_plain_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise VerificationError(f"报告含 BOM：{path}")
    text = raw.decode("utf-8")
    if not text.strip():
        raise VerificationError(f"报告为空：{path}")
    return f"文本 {len(raw)} 字节，UTF-8 无 BOM"


def perform_text_write(path: Path, text: str, verifier) -> dict:
    backup: Path | None = None
    if path.exists():
        backup = SC.backup_file_with_timestamp(path)
    R.write_text_atomic(path, text)
    try:
        verified = verifier(path)
    except VerificationError:
        _restore_backup(path, backup)
        raise
    return {
        "path": str(path),
        "backup": str(backup) if backup else None,
        "bytes": len(text.encode("utf-8")),
        "verified": verified,
        "rollback": f'mv "{backup}" "{path}"' if backup else f'rm "{path}"',
    }


def verify_project_after_write(project_dir: Path, cues: Sequence[G.Cue]) -> str:
    data = SC.load_project_json(project_dir)
    subs = data.get("subtitles")
    if not isinstance(subs, dict):
        raise VerificationError("project.json 缺少 subtitles 对象")
    if subs.get("fromWords") is not False:
        raise VerificationError("project.json 的 subtitles.fromWords 不是 false")
    arr = subs.get("cues")
    if not isinstance(arr, list) or len(arr) != len(cues):
        raise VerificationError(
            f"project.json 的 cues 条数不一致：期望 {len(cues)}，实际 {len(arr) if isinstance(arr, list) else '非数组'}"
        )
    if cues:
        for label, item, cue in (("首条", arr[0], cues[0]), ("末条", arr[-1], cues[-1])):
            if not isinstance(item, dict):
                raise VerificationError(f"project.json 的{label}不是对象")
            try:
                st = float(item.get("start"))
                en = float(item.get("end"))
            except (TypeError, ValueError) as exc:
                raise VerificationError(f"project.json 的{label}时间不是数字") from exc
            if abs(st - cue.start) > 0.002 or abs(en - cue.end) > 0.002:
                raise VerificationError(f"project.json 的{label}时间与生成结果不一致")
            if str(item.get("text", "")) != cue.text:
                raise VerificationError(f"project.json 的{label}文字与生成结果不一致")
    return f"project.json 合法，subtitles.cues 共 {len(cues)} 条，fromWords=false"


def perform_project_writeback(
    args: argparse.Namespace, project_dir: Path, cues: Sequence[G.Cue]
) -> dict:
    if args.via == "mcp":
        bin_path = SC.find_spacecut_bin()
        if not bin_path:
            raise EnvError("找不到 SpaceCut 可执行文件，无法使用 --via mcp")
        try:
            result = SC.write_cues_via_mcp(project_dir, cues, bin_path=bin_path, timeout=60.0)
        except SC.SpaceCutError as exc:
            raise EnvError(f"MCP 写回失败：{exc}") from exc
        backup = Path(result.backup) if result.backup else None
        if result.changed:
            try:
                verified = verify_project_after_write(project_dir, cues)
            except (SC.SpaceCutError, VerificationError) as exc:
                pj = project_dir / "project.json"
                _restore_backup(pj, backup)
                raise VerificationError(f"写回后校验失败，已从备份恢复：{exc}") from exc
        else:
            verified = "内容一致，未改动文件"
        return {
            "mode": "mcp",
            "path": str(project_dir / "project.json"),
            "changed": result.changed,
            "backup": result.backup,
            "verified": verified,
            "message": result.message,
            "response": result.response,
            "rollback": f'mv "{backup}" "{project_dir / "project.json"}"' if backup else "无需回滚（文件未改动）",
        }
    try:
        result = SC.write_cues_direct(
            project_dir,
            cues,
            check_running=True,
            force=bool(args.force),
            project_data=None,
        )
    except SC.AppRunningError as exc:
        raise EnvError(str(exc)) from exc
    except SC.SpaceCutError as exc:
        raise InputError(str(exc)) from exc
    backup = Path(result.backup) if result.backup else None
    if result.changed:
        try:
            verified = verify_project_after_write(project_dir, cues)
        except (SC.SpaceCutError, VerificationError) as exc:
            pj = project_dir / "project.json"
            _restore_backup(pj, backup)
            raise VerificationError(f"写回后校验失败，已从备份恢复：{exc}") from exc
    else:
        verified = "内容一致，未改动文件"
    return {
        "mode": "json",
        "path": str(project_dir / "project.json"),
        "changed": result.changed,
        "backup": result.backup,
        "verified": verified,
        "message": result.message,
        "response": "",
        "rollback": f'mv "{backup}" "{project_dir / "project.json"}"' if backup else "无需回滚（文件未改动）",
    }


def perform_mux(
    args: argparse.Namespace, srt_path: Path, video_path: Path, out_path: Path, ffmpeg_info: dict
) -> dict:
    backup: Path | None = None
    if out_path.exists():
        backup = SC.backup_file_with_timestamp(out_path)
    suffix = out_path.suffix or ".mp4"
    temp = out_path.with_name(f".{out_path.stem}.tmp-{os.getpid()}{suffix}")
    use_burn = bool(args.burn and ffmpeg_info.get("libass"))
    try:
        if use_burn:
            res = R.burn_srt(video_path, srt_path, temp)
        else:
            res = R.soft_mux_srt(video_path, srt_path, temp)
        if not res.get("ok"):
            msg = str(res.get("message", "封装失败"))
            if args.burn and not ffmpeg_info.get("libass"):
                msg += "；本机缺少 libass，已无法烧录，请去掉 --burn 走软字幕"
            raise EnvError(msg)
        info = R.ffprobe_streams(temp)
        verified = ""
        if info is not None:
            streams = [s for s in info.get("streams", []) if isinstance(s, dict)]
            v_streams = [s for s in streams if s.get("codec_type") == "video"]
            s_streams = [s for s in streams if s.get("codec_type") == "subtitle"]
            if not v_streams:
                raise VerificationError("封装结果缺少视频流")
            if not use_burn:
                if not any(s.get("codec_name") == "mov_text" for s in s_streams):
                    raise VerificationError("封装结果缺少 mov_text 软字幕流")
                verified = f"视频流 {len(v_streams)} 条，mov_text 软字幕流 {len(s_streams)} 条"
            else:
                verified = f"视频流 {len(v_streams)} 条，已烧录（无软字幕流要求）"
        else:
            verified = "未找到 ffprobe，无法校验封装后的流信息"
        os.replace(temp, out_path)
    except Exception:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
        raise
    size = out_path.stat().st_size
    return {
        "path": str(out_path),
        "backup": str(backup) if backup else None,
        "bytes": size,
        "mode": "burn" if use_burn else "soft-mov_text",
        "verified": verified,
        "rollback": f'mv "{backup}" "{out_path}"' if backup else f'rm "{out_path}"',
    }


# ---------------------------------------------------------------------------
# 生成流程
# ---------------------------------------------------------------------------


def run_generate(args: argparse.Namespace, data_dir: Path) -> int:
    if args.burn and not args.mux_out:
        raise InputError("--burn 需要配合 --mux-out 使用")
    rules = load_rules_for_args(args)
    project_dir = require_explicit_project(args) if args.project else None
    project_data = load_project_context(project_dir) if project_dir else None
    if args.write_back and project_dir is None:
        raise InputError("--write-back 必须用 --project 明确指定 SpaceCut 工程目录")
    source = resolve_source(args, rules, data_dir, project_dir, project_data, check_mode=False)
    number_changes: list[dict] = []
    if source.kind == "words":
        words = source.words
        if args.normalize_numbers:
            words, word_changes = C.normalize_numbers_in_words(words)
            number_changes.extend(word_changes)
        cues = G.segment_words(words, rules)
        if args.normalize_numbers:
            cues, cue_changes = C.normalize_numbers_in_cues(cues)
            number_changes.extend(cue_changes)
    else:
        cues = G.resegment_cues(source.cues, rules)
        if args.normalize_numbers:
            cues, number_changes = C.normalize_numbers_in_cues(cues)

    video = Path(args.video).expanduser() if args.video else None
    ri = render_info(project_data, video)
    glossary_entries, glossary_path = load_glossary_entries(args, data_dir)
    issues = C.check_cues(
        cues,
        cps_limit=float(rules["cps_limit"]),
        max_chars=float(rules["max_chars"]),
        min_duration=float(rules["min_duration"]),
        max_duration=float(rules["max_duration"]),
        min_gap=float(rules["min_gap"]),
        duration=source.duration,
        vertical=ri["vertical"],
        position=ri["position"],
    )
    issues.extend(C.check_proofreading(cues, glossary_entries))
    errors, warnings = C.summarize(issues)
    infos = C.count_infos(issues)
    quality_status = EXIT_MUST_FIX if errors else EXIT_WARN if warnings else EXIT_OK

    srt_text = R.render_srt(cues)
    ass_text = R.render_ass(
        cues,
        width=ri["width"],
        height=ri["height"],
        font=args.font,
        size_ratio=ri["size_ratio"],
        color=ri["color"],
        stroke=ri["stroke"],
        position=ri["position"],
    )
    if project_dir is not None:
        stem = project_dir.name[:-7] if project_dir.name.endswith(".srproj") else project_dir.name
    elif video is not None:
        stem = video.stem
    else:
        stem = "subtitle"
    out_dir = Path(args.out_dir).expanduser() if args.out_dir else (data_dir / "out" / stem)
    srt_path = out_dir / f"{stem}.srt"
    ass_path = out_dir / f"{stem}.ass"
    report_path = out_dir / f"{stem}.report.txt"

    meta = {
        "工程": str(project_dir) if project_dir else "",
        "视频": str(video) if video else "",
        "时间源": source.label,
        "字幕条数": len(cues),
        "画幅": f"{ri['width']}x{ri['height']}" + ("（竖屏）" if ri["vertical"] else ""),
        "术语表": glossary_path or "未提供（建议先建立术语表）",
    }
    if source.duration:
        meta["素材时长"] = f"{source.duration:.2f} 秒"
    report_text = C.format_report(
        meta, issues, cps_limit=float(rules["cps_limit"]), max_chars=float(rules["max_chars"])
    )

    entries: list[dict] = []
    notes: list[str] = list(source.notes)
    noted_degraded: list[str] = list(source.degraded)

    srt_bytes = len(srt_text.encode("utf-8"))
    ass_bytes = len(ass_text.encode("utf-8"))
    report_bytes = len(report_text.encode("utf-8"))
    entries.append(
        make_entry(
            str(srt_path),
            "字幕内容（SRT）",
            file_before_desc(srt_path, "srt"),
            f"{len(cues)} 条字幕，{srt_bytes} 字节",
            output_impact(srt_path),
        )
    )
    entries.append(
        make_entry(
            str(ass_path),
            "字幕内容（ASS）",
            file_before_desc(ass_path, "ass"),
            f"{len(cues)} 条字幕，画幅 {ri['width']}x{ri['height']}，字体 {args.font}，{ass_bytes} 字节",
            output_impact(ass_path),
        )
    )
    entries.append(
        make_entry(
            str(report_path),
            "质量与校对报告",
            file_before_desc(report_path, "file"),
            f"错误 {errors} 条，警告 {warnings} 条，提示 {infos} 条，{report_bytes} 字节",
            output_impact(report_path),
        )
    )

    for change in number_changes:
        idx = change.get("index")
        label = f"第 {idx} 条文字（数字规整）" if idx else "文字（数字规整）"
        entries.append(
            make_entry(
                f"{srt_path} / {ass_path}",
                label,
                change["before"],
                change["after"],
                "按 --normalize-numbers 把口播百分比规整为阿拉伯数字百分比",
            )
        )

    write_back_info: dict | None = None
    new_project_cues = SC.build_project_cues(cues)
    if args.write_back and project_dir is not None and project_data is not None:
        subs = project_data.get("subtitles")
        if not isinstance(subs, dict):
            raise InputError("project.json 缺少 subtitles 对象，无法写回")
        old_cues = subs.get("cues") if isinstance(subs.get("cues"), list) else []
        matches = SC._project_cues_match(project_data, new_project_cues)
        backend = "SpaceCut MCP set_subtitles" if args.via == "mcp" else "直接写 project.json"
        project_json = project_dir / "project.json"
        if matches:
            impact = "内容与当前工程一致，无需写回（不会改动文件）"
        else:
            impact = (
                f"整体替换工程字幕（{backend}）；subtitles 里其他样式字段保持不变；"
                "写前备份 project.json（文件名带时间戳），原子写或 MCP 写入，写后回读校验"
            )
            if args.via == "json" and SC.is_spacecut_running():
                notes.append("检测到 SpaceCut 正在运行：直接写 project.json 前需退出 App，或改用 --via mcp，或在确认后加 --force 承担被覆盖风险")
        entries.append(
            make_entry(
                str(project_json),
                "subtitles.cues",
                summarize_dict_cues(old_cues),
                summarize_dict_cues(new_project_cues),
                impact,
            )
        )
        old_from_words = subs.get("fromWords")
        if old_from_words is not False and not matches:
            entries.append(
                make_entry(
                    str(project_json),
                    "subtitles.fromWords",
                    str(old_from_words).lower() if old_from_words is not None else "不存在",
                    "false",
                    "关闭逐词生成，固定为本次字幕条目",
                )
            )
        write_back_info = {
            "project": str(project_dir),
            "project_json": str(project_json),
            "via": args.via,
            "matches": matches,
            "old_summary": summarize_dict_cues(old_cues),
            "new_summary": summarize_dict_cues(new_project_cues),
        }

    mux_info: dict | None = None
    if args.mux_out:
        if video is None or not video.exists():
            raise InputError("--mux-out 需要 --video 指定存在的视频文件")
        if not R.detect_ffmpeg().get("ffmpeg"):
            raise EnvError("未找到 ffmpeg，无法封装字幕")
        ffmpeg_info = R.detect_ffmpeg()
        mux_out = Path(args.mux_out).expanduser()
        if args.burn and not ffmpeg_info.get("libass"):
            mux_desc = "本机 ffmpeg 缺少 libass，无法烧录，将自动改用 mov_text 软字幕封装"
            notes.append("本机 ffmpeg 缺少 libass（无 subtitles/ass 滤镜）：无法烧录，已改走 mov_text 软字幕；需要烧录可用 SpaceCut --export")
            use_burn_effective = False
        elif args.burn:
            mux_desc = "烧录字幕（subtitles 滤镜）"
            use_burn_effective = True
        else:
            mux_desc = "mov_text 软字幕封装（不重新编码视频）"
            use_burn_effective = False
        if mux_info is None:
            mux_info = {
                "video": str(video),
                "out": str(mux_out),
                "burn": use_burn_effective,
            }
        entries.append(
            make_entry(
                str(mux_out),
                "视频字幕流",
                file_before_desc(mux_out, "video"),
                mux_desc,
                "先写临时文件并用 ffprobe 校验流信息，再原子替换；覆盖已有文件时先备份为 <文件名>.bak-时间戳",
            )
        )

    sig = {
        "mode": "generate",
        "entries": entries,
        "out": {
            "srt": text_sha1(srt_text),
            "ass": text_sha1(ass_text),
            "report": text_sha1(report_text),
        },
        "write_back": bool(args.write_back),
        "via": args.via if args.write_back else None,
        "project_json": file_sha1(project_dir / "project.json") if args.write_back and project_dir else None,
        "normalize_numbers": bool(args.normalize_numbers),
        "number_changes": number_changes,
        "mux": None,
        "video": None,
    }
    if mux_info is not None:
        mux_path = Path(mux_info["out"])
        vp = Path(mux_info["video"])
        sig["mux"] = {
            "out": str(mux_path),
            "before": file_sha1(mux_path) if mux_path.exists() and mux_path.is_file() else None,
            "burn": mux_info["burn"],
        }
        try:
            st = vp.stat()
            sig["video"] = [str(vp), st.st_size, st.st_mtime_ns]
        except OSError:
            sig["video"] = [str(vp), None, None]
    token = hashlib.sha1(json.dumps(sig, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:12].upper()

    plan = {
        "mode": "plan",
        "token": token,
        "summary": f"时间源：{source.label}；生成字幕 {len(cues)} 条；输出目录：{out_dir}",
        "entries": entries,
        "notes": notes,
        "degraded": noted_degraded,
        "quality": {"errors": errors, "warnings": warnings, "infos": infos},
        "issues": [x.to_dict() for x in issues],
        "source": {"name": source.name, "label": source.label, "duration": source.duration},
        "after_cues": [{"start": c.start, "end": c.end, "text": c.text} for c in cues],
        "write_back": write_back_info,
        "mux": mux_info,
        "exit_code": quality_status,
    }

    if not args.confirm:
        show_plan(plan, args, report_text)
        return quality_status

    if args.confirm.strip().upper() != token:
        raise InputError(
            f"方案编号不匹配或方案已过期（当前方案编号：{token}）；请重新生成方案并把新编号给用户确认，未写入任何文件"
        )
    if errors:
        show_plan_errors = "质量检查有必须修复的错误，未执行任何写入：\n" + report_text
        print(show_plan_errors, end="", file=sys.stderr)
        return EXIT_MUST_FIX

    # 执行写入
    writes: list[dict] = []
    write_back_result: dict | None = None
    mux_result: dict | None = None
    try:
        writes.append(perform_text_write(srt_path, srt_text, lambda p: verify_srt_text(p, cues)))
        writes.append(
            perform_text_write(
                ass_path, ass_text, lambda p: verify_ass_text(p, cues, ri["width"], ri["height"])
            )
        )
        writes.append(perform_text_write(report_path, report_text, verify_plain_text))
        if args.write_back and project_dir is not None:
            write_back_result = perform_project_writeback(args, project_dir, cues)
        if args.mux_out and mux_info is not None:
            ffmpeg_info = R.detect_ffmpeg()
            mux_result = perform_mux(args, srt_path, Path(mux_info["video"]), Path(mux_info["out"]), ffmpeg_info)
    except VerificationError as exc:
        payload = {"mode": "execute", "token": token, "writes": writes, "error": str(exc), "exit_code": EXIT_MUST_FIX}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"写入校验失败：{exc}", file=sys.stderr)
        return EXIT_MUST_FIX
    except EnvError as exc:
        payload = {"mode": "execute", "token": token, "writes": writes, "error": str(exc), "exit_code": EXIT_ENV}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"执行失败：{exc}", file=sys.stderr)
        return EXIT_ENV

    result = {
        "mode": "execute",
        "token": token,
        "writes": writes,
        "write_back": write_back_result,
        "mux": mux_result,
        "degraded": noted_degraded,
        "quality": {"errors": errors, "warnings": warnings, "infos": infos},
        "issues": [x.to_dict() for x in issues],
        "exit_code": quality_status,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("已执行写入并完成回读校验：")
        for w in writes:
            print(f"- 文件：{w['path']}")
            print(f"  备份：{w['backup'] or '无（新建文件）'}")
            print(f"  校验：{w['verified']}（{w['bytes']} 字节）")
            print(f"  回滚：{w['rollback']}")
        if write_back_result:
            print(f"- 工程写回（{write_back_result['mode']}）：{write_back_result['path']}")
            print(f"  结果：{write_back_result['message']}")
            print(f"  备份：{write_back_result['backup'] or '无（未改动）'}")
            print(f"  校验：{write_back_result['verified']}")
            print(f"  回滚：{write_back_result['rollback']}")
        if mux_result:
            print(f"- 视频字幕：{mux_result['path']}（{mux_result['mode']}）")
            print(f"  备份：{mux_result['backup'] or '无（新建文件）'}")
            print(f"  校验：{mux_result['verified']}（{mux_result['bytes']} 字节）")
            print(f"  回滚：{mux_result['rollback']}")
        if noted_degraded:
            print("降级说明：")
            for d in noted_degraded:
                print(f"- {d}")
        print(f"质量检查：错误 {errors} 条，警告 {warnings} 条，提示 {infos} 条")
    return quality_status


# ---------------------------------------------------------------------------
# SpaceCut 转写流程（先出方案，确认后执行）
# ---------------------------------------------------------------------------


def run_transcribe_project(args: argparse.Namespace, data_dir: Path) -> int:
    project_dir = require_explicit_project(args)
    project_data = load_project_context(project_dir)
    pj = project_dir / "project.json"
    analysis_path = project_dir / "autocut" / "analysis.json"
    subs = project_data.get("subtitles") if isinstance(project_data.get("subtitles"), dict) else {}
    old_cues = subs.get("cues") if isinstance(subs.get("cues"), list) else []
    analysis_before = "不存在"
    if analysis_path.exists():
        try:
            adata = SC.load_analysis_json(project_dir)
            if adata is not None:
                pairs = []
                for ph in adata.get("phrases", []) or []:
                    if isinstance(ph, dict) and isinstance(ph.get("words"), list):
                        pairs.extend(ph.get("words"))
                analysis_before = f"现有约 {len(pairs)} 个词"
            else:
                analysis_before = "存在但无法解析"
        except SC.SpaceCutError:
            analysis_before = "存在但无法解析"
    backend = "SpaceCut MCP transcribe" if args.via == "mcp" else "SpaceCut CLI --transcribe <工程>"
    entries = [
        make_entry(
            str(pj),
            "subtitles.cues 与 autocut/analysis.json",
            f"字幕 {summarize_dict_cues(old_cues)}；词级时间 {analysis_before}",
            f"调用 {backend} 生成新字幕与新词级时间（具体内容取决于转写结果）",
            "覆盖工程现有字幕与词级分析；执行前备份 project.json 与已有 analysis.json，带硬超时，完成后回读校验，失败或不合法时从备份恢复",
        )
    ]
    notes = [
        f"转写超时为 {args.transcribe_timeout:.0f} 秒，超时会终止并恢复备份",
        f"写回后端：{backend}",
    ]
    if args.via == "json" and SC.is_spacecut_running():
        notes.append("检测到 SpaceCut 正在运行：直接调用 CLI 转写前需退出 App，或在确认后加 --force 承担风险；也可改用 --via mcp")
    sig = {
        "mode": "transcribe",
        "project": str(project_dir),
        "via": args.via,
        "timeout": args.transcribe_timeout,
        "project_json": file_sha1(pj) if pj.exists() else None,
        "analysis": file_sha1(analysis_path) if analysis_path.exists() else None,
    }
    token = hashlib.sha1(json.dumps(sig, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12].upper()
    plan = {
        "mode": "plan",
        "token": token,
        "summary": f"调用 SpaceCut 转写工程：{project_dir}",
        "entries": entries,
        "notes": notes,
        "degraded": [],
    }
    if not args.confirm:
        show_plan(plan, args)
        return EXIT_OK
    if args.confirm.strip().upper() != token:
        raise InputError(
            f"方案编号不匹配或方案已过期（当前方案编号：{token}）；未执行转写，请重新生成方案并确认"
        )
    if args.via == "json" and SC.is_spacecut_running() and not args.force:
        raise EnvError("检测到 SpaceCut 正在运行，请先退出 App 再执行 CLI 转写，或改用 --via mcp，或在确认后加 --force")

    analysis_existed = analysis_path.exists()
    scratch_rels = (".agent-handoff", "autocut/autocut.lock")
    preexisting_scratch = {rel for rel in scratch_rels if (project_dir / rel).exists()}
    project_backup = SC.backup_project_json(project_dir)
    analysis_backup: Path | None = None
    if analysis_existed:
        analysis_backup = SC.backup_file_with_timestamp(analysis_path)

    def rollback() -> None:
        try:
            SC.atomic_write_bytes(pj, project_backup.read_bytes())
        except Exception:
            pass
        if analysis_backup and analysis_backup.exists():
            try:
                SC.atomic_write_bytes(analysis_path, analysis_backup.read_bytes())
            except Exception:
                pass
        elif not analysis_existed and analysis_path.exists():
            try:
                analysis_path.unlink()
            except OSError:
                pass
        for rel in scratch_rels:
            if rel in preexisting_scratch:
                continue
            scratch_path = project_dir / rel
            if scratch_path.exists() and scratch_path.is_file():
                try:
                    scratch_path.unlink()
                except OSError:
                    pass

    ts = float(args.transcribe_timeout)
    if args.via == "mcp":
        res = SC.transcribe_via_mcp(project_dir, bin_path=SC.find_spacecut_bin(), timeout=ts)
        ok = bool(res.get("ok"))
        message = str(res.get("message", ""))
        stdout_text = str(res.get("text", ""))
    else:
        bin_path = SC.find_spacecut_bin()
        if not bin_path:
            rollback()
            raise EnvError("找不到 SpaceCut 可执行文件，无法运行 --transcribe")
        cli_res = S.run_spacecut_transcribe_cli(project_dir, bin_path, timeout=ts)
        ok = cli_res.ok
        if cli_res.timed_out:
            message = f"SpaceCut --transcribe 超时（{ts:.0f} 秒）"
        elif not cli_res.ok:
            tail = (cli_res.stderr or cli_res.stdout).strip().splitlines()[-1:] or [""]
            message = f"SpaceCut --transcribe 失败：{tail[0][:200]}"
        else:
            message = "SpaceCut --transcribe 完成"
        stdout_text = cli_res.stdout

    if not ok:
        rollback()
        payload = {
            "mode": "execute",
            "token": token,
            "error": message + "；已从备份恢复工程文件",
            "backup": str(project_backup),
            "exit_code": EXIT_ENV,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"转写失败：{message}；已恢复备份：{project_backup}", file=sys.stderr)
        return EXIT_ENV

    try:
        SC.load_project_json(project_dir)
    except SC.SpaceCutError as exc:
        rollback()
        raise VerificationError(f"转写后 project.json 校验失败，已从备份恢复：{exc}") from exc
    analysis_words = 0
    try:
        adata = SC.load_analysis_json(project_dir)
        if adata is not None:
            words, _ = S.parse_analysis(adata, G.load_rules())
            analysis_words = len(words)
    except (SC.SpaceCutError, S.SourceError):
        analysis_words = 0
    warning_note = ""
    status = EXIT_OK
    if analysis_words <= 0:
        warning_note = "转写完成，但未找到可用的 autocut/analysis.json 词级时间；后续可改用 --srt-in 或工程现有字幕"
        status = EXIT_WARN
    result = {
        "mode": "execute",
        "token": token,
        "via": args.via,
        "message": message,
        "output_excerpt": stdout_text[:2000],
        "backup": str(project_backup),
        "analysis_backup": str(analysis_backup) if analysis_backup else None,
        "analysis_words": analysis_words,
        "verified": f"project.json 可解析；词级时间 {analysis_words} 个词",
        "warning": warning_note,
        "rollback": (
            f'mv "{project_backup}" "{pj}"'
            + (f' && mv "{analysis_backup}" "{analysis_path}"' if analysis_backup else "")
        ),
        "exit_code": status,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("转写已执行并完成回读校验：")
        print(f"- 工程：{project_dir}")
        print(f"- 结果：{message}")
        print(f"- 校验：{result['verified']}")
        print(f"- 备份：{project_backup}")
        if analysis_backup:
            print(f"- 分析备份：{analysis_backup}")
        if warning_note:
            print(f"- 提示：{warning_note}")
        print(f"- 回滚：{result['rollback']}")
    return status


# ---------------------------------------------------------------------------
# 候选工程列表
# ---------------------------------------------------------------------------


def list_projects_payload(root: Path) -> list[dict]:
    items: list[dict] = []
    if not root.exists() or not root.is_dir():
        return items
    dirs = [d for d in root.iterdir() if d.is_dir() and d.name.endswith(".srproj")]
    dirs.sort(key=lambda d: (d.stat().st_mtime, d.name), reverse=True)
    for d in dirs:
        item: dict[str, Any] = {
            "name": d.name,
            "path": str(d.resolve()),
            "project_json": str((d / "project.json").resolve()),
            "project_json_exists": (d / "project.json").exists(),
            "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d.stat().st_mtime)),
            "cues": None,
            "analysis": False,
            "analysis_words": 0,
            "project_name": "",
            "duration": None,
        }
        try:
            data = json.loads((d / "project.json").read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                item["project_name"] = str(data.get("name", "") or "")
                try:
                    item["duration"] = round(float(data.get("duration")), 2)
                except (TypeError, ValueError):
                    item["duration"] = None
                subs = data.get("subtitles")
                if isinstance(subs, dict) and isinstance(subs.get("cues"), list):
                    item["cues"] = len(subs.get("cues"))
        except Exception:
            pass
        ap = d / "autocut" / "analysis.json"
        if ap.exists():
            item["analysis"] = True
            try:
                adata = json.loads(ap.read_text(encoding="utf-8-sig"))
                words_count = 0
                for ph in adata.get("phrases", []) or []:
                    if isinstance(ph, dict) and isinstance(ph.get("words"), list):
                        words_count += len(ph.get("words"))
                item["analysis_words"] = words_count
            except Exception:
                pass
        items.append(item)
    return items


def run_list_projects(args: argparse.Namespace) -> int:
    root = SC.spacecut_root()
    items = list_projects_payload(root)
    if args.json:
        print(json.dumps({"root": str(root), "projects": items}, ensure_ascii=False, indent=2))
        return EXIT_OK
    if not root.exists():
        raise EnvError(f"找不到 SpaceCut 工程根目录：{root}；可用环境变量 SPACECUT_ROOT 指定")
    if not items:
        print(f"{root} 下没有 .srproj 工程。")
        return EXIT_OK
    print(f"候选 SpaceCut 工程（共 {len(items)} 个），请明确选择一个工程目录传给 --project：")
    for idx, item in enumerate(items, 1):
        print(f"{idx}. {item['name']}" + (f"（工程名：{item['project_name']}）" if item["project_name"] else ""))
        print(f"   工程目录：{item['path']}")
        print(f"   project.json：{item['project_json']}（{'存在' if item['project_json_exists'] else '不存在'}，字幕 {item['cues'] if item['cues'] is not None else '未知'} 条）")
        analysis_desc = f"存在（约 {item['analysis_words']} 个词）" if item["analysis"] else "不存在"
        print(f"   autocut/analysis.json：{analysis_desc}")
        if item["duration"] is not None:
            print(f"   时长：{item['duration']:.2f} 秒；修改时间：{item['modified']}")
        else:
            print(f"   修改时间：{item['modified']}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# 环境检测
# ---------------------------------------------------------------------------


def _writable_without_create(path: Path) -> bool:
    p = path
    while not p.exists() and p != p.parent:
        p = p.parent
    if not p.exists():
        return False
    return os.access(str(p), os.W_OK)


def run_doctor(args: argparse.Namespace, data_dir: Path) -> int:
    checks: list[dict] = []

    def add(name: str, status: str, message: str, core: bool = False) -> None:
        checks.append({"name": name, "status": status, "message": message, "core": core})

    if sys.version_info >= (3, 10):
        add("Python", "通过", sys.version.split()[0] + "（需要 3.10 及以上）", True)
    else:
        add("Python", "失败", sys.version.split()[0] + "（需要 3.10 及以上）", True)

    if _writable_without_create(data_dir):
        add("数据目录", "通过", f"{data_dir}（可写，检查过程不创建文件）", True)
    else:
        add("数据目录", "失败", f"{data_dir}（不可写）", True)

    root = SC.spacecut_root()
    projects = list_projects_payload(root) if root.exists() else []
    if root.exists() and root.is_dir():
        add("SpaceCut 工程根目录", "通过", f"{root}（{len(projects)} 个工程）", True)
    else:
        add("SpaceCut 工程根目录", "失败", f"找不到 {root}；可用环境变量 SPACECUT_ROOT 指定", True)

    bin_path = SC.find_spacecut_bin()
    if bin_path:
        add("SpaceCut 可执行文件", "通过", bin_path, True)
        has_transcribe_flag = False
        try:
            with open(bin_path, "rb") as fh:
                data = fh.read()
            has_transcribe_flag = b"--transcribe" in data and b"--mcp" in data
        except OSError:
            has_transcribe_flag = False
        if has_transcribe_flag:
            add("SpaceCut CLI 参数", "通过", "二进制含 --transcribe 与 --mcp（实际转写需 --transcribe-project 确认后执行）", False)
        else:
            add("SpaceCut CLI 参数", "警告", "二进制中未同时找到 --transcribe 与 --mcp", False)
    else:
        add("SpaceCut 可执行文件", "失败", "未找到 /Applications/SpaceCut.app/Contents/MacOS/SpaceCut；可用 SPACECUT_BIN 指定", True)

    probe = SC.mcp_probe(bin_path, timeout=min(8.0, max(2.0, args.doctor_timeout / 2)))
    if probe.get("ok"):
        missing = probe.get("missing") or []
        if missing:
            add("SpaceCut MCP", "警告", f"可连接，但缺少工具：{'、'.join(missing)}", False)
        else:
            add("SpaceCut MCP", "通过", f"可连接，工具齐全（{len(probe.get('tools') or [])} 个，{probe.get('elapsed')} 秒）", False)
    else:
        add("SpaceCut MCP", "警告", f"未连接：{probe.get('error', '未知错误')}（没有 MCP 也可全部用工程文件模式）", False)

    ff = R.detect_ffmpeg()
    if ff.get("ffmpeg"):
        add("ffmpeg", "通过", f"{ff['ffmpeg']}（{ff.get('version', '未知版本')}）", False)
        if ff.get("libass"):
            add("ffmpeg libass", "通过", "有 subtitles/ass 滤镜，可烧录字幕", False)
        else:
            add(
                "ffmpeg libass",
                "警告",
                "缺少 libass（无 subtitles/ass 滤镜），不能用 ffmpeg 烧录；可走 mov_text 软字幕，或用 SpaceCut --export 导出烧录",
                False,
            )
        if ff.get("mov_text"):
            add("ffmpeg mov_text", "通过", "有 mov_text 编码器，可封装软字幕", False)
        else:
            add("ffmpeg mov_text", "警告", "缺少 mov_text 编码器，无法封装 MP4 软字幕", False)
        if ff.get("drawbox"):
            add("ffmpeg drawbox", "通过", "有 drawbox 滤镜", False)
        if ff.get("ffprobe"):
            add("ffprobe", "通过", str(ff["ffprobe"]), False)
        else:
            add("ffprobe", "警告", "未找到 ffprobe，封装后无法校验流信息", False)
    else:
        add("ffmpeg", "警告", "未找到 ffmpeg：无法封装软字幕或探测视频时长", False)

    whisper = S.find_whisper()
    if not whisper:
        add("本机 ASR", "警告", "未找到 whisper 命令行工具；仅作为可插拔降级，不影响主流程", False)
    else:
        smoke = S.whisper_smoke_test(timeout=max(1.0, args.doctor_timeout), data_dir=None)
        add(
            "本机 ASR",
            "通过" if smoke.get("ok") else "警告",
            f"{whisper}：{smoke.get('status')}，{smoke.get('message')}",
            False,
        )

    core_fail = any(c["core"] and c["status"] == "失败" for c in checks)
    exit_code = EXIT_ENV if core_fail else EXIT_OK
    if args.json:
        print(json.dumps({"checks": checks, "exit_code": exit_code}, ensure_ascii=False, indent=2))
    else:
        print("环境检测结果：")
        for c in checks:
            marker = "核心" if c["core"] else "附加"
            print(f"[{c['status']}][{marker}] {c['name']}：{c['message']}")
        print("")
        print("结论：" + ("核心环境不满足，退出码 3" if core_fail else "核心环境可用"))
    return exit_code


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def run(args: argparse.Namespace) -> int:
    data_dir = resolve_data_dir(args.data_dir)
    if args.doctor:
        if args.check or args.write_back or args.transcribe_project or args.mux_out:
            raise InputError("--doctor 不能和其他动作参数同时使用")
        return run_doctor(args, data_dir)
    if args.list_projects:
        if args.write_back or args.transcribe_project or args.mux_out:
            raise InputError("--list-projects 只列出候选，不执行写入")
        return run_list_projects(args)
    if args.check:
        if args.write_back or args.mux_out or args.transcribe_project:
            raise InputError("--check 只检查，不能和 --write-back、--mux-out、--transcribe-project 同用")
        if args.confirm:
            raise InputError("--check 不写文件，不需要 --confirm")
        return run_check(args, data_dir)
    if args.transcribe_project:
        if args.srt_in or args.text is not None or args.text_file or args.mux_out:
            raise InputError("--transcribe-project 不能和 --srt-in、--text、--text-file、--mux-out 同用")
        return run_transcribe_project(args, data_dir)
    return run_generate(args, data_dir)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except InputError as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return EXIT_INPUT
    except EnvError as exc:
        print(f"环境不满足：{exc}", file=sys.stderr)
        return EXIT_ENV
    except VerificationError as exc:
        print(f"校验失败：{exc}", file=sys.stderr)
        return EXIT_MUST_FIX
    except S.SourceError as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return EXIT_INPUT
    except SC.SpaceCutError as exc:
        print(f"工程错误：{exc}", file=sys.stderr)
        return EXIT_INPUT
    except KeyboardInterrupt:
        print("已中断，未继续执行", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
