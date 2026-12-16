#!/usr/bin/env python3
"""断句模块单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sub_segment as G
import sub_sources as S


def make_words(items):
    return [G.Word(text=t, start=s, end=e, punct=p) for (t, s, e, p) in items]


class TestSegmentRules(unittest.TestCase):
    def test_weighted_len(self):
        self.assertAlmostEqual(G.weighted_len("你好"), 2.0)
        self.assertAlmostEqual(G.weighted_len("Space"), 2.5)
        self.assertAlmostEqual(G.weighted_len("你好，ok"), 2.0 + 1.0 + 0.5 + 0.5)
        self.assertAlmostEqual(G.weighted_len("你 好"), 2.0)

    def test_hard_punct_splits_and_strips_period(self):
        words = make_words([("你好", 0.0, 0.36, "。"), ("世界", 0.5, 0.86, "？")])
        cues = G.segment_words(words)
        self.assertEqual([c.text for c in cues], ["你好", "世界？"])
        self.assertGreaterEqual(round(cues[1].start - cues[0].end, 3), 0.04)

    def test_question_and_quote_kept(self):
        self.assertEqual(G.strip_line_end("真的吗？"), "真的吗？")
        self.assertEqual(G.strip_line_end("“你好”"), "“你好”")
        self.assertEqual(G.strip_line_end("好的。"), "好的")
        self.assertEqual(G.strip_line_end("好的，"), "好的")

    def test_pause_boundary(self):
        words = make_words([("甲", 0.0, 0.18, ""), ("乙", 0.6, 0.78, "")])
        cues = G.segment_words(words)
        self.assertEqual(len(cues), 2)
        words2 = make_words([("甲", 0.0, 0.18, ""), ("乙", 0.25, 0.43, "")])
        self.assertEqual(len(G.segment_words(words2)), 1)

    def test_soft_boundary_used_when_over_max_chars(self):
        words = make_words([("一二三", 0.0, 0.54, "，"), ("四五六", 0.6, 1.14, "")])
        cues = G.segment_words(words, {"max_chars": 6})
        self.assertEqual([c.text for c in cues], ["一二三", "四五六"])

    def test_hard_boundary_always_splits(self):
        words = make_words([("第一句", 0.0, 0.54, "。"), ("第二句", 0.6, 1.14, "")])
        cues = G.segment_words(words, {"max_chars": 16})
        self.assertEqual([c.text for c in cues], ["第一句", "第二句"])

    def test_min_duration_extension_capped_by_max_extend(self):
        words = make_words([("啊", 1.0, 1.1, "")])
        cues = G.segment_words(words)
        self.assertAlmostEqual(cues[0].start, 1.0)
        self.assertAlmostEqual(cues[0].end, 1.35, places=3)

    def test_extension_does_not_cross_next_start(self):
        words = make_words([("甲", 0.0, 0.2, "。"), ("乙", 0.42, 0.8, "")])
        cues = G.segment_words(words)
        self.assertEqual(len(cues), 2)
        self.assertLessEqual(cues[0].end, cues[1].start - 0.04 + 1e-6)

    def test_min_duration_reached_when_space_allows(self):
        words = make_words([("短", 1.0, 1.5, ""), ("后面", 2.5, 2.9, "")])
        cues = G.segment_words(words)
        self.assertAlmostEqual(cues[0].end, 1.7, places=3)

    def test_max_duration_splits(self):
        words = []
        t = 0.0
        for i in range(30):
            words.append(G.Word(text="字", start=t, end=t + 0.25))
            t += 0.25
        cues = G.segment_words(words, {"max_duration": 5.0, "max_chars": 100})
        self.assertGreater(len(cues), 1)
        for c in cues:
            self.assertLessEqual(c.end - c.start, 5.0 + 1e-6)
            self.assertGreater(c.end, c.start)

    def test_no_overlap_and_min_gap(self):
        words = make_words([("甲", 0.0, 0.2, "。"), ("乙", 0.2, 0.4, "。"), ("丙", 0.4, 0.6, "")])
        cues = G.segment_words(words)
        for i in range(1, len(cues)):
            self.assertGreaterEqual(cues[i].start - cues[i - 1].end, 0.04 - 1e-6)

    def test_fullwidth_digits_normalized(self):
        words = make_words([("第１２３", 0.0, 0.5, "")])
        cues = G.segment_words(words)
        self.assertEqual(cues[0].text, "第123")

    def test_protected_units_not_split(self):
        rules = {"max_chars": 7.0, "max_duration": 60.0}
        for text, must_keep in (
            ("看《这是一本很长的书名》好", "《这是一本很长的书名》"),
            ("价格1234.5元的商品", "1234.5"),
            ("用SpaceDesign做原型", "SpaceDesign"),
            ("进度百分之八十七左右", "百分之八十七"),
        ):
            words = S.words_from_text(text, rules)
            cues = G.segment_words(words, rules)
            joined = "".join(c.text for c in cues)
            self.assertIn(must_keep, joined, f"{text} 被切碎")
            self.assertTrue(
                any(must_keep in c.text for c in cues),
                f"{must_keep} 不应跨条",
            )
            if must_keep == "《这是一本很长的书名》":
                for c in cues:
                    if "《" in c.text:
                        self.assertIn("》", c.text)

    def test_resegment_cues_splits_long_cue(self):
        cues = [G.Cue(0.0, 4.0, "一二三四五，六七八九十。")]
        out = G.resegment_cues(cues, {"max_chars": 6.0})
        self.assertGreater(len(out), 1)
        for c in out:
            self.assertLessEqual(G.weighted_len(c.text), 6.0 + 1e-9)
            self.assertFalse(c.text.endswith("。"))
        for i in range(1, len(out)):
            self.assertGreaterEqual(out[i].start - out[i - 1].end, 0.04 - 1e-3)

    def test_resegment_short_cue_normalizes(self):
        cues = [G.Cue(0.0, 1.0, "  你好。 ")]
        out = G.resegment_cues(cues)
        self.assertEqual(out[0].text, "你好")
        self.assertEqual(out[0].start, 0.0)
        self.assertEqual(out[0].end, 1.0)


if __name__ == "__main__":
    unittest.main()
