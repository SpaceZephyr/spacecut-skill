import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import script_tool  # noqa: E402


def run_cli(*args):
    stdout = io.StringIO()
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = script_tool.main(list(args))
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    return code, stdout.getvalue(), stderr.getvalue()


CLEAN_SCRIPT = """今天讲录屏口播脚本怎么写。
先定主线，再排每一秒的画面。
开头一句话，先说清观众能带走什么。
中间只放你确认过的事实和例子。
图片
一句话一行，念起来不用换气。
--
结尾告诉观众下一步做什么。
改好以后，再对着镜头完整念一遍。
"""


class TextCountingTests(unittest.TestCase):
    def test_chinese_and_punctuation(self):
        self.assertEqual(script_tool.count_spoken("你好，世界！"), 4)
        self.assertEqual(script_tool.count_spoken("  一句话一行。\n"), 5)

    def test_english_words_count_two_each(self):
        self.assertEqual(script_tool.count_spoken("Hello world"), 4)
        self.assertEqual(script_tool.count_spoken("用 SpaceCut 剪辑"), 5)
        self.assertEqual(script_tool.count_spoken("don't stop"), 4)

    def test_digits_and_placeholders(self):
        self.assertEqual(script_tool.count_spoken("2026 年"), 5)
        self.assertEqual(script_tool.count_spoken("这里需要[待补]。"), 4)
        self.assertEqual(script_tool.count_spoken("这里需要[待补：数字]。"), 4)

    def test_segments_ignore_image_cue_and_break(self):
        segments = script_tool.split_segments(CLEAN_SCRIPT)
        self.assertEqual(len(segments), 2)
        self.assertEqual([script_tool.count_spoken(item) for item in segments], [65, 26])


class EstimateCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.script = self.root / "script.txt"
        self.script.write_text(
            "今天讲录屏脚本怎么写。\n"
            "先定主心骨，再排分镜。\n"
            "图片\n"
            "最后照着分镜念一遍。\n"
            "--\n"
            "有问题就回到对应段落改。\n",
            encoding="utf-8",
        )

    def test_official_and_configured_estimates_with_segments(self):
        code, out, err = run_cli(
            "estimate", str(self.script), "--rate", "5", "--target", "8"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("字数：39 字", out)
        self.assertIn("约读秒数：9.75 秒（按 SpaceCut 规则，字数 / 4）", out)
        self.assertIn("按 5 字/秒估算：7.8 秒", out)
        self.assertIn("第 1 段：28 字，约 5.6 秒", out)
        self.assertIn("第 2 段：11 字，约 2.2 秒", out)
        self.assertIn("比目标少 0.2 秒", out)
        self.assertNotIn("图片", "".join(script_tool.split_segments(self.script.read_text(encoding="utf-8"))))

    def test_default_rate_reports_over_target(self):
        code, out, err = run_cli("estimate", str(self.script), "--target", "9")
        self.assertEqual(code, 0, err)
        self.assertIn("约读秒数：9.75 秒", out)
        self.assertIn("超出目标 0.75 秒", out)

    def test_target_match(self):
        code, out, err = run_cli("estimate", str(self.script), "--target", "9.75")
        self.assertEqual(code, 0, err)
        self.assertIn("与目标一致", out)

    def test_paragraphs_split_on_blank_lines_without_break_marker(self):
        path = self.root / "plain.md"
        path.write_text("今天讲录屏脚本怎么写。\n\n先定主线，再排每一秒的画面。\n", encoding="utf-8")
        code, out, err = run_cli("estimate", str(path))
        self.assertEqual(code, 0, err)
        self.assertIn("字数：22 字", out)
        self.assertIn("第 1 段：10 字", out)
        self.assertIn("第 2 段：12 字", out)

    def test_invalid_options_and_missing_file(self):
        code, _, err = run_cli("estimate", str(self.script), "--rate", "0")
        self.assertEqual(code, 2)
        self.assertIn("--rate", err)
        code, _, err = run_cli("estimate", str(self.root / "missing.txt"))
        self.assertEqual(code, 2)
        self.assertIn("找不到口播稿", err)


class LintRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bad_lines = [
            "今天讲录屏脚本怎么写。",
            "首先，我们要讲一个非常重要的并且能帮你节省很多时间的工具。",
            "它更快、更稳、更省心。",
            "它帮你省时间，帮你少出错，帮你理清思路。",
            "这不是简单的工具，而是完整的流程。",
            "这里补充一下（这其实是备注说明）。",
            "在当今这个时代，人人都要学会整理素材。",
            "这是一个能帮你把所有录屏素材自动整理成字幕并直接导出的工具。",
            "先把每句话的时间算清楚。再把每个镜头的画面写出来。",
            "就这样。",
            "今天讲这一件事" + chr(0x1F600) + "，先把重点说清楚。",
            "今天讲这件事" + chr(0x2014) * 2 + "先把重点说清楚。",
            "此外，我们还要检查画面和字幕。",
            "这不仅是一个工具，而且是一个完整的流程。",
            "综上，先把脚本写顺，再考虑画面效果。",
            "这意味着你每次都要从头检查一遍。",
            "值得注意的是，开头两句必须直接说重点。",
        ]
        self.bad_file = self.root / "bad.txt"
        self.bad_file.write_text("\n".join(self.bad_lines) + "\n", encoding="utf-8")

    def test_clean_script_has_no_issues(self):
        path = self.root / "clean.txt"
        path.write_text(CLEAN_SCRIPT, encoding="utf-8")
        code, out, err = run_cli("lint", str(path))
        self.assertEqual(code, 0, out + err)
        self.assertIn("没有发现问题。", out)
        self.assertIn("每句 8 到 25 字（默认）", out)

    def test_clean_json_output(self):
        path = self.root / "clean.txt"
        path.write_text(CLEAN_SCRIPT, encoding="utf-8")
        code, out, err = run_cli("lint", str(path), "--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["issue_count"], 0)
        self.assertEqual(payload["issues"], [])
        self.assertFalse(payload["style"]["used"])
        self.assertEqual(payload["constraints"]["min_chars"], 8)
        self.assertEqual(payload["constraints"]["max_chars"], 25)

    def test_bad_draft_reports_each_rule_with_line_numbers(self):
        code, out, err = run_cli("lint", str(self.bad_file), "--json")
        self.assertEqual(code, 10, err)
        payload = json.loads(out)
        labels_by_line = {}
        for issue in payload["issues"]:
            labels_by_line.setdefault(issue["line"], set()).add(issue["label"])
            self.assertTrue(issue["suggestion"])
            self.assertTrue(issue["message"])

        self.assertNotIn(1, labels_by_line)
        self.assertTrue({"句长超限", "书面连接词", "过长定语"} <= labels_by_line[2])
        self.assertIn("排比三连", labels_by_line[3])
        self.assertIn("排比三连", labels_by_line[4])
        self.assertIn("不是而是句式", labels_by_line[5])
        self.assertIn("括号补充", labels_by_line[6])
        self.assertIn("套话", labels_by_line[7])
        self.assertTrue({"句长超限", "过长定语"} <= labels_by_line[8])
        self.assertIn("一行多句", labels_by_line[9])
        self.assertIn("句长不足", labels_by_line[10])
        self.assertIn("emoji", labels_by_line[11])
        self.assertIn("破折号", labels_by_line[12])
        self.assertIn("书面连接词", labels_by_line[13])
        self.assertIn("书面句式", labels_by_line[14])
        self.assertIn("书面连接词", labels_by_line[15])
        self.assertIn("书面连接词", labels_by_line[16])
        self.assertIn("书面连接词", labels_by_line[17])

    def test_text_output_has_line_numbers_and_suggestions(self):
        code, out, err = run_cli("lint", str(self.bad_file))
        self.assertEqual(code, 10, err)
        self.assertIn("第 10 行 [句长不足]", out)
        self.assertIn("改法：", out)
        self.assertIn("共发现 ", out)

    def test_placeholder_does_not_inflate_sentence_length(self):
        path = self.root / "placeholder.txt"
        path.write_text("这里先留一个[待补]位置。\n", encoding="utf-8")
        code, out, err = run_cli("lint", str(path))
        self.assertEqual(code, 0, out + err)

    def test_common_instruction_wording_is_not_flagged(self):
        path = self.root / "instruction.txt"
        path.write_text("再次点击导出按钮，检查字幕是否对齐。\n", encoding="utf-8")
        code, out, err = run_cli("lint", str(path))
        self.assertEqual(code, 0, out + err)
        self.assertIn("没有发现问题", out)

    def test_missing_script_returns_two(self):
        code, _, err = run_cli("lint", str(self.root / "nope.txt"))
        self.assertEqual(code, 2)
        self.assertIn("找不到口播稿", err)


class StyleConstraintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_style_range_overrides_default_bounds(self):
        style = self.root / "风格.md"
        style.write_text("一句话一行，每句 10 到 20 个字。\n", encoding="utf-8")
        script = self.root / "script.txt"
        script.write_text(
            "这一句刚好八个字。\n这一句话写得实在是太长了已经超过了二十个字。\n",
            encoding="utf-8",
        )

        code, out, err = run_cli("lint", str(script))
        self.assertEqual(code, 0, out + err)

        code, out, err = run_cli("lint", str(script), "--style", str(style), "--json")
        self.assertEqual(code, 10, err)
        payload = json.loads(out)
        self.assertTrue(payload["style"]["used"])
        self.assertEqual(payload["constraints"]["min_chars"], 10)
        self.assertEqual(payload["constraints"]["max_chars"], 20)
        labels = {(issue["line"], issue["label"]) for issue in payload["issues"]}
        self.assertIn((1, "句长不足"), labels)
        self.assertIn((2, "句长超限"), labels)

    def test_style_can_allow_shorter_sentences(self):
        style = self.root / "短句.md"
        style.write_text("一句话一行，每句 4 到 12 个字。\n", encoding="utf-8")
        script = self.root / "short.txt"
        script.write_text("先看时间。\n", encoding="utf-8")

        code, out, err = run_cli("lint", str(script))
        self.assertEqual(code, 10, err)
        self.assertIn("句长不足", out)

        code, out, err = run_cli("lint", str(script), "--style", str(style))
        self.assertEqual(code, 0, out + err)
        self.assertIn("每句 4 到 12 字（来自", out)

    def test_style_at_most_form(self):
        style = self.root / "上限.md"
        style.write_text("每句最多 10 个字。\n", encoding="utf-8")
        code, out, err = run_cli("lint", str(self.root / "missing.txt"), "--style", str(style))
        self.assertEqual(code, 2)

        script = self.root / "script.txt"
        script.write_text("这一句话现在一共写了十一个字。\n", encoding="utf-8")
        code, out, err = run_cli("lint", str(script), "--style", str(style), "--json")
        self.assertEqual(code, 10, err)
        payload = json.loads(out)
        self.assertEqual(payload["constraints"]["max_chars"], 10)
        self.assertEqual(payload["constraints"]["min_chars"], 8)

    def test_missing_style_falls_back_to_defaults(self):
        script = self.root / "script.txt"
        script.write_text(CLEAN_SCRIPT, encoding="utf-8")
        code, out, err = run_cli(
            "lint", str(script), "--style", str(self.root / "不存在.md")
        )
        self.assertEqual(code, 0, err)
        self.assertIn("风格文件不存在", out)
        self.assertIn("使用默认约束", out)
        self.assertIn("没有发现问题", out)

    def test_style_without_numbers_falls_back_to_defaults(self):
        style = self.root / "无数字.md"
        style.write_text("用大白话，别写书面词。\n", encoding="utf-8")
        script = self.root / "script.txt"
        script.write_text(CLEAN_SCRIPT, encoding="utf-8")
        code, out, err = run_cli("lint", str(script), "--style", str(style), "--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertFalse(payload["style"]["used"])
        self.assertIn("未在风格文件中找到", payload["style"]["note"])
        self.assertEqual(payload["constraints"]["min_chars"], 8)
        self.assertEqual(payload["constraints"]["max_chars"], 25)


if __name__ == "__main__":
    unittest.main()
