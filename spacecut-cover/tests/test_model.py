import copy
import unittest

import helpers
import cv_model


class CatalogTests(unittest.TestCase):
    def test_templates_and_fonts_catalog(self):
        tpls = cv_model.list_templates()
        self.assertEqual(len(tpls), 20)
        self.assertEqual(len(cv_model.TEMPLATE_IDS), 20)
        self.assertEqual(len(set(cv_model.TEMPLATE_IDS)), 20)
        counts = {}
        for t in tpls:
            counts[t["group"]] = counts.get(t["group"], 0) + 1
            self.assertTrue(t["name"])
            self.assertTrue(t["suitable"])
        self.assertEqual(counts, {"干货": 5, "观点": 5, "科技": 5, "生活": 5})
        self.assertEqual(sorted(cv_model.TEMPLATE_IDS), sorted([
            "variety", "number", "label", "steps", "marker",
            "sandwich", "why", "magazine", "quote", "news",
            "neon", "gradient", "solid", "terminal", "versus",
            "vlog", "handwrite", "sticker", "vertical", "y2k",
        ]))
        fonts = cv_model.list_fonts()
        self.assertEqual(len(fonts), 8)
        self.assertEqual(sorted(f["id"] for f in fonts),
                         sorted(["hei", "smiley", "butter", "happy", "brush", "song", "script", "mono"]))
        for t in cv_model.TEMPLATES:
            self.assertIn("style", t["main"])
            self.assertIn("style", t["sub"])
            self.assertEqual(len(t["main"]["style"]), len(cv_model.COVER_STYLE_KEYS))


class BasicHelpersTests(unittest.TestCase):
    def test_count_copy_chars(self):
        self.assertEqual(cv_model.count_copy_chars("三步搞定口播封面！"), 8)
        self.assertEqual(cv_model.count_copy_chars("AI 剪辑 3 步"), 6)
        self.assertEqual(cv_model.count_copy_chars("  "), 0)

    def test_deterministic_id_format_and_stability(self):
        a = cv_model.deterministic_text_id(100, "剪视频别再熬夜", 0.5, 0.2)
        b = cv_model.deterministic_text_id(100, "剪视频别再熬夜", 0.5, 0.2)
        c = cv_model.deterministic_text_id(100, "换一个标题", 0.5, 0.2)
        self.assertRegex(a, r"^t[0-9a-f]{6}$")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        d = cv_model.deterministic_text_id(100, "剪视频别再熬夜", 0.5, 0.2, {a})
        self.assertRegex(d, r"^t[0-9a-f]{6}$")
        self.assertNotEqual(a, d)

    def test_canvas_info_aspects(self):
        rules = helpers.rules()
        p = {"canvas": {"aspect": "3:4"}, "media": {"screenWidth": 1920, "screenHeight": 1080}}
        ci = cv_model.canvas_info(p, rules)
        self.assertAlmostEqual(ci["ratio"], 0.75)
        self.assertEqual(ci["pixels"], [1620, 2160])
        p["canvas"]["aspect"] = "9:16"
        self.assertAlmostEqual(cv_model.canvas_info(p, rules)["ratio"], 0.5625)
        p["canvas"]["aspect"] = "16:9"
        p["media"]["screenWidth"] = 2560
        ci = cv_model.canvas_info(p, rules)
        self.assertAlmostEqual(ci["ratio"], 16 / 9)
        self.assertEqual(ci["pixels"], [2560, 1440])
        p["canvas"]["aspect"] = "16:9"
        p["media"]["screenWidth"] = 1920
        self.assertEqual(cv_model.canvas_info(p, rules)["pixels"], [1920, 1080])

    def test_canvas_info_source_and_crop(self):
        rules = helpers.rules()
        p = {"canvas": {"aspect": "source"}, "media": {"screenWidth": 1000, "screenHeight": 500}}
        ci = cv_model.canvas_info(p, rules)
        self.assertTrue(ci["source"])
        self.assertAlmostEqual(ci["ratio"], 2.0)
        p["canvas"]["crop"] = {"x": 0, "y": 0, "w": 0.5, "h": 1.0}
        ci = cv_model.canvas_info(p, rules)
        self.assertAlmostEqual(ci["ratio"], 1.0)
        # 结合裁剪后短边小于 1080，SpaceCut 会把画布放大到短边 1080
        self.assertEqual(ci["pixels"], [1080, 1080])


class FittedTests(unittest.TestCase):
    def test_fitted_matches_spacecut_formula_vertical_to_taller(self):
        texts = [
            {"slot": 100, "cx": 0.5, "cy": 0.2, "align": "center", "text": "a"},
            {"slot": 101, "cx": 0.5, "cy": 0.8, "align": "center", "text": "b"},
        ]
        out, changes = cv_model.fitted_texts(texts, 0.75, 0.5625)
        # 0.75 的短边为宽：w=1,h=1.3333；0.5625 的短边为宽：w=1,h=1.7778
        self.assertAlmostEqual(out[0]["cy"], 0.15, places=4)
        self.assertAlmostEqual(out[1]["cy"], 0.85, places=4)
        self.assertAlmostEqual(out[0]["cx"], 0.5, places=4)
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0]["before"]["cy"], 0.2)
        self.assertEqual(changes[0]["after"]["cy"], 0.15)
        self.assertEqual(texts[0]["cy"], 0.2)  # 不改原对象

    def test_fitted_width_change_and_alignment(self):
        texts = [
            {"slot": 100, "cx": 0.1, "cy": 0.5, "align": "left", "text": "a"},
            {"slot": 101, "cx": 0.9, "cy": 0.5, "align": "right", "text": "b"},
            {"slot": 102, "cx": 0.2, "cy": 0.5, "align": "center", "text": "c"},
        ]
        out, changes = cv_model.fitted_texts(texts, 0.75, 1.6)
        # from box w=1, to box w=1.6
        self.assertAlmostEqual(out[0]["cx"], 0.0625, places=4)
        self.assertAlmostEqual(out[1]["cx"], 1 - (1 - 0.9) / 1.6, places=4)
        self.assertAlmostEqual(out[2]["cx"], 0.125, places=4)
        self.assertEqual(len(changes), 3)

    def test_fitted_noop_when_close(self):
        texts = [{"slot": 100, "cx": 0.3, "cy": 0.3, "align": "center", "text": "a"}]
        out, changes = cv_model.fitted_texts(texts, 0.75, 0.752)
        self.assertEqual(changes, [])
        self.assertEqual(out[0]["cx"], 0.3)


def make_valid_cover():
    return {
        "time": 5.0,
        "image": "",
        "ratio": 0.75,
        "template": "variety",
        "texts": [{
            "id": "t1a2b3c",
            "slot": 100,
            "edited": True,
            "text": "剪视频别再熬夜",
            "font": "hei",
            "size": 0.18,
            "maxW": 0.76,
            "cx": 0.5,
            "cy": 0.2,
            "align": "center",
            "angle": -3.0,
            "spacing": 0.0,
            "vertical": False,
            "style": cv_model.style("#FFFFFF", stroke=("#151515", 0.08), shadow=0.4),
        }],
        "shade": "bottom",
        "border": "",
    }


class ValidateCoverTests(unittest.TestCase):
    def setUp(self):
        self.rules = helpers.rules()
        self.project = {"duration": 20.0, "cuts": [], "media": {"screenWidth": 1920, "screenHeight": 1080},
                        "canvas": {"aspect": "3:4"}}

    def errors(self, cover, project=None):
        issues = cv_model.validate_cover(cover, self.rules, project if project is not None else self.project)
        return [x for x in issues if x["severity"] == "error"], issues

    def test_valid_cover_passes(self):
        errs, issues = self.errors(make_valid_cover())
        self.assertEqual(errs, [])
        self.assertEqual(cv_model.exit_level(issues), 0)

    def test_required_and_unknown_fields(self):
        c = make_valid_cover()
        del c["template"]
        c["extra"] = 1
        errs, _ = self.errors(c)
        self.assertTrue(any("缺少 cover 字段" in e["message"] for e in errs))
        self.assertTrue(any("未知 cover 字段" in e["message"] for e in errs))

    def test_template_font_align_plate_shade_validation(self):
        c = make_valid_cover()
        c["template"] = "nope"
        c["shade"] = "left"
        c["texts"][0]["font"] = "comic"
        c["texts"][0]["align"] = "justify"
        c["texts"][0]["style"]["plate"] = "circle"
        errs, _ = self.errors(c)
        msgs = "\n".join(e["message"] for e in errs)
        self.assertIn("未知模板 id", msgs)
        self.assertIn("shade 只能是空", msgs)
        self.assertIn("字体不在 8 个可选字体里", msgs)
        self.assertIn("align 只能是 center", msgs)
        self.assertIn("plate 取值只能是", msgs)

    def test_numeric_ranges(self):
        cases = [
            ("size", 0.01, "0.02 到 1"), ("size", 1.2, "0.02 到 1"),
            ("maxW", 0.04, "0.05 到 2"), ("maxW", 2.5, "0.05 到 2"),
            ("cx", -0.6, "-0.5 到 1.5"), ("cy", 1.6, "-0.5 到 1.5"),
            ("angle", 181, "-180 到 180"), ("spacing", 1.2, "-0.3 到 1"),
        ]
        for field, value, hint in cases:
            c = make_valid_cover()
            c["texts"][0][field] = value
            errs, _ = self.errors(c)
            self.assertTrue(any(hint in e["message"] for e in errs), (field, value, errs))
        c = make_valid_cover()
        c["texts"][0]["style"]["shadow"] = 1.5
        errs, _ = self.errors(c)
        self.assertTrue(any("shadow" in e["path"] for e in errs))
        c = make_valid_cover()
        c["texts"][0]["style"]["strokeW"] = -0.2
        errs, _ = self.errors(c)
        self.assertTrue(any("strokeW" in e["path"] for e in errs))

    def test_id_slot_and_text_validation(self):
        c = make_valid_cover()
        c["texts"][0]["id"] = "bad-id"
        errs, _ = self.errors(c)
        self.assertTrue(any(".id" in e["path"] for e in errs))
        c = make_valid_cover()
        c["texts"][0]["slot"] = 3
        errs, _ = self.errors(c)
        self.assertTrue(any("slot 从 100 起" in e["message"] for e in errs))
        c = make_valid_cover()
        c["texts"][0]["text"] = "   "
        errs, _ = self.errors(c)
        self.assertTrue(any("text 不能为空" in e["message"] for e in errs))
        c = make_valid_cover()
        dup = copy.deepcopy(c["texts"][0])
        c["texts"].append(dup)
        errs, _ = self.errors(c)
        self.assertTrue(any("id 重复" in e["message"] for e in errs))

    def test_colors_and_image_safety(self):
        for field in ("color", "stroke", "glow"):
            c = make_valid_cover()
            c["texts"][0]["style"][field] = "white"
            errs, _ = self.errors(c)
            self.assertTrue(any(field in e["path"] for e in errs), field)
        c = make_valid_cover()
        c["border"] = "#12"
        errs, _ = self.errors(c)
        self.assertTrue(any("border" in e["path"] for e in errs))
        for bad in ("/abs/a.png", "../a.png", "media/../../a.png"):
            c = make_valid_cover()
            c["image"] = bad
            errs, _ = self.errors(c)
            self.assertTrue(any("相对路径" in e["message"] for e in errs), bad)
        c = make_valid_cover()
        c["image"] = "media/cover.png"
        errs, _ = self.errors(c)
        self.assertEqual(errs, [])

    def test_time_ratio_and_warnings(self):
        c = make_valid_cover()
        c["time"] = 25.0
        errs, _ = self.errors(c)
        self.assertTrue(any("超过工程总时长" in e["message"] for e in errs))
        c = make_valid_cover()
        c["time"] = -1
        errs, _ = self.errors(c)
        self.assertTrue(any("不能小于 0" in e["message"] for e in errs))
        # 落在剪切区间是提醒，不是错误
        project = dict(self.project, cuts=[{"start": 4.0, "end": 6.0}])
        c = make_valid_cover()
        c["time"] = 5.0
        errs, issues = self.errors(c, project)
        self.assertEqual(errs, [])
        self.assertEqual(cv_model.exit_level(issues), 10)
        self.assertTrue(any("落在被剪掉的区间" in x["message"] for x in issues if x["severity"] == "warning"))
        # ratio 和画布不一致是必须修
        c = make_valid_cover()
        c["ratio"] = 1.0
        errs, _ = self.errors(c)
        self.assertTrue(any("与画布比例" in e["message"] for e in errs))
        # 字号过小或角度过大的提醒
        c = make_valid_cover()
        c["texts"][0]["size"] = 0.03
        errs, issues = self.errors(c)
        self.assertEqual(errs, [])
        self.assertEqual(cv_model.exit_level(issues), 10)

    def test_blocks_count_warning_and_error(self):
        c = make_valid_cover()
        base = c["texts"][0]
        for i in range(1, 6):
            t = copy.deepcopy(base)
            t["id"] = "t0000{:02d}".format(i)
            t["slot"] = 100 + i
            c["texts"].append(t)
        errs, issues = self.errors(c)
        self.assertEqual(errs, [])
        self.assertEqual(cv_model.exit_level(issues), 10)
        for i in range(6, 10):
            t = copy.deepcopy(base)
            t["id"] = "t0000{:02d}".format(i)
            t["slot"] = 100 + i
            c["texts"].append(t)
        errs, _ = self.errors(c)
        self.assertTrue(any("字块超过" in e["message"] for e in errs))


if __name__ == "__main__":
    unittest.main()
