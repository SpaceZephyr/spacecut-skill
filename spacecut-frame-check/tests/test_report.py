"""中文报告与 JSON 渲染测试。"""

import json
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from helpers import PROFILE, default_rules, frame, line, qr, run_eval, visual  # noqa: E402
import fc_engine  # noqa: E402
import fc_report  # noqa: E402


def build(frames, profile=None, platform="xiaohongshu"):
    ev = run_eval(frames, profile=profile, platform=platform)
    return ev, fc_report.build_report(
        platform=platform,
        mode="ocr_json",
        frames=frames,
        evaluation=ev,
        video="demo.mp4",
        video_meta={"duration": 9.37, "width": 1080, "height": 608, "fps": 60.0},
        sampling=None,
        ocr_json="frames.jsonl",
        rules_path="rules/frame_rules.json",
        rules_doc=default_rules(),
        profile_path="profile.json",
        profile=profile,
        frames_dir=None,
        elapsed=1.23,
    )


class ReportTest(unittest.TestCase):
    def test_text_report_contains_required_sections_and_finding_fields(self):
        frames = [
            frame(3.5, lines=[line("访问 shop.example.com 立即购买", box=(0.4, 0.05, 0.3, 0.06))],
                  barcodes=[qr(payload="https://shop.example.com/pay", box=(0.4, 0.05, 0.2, 0.1))]),
            frame(4.0, lines=[line("联系微信：spacecut_888")], v=visual()),
        ]
        ev, report = build(frames)
        text = fc_report.render_text(report)
        for token in ("SpaceCut 抽帧检测 报告", "结论:", "硬拦截（退出码 20）", "命中列表", "未覆盖的检查项",
                      "规则: FC-BLOCK-QRCODE", "命中文字:", "为什么:", "怎么改:",
                      "00:03.5", "顶部居中", "x=0.400"):
            self.assertIn(token, text)
        # 观察项段与白名单统计
        self.assertIn("观察项（只提示，不影响退出码）", text)
        self.assertIn("白名单命中:", text)
        # 不使用破折号和 emoji（字符用转义写法，避免源码里出现这些符号）
        self.assertNotIn("\u2014", text)
        self.assertNotIn("\u2013", text)
        self.assertNotIn("\u2014\u2014", text)
        for ch in text:
            self.assertFalse(0x1F300 <= ord(ch) <= 0x1FAFF, "报告里出现 emoji: {}".format(ch))

    def test_empty_report_passes(self):
        ev, report = build([frame(0.0, lines=[line("今天教你用开源工具剪视频")], v=visual())])
        text = fc_report.render_text(report)
        self.assertIn("通过（退出码 0）", text)
        self.assertIn("没有硬拦截或警告命中。", text)
        self.assertIn("观察项（只提示，不影响退出码）\n" + "-" * 8 + "\n  无。", text)
        self.assertEqual(report["verdict"]["exit_code"], 0)

    def test_observe_only_report_still_passes(self):
        from helpers import desktop
        frames = [frame(i, v=visual(desktop_info=desktop(0.7, True, menubar=0.8))) for i in range(3)]
        ev, report = build(frames)
        text = fc_report.render_text(report)
        self.assertIn("通过（退出码 0）", text)
        self.assertIn("观察项（只提示，不影响退出码）", text)
        self.assertIn("FC-OBSERVE-UNTRIMMED-DESKTOP", text)
        self.assertNotIn("没有硬拦截或警告命中。\n\n观察项（只提示，不影响退出码）\n" + "-" * 8 + "\n  无。", text)

    def test_whitelist_conflict_rendering(self):
        ev, report = build([frame(0.0, lines=[line("用 DeepSeek 写脚本 立即购买")])], profile=PROFILE)
        text = fc_report.render_text(report)
        self.assertIn("FC-ALLOW-MODEL-NAMES", text)
        self.assertIn("与交易引导同帧冲突，转警告", text)
        self.assertIn("有警告（退出码 10）", text)

    def test_json_structure_and_serializable(self):
        frames = [frame(0.0, lines=[line("电话 13800138000")], v=visual())]
        ev, report = build(frames)
        dumped = json.dumps(report, ensure_ascii=False)
        back = json.loads(dumped)
        for key in ("schema_version", "tool", "generated_at", "verdict", "input", "profile",
                    "frames", "findings", "skipped_rules", "uncovered", "stats"):
            self.assertIn(key, back)
        self.assertEqual(back["schema_version"], "1.0")
        self.assertEqual(back["tool"], "spacecut-frame-check")
        self.assertEqual(back["verdict"]["exit_code"], 10)
        self.assertEqual(back["input"]["platform"], "xiaohongshu")
        self.assertEqual(back["input"]["platform_label"], "小红书")
        self.assertEqual(back["input"]["duration_timecode"], "00:09.4")
        self.assertEqual(len(back["frames"]), 1)
        self.assertEqual(back["frames"][0]["timecode"], "00:00.0")
        self.assertIn("visual", back["frames"][0])
        self.assertTrue(back["findings"][0]["hits"])
        self.assertTrue(back["uncovered"])
        self.assertEqual(back["stats"]["frames"], 1)

    def test_uncovered_lists_skipped_rules_and_gaps(self):
        frames = [frame(0.0, lines=[line("普通字幕")])]
        ev = run_eval(frames, profile=None, has_barcodes=False, has_visual=False)
        report = fc_report.build_report(
            platform="douyin", mode="ocr_json", frames=frames, evaluation=ev,
            rules_path="rules/frame_rules.json", rules_doc=default_rules(),
            profile_path="profile.json", profile=None,
        )
        text = fc_report.render_text(report)
        self.assertIn("规则 FC-WARN-ADDRESS-BAR-EXTERNAL", text)
        self.assertIn("规则 FC-ALLOW-BRAND-OWNED", text)
        self.assertIn("依赖 profile 的规则已跳过", text)
        joined = " ".join(report["uncovered"])
        self.assertIn("barcodes", joined)
        self.assertIn("visual", joined)

    def test_build_with_video_mode_sampling(self):
        frames = [frame(i * 0.5, lines=[], v=visual()) for i in range(4)]
        ev = run_eval(frames)
        report = fc_report.build_report(
            platform="wechat-channels", mode="video", frames=frames, evaluation=ev,
            video="/tmp/demo.mp4", video_meta={"duration": 2.0, "width": 1080, "height": 608, "fps": 30.0},
            sampling={"bucket": 3.0, "edge_seconds": 15.0, "edge_fps": 2.0, "duration": 2.0},
            rules_path="rules/frame_rules.json", rules_doc=default_rules(),
            profile_path="profile.json", profile=None, frames_dir="/tmp/run/frames", elapsed=0.5,
        )
        text = fc_report.render_text(report)
        self.assertIn("视频抽帧检测", text)
        self.assertIn("共 4 帧，分桶 3.0 秒，首尾各 15.0 秒加密到 2.0 fps", text)
        self.assertIn("帧文件: 保留在 /tmp/run/frames", text)
        self.assertEqual(report["input"]["platform_label"], "微信视频号")
        self.assertTrue(report["input"]["frames_kept"])

    def test_report_never_mentions_forbidden_words(self):
        ev, report = build([frame(0.0, lines=[line("访问 a.com 立即下载")])])
        text = fc_report.render_text(report)
        # 外部项目相关字样不允许出现在报告里（转义写法避免源码里出现这些词）
        for word in ("\u53c2\u8003", "\u501f\u9274", "\u81f4\u8c22"):
            self.assertNotIn(word, text)

    def test_timecode_helpers(self):
        self.assertEqual(fc_engine.fmt_timecode(125.04), "02:05.0")
        self.assertEqual(fc_engine.fmt_timecode(9.37), "00:09.4")


if __name__ == "__main__":
    unittest.main()
