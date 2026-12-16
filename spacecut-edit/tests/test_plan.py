#!/usr/bin/env python3
"""方案测试：合并剪切、autoCuts 编号、风险分层、字幕提示、已剪跳过、清空风险。"""

from __future__ import annotations

import unittest

from helpers import P, W, base_project, cleanup_dir, seq_phrase, tmp_dir, write_project

import ed_model
import ed_plan


def build_case(phrases, duration=10.0, speed=2.0, cuts=None, auto_cuts=None, from_words=True, splits=None, cues=None):
    root = tmp_dir()
    project = base_project(duration=duration, speed=speed, cuts=cuts, auto_cuts=auto_cuts,
                           from_words=from_words, splits=splits, cues=cues)
    pdir = write_project(root, project, {"version": 2, "duration": duration, "phrases": phrases})
    proj = ed_model.load_project(str(pdir))
    rules = ed_model.load_rules()
    words, _ = ed_model.load_words(proj.dir, rules)
    return root, proj, words, rules


class MixedLowRiskCase(unittest.TestCase):
    def setUp(self):
        phrases = [
            P(0.0, 1.2, [W(0.0, "嗯"), W(0.6, "我们"), W(0.9, "开始", "。")], "p1"),
            P(2.0, 3.2, [W(2.1, "我们"), W(2.4, "开始"), W(2.7, "吧", "。")], "p2"),
            P(5.0, 6.0, [W(5.0, "我"), W(5.2, "我"), W(5.4, "们")], "p3"),
        ]
        self.root, self.proj, self.words, self.rules = build_case(
            phrases,
            duration=10.0,
            speed=2.0,
            cuts=[{"start": 3.5, "end": 3.8}],
            auto_cuts=[
                {"id": "c1", "kind": "repeat", "ranges": [{"start": 3.5, "end": 3.8}], "text": "旧", "reason": "旧记录", "applied": True},
                {"id": "s2", "kind": "silence", "ranges": [{"start": 3.5, "end": 3.8}], "text": "旧", "reason": "旧记录", "applied": True},
            ],
            from_words=True,
            splits=[1.6],
        )

    def tearDown(self):
        cleanup_dir(self.root)

    def test_all_changes_and_merged_cuts(self):
        plan = ed_plan.build_plan(self.proj, self.words, self.rules)
        self.assertEqual(plan["schema"], ed_plan.PLAN_SCHEMA)
        self.assertEqual(len(plan["changes"]), 6)
        self.assertEqual(plan["risk_summary"]["low"], 6)
        self.assertEqual(plan["risk_summary"]["high"], 0)
        self.assertTrue(plan["can_apply_without_high_risk_flag"])

        # 新编号从已有最大编号续上：c2、c3；s3 到 s6
        ids = [ch["id"] for ch in plan["changes"]]
        self.assertEqual(sorted(i for i in ids if i.startswith("c")), ["c2", "c3"])
        self.assertEqual(sorted(i for i in ids if i.startswith("s")), ["s3", "s4", "s5", "s6"])
        self.assertEqual([a["id"] for a in plan["auto_cuts_to_add"]], ids)

        # 有部分被已有剪切覆盖的静音：只补未剪部分
        partial = [ch for ch in plan["changes"] if ch.get("partially_cut")]
        self.assertEqual(len(partial), 1)
        self.assertEqual(len(partial[0]["new_ranges"]), 2)
        self.assertAlmostEqual(partial[0]["new_ranges"][0]["start"], 3.35, places=3)
        self.assertAlmostEqual(partial[0]["new_ranges"][0]["end"], 3.5, places=3)
        self.assertAlmostEqual(partial[0]["new_ranges"][1]["start"], 3.8, places=3)
        self.assertAlmostEqual(partial[0]["new_ranges"][1]["end"], 4.88, places=3)

        # merged_cuts 已排序合并，与 TimeMap 重算一致
        merged = plan["merged_cuts"]
        self.assertTrue(ed_model.is_canonical_cuts(merged, 10.0))
        tm = ed_model.build_time_map(merged, 10.0, 2.0)
        self.assertAlmostEqual(plan["expected"]["edited_duration"], round(tm.edited_duration, 3), places=2)
        self.assertAlmostEqual(plan["expected"]["output_duration"], round(tm.output_duration, 3), places=2)
        self.assertLess(plan["expected"]["output_duration"], plan["base"]["output_duration"])

        # 落在剪切内的分割点被列出
        self.assertEqual(plan["splits_to_remove"], [1.6])

        # 逐条方案有文件、字段、改动前、改动后、影响
        for ch in plan["changes"]:
            rv = ch["review"]
            self.assertEqual(rv["file"], "project.json")
            self.assertEqual(rv["field"], "cuts")
            for key in ("before", "after", "impact"):
                self.assertTrue(rv[key])
            self.assertEqual(ch["kind"] in ("silence", "filler", "repeat"), True)

        # 字幕来自逐字稿：会重排，没有字幕警告
        self.assertTrue(plan["subtitles"]["auto_refresh"])
        self.assertNotIn("不会自动重排", plan["subtitles"]["notice"])
        self.assertEqual(plan["warnings"], [])

        # 方案编号稳定
        plan2 = ed_plan.build_plan(self.proj, self.words, self.rules)
        self.assertEqual(plan["plan_id"], plan2["plan_id"])

    def test_kinds_filter_accepts_candidate_type_and_spacecut_kind(self):
        plan = ed_plan.build_plan(self.proj, self.words, self.rules, kinds=["filler"])
        self.assertEqual(len(plan["changes"]), 1)
        self.assertEqual(plan["changes"][0]["type"], "filler")
        self.assertEqual(plan["changes"][0]["id"], "c2")

        plan = ed_plan.build_plan(self.proj, self.words, self.rules, kinds=["repeat"])
        types = [ch["type"] for ch in plan["changes"]]
        self.assertEqual(types, ["stutter"])
        self.assertEqual(plan["changes"][0]["id"], "c2")

        plan = ed_plan.build_plan(self.proj, self.words, self.rules, kinds=["silence"])
        self.assertEqual(len(plan["changes"]), 4)
        self.assertTrue(all(ch["kind"] == "silence" for ch in plan["changes"]))

    def test_only_filter(self):
        plan = ed_plan.build_plan(self.proj, self.words, self.rules, only="high")
        self.assertEqual(plan["changes"], [])
        self.assertTrue(any("没有新的可删除候选" in w for w in plan["warnings"]))
        plan = ed_plan.build_plan(self.proj, self.words, self.rules, only="low")
        self.assertEqual(len(plan["changes"]), 6)


class HighRiskCase(unittest.TestCase):
    def setUp(self):
        phrases = [
            P(0.0, 1.2, [W(0.0, "我"), W(0.2, "们"), W(0.4, "开"), W(0.6, "始"), W(0.8, "吧", "。")], "p1"),
            P(1.5, 3.0, [W(1.6, "我"), W(1.8, "们"), W(2.0, "开"), W(2.2, "始"), W(2.4, "吧")], "p2"),
        ]
        self.root, self.proj, self.words, self.rules = build_case(
            phrases, duration=4.0, speed=1.0, from_words=False,
            cues=[{"id": "bbbbbbbb", "start": 0.0, "end": 1.0, "text": "手动字幕"}],
        )

    def tearDown(self):
        cleanup_dir(self.root)

    def test_high_risk_marked_and_subtitle_notice(self):
        plan = ed_plan.build_plan(self.proj, self.words, self.rules, kinds=["rephrase"])
        self.assertEqual(len(plan["changes"]), 1)
        ch = plan["changes"][0]
        self.assertEqual(ch["type"], "rephrase")
        self.assertEqual(ch["risk"], "high")
        self.assertEqual(ch["kind"], "repeat")
        self.assertEqual(plan["risk_summary"]["high"], 1)
        self.assertEqual(len(plan["risk_summary"]["high_items"]), 1)
        self.assertFalse(plan["can_apply_without_high_risk_flag"])
        # 手动字幕工程必须提示字幕不会自动重排
        self.assertFalse(plan["subtitles"]["fromWords"])
        self.assertFalse(plan["subtitles"]["auto_refresh"])
        self.assertIn("不会自动重排", plan["subtitles"]["notice"])
        self.assertTrue(any("不会自动重排" in w for w in plan["warnings"]))
        self.assertTrue(any("--allow-high-risk" in w for w in plan["warnings"]))
        self.assertIn("不会自动重排", ch["review"]["impact"])

    def test_only_high_and_low(self):
        self.assertEqual(len(ed_plan.build_plan(self.proj, self.words, self.rules, only="high")["changes"]) >= 1, True)
        low = ed_plan.build_plan(self.proj, self.words, self.rules, only="low")
        self.assertFalse(any(ch["risk"] == "high" for ch in low["changes"]))

    def test_keep_first_marks_direction(self):
        plan = ed_plan.build_plan(self.proj, self.words, self.rules, kinds=["rephrase"], keep_first=True)
        self.assertTrue(plan["options"]["keep_first"])
        self.assertEqual(len(plan["changes"]), 1)
        self.assertGreater(plan["changes"][0]["start"], 1.4)


class AlreadyCutCase(unittest.TestCase):
    def setUp(self):
        phrases = [P(0.0, 1.0, [W(0.0, "嗯"), W(0.5, "我们")])]
        self.root, self.proj, self.words, self.rules = build_case(
            phrases, duration=2.0, speed=1.0, cuts=[{"start": 0.0, "end": 0.3}],
        )

    def tearDown(self):
        cleanup_dir(self.root)

    def test_candidate_already_in_cuts_is_skipped(self):
        plan = ed_plan.build_plan(self.proj, self.words, self.rules, kinds=["filler"])
        self.assertEqual(plan["changes"], [])
        self.assertEqual(len(plan["skipped"]), 1)
        self.assertIn("已在剪切中", plan["skipped"][0]["reason"])
        self.assertEqual(plan["merged_cuts"], [{"start": 0.0, "end": 0.3}])
        self.assertAlmostEqual(plan["expected"]["output_duration"], plan["base"]["output_duration"])


class ClearAllRiskCase(unittest.TestCase):
    def test_clear_all_risk_flagged(self):
        phrases = [P(1.5, 1.75, [W(1.5, "嗯"), W(1.7, "好")])]
        root, proj, words, rules = build_case(
            phrases, duration=1.75, speed=1.0, cuts=[{"start": 0.0, "end": 1.5}],
            from_words=True,
        )
        try:
            plan = ed_plan.build_plan(proj, words, rules, kinds=["filler"])
            self.assertEqual(len(plan["changes"]), 1)
            self.assertEqual(plan["merged_cuts"], [])
            self.assertTrue(plan["clear_all_risk"])
            self.assertTrue(any("清空 cuts" in w for w in plan["warnings"]))
        finally:
            cleanup_dir(root)


if __name__ == "__main__":
    unittest.main()
