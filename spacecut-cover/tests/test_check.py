import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers
import cv_check


class AnalyzeProbeTests(unittest.TestCase):
    def setUp(self):
        self.rules = helpers.rules()
        self.title = "剪视频别再熬夜"

    def run_probe(self, lines, thumb_lines, title=None, **kwargs):
        p = helpers.probe(lines=lines, thumb_lines=thumb_lines, **kwargs)
        return cv_check.analyze_probe(p, self.title if title is None else title, self.rules, "cover.png")

    def test_all_good_passes(self):
        res = self.run_probe(
            [helpers.line(self.title, 0.95, (0.15, 0.15, 0.7, 0.1)),
             helpers.line("三步搞定口播封面", 0.92, (0.15, 0.30, 0.7, 0.06))],
            [helpers.line(self.title, 0.8, (0.15, 0.15, 0.7, 0.1))],
        )
        self.assertEqual(res["exit_code"], 0, res["conclusions"])
        by_key = {c["key"]: c for c in res["conclusions"]}
        self.assertEqual(by_key["title_exact"]["level"], "pass")
        self.assertEqual(by_key["thumbnail_readable"]["level"], "pass")
        self.assertEqual(by_key["safe_margin"]["level"], "pass")
        self.assertEqual(by_key["text_amount"]["level"], "pass")
        self.assertEqual(res["metrics"]["total_chars"], 7 + 8)
        self.assertEqual(len(res["full"]["lines"]), 2)

    def test_title_one_char_diff_is_warning(self):
        res = self.run_probe(
            [helpers.line("剪视频别再熬液", 0.95, (0.15, 0.15, 0.7, 0.1))],
            [helpers.line("剪视频别再熬液", 0.6, (0.15, 0.15, 0.7, 0.1))],
        )
        self.assertEqual(res["exit_code"], 10)
        c = {x["key"]: x for x in res["conclusions"]}["title_exact"]
        self.assertEqual(c["level"], "warning")
        self.assertIn("有 1 处不同", c["detail"])
        self.assertIn("识别为「液」", c["detail"])
        self.assertFalse(res["metrics"]["title"]["matched"])
        self.assertEqual(res["metrics"]["title"]["diff"], 1)

    def test_title_traditional_variant_is_warning(self):
        res = self.run_probe(
            [helpers.line("剪视频別再熬夜", 0.95, (0.15, 0.15, 0.7, 0.1))],
            [helpers.line("剪视频別再熬夜", 0.8, (0.15, 0.15, 0.7, 0.1))],
        )
        self.assertEqual(res["exit_code"], 10)
        c = {x["key"]: x for x in res["conclusions"]}["title_exact"]
        self.assertEqual(c["level"], "warning")
        self.assertIn("预期「别」识别为「別」", c["detail"])

    def test_title_far_mismatch_is_error(self):
        res = self.run_probe(
            [helpers.line("剪视步别再敖液", 0.95, (0.15, 0.15, 0.7, 0.1))],
            [helpers.line("剪视步别再敖液", 0.6, (0.15, 0.15, 0.7, 0.1))],
        )
        self.assertEqual(res["exit_code"], 20)
        c = {x["key"]: x for x in res["conclusions"]}["title_exact"]
        self.assertEqual(c["level"], "error")
        self.assertIn("没有逐字识别出", c["detail"])
        self.assertIn("剪视步别再敖液", c["detail"])
        self.assertFalse(res["metrics"]["title"]["matched"])
        self.assertEqual(res["metrics"]["title"]["diff"], 3)

    def test_long_title_tolerates_two_diffs(self):
        title = "剪视频别再熬夜三步搞定口播封面"
        res = self.run_probe(
            [helpers.line("剪视频別再熬夜三步搞定口播封而", 0.95, (0.15, 0.15, 0.7, 0.1))],
            [helpers.line("剪视频別再熬夜三步搞定口播封而", 0.8, (0.15, 0.15, 0.7, 0.1))],
            title=title,
        )
        c = {x["key"]: x for x in res["conclusions"]}["title_exact"]
        self.assertEqual(c["level"], "warning")
        self.assertEqual(res["metrics"]["title"]["diff"], 2)
        res2 = self.run_probe(
            [helpers.line("剪视频別再熬夜三步稿定口播封而", 0.95, (0.15, 0.15, 0.7, 0.1))],
            [helpers.line("剪视频別再熬夜三步稿定口播封而", 0.8, (0.15, 0.15, 0.7, 0.1))],
            title=title,
        )
        c2 = {x["key"]: x for x in res2["conclusions"]}["title_exact"]
        self.assertEqual(c2["level"], "error")

    def test_no_text_is_error_even_for_one_char_title(self):
        res = self.run_probe([], [], title="好")
        c = {x["key"]: x for x in res["conclusions"]}["title_exact"]
        self.assertEqual(c["level"], "error")
        self.assertEqual(res["exit_code"], 20)

    def test_title_split_across_lines_still_matches(self):
        res = self.run_probe(
            [helpers.line("剪视频", 0.95, (0.15, 0.15, 0.3, 0.1)),
             helpers.line("别再熬夜", 0.94, (0.15, 0.26, 0.5, 0.1))],
            [helpers.line("剪视频别再熬夜", 0.7, (0.15, 0.15, 0.7, 0.1))],
        )
        by_key = {c["key"]: c for c in res["conclusions"]}
        self.assertEqual(by_key["title_exact"]["level"], "pass")
        self.assertEqual(by_key["thumbnail_readable"]["level"], "pass")
        self.assertEqual(res["exit_code"], 0)

    def test_thumbnail_unreadable_is_error(self):
        res = self.run_probe(
            [helpers.line(self.title, 0.95, (0.15, 0.15, 0.7, 0.1))],
            [],
        )
        c = {x["key"]: x for x in res["conclusions"]}["thumbnail_readable"]
        self.assertEqual(c["level"], "error")
        self.assertIn("没有识别到文字", c["detail"])
        self.assertEqual(res["exit_code"], 20)

    def test_thumbnail_partial_is_warning(self):
        res = self.run_probe(
            [helpers.line(self.title, 0.95, (0.15, 0.15, 0.7, 0.1))],
            [helpers.line("剪视频别再", 0.5, (0.1, 0.15, 0.8, 0.1))],
        )
        c = {x["key"]: x for x in res["conclusions"]}["thumbnail_readable"]
        self.assertEqual(c["level"], "warning")
        self.assertIn("只能认出部分主标题", c["detail"])
        self.assertEqual(res["exit_code"], 10)

    def test_margin_violation_error_and_slight_warning(self):
        res = self.run_probe(
            [helpers.line(self.title, 0.95, (0.03, 0.15, 0.7, 0.1))],
            [helpers.line(self.title, 0.7, (0.15, 0.15, 0.7, 0.1))],
        )
        c = {x["key"]: x for x in res["conclusions"]}["safe_margin"]
        self.assertEqual(c["level"], "error")
        self.assertIn("左边", c["detail"])
        self.assertEqual(res["exit_code"], 20)
        res2 = self.run_probe(
            [helpers.line(self.title, 0.95, (0.095, 0.15, 0.7, 0.1))],
            [helpers.line(self.title, 0.7, (0.15, 0.15, 0.7, 0.1))],
        )
        c2 = {x["key"]: x for x in res2["conclusions"]}["safe_margin"]
        self.assertEqual(c2["level"], "warning")
        self.assertEqual(res2["exit_code"], 10)

    def test_too_many_chars_warning_and_error(self):
        res = self.run_probe(
            [helpers.line("剪视频别再熬夜", 0.95, (0.15, 0.15, 0.7, 0.1)),
             helpers.line("三步搞定口播封面再也不用熬夜了还要记住这些细节一个都不能少", 0.9, (0.15, 0.3, 0.7, 0.06))],
            [helpers.line("剪视频别再熬夜", 0.7, (0.15, 0.15, 0.7, 0.1))],
        )
        c = {x["key"]: x for x in res["conclusions"]}["text_amount"]
        self.assertEqual(c["level"], "warning")
        self.assertEqual(res["exit_code"], 10)
        res2 = self.run_probe(
            [helpers.line("一二三四五六七八九十一二三四五六七八九十", 0.95, (0.15, 0.15, 0.7, 0.1)),
             helpers.line("甲乙丙丁戊己庚辛壬癸甲乙丙丁戊己庚辛壬癸甲乙丙丁戊己", 0.9, (0.15, 0.3, 0.7, 0.06)),
             helpers.line("子丑寅卯辰巳午未申酉", 0.9, (0.15, 0.4, 0.7, 0.06))],
            [helpers.line("剪视频别再熬夜", 0.7, (0.15, 0.15, 0.7, 0.1))],
        )
        c2 = {x["key"]: x for x in res2["conclusions"]}["text_amount"]
        self.assertEqual(c2["level"], "error")
        self.assertEqual(res2["exit_code"], 20)

    def test_no_title_provided(self):
        p = helpers.probe(
            lines=[helpers.line(self.title, 0.95, (0.15, 0.15, 0.7, 0.1))],
            thumb_lines=[helpers.line(self.title, 0.8, (0.15, 0.15, 0.7, 0.1))],
        )
        res = cv_check.analyze_probe(p, None, self.rules)
        by_key = {c["key"]: c for c in res["conclusions"]}
        self.assertEqual(by_key["title_exact"]["level"], "warning")
        self.assertEqual(by_key["thumbnail_readable"]["level"], "pass")
        self.assertEqual(res["exit_code"], 10)
        p2 = helpers.probe(lines=[], thumb_lines=[])
        res2 = cv_check.analyze_probe(p2, None, self.rules)
        self.assertEqual(res2["exit_code"], 20)

    def test_format_check_is_chinese_and_has_conclusions(self):
        res = self.run_probe(
            [helpers.line(self.title, 0.95, (0.15, 0.15, 0.7, 0.1))],
            [helpers.line(self.title, 0.8, (0.15, 0.15, 0.7, 0.1))],
        )
        text = cv_check.format_check(res)
        self.assertIn("封面可读性检查（只读，不改任何文件）", text)
        self.assertIn("整体识别", text)
        self.assertIn("缩略图识别", text)
        self.assertIn("结论:", text)
        self.assertIn("退出码: 0", text)
        for bad in ("\u2014", "\u2013", "\u53c2\u8003", "\u501f\u9274", "\u81f4\u8c22"):
            self.assertNotIn(bad, text)

    def test_analyze_sorting_is_reading_order(self):
        p = helpers.probe(
            lines=[helpers.line("第二行", 0.9, (0.1, 0.4, 0.3, 0.05)),
                   helpers.line("第一行", 0.9, (0.1, 0.1, 0.3, 0.05))],
            thumb_lines=[],
        )
        res = cv_check.analyze_probe(p, None, self.rules)
        self.assertEqual([ln["text"] for ln in res["full"]["lines"]], ["第一行", "第二行"])


class CheckCliInputTests(unittest.TestCase):
    def test_missing_image_returns_2(self):
        tool = helpers.SKILL_DIR / "scripts" / "cover_tool.py"
        with tempfile.TemporaryDirectory() as td:
            cp = subprocess.run([sys.executable, "-B", str(tool), "check", str(Path(td) / "nope.png"),
                                 "--data-dir", str(Path(td) / "data")],
                                capture_output=True, text=True)
        self.assertEqual(cp.returncode, 2)
        self.assertIn("图片不存在", cp.stderr)

    def test_no_swift_returns_3(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-c",
             "import sys; sys.path.insert(0, sys.argv[1]); "
             "import cv_check, cv_model, pathlib, tempfile; "
             "p = pathlib.Path(tempfile.mkdtemp()); img = p / 'x.png'; img.write_bytes(b'x'); "
             "tool = pathlib.Path(sys.argv[1]) / 'cover_tool.py'; "
             "import subprocess; cp = subprocess.run([sys.executable, '-B', str(tool), 'check', str(img), '--no-swift', '--data-dir', str(p / 'd')], capture_output=True, text=True); "
             "print(cp.returncode); print(cp.stderr.strip())",
             str(helpers.SCRIPTS_DIR)],
            capture_output=True, text=True)
        self.assertIn("3", proc.stdout)


if __name__ == "__main__":
    unittest.main()
