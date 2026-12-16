import json
import tempfile
import unittest
from pathlib import Path

import helpers
import cv_model
import cv_plan
import cv_timemap


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.rules = helpers.rules()
        self.project_dir = helpers.make_project(self.tmp, name="plan-demo", duration=20.0,
                                                cuts=[{"start": 2.0, "end": 4.0}], speed=1.0, aspect="3:4")
        self.project = json.loads((self.project_dir / "project.json").read_text(encoding="utf-8"))

    def gen(self, **kwargs):
        params = dict(platform_id="xiaohongshu", title="剪视频别再熬夜", subtitle="三步搞定口播封面")
        params.update(kwargs)
        return cv_plan.generate_plan(self.project_dir, self.project, self.rules, **params)

    def test_basic_plan_structure_and_cover(self):
        plan, issues = self.gen()
        self.assertEqual(plan["schema"], "spacecut-cover-plan/1")
        self.assertEqual(cv_model.exit_level(issues), 0, issues)
        cover = plan["cover"]
        errs = [x for x in cv_model.validate_cover(cover, self.rules, self.project) if x["severity"] == "error"]
        self.assertEqual(errs, [])
        self.assertIn(cover["template"], cv_model.TEMPLATE_IDS)
        self.assertIn(plan["design"]["font"], cv_model.FONT_IDS)
        self.assertEqual(len(cover["texts"]), 2)
        self.assertEqual([t["slot"] for t in cover["texts"]], [100, 101])
        for t in cover["texts"]:
            self.assertRegex(t["id"], r"^t[0-9a-f]{6}$")
            self.assertTrue(t["edited"])
            self.assertGreaterEqual(t["size"], 0.02)
            self.assertLessEqual(t["size"], 1.0)
        self.assertEqual(cover["ratio"], 0.75)
        self.assertEqual(plan["platform"]["size"], [1080, 1440])
        self.assertEqual(plan["copy"]["title_chars"], 7)
        self.assertEqual(plan["copy"]["title_line_count"], 1)
        self.assertEqual(plan["copy"]["subtitle_chars"], 8)
        self.assertEqual(plan["project"]["canvas_aspect"], "3:4")
        # 方案里包含文件、字段、改动前、改动后、影响
        for ch in plan["changes"]:
            self.assertEqual(ch["file"], "project.json")
            self.assertTrue(ch["field"].startswith("cover"))
            for k in ("before", "after", "impact"):
                self.assertIn(k, ch)
        self.assertEqual(plan["changes"][0]["field"], "cover")
        # 预览时间换算
        tm = cv_timemap.TimeMap(self.project)
        self.assertAlmostEqual(plan["preview"]["output_time"], round(tm.source_to_output(cover["time"]), 3))
        self.assertIn("--frame", plan["preview"]["frame_command"])
        self.assertTrue(plan["apply"]["requires_confirm"])

    def test_deterministic_cover_and_idempotent_ids(self):
        p1, _ = self.gen()
        p2, _ = self.gen()
        self.assertEqual(p1["cover"], p2["cover"])
        self.assertEqual(p1["apply"]["command"], p2["apply"]["command"])

    def test_templates_vary_across_titles_but_stay_in_family(self):
        titles = [
            "为什么你的封面没人点", "别再乱剪口播视频了", "其实九成人做封面都做错了",
            "这个观点慢但值得坚持", "一句金句改变我的习惯", "重磅新版本真的来了",
            "这个观点我不同意很久", "普通人做封面也有机会", "现在的观点变了",
            "做内容的人该知道这个真相",
        ]
        chosen = set()
        for title in titles:
            plan, _ = self.gen(title=title, subtitle=None)
            chosen.add(plan["design"]["template"])
            self.assertEqual(plan["design"]["group"], "观点")
        self.assertGreaterEqual(len(chosen), 2, chosen)
        self.assertTrue(chosen.issubset({"sandwich", "why", "magazine", "quote", "news"}))

    def test_explicit_title_lines_and_copy_errors(self):
        plan, issues = self.gen(title="剪视频|别再熬夜", subtitle=None)
        self.assertEqual(plan["copy"]["title_lines"], ["剪视频", "别再熬夜"])
        self.assertEqual(plan["copy"]["title_line_count"], 2)
        self.assertEqual(cv_model.exit_level(issues), 0)
        # 太短
        plan, issues = self.gen(title="太短了", subtitle=None)
        self.assertEqual(cv_model.exit_level(issues), 20)
        self.assertTrue(any("少于下限" in x["message"] for x in issues))
        # 太长
        plan, issues = self.gen(title="这是一个明显超过十四个字上限的封面标题", subtitle=None)
        self.assertEqual(cv_model.exit_level(issues), 20)
        self.assertTrue(any("超过上限" in x["message"] for x in issues))
        # 超过三行
        plan, issues = self.gen(title="第一行|第二行|第三行|第四行", subtitle=None)
        self.assertEqual(cv_model.exit_level(issues), 20)
        # 副标题超过 22 字
        plan, issues = self.gen(subtitle="这是一个明显超过二十二个字上限的副标题文案内容")
        self.assertEqual(cv_model.exit_level(issues), 20)
        self.assertTrue(any("副标题" in x["message"] for x in issues))

    def test_derive_title_and_subtitle_from_script(self):
        script = "三步学会剪辑封面，新手也能做出来。第二步加字更简单，记得留白。"
        plan, issues = self.gen(title=None, subtitle=None, script=script)
        self.assertGreaterEqual(plan["copy"]["title_chars"], 6)
        self.assertLessEqual(plan["copy"]["title_chars"], 14)
        self.assertIn("提炼", plan["copy"]["source"])
        self.assertTrue(plan["copy"]["subtitle"])
        self.assertLessEqual(plan["copy"]["subtitle_chars"], 22)
        self.assertEqual(cv_model.exit_level(issues), 0, issues)

    def test_script_with_title_gives_subtitle(self):
        plan, issues = self.gen(title="剪视频别再熬夜", subtitle=None,
                                script="三步搞定口播封面，新手也能学会。")
        self.assertTrue(plan["copy"]["subtitle"])
        self.assertLessEqual(plan["copy"]["subtitle_chars"], 22)
        self.assertEqual(cv_model.exit_level(issues), 0, issues)

    def test_platform_ratios(self):
        cases = [
            ("xiaohongshu", None, "3:4", [1080, 1440], 0.75),
            ("douyin", "9:16", "9:16", [1080, 1920], 0.5625),
            ("wechat-channels", "3:4", "3:4", [1080, 1440], 0.75),
            ("bilibili", None, "16:10", [1280, 800], 1.6),
            ("youtube", None, "16:9", [1280, 720], 16 / 9),
            ("wechat-official", None, "2.35:1", [1175, 500], 2.35),
        ]
        for pid, ratio, ratio_id, size, value in cases:
            plan, _ = self.gen(platform_id=pid, ratio=ratio, title="剪视频别再熬夜", subtitle="三步搞定口播封面")
            self.assertEqual(plan["platform"]["ratio_id"], ratio_id)
            self.assertEqual(plan["platform"]["size"], size)
            self.assertAlmostEqual(plan["platform"]["ratio"], value, places=4)
        with self.assertRaises(cv_model.InputError):
            self.gen(platform_id="bilibili", ratio="3:4")
        with self.assertRaises(cv_model.InputError):
            self.gen(platform_id="nope")
        with self.assertRaises(cv_model.InputError):
            self.gen(template_id="nope")
        with self.assertRaises(cv_model.InputError):
            self.gen(font_id="comic")

    def test_canvas_ratio_mismatch_fits_texts(self):
        # 工程是 9:16，平台选小红书 3:4
        proj_dir = helpers.make_project(self.tmp, name="tall", aspect="9:16")
        proj = json.loads((proj_dir / "project.json").read_text(encoding="utf-8"))
        plan, issues = cv_plan.generate_plan(proj_dir, proj, self.rules, "xiaohongshu",
                                             title="剪视频别再熬夜", subtitle="三步搞定口播封面")
        self.assertIsNotNone(plan["ratio_adjustment"])
        ra = plan["ratio_adjustment"]
        self.assertAlmostEqual(ra["from_ratio"], 0.75)
        self.assertAlmostEqual(ra["to_ratio"], 0.5625)
        self.assertGreater(ra["moved_count"], 0)
        self.assertEqual(plan["cover"]["ratio"], 0.5625)
        self.assertTrue(any("不一致" in x["message"] for x in issues))
        self.assertEqual(cv_model.exit_level(issues), 10)
        # 换算结果与 fitted_texts 一致
        p2, _ = cv_plan.generate_plan(proj_dir, proj, self.rules, "xiaohongshu",
                                      title="剪视频别再熬夜", subtitle="三步搞定口播封面")
        self.assertEqual(p2["cover"], plan["cover"])

    def test_explicit_time_and_cut_warning(self):
        plan, issues = self.gen(time_value=7.5)
        self.assertEqual(plan["cover"]["time"], 7.5)
        self.assertAlmostEqual(plan["preview"]["output_time"], 5.5)
        self.assertEqual(cv_model.exit_level(issues), 0)
        plan, issues = self.gen(time_value=3.0)
        self.assertEqual(plan["cover"]["time"], 3.0)
        self.assertEqual(cv_model.exit_level(issues), 10)
        self.assertTrue(any("剪掉" in x["message"] or "剪切" in x["message"] for x in issues))
        with self.assertRaises(cv_model.InputError):
            self.gen(time_value=-1)
        with self.assertRaises(cv_model.InputError):
            self.gen(time_value=999)

    def test_font_override_applies_to_all_blocks(self):
        plan, issues = self.gen(font_id="song")
        for t in plan["cover"]["texts"]:
            self.assertEqual(t["font"], "song")
        self.assertEqual(plan["design"]["font"], "song")
        self.assertEqual(cv_model.exit_level(issues), 0)

    def test_layout_respects_safe_margins_for_all_templates_and_ratios(self):
        titles = ["剪视频别再熬夜", "三步学会|口播封面"]
        ratios = [
            ("xiaohongshu", None, 0.75, "3:4", (1920, 1080)),
            ("douyin", "9:16", 0.5625, "9:16", (1080, 1920)),
            ("bilibili", None, 1.6, "source", (1600, 1000)),
            ("youtube", None, 16 / 9, "16:9", (1920, 1080)),
            ("wechat-official", None, 2.35, "source", (2350, 1000)),
        ]
        for tpl in cv_model.TEMPLATES:
            for pid, ratio, rvalue, aspect, dims in ratios:
                for title in titles:
                    # 用匹配该比例的工程画布，避免拟合干扰 10% 边距检查
                    proj = {"duration": 20.0, "cuts": [], "speed": 1.0,
                            "canvas": {"aspect": aspect},
                            "media": {"screenWidth": dims[0], "screenHeight": dims[1]}}
                    plan, issues = cv_plan.generate_plan(
                        self.tmp, proj, self.rules, pid, ratio=ratio, title=title,
                        subtitle="三步搞定口播封面", template_id=tpl["id"])
                    errors = [x for x in issues if x["severity"] == "error"]
                    self.assertEqual(errors, [], (tpl["id"], pid, title, errors))
                    self.assertIsNone(plan["ratio_adjustment"], (tpl["id"], pid, title))
                    for t in plan["cover"]["texts"]:
                        w, h, shrink = cv_plan.measure_block(
                            t["text"], t["size"], t["maxW"], rvalue,
                            bool(t["vertical"]), t["spacing"])
                        if t["align"] == "left":
                            x0, x1 = t["cx"], t["cx"] + w
                        elif t["align"] == "right":
                            x0, x1 = t["cx"] - w, t["cx"]
                        else:
                            x0, x1 = t["cx"] - w / 2, t["cx"] + w / 2
                        y0, y1 = t["cy"] - h / 2, t["cy"] + h / 2
                        self.assertGreaterEqual(min(x0, 1 - x1), 0.099,
                                                (tpl["id"], pid, title, t["slot"], x0, x1, t))
                        self.assertGreaterEqual(min(y0, 1 - y1), 0.099,
                                                (tpl["id"], pid, title, t["slot"], y0, y1, t))

    def test_format_plan_is_human_readable(self):
        plan, _ = self.gen()
        text = cv_plan.format_plan(plan)
        self.assertIn("SpaceCut 封面方案（未写入工程）", text)
        self.assertIn("改动清单", text)
        self.assertIn("改动前", text)
        self.assertIn("改动后", text)
        self.assertIn("影响", text)
        self.assertIn("--confirm", text)
        self.assertIn("主标题: 7 字", text)
        for bad in ("\u2014", "\u2013", "\u53c2\u8003", "\u501f\u9274", "\u81f4\u8c22"):
            self.assertNotIn(bad, text)


if __name__ == "__main__":
    unittest.main()
