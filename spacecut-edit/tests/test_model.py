#!/usr/bin/env python3
"""模型层测试：normalize、subtract、TimeMap、词级时间语义、数据目录。"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from helpers import P, W, cleanup_dir, make_words, tmp_dir

import ed_model


class NormalizeCutsTest(unittest.TestCase):
    def test_clamp_drop_merge_sort(self):
        cuts = [
            {"start": 6, "end": 20},
            {"start": 2.5, "end": 4},
            {"start": -1, "end": 2},
            {"start": 2.0005, "end": 3},
            {"start": 5, "end": 5.0005},  # 长度 0.0005，丢掉
        ]
        out = ed_model.normalize_cuts(cuts, 10.0)
        self.assertEqual(out, [{"start": 0, "end": 4}, {"start": 6, "end": 10}])

    def test_merge_gap_at_most_0_001(self):
        out = ed_model.normalize_cuts([{"start": 1, "end": 2}, {"start": 2.001, "end": 3}], 10.0)
        self.assertEqual(out, [{"start": 1, "end": 3}])

    def test_clear_all_when_remaining_under_0_2(self):
        self.assertEqual(ed_model.normalize_cuts([{"start": 0, "end": 9.9}], 10.0), [])
        self.assertEqual(ed_model.normalize_cuts([{"start": 0, "end": 9.81}], 10.0), [])
        # 剩 0.3 秒不清空
        self.assertEqual(ed_model.normalize_cuts([{"start": 0, "end": 9.7}], 10.0), [{"start": 0, "end": 9.7}])

    def test_canonical_check(self):
        self.assertTrue(ed_model.is_canonical_cuts([{"start": 1, "end": 2}, {"start": 2.5, "end": 3}], 10.0))
        self.assertFalse(ed_model.is_canonical_cuts([{"start": 2.5, "end": 3}, {"start": 1, "end": 2}], 10.0))
        self.assertFalse(ed_model.is_canonical_cuts([{"start": 1, "end": 2}, {"start": 2.0005, "end": 3}], 10.0))


class SubtractTest(unittest.TestCase):
    def test_subtract_middle_and_partial(self):
        cuts = [{"start": 0, "end": 5}, {"start": 6, "end": 10}]
        self.assertEqual(
            ed_model.subtract_range(cuts, 2, 3),
            [{"start": 0, "end": 2}, {"start": 3, "end": 5}, {"start": 6, "end": 10}],
        )
        self.assertEqual(
            ed_model.subtract_range(cuts, 4, 7),
            [{"start": 0, "end": 4}, {"start": 7, "end": 10}],
        )
        self.assertEqual(ed_model.subtract_range(cuts, 20, 30), cuts)


class TimeMapTest(unittest.TestCase):
    def test_segments_durations_and_conversion(self):
        cuts = [{"start": 2, "end": 4}, {"start": 6, "end": 7}]
        tm = ed_model.build_time_map(cuts, 10.0, 2.0)
        self.assertEqual(tm.segments, [{"start": 0, "end": 2}, {"start": 4, "end": 6}, {"start": 7, "end": 10}])
        self.assertAlmostEqual(tm.edited_duration, 7.0)
        self.assertAlmostEqual(tm.output_duration, 3.5)
        self.assertAlmostEqual(tm.source_to_output(2.0), 1.0)
        self.assertAlmostEqual(tm.source_to_output(3.0), 1.0)  # 落在剪掉区间吸附到剪切点
        self.assertAlmostEqual(tm.source_to_output(5.0), 1.5)
        self.assertAlmostEqual(tm.output_to_source(1.0), 2.0)
        self.assertAlmostEqual(tm.output_to_source(1.5), 5.0)

    def test_no_cuts(self):
        tm = ed_model.build_time_map([], 8.0, 1.25)
        self.assertAlmostEqual(tm.edited_duration, 8.0)
        self.assertAlmostEqual(tm.output_duration, 6.4)


class ParseWordsTest(unittest.TestCase):
    def test_t_is_word_start_and_p_is_trailing_punctuation(self):
        rules = ed_model.load_rules()
        phrases = [
            P(1.93, 5.79, [W(2.04, "Hello", ","), W(2.28, "今天"), W(2.46, "给"), W(2.64, "大家")], "p1"),
            P(6.0, 8.85, [W(6.1, "它"), W(6.22, "里面")], "p2"),
        ]
        words = ed_model.parse_words({"version": 2, "duration": 9.0, "phrases": phrases}, rules)
        self.assertEqual(len(words), 6)
        hello = words[0]
        self.assertEqual(hello.t, 2.04)  # 是开始时间，不是中心时间
        self.assertEqual(hello.p, ",")  # p 是词后标点
        self.assertEqual(hello.norm, "hello")
        self.assertEqual(hello.speech_start, 1.93)  # 短语首词用短语起点
        # 非末词结束时间取估算值并夹在下一词开始之前
        self.assertAlmostEqual(hello.end, 2.28, places=6)  # 估算 0.45 秒，被下一词 2.28 夹住
        self.assertLessEqual(words[2].end, words[3].t + 1e-9)
        # 短语末词结束时间取 phrases[].end
        self.assertEqual(words[3].end, 5.79)
        self.assertEqual(words[4].speech_start, 6.0)
        self.assertEqual(words[5].end, 8.85)

    def test_clean_text(self):
        self.assertEqual(ed_model.clean_text(" Hello，世界！ "), "hello世界")


class DataDirTest(unittest.TestCase):
    def test_reject_skill_dir(self):
        skill_scripts = Path(ed_model.__file__).resolve().parent
        with self.assertRaises(ed_model.EditError) as ctx:
            ed_model.resolve_data_dir(str(skill_scripts))
        self.assertEqual(ctx.exception.code, ed_model.EXIT_USAGE)

    def test_env_override(self):
        root = tmp_dir()
        try:
            old = os.environ.get("SPACECUT_SKILLS_HOME")
            os.environ["SPACECUT_SKILLS_HOME"] = str(root / "data")
            try:
                self.assertEqual(ed_model.resolve_data_dir(None), (root / "data").resolve())
            finally:
                if old is None:
                    os.environ.pop("SPACECUT_SKILLS_HOME", None)
                else:
                    os.environ["SPACECUT_SKILLS_HOME"] = old
        finally:
            cleanup_dir(root)


if __name__ == "__main__":
    unittest.main()
