#!/usr/bin/env python3
"""SpaceCut 抽帧检测命令行入口。

用法示例：
  python3 scripts/frame_check.py --doctor
  python3 scripts/frame_check.py --video demo.mp4 --platform xiaohongshu
  python3 scripts/frame_check.py --ocr-json frames.jsonl --platform douyin --json
"""

from __future__ import annotations

import sys

# 不往 Skill 目录写 __pycache__ 等运行时缓存
sys.dont_write_bytecode = True

import argparse
import json
import os
import shutil
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import fc_engine  # noqa: E402
import fc_ocr  # noqa: E402
import fc_report  # noqa: E402
import fc_sampling  # noqa: E402
from fc_engine import PLATFORMS, PLATFORM_LABELS  # noqa: E402

DEFAULT_RULES = SCRIPT_DIR / "rules" / "frame_rules.json"
SKILL_ROOT = SCRIPT_DIR.parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spacecut-frame-check",
        description=(
            "SpaceCut 抽帧检测（spacecut-frame-check）：给即将发布的视频做画面文字与画面形态的发前检测。"
            "按时间抽帧，调用 macOS Vision 做中文 OCR 与条码检测，并用自写画面形态分析判断"
            "未裁剪桌面录屏、常驻条带、大面积纯色或黑场，再按规则包判定并输出中文报告和 JSON。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "退出码:\n"
            "  0   通过\n"
            "  10  有警告\n"
            "  20  有硬拦截\n"
            "  2   参数或输入错误\n"
            "  3   环境不满足（例如没有 swiftc 或 ffmpeg）\n\n"
            "数据目录默认 ~/.spacecut-skills，可用 --data-dir 或环境变量 SPACECUT_SKILLS_HOME 覆盖。\n"
            "规则可以改：复制 scripts/rules/frame_rules.json 后用 --rules 指向副本。\n"
            "没有 swiftc 或 ffmpeg 时，可用 --ocr-json 导入外部识别结果跑完整判定链路。\n"
            "本工具是发前预检，不是平台规则的权威解释。"
        ),
    )
    parser.add_argument("--video", metavar="文件", help="待检测的视频文件路径")
    parser.add_argument("--platform", metavar="平台ID",
                        help="发布平台 ID：xiaohongshu、douyin、bilibili、wechat-channels")
    parser.add_argument("--data-dir", metavar="目录",
                        help="数据目录（默认 ~/.spacecut-skills，环境变量 SPACECUT_SKILLS_HOME 可覆盖）")
    parser.add_argument("--rules", metavar="文件",
                        help="规则文件路径（默认 Skill 自带 scripts/rules/frame_rules.json）")
    parser.add_argument("--ocr-json", metavar="文件",
                        help="导入外部识别结果（每帧一行 JSON，字段与自家输出兼容），跳过抽帧与 Swift 识别")
    parser.add_argument("--json", action="store_true", help="在标准输出打印 JSON，而不是中文文本报告")
    parser.add_argument("--out", metavar="文件",
                        help="把报告写入文件：.json 后缀写 JSON，其他后缀写中文文本报告")
    parser.add_argument("--keep-frames", action="store_true", help="保留抽出的帧到数据目录 runs/ 下")
    parser.add_argument("--bucket", type=float, default=fc_sampling.DEFAULT_BUCKET,
                        help="分桶间隔秒数（默认 3.0，每桶取桶首帧）")
    parser.add_argument("--edge-seconds", type=float, default=fc_sampling.DEFAULT_EDGE_SECONDS,
                        help="开头和结尾的加密区秒数（默认 15.0）")
    parser.add_argument("--edge-fps", type=float, default=fc_sampling.DEFAULT_EDGE_FPS,
                        help="首尾加密区的帧率（默认 2.0）")
    parser.add_argument("--no-swift", action="store_true",
                        help="禁用 Swift 探针（等价于环境变量 SPACECUT_FC_NO_SWIFT=1），用于降级与排查")
    parser.add_argument("--doctor", action="store_true",
                        help="检查 ffmpeg、swiftc 与 Vision 可用性并给出中文结论")
    return parser


def resolve_data_dir(arg: str) -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    env = os.environ.get(fc_ocr.DATA_DIR_ENV, "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".spacecut-skills").resolve()


def _check_data_dir(data_dir: Path) -> None:
    try:
        data_dir.relative_to(SKILL_ROOT.resolve())
    except ValueError:
        return
    raise fc_ocr.InputError("数据目录不能放在 Skill 目录内，请换一个位置（当前: {}）".format(data_dir))


def _validate_sampling_args(args) -> None:
    if args.bucket <= 0 or args.bucket != args.bucket:
        raise fc_ocr.InputError("--bucket 必须大于 0")
    if args.edge_seconds < 0 or args.edge_seconds != args.edge_seconds:
        raise fc_ocr.InputError("--edge-seconds 不能小于 0")
    if args.edge_fps <= 0 or args.edge_fps != args.edge_fps:
        raise fc_ocr.InputError("--edge-fps 必须大于 0")


def run(args, data_dir: Path) -> int:
    started = time.time()
    if not args.video and not args.ocr_json:
        raise fc_ocr.InputError("必须提供 --video 或 --ocr-json 之一")
    platform = (args.platform or "").strip()
    if not platform:
        raise fc_ocr.InputError("缺少 --platform，可选值: {}".format(", ".join(PLATFORMS)))
    if platform not in PLATFORMS:
        raise fc_ocr.InputError("未知平台 ID: {}，可选值: {}".format(platform, ", ".join(PLATFORMS)))
    _validate_sampling_args(args)

    rules_path = Path(args.rules).expanduser() if args.rules else DEFAULT_RULES
    rules_doc = fc_engine.load_rules(rules_path)
    profile, profile_path, profile_present = fc_engine.load_profile(data_dir)

    frames_dir_report = None
    sampling = None
    extra_uncovered = []

    if args.ocr_json:
        mode = "ocr_json"
        if args.video and not Path(args.video).expanduser().is_file():
            raise fc_ocr.InputError("视频文件不存在: {}".format(args.video))
        loaded = fc_ocr.load_ocr_json(str(Path(args.ocr_json).expanduser()))
        frames = loaded["frames"]
        meta = loaded["meta"] if isinstance(loaded.get("meta"), dict) else {}
        has_barcodes = loaded["has_barcodes"]
        has_visual = loaded["has_visual"]
        if loaded.get("frames_missing_visual"):
            extra_uncovered.append(
                "有 {} 帧的识别结果不含 visual 字段，画面形态规则只在其余帧上评估。".format(
                    loaded["frames_missing_visual"]))
        video_meta = {}
        for key in ("duration", "width", "height", "fps"):
            if meta.get(key) is not None:
                try:
                    video_meta[key] = float(meta[key]) if key in ("duration", "fps") else int(meta[key])
                except (TypeError, ValueError):
                    pass
        if args.video:
            ffprobe = fc_ocr.find_tool("ffprobe")
            if ffprobe:
                probed = fc_ocr.probe_video(str(Path(args.video).expanduser()), ffprobe)
                video_meta.update(probed)
            else:
                extra_uncovered.append("未找到 ffprobe，输入摘要里的时长和分辨率来自识别结果或帧时间。")
        if video_meta.get("duration") is None:
            video_meta["duration"] = round(max((f["time"] for f in frames), default=0.0), 3)
    else:
        mode = "video"
        video_path = Path(args.video).expanduser()
        if not video_path.is_file():
            raise fc_ocr.InputError("视频文件不存在: {}".format(args.video))
        ffmpeg = fc_ocr.find_tool("ffmpeg")
        ffprobe = fc_ocr.find_tool("ffprobe")
        missing = []
        if not ffmpeg:
            missing.append("ffmpeg")
        if not ffprobe:
            missing.append("ffprobe")
        if missing:
            raise fc_ocr.EnvError(
                "未找到 {}，无法抽帧和读取视频信息。请安装 ffmpeg 后重试，"
                "或用 --ocr-json 导入外部识别结果后运行判定。".format(" 和 ".join(missing)))
        if fc_ocr.swift_disabled(args.no_swift):
            raise fc_ocr.EnvError(
                "Swift 探针已被禁用（--no-swift 或 {}），视频抽帧模式无法做 Vision 识别。"
                "请去掉禁用，或用 --ocr-json 导入外部识别结果后运行判定。".format(fc_ocr.NO_SWIFT_ENV))
        if not fc_ocr.find_tool("swiftc"):
            raise fc_ocr.EnvError(
                "未找到 swiftc，无法编译 Vision 探针。请安装 Xcode 命令行工具（xcode-select --install）后重试，"
                "或用 --ocr-json 导入外部识别结果后运行判定。")

        video_meta = fc_ocr.probe_video(str(video_path), ffprobe)
        try:
            plan = fc_sampling.plan_frames(
                video_meta["duration"], bucket=args.bucket,
                edge_seconds=args.edge_seconds, edge_fps=args.edge_fps)
        except ValueError as exc:
            raise fc_ocr.InputError(str(exc))
        if not plan:
            raise fc_ocr.InputError("抽帧计划为空，请检查视频时长")
        sampling = fc_sampling.plan_summary(
            video_meta["duration"], bucket=args.bucket,
            edge_seconds=args.edge_seconds, edge_fps=args.edge_fps)

        probe_bin, _compiled = fc_ocr.ensure_probe(data_dir)
        run_id = "{}-{}".format(time.strftime("%Y%m%d-%H%M%S"), os.getpid())
        run_dir = data_dir / "runs" / run_id
        frames_dir = run_dir / "frames"
        try:
            paths = fc_ocr.extract_frames(str(video_path), plan, frames_dir, ffmpeg, workers=4)
            ordered = [paths[name] for _t, name in plan]
            probe_results = fc_ocr.run_probe(probe_bin, ordered)
            frames, has_barcodes, has_visual = fc_ocr.video_frames_from_probe(plan, probe_results)
        finally:
            if not args.keep_frames:
                shutil.rmtree(run_dir, ignore_errors=True)
        if args.keep_frames:
            frames_dir_report = str(frames_dir)

    evaluation = fc_engine.evaluate(
        rules_doc, profile, frames, platform,
        has_barcodes=has_barcodes, has_visual=has_visual)
    elapsed = time.time() - started
    report = fc_report.build_report(
        platform=platform,
        mode=mode,
        frames=frames,
        evaluation=evaluation,
        video=str(Path(args.video).expanduser()) if args.video else None,
        video_meta=video_meta,
        sampling=sampling,
        ocr_json=str(Path(args.ocr_json).expanduser()) if args.ocr_json else None,
        rules_path=str(rules_path),
        rules_doc=rules_doc,
        profile_path=profile_path,
        profile=profile,
        frames_dir=frames_dir_report,
        elapsed=elapsed,
        extra_uncovered=extra_uncovered,
    )
    text = fc_report.render_text(report)
    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"

    if args.out:
        out_path = Path(args.out).expanduser()
        if out_path.suffix.lower() == ".json":
            fc_ocr.atomic_write_text(out_path, json_text)
        else:
            fc_ocr.atomic_write_text(out_path, text)

    if args.json:
        sys.stdout.write(json_text)
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return int(report["verdict"]["exit_code"])


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        data_dir = resolve_data_dir(args.data_dir)
        _check_data_dir(data_dir)
        if args.doctor:
            text, code = fc_ocr.doctor(data_dir, no_swift=args.no_swift)
            print(text)
            return code
        return run(args, data_dir)
    except (fc_ocr.InputError, fc_engine.InputError) as exc:
        sys.stderr.write("错误: {}\n".format(exc))
        return 2
    except fc_ocr.EnvError as exc:
        sys.stderr.write("环境不满足: {}\n".format(exc))
        return 3
    except KeyboardInterrupt:
        sys.stderr.write("已中断\n")
        return 130


if __name__ == "__main__":
    sys.exit(main())
