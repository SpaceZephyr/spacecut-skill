#!/usr/bin/env python3
"""质量门测试：全屏层与点缀层的规则、错误码、退出码映射与报告格式。"""

from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import helpers as H
import br_model as M
import br_plan as P
from br_check import check_plan, format_check_report, load_plan


def codes(result: dict, key: str = "errors") -> set[str]:
    return {x["code"] for x in result[key]}


class CheckCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_root = Path(tempfile.mkdtemp(prefix="br-check-"))
        cls.stub = H.make_stub_fail(cls.tmp_root)
        cls.rules = M.load_rules()
        p_short = H.make_project(cls.tmp_root / "short")
        cls.short_plan = P.build_plan(project_dir=str(p_short), platform="xiaohongshu", layer="cover", spacecut_bin=str(cls.stub))
        p_long = H.make_project(cls.tmp_root / "long", duration=55.0, cues=H.long_cues())
        cls.long_plan = P.build_plan(project_dir=str(p_long), platform="bilibili", layer="cover", spacecut_bin=str(cls.stub))
        cls.overlay_plan = P.build_plan(project_dir=str(p_long), platform="bilibili", layer="overlay", spacecut_bin=str(cls.stub))
        p_ovshort = H.make_project(cls.tmp_root / "ovshort")
        cls.overlay_short = P.build_plan(project_dir=str(p_ovshort), platform="xiaohongshu", layer="overlay", spacecut_bin=str(cls.stub))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp_root, ignore_errors=True)

    def cover(self) -> dict:
        return copy.deepcopy(self.long_plan)

    def overlay(self) -> dict:
        return copy.deepcopy(self.overlay_plan)

    def check(self, plan: dict) -> dict:
        return check_plan(plan, self.rules)


class CoverCheckTests(CheckCase):
    def test_good_plan_passes(self) -> None:
        res = self.check(self.cover())
        self.assertEqual(res["exit_code"], 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])
        self.assertEqual(res["stats"]["beats_count"], 3)
        self.assertEqual(res["stats"]["anti_ppt_ratio"], 1.0)
        self.assertEqual(res["thresholds"]["hold_min_s"], 3.0)

    def test_short_plan_warns_beats_count(self) -> None:
        res = self.check(copy.deepcopy(self.short_plan))
        self.assertEqual(res["exit_code"], 10)
        self.assertTrue(res["ok"])
        self.assertIn("beats_count", codes(res, "warnings"))

    def test_emoji_and_dash_rejected(self) -> None:
        p = self.cover()
        p["beats"][0]["title"] = "标题里有🚀"
        res = self.check(p)
        self.assertEqual(res["exit_code"], 20)
        self.assertIn("emoji", codes(res))
        p2 = self.cover()
        p2["beats_code"] = p2["beats_code"] + "\n// 注释——破折号"
        res2 = self.check(p2)
        self.assertIn("dash", codes(res2))
        p3 = self.cover()
        p3["motion_thesis"]["sentence"] = p3["motion_thesis"]["sentence"] + "🚀"
        self.assertIn("emoji", codes(self.check(p3)))

    def test_code_required_and_mismatch(self) -> None:
        p = self.cover()
        p["beats_code"] = ""
        res = self.check(p)
        self.assertIn("code_missing", codes(res))
        p2 = self.cover()
        p2["write_spec"]["beats_code"] = p2["beats_code"] + "\n// 注释"
        res2 = self.check(p2)
        self.assertEqual(res2["exit_code"], 10)
        self.assertIn("code_mismatch", codes(res2, "warnings"))

    def test_code_beat_missing(self) -> None:
        p = self.cover()
        p["beats_code"] = p["beats_code"].replace('id: "b1"', 'id: "x1"')
        p["write_spec"]["beats_code"] = p["beats_code"]
        res = self.check(p)
        self.assertIn("code_beat_missing", codes(res))

    def test_thesis_rules(self) -> None:
        p = self.cover()
        p["motion_thesis"] = {"sentence": "", "metaphor": ""}
        self.assertIn("thesis_missing", codes(self.check(p)))
        p2 = self.cover()
        p2["motion_thesis"] = {"sentence": "太短", "metaphor": "管道"}
        self.assertIn("thesis_short", codes(self.check(p2)))
        p3 = self.cover()
        p3["motion_thesis"] = {"sentence": "靠「管道」把零散东西全部接通起来", "metaphor": "管道"}
        res3 = self.check(p3)
        self.assertIn("thesis_shape", codes(res3, "warnings"))
        self.assertEqual(res3["exit_code"], 10)

    def test_beat_id_and_time_rules(self) -> None:
        p = self.cover()
        p["beats"][0]["id"] = "1bad"
        self.assertIn("beat_id", codes(self.check(p)))
        p2 = self.cover()
        p2["beats"][1]["id"] = p2["beats"][0]["id"]
        self.assertIn("beat_id_dup", codes(self.check(p2)))
        p3 = self.cover()
        p3["beats"][0]["start_s"] = -1.0
        self.assertIn("beat_time", codes(self.check(p3)))
        p4 = self.cover()
        p4["beats"][0]["dur_s"] = 0
        self.assertIn("beat_time", codes(self.check(p4)))
        p5 = self.cover()
        p5["beats"][0]["end_s"] = p5["beats"][0]["start_s"] + p5["beats"][0]["dur_s"] + 2.0
        self.assertIn("beat_time", codes(self.check(p5)))
        p6 = self.cover()
        p6["beats"][-1]["start_s"] = 50.0
        p6["beats"][-1]["end_s"] = 80.0
        p6["beats"][-1]["dur_s"] = 30.0
        self.assertIn("beat_bounds", codes(self.check(p6)))

    def test_overlap_and_gap(self) -> None:
        p = self.cover()
        p["beats"][1]["start_s"] = p["beats"][0]["end_s"] - 1.0
        p["beats"][1]["end_s"] = p["beats"][1]["start_s"] + p["beats"][1]["dur_s"]
        self.assertIn("beat_overlap", codes(self.check(p)))
        p2 = self.cover()
        p2["beats"][1]["start_s"] = round(p2["beats"][0]["end_s"] + 0.1, 1)
        p2["beats"][1]["end_s"] = round(p2["beats"][1]["start_s"] + p2["beats"][1]["dur_s"], 1)
        self.assertIn("beat_gap", codes(self.check(p2)))

    def test_hold_short_and_action_after_end(self) -> None:
        p = self.cover()
        b = p["beats"][0]
        b["content_end_s"] = round(b["end_s"] - 1.0, 2)
        self.assertIn("hold_short", codes(self.check(p)))
        p2 = self.cover()
        b2 = p2["beats"][0]
        b2["content_end_s"] = round(b2["end_s"] + 1.0, 2)
        self.assertIn("action_after_end", codes(self.check(p2)))
        p3 = self.cover()
        b3 = p3["beats"][0]
        b3["content_end_s"] = round(b3["start_s"] - 2.0, 2)
        self.assertIn("hold_action_before", codes(self.check(p3)))

    def test_hold_falls_back_to_elements(self) -> None:
        p = self.cover()
        b = p["beats"][0]
        b.pop("content_end_s")
        b.pop("last_action_s")
        res = self.check(p)
        self.assertNotIn("hold_unknown", codes(res, "warnings"))
        # 把元素时间全部推到段尾附近，按元素时长重算后应触发 hold_short
        p2 = self.cover()
        b2 = p2["beats"][0]
        b2.pop("content_end_s")
        b2.pop("last_action_s")
        for el in b2["elements"]:
            el["t"] = f"@{b2['end_s'] - 0.2:.1f}"
            el["duration_s"] = 1.0
        self.assertIn("hold_short", codes(self.check(p2)))
        p3 = self.cover()
        b3 = p3["beats"][0]
        b3.pop("content_end_s")
        b3.pop("last_action_s")
        b3.pop("elements")
        res3 = self.check(p3)
        self.assertIn("hold_unknown", codes(res3, "warnings"))
        self.assertIn("elements_missing", codes(res3, "warnings"))

    def test_structure_checks(self) -> None:
        p = self.cover()
        p["beats"][0]["mover_span_px"] = 100
        res = self.check(p)
        self.assertIn("mover_small", codes(res))
        p2 = self.cover()
        p2["beats"][0]["mover_ratio"] = 0.05
        self.assertIn("mover_small", codes(self.check(p2)))
        p3 = self.cover()
        p3["beats"][0]["text_chars"] = 61
        self.assertIn("text_heavy", codes(self.check(p3)))
        p4 = self.cover()
        p4["beats"][0]["element_count"] = 2
        self.assertIn("few_elements", codes(self.check(p4)))
        p5 = self.cover()
        p5["beats"][0]["element_count"] = 8
        self.assertIn("many_elements", codes(self.check(p5), "warnings"))
        p6 = self.cover()
        p6["beats"][0]["title"] = "很" * 19
        self.assertIn("title_long", codes(self.check(p6)))
        p7 = self.cover()
        p7["platform"] = "xiaohongshu"
        p7["beats"][0]["title"] = "很" * 15
        self.assertIn("title_platform", codes(self.check(p7), "warnings"))

    def test_text_only_beat(self) -> None:
        p = self.cover()
        p["beats"][0]["elements"] = [{"fn": "text", "kind": "text", "text": "只有字", "text_chars": 3}]
        p["beats"][0]["element_count"] = 1
        res = self.check(p)
        self.assertIn("text_only", codes(res))
        self.assertIn("few_elements", codes(res))

    def test_anti_ppt_gate(self) -> None:
        p = self.cover()
        for b in p["beats"]:
            b["motion_kind"] = "fade"
            b["state_change"] = False
            b["motion_effects"] = ["fade"]
        res = self.check(p)
        self.assertEqual(res["exit_code"], 20)
        self.assertIn("anti_ppt", codes(res))
        self.assertIn("passive_beats", codes(res, "warnings"))
        self.assertEqual(res["stats"]["anti_ppt_eligible"], 0)
        # 两段合格一段被动：2/3 低于 80%
        p2 = self.cover()
        p2["beats"][0]["motion_kind"] = "slide"
        p2["beats"][0]["state_change"] = False
        res2 = self.check(p2)
        self.assertIn("anti_ppt", codes(res2))
        # 3/4 合格达到 75% 仍低于 80%，四段里一段被动
        p4 = self.cover()
        p4["beats"][0]["motion_kind"] = "slide"
        p4["beats"][0]["state_change"] = False
        p4["beats"].append(copy.deepcopy(p4["beats"][1]))
        p4["beats"][-1]["id"] = "b4"
        p4["beats"][-1]["start_s"] = 50.0
        p4["beats"][-1]["end_s"] = 54.0
        p4["beats"][-1]["dur_s"] = 4.0
        p4["beats"][-1]["title"] = "标题"
        p4["beats_code"] = p4["beats_code"] + '\n// id: "b4"\n'
        p4["write_spec"]["beats_code"] = p4["beats_code"]
        p4["beats"][-1]["content_end_s"] = 50.0
        p4["beats"][-1]["hold_s"] = 4.55
        res4 = self.check(p4)
        self.assertGreaterEqual(res4["stats"]["anti_ppt_ratio"], 0.75)
        self.assertIn("anti_ppt", codes(res4))

    def test_beat_align(self) -> None:
        p = self.cover()
        b = p["beats"][0]
        b["start_s"] = 1.0
        b["end_s"] = round(1.0 + b["dur_s"], 1)
        res = self.check(p)
        self.assertIn("beat_align", codes(res))

    def test_spec_and_platform_errors(self) -> None:
        p = self.cover()
        p["write_spec"]["theme"] = "mg-cards"
        res = self.check(p)
        self.assertIn("theme", codes(res))
        p2 = self.cover()
        p2["write_spec"]["layer"] = "overlay"
        self.assertIn("write_spec_layer", codes(self.check(p2)))
        p3 = self.cover()
        p3["platform"] = "myspace"
        self.assertIn("platform", codes(self.check(p3)))
        p4 = self.cover()
        p4["layer"] = "other"
        self.assertIn("layer", codes(self.check(p4)))
        p5 = self.cover()
        p5["beats"] = []
        self.assertIn("beats_empty", codes(self.check(p5)))
        p6 = self.cover()
        p6["write_spec"]["refSources"] = [{"id": "r1", "kind": "ftp", "value": "x"}]
        self.assertIn("write_spec.refSources[0].kind", codes(self.check(p6)))

    def test_transcript_missing_warning(self) -> None:
        p = self.cover()
        p["transcript_cues"] = []
        res = self.check(p)
        self.assertIn("transcript_missing", codes(res, "warnings"))
        self.assertEqual(res["exit_code"], 10)

    def test_report_format(self) -> None:
        res = self.check(self.cover())
        report = format_check_report(res)
        self.assertIn("质量门检查结果", report)
        self.assertIn("结论: 通过", report)
        self.assertIn("Anti-PPT", report)
        p = self.cover()
        p["beats"][0]["title"] = "🚀"
        report2 = format_check_report(self.check(p))
        self.assertIn("结论: 未通过", report2)
        self.assertIn("[错误]", report2)
        self.assertIn("emoji", report2)


class OverlayCheckTests(CheckCase):
    def test_overlay_good_plans(self) -> None:
        res = self.check(self.overlay())
        self.assertEqual(res["exit_code"], 0, msg=str(res["errors"]) + str(res["warnings"]))
        self.assertEqual(res["stats"]["beats_count"], len(self.overlay()["beats"]))
        self.assertIn("overlay_per_minute", res["stats"])
        res2 = self.check(copy.deepcopy(self.overlay_short))
        self.assertEqual(res2["exit_code"], 0, msg=str(res2["errors"]) + str(res2["warnings"]))

    def _beat(self, plan: dict, form: str) -> dict:
        for b in plan["beats"]:
            if b["form"] == form:
                return b
        # 没有该形式时，复制一段改成目标形式（保留 *_s 之外的必填字段）
        src = plan["beats"][0]
        b = copy.deepcopy(src)
        b["form"] = form
        b["form_fields"] = {}
        b["id"] = "ox-" + form
        plan["beats"].append(b)
        plan["beats_code"] = plan["beats_code"] + f'\n// id: "{b["id"]}"\n'
        plan["write_spec"]["beats_code"] = plan["beats_code"]
        return b

    def test_headline_rules(self) -> None:
        p = self.overlay()
        b = self._beat(p, "headline")
        b["form_fields"] = {"lines": ["很长很长很长很长很长的一行字"], "hl": ["不存在"]}
        res = self.check(p)
        self.assertIn("headline_line_len", codes(res))
        self.assertIn("headline_hl_missing", codes(res))
        p2 = self.overlay()
        b2 = self._beat(p2, "headline")
        b2["form_fields"] = {"lines": ["一", "二", "三", "四"]}
        self.assertIn("headline_lines", codes(self.check(p2)))
        p3 = self.overlay()
        b3 = self._beat(p3, "headline")
        b3["form_fields"] = {"lines": [], }
        self.assertIn("headline_lines", codes(self.check(p3)))
        p4 = self.overlay()
        b4 = self._beat(p4, "headline")
        b4["form_fields"] = {"lines": ["关键的一步"], "hl": ["关键", "一步", "的"]}
        self.assertIn("headline_hl_count", codes(self.check(p4), "warnings"))
        p5 = self.overlay()
        b5 = self._beat(p5, "headline")
        b5["form_fields"] = {"lines": ["关键的一步"]}
        b5["text"] = ""
        self.assertNotIn("headline_hl", codes(self.check(p5)))

    def test_chip_sticker_icons_rules(self) -> None:
        p = self.overlay()
        b = self._beat(p, "chip")
        b["form_fields"] = {"text": "超过十个字的顶部标签内容"}
        self.assertIn("chip_len", codes(self.check(p)))
        p2 = self.overlay()
        b2 = self._beat(p2, "chip")
        b2["form_fields"] = {"text": "两字", "step": 1}
        self.assertIn("chip_progress", codes(self.check(p2)))
        p3 = self.overlay()
        b3 = self._beat(p3, "chip")
        b3["form_fields"] = {"text": "两字", "step": 3, "of": 2}
        self.assertIn("chip_progress", codes(self.check(p3)))
        p4 = self.overlay()
        b4 = self._beat(p4, "icons")
        b4["form_fields"] = {"icons": ["star"]}
        self.assertIn("icons_count", codes(self.check(p4)))
        p5 = self.overlay()
        b5 = self._beat(p5, "icons")
        b5["form_fields"] = {"icons": ["star", "不存在的图标"]}
        self.assertIn("icons_name", codes(self.check(p5)))
        p6 = self.overlay()
        b6 = self._beat(p6, "sticker")
        b6["form_fields"] = {"text": "超过八个字的贴纸文字啊", "sub": "副标题"}
        self.assertIn("sticker_len", codes(self.check(p6)))
        p7 = self.overlay()
        b7 = self._beat(p7, "sticker")
        b7["form_fields"] = {"text": "贴纸", "sub": "副" * 17}
        self.assertIn("sticker_sub_len", codes(self.check(p7), "warnings"))
        p8 = self.overlay()
        p8["beats"][0]["form"] = "banner"
        self.assertIn("overlay_form", codes(self.check(p8)))

    def test_overlay_duration_and_repeat(self) -> None:
        p = self.overlay()
        p["beats"][0]["dur_s"] = 1.0
        p["beats"][0]["end_s"] = round(p["beats"][0]["start_s"] + 1.0, 1)
        self.assertIn("overlay_dur", codes(self.check(p)))
        p2 = self.overlay()
        p2["beats"][0]["dur_s"] = 5.5
        p2["beats"][0]["end_s"] = round(p2["beats"][0]["start_s"] + 5.5, 1)
        if p2["beats"][0]["end_s"] < p2["beats"][1]["start_s"] - 0.2:
            self.assertIn("overlay_dur", codes(self.check(p2)))
        p3 = self.overlay()
        for b in p3["beats"]:
            b["form"] = "headline"
            b["form_fields"] = {"lines": ["关键一步"], "hl": ["关键"]}
        p3["allowed_forms"] = []
        res = self.check(p3)
        self.assertIn("overlay_form_repeat", codes(res))

    def test_overlay_disallowed_and_busy(self) -> None:
        p = self.overlay()
        forms = sorted({b["form"] for b in p["beats"]})
        keep = forms[0]
        p["allowed_forms"] = [keep]
        res = self.check(p)
        self.assertIn("overlay_form_disallowed", codes(res))
        p2 = self.overlay()
        b = p2["beats"][0]
        p2["busy_intervals"] = [[b["start_s"] - 0.5, b["end_s"] + 0.5]]
        self.assertIn("overlay_busy", codes(self.check(p2)))

    def test_overlay_rate_warning(self) -> None:
        p = self.overlay()
        # 取两种不同形式各一段，55 秒只有 2 处，低于每分钟 4 处
        picked = []
        seen = set()
        for b in p["beats"]:
            if b["form"] not in seen:
                seen.add(b["form"])
                picked.append(copy.deepcopy(b))
            if len(picked) == 2:
                break
        self.assertEqual(len(picked), 2)
        p["beats"] = picked
        res = self.check(p)
        self.assertEqual(res["errors"], [])
        self.assertIn("overlay_rate", codes(res, "warnings"))
        self.assertEqual(res["exit_code"], 10)

    def test_overlay_without_duration_rate(self) -> None:
        res = self.check(copy.deepcopy(self.overlay_short))
        self.assertNotIn("overlay_per_minute", res["stats"])


class LoadPlanTests(unittest.TestCase):
    def test_load_plan_errors(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="br-load-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        from br_model import InputError
        with self.assertRaises(InputError):
            load_plan(tmp / "没有.json")
        bad = tmp / "bad.json"
        bad.write_text("{坏的", encoding="utf-8")
        with self.assertRaises(InputError):
            load_plan(bad)
        arr = tmp / "arr.json"
        arr.write_text("[]", encoding="utf-8")
        with self.assertRaises(InputError):
            load_plan(arr)
        good = tmp / "good.json"
        good.write_text('{"layer": "cover"}', encoding="utf-8")
        self.assertEqual(load_plan(good), {"layer": "cover"})


if __name__ == "__main__":
    unittest.main()
