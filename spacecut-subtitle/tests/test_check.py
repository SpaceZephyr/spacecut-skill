#!/usr/bin/env python3
"""质量检查与校对模块单元测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sub_check as C
import sub_segment as G


class TestCheckCues(unittest.TestCase):
    def test_clean_cues_pass(self):
        cues = [G.Cue(0.0, 1.5, "今天天气很好"), G.Cue(1.6, 3.0, "我们出去玩")]
        issues = C.check_cues(cues)
        self.assertEqual(issues, [])
        self.assertEqual(C.summarize(issues), (0, 0))

    def test_overlap_and_gap(self):
        cues = [G.Cue(0.0, 2.0, "第一条"), G.Cue(1.5, 3.0, "第二条"), G.Cue(3.02, 4.0, "第三条")]
        issues = C.check_cues(cues)
        codes = [i.code for i in issues]
        self.assertIn("overlap", codes)
        self.assertIn("gap_small", codes)
        overlap = [i for i in issues if i.code == "overlap"][0]
        self.assertEqual(overlap.severity, "error")
        self.assertEqual(overlap.index, 2)
        self.assertIn("00:00:02.000", overlap.problem)
        self.assertIn("重叠", overlap.problem)

    def test_bad_times_and_empty_text(self):
        cues = [G.Cue(-0.5, 0.2, ""), G.Cue(1.0, 1.0, "好")]
        issues = C.check_cues(cues)
        codes = [i.code for i in issues]
        self.assertIn("negative_start", codes)
        self.assertIn("empty_text", codes)
        self.assertIn("bad_duration", codes)

    def test_cps_and_length_and_duration_warnings(self):
        cues = [
            G.Cue(0.0, 0.5, "这句话非常非常长而且说得特别快"),
            G.Cue(6.0, 12.0, "太长了"),
        ]
        issues = C.check_cues(cues, cps_limit=9.0, max_chars=10.0)
        codes = [i.code for i in issues]
        self.assertIn("too_short", codes)
        self.assertIn("too_many_chars", codes)
        self.assertIn("cps_high", codes)
        self.assertIn("too_long", codes)
        for i in issues:
            self.assertTrue(i.suggestion)

    def test_spaces_punct_digits_pairs(self):
        cues = [
            G.Cue(0.0, 1.5, " 你好 世界，"),
            G.Cue(1.6, 3.0, "你好，，世界"),
            G.Cue(3.1, 4.5, "第１２３名（未闭合"),
            G.Cue(4.6, 6.0, "换行\n文字"),
        ]
        issues = C.check_cues(cues)
        codes = {i.code for i in issues}
        for expected in ("edge_space", "cjk_space", "trailing_punct", "repeated_punct", "fullwidth_digit", "unmatched_pair", "newline"):
            self.assertIn(expected, codes)

    def test_beyond_duration(self):
        issues = C.check_cues([G.Cue(0.0, 5.0, "你好")], duration=3.0)
        self.assertIn("beyond_duration", [i.code for i in issues])

    def test_vertical_safe_area_info(self):
        cues = [G.Cue(0.0, 1.5, "你好")]
        issues = C.check_cues(cues, vertical=True, position="bottom")
        info = [i for i in issues if i.code == "vertical_safe_area"]
        self.assertEqual(len(info), 1)
        self.assertEqual(info[0].severity, "info")
        self.assertEqual(C.summarize(issues), (0, 0))
        self.assertEqual(C.count_infos(issues), 1)
        self.assertEqual(
            [i for i in C.check_cues(cues, vertical=True, position="top") if i.code == "vertical_safe_area"],
            [],
        )

    def test_report_text_chinese(self):
        cues = [G.Cue(0.0, 1.5, "第一句。"), G.Cue(1.5, 3.0, "第二句")]
        issues = C.check_cues(cues)
        report = C.format_report({"时间源": "测试"}, issues, cps_limit=9.0, max_chars=16.0)
        self.assertIn("字幕质量报告", report)
        self.assertIn("问题：", report)
        self.assertIn("建议：", report)
        self.assertIn("汇总：错误", report)


class TestProofreading(unittest.TestCase):
    def test_parse_cn_number_and_conversion(self):
        self.assertEqual(C.parse_cn_number("八十七"), 87.0)
        self.assertEqual(C.parse_cn_number("十"), 10.0)
        self.assertEqual(C.parse_cn_number("一百零五"), 105.0)
        self.assertEqual(C.parse_cn_number("三点五"), 3.5)
        self.assertIsNone(C.parse_cn_number("abc"))
        self.assertEqual(C.convert_spoken_percentages("百分之八十七的用户"), "87%的用户")
        self.assertEqual(C.convert_spoken_percentages("百分之三点五"), "3.5%")
        self.assertEqual(C.convert_spoken_percentages("百分之一百"), "100%")
        self.assertEqual(C.convert_spoken_percentages("保持不变"), "保持不变")

    def test_normalize_numbers_in_cues_and_words(self):
        cues = [G.Cue(0.0, 1.0, "约百分之八十七。")]
        out, changes = C.normalize_numbers_in_cues(cues)
        self.assertEqual(out[0].text, "约87%。")
        self.assertEqual(changes[0]["before"], "约百分之八十七。")
        words = [G.Word(text="百分之八十七", start=0.0, end=1.0)]
        w2, wchanges = C.normalize_numbers_in_words(words)
        self.assertEqual(w2[0].text, "87%")
        self.assertEqual(len(wchanges), 1)

    def test_homophone_issues_without_silent_rewrite(self):
        cues = [
            G.Cue(0.0, 1.5, "这个帐号做的很好"),
            G.Cue(1.6, 3.0, "在次确认一下作视频的方法"),
            G.Cue(3.1, 4.5, "他慢慢的说"),
        ]
        before = [c.text for c in cues]
        issues = C.check_proofreading(cues, [])
        self.assertEqual([c.text for c in cues], before)
        problems = " ".join(i.problem for i in issues if i.code == "homophone_review")
        self.assertIn("账号", problems)
        self.assertIn("做得很", problems)
        self.assertIn("再次", problems)
        self.assertIn("做视频", problems)
        self.assertIn("慢慢地说", problems)
        for i in issues:
            self.assertIn("不要静默改写原意", i.suggestion)

    def test_glossary_variants_and_number_style(self):
        with tempfile.TemporaryDirectory() as td:
            gp = Path(td) / "glossary.json"
            gp.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "entries": [
                            {"term": "SpaceCut", "aliases": ["spacecut", "space cut"], "note": "产品名"},
                            {"term": "Qoder", "aliases": ["qoder"]},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            entries = C.load_glossary(gp)
            self.assertEqual(len(entries), 2)
        cues = [
            G.Cue(0.0, 2.0, "用 spacecut 和 SpaceCut 以及 SPACE CUT"),
            G.Cue(2.1, 4.0, "百分之八十七的人用 87% 表示"),
        ]
        issues = C.check_proofreading(cues, entries)
        term_issues = [i for i in issues if i.code == "term_variant"]
        self.assertTrue(any("SpaceCut" in i.problem for i in term_issues))
        self.assertTrue(any(i.code == "number_style_mixed" for i in issues))
        self.assertTrue(any(i.code == "spoken_percent" for i in issues))

    def test_load_glossary_format_variants(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "g.json"
            p.write_text('["SpaceCut"]', encoding="utf-8")
            entries = C.load_glossary(p)
            self.assertEqual(entries[0]["term"], "SpaceCut")
            bad = Path(td) / "bad.json"
            bad.write_text("{bad json", encoding="utf-8")
            with self.assertRaises(ValueError):
                C.load_glossary(bad)
        self.assertEqual(C.load_glossary(Path(td) / "missing.json"), [])


if __name__ == "__main__":
    unittest.main()
