#!/usr/bin/env python3
"""时间源解析模块单元测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sub_sources as S


class TestAnalysis(unittest.TestCase):
    def test_parse_analysis_semantics(self):
        data = {
            "version": 2,
            "duration": 10.0,
            "phrases": [
                {
                    "id": "p1",
                    "start": 0.5,
                    "end": 3.0,
                    "words": [
                        {"t": 0.62, "text": "你"},
                        {"t": 0.8, "text": "好", "p": "，"},
                        {"t": 1.5, "text": "世界", "p": "。"},
                    ],
                },
                {
                    "id": "p2",
                    "start": 4.2,
                    "end": 5.0,
                    "words": [{"t": 4.3, "text": "再"}, {"t": 4.6, "text": "见", "p": "。"}],
                },
            ],
        }
        words, duration = S.parse_analysis(data)
        self.assertEqual(duration, 10.0)
        self.assertEqual(len(words), 5)
        self.assertAlmostEqual(words[0].start, 0.62)
        self.assertEqual(words[1].punct, "，")
        self.assertLessEqual(words[0].end, words[1].start + 1e-9)
        self.assertGreater(words[0].end, words[0].start)
        # 词 t 是词开始时间，结束时间按字数估算并夹在下一个词之前
        self.assertAlmostEqual(words[1].start, 0.8)
        self.assertLessEqual(words[1].end, 1.5)
        # 短语最后一个词结束取短语 end
        self.assertAlmostEqual(words[2].end, 3.0)
        self.assertAlmostEqual(words[4].end, 5.0)

    def test_parse_analysis_missing_phrases(self):
        with self.assertRaises(S.SourceError):
            S.parse_analysis({"duration": 1})


class TestSrtVtt(unittest.TestCase):
    def test_parse_srt(self):
        text = (
            "1\n"
            "00:00:01,230 --> 00:00:02,340\n"
            "你好 <i>世界</i>\n\n"
            "2\n"
            "00:00:03,000 --> 00:00:04,000\n"
            "第二句\n喂\n"
        )
        cues = S.parse_srt(text)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0].start, 1.23)
        self.assertAlmostEqual(cues[0].end, 2.34)
        self.assertEqual(cues[0].text, "你好 世界")
        self.assertEqual(cues[1].text, "第二句 喂")

    def test_parse_vtt(self):
        text = (
            "WEBVTT\n\n"
            "NOTE 注释\n\n"
            "cue-1\n"
            "00:01.500 --> 00:02.750 align:start\n"
            "第一句\n\n"
            "01:02:03.456 --> 01:02:04.000\n"
            "第二句\n"
        )
        cues = S.parse_vtt(text)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0].start, 1.5)
        self.assertAlmostEqual(cues[0].end, 2.75)
        self.assertAlmostEqual(cues[1].start, 3723.456)

    def test_parse_cues_file_detects_vtt(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.vtt"
            p.write_text("WEBVTT\n\n00:01.000 --> 00:02.000\n你好\n", encoding="utf-8")
            cues, kind = S.parse_cues_file(p)
            self.assertEqual(kind, "vtt")
            self.assertEqual(cues[0].text, "你好")


class TestTextRate(unittest.TestCase):
    def test_four_chars_per_second_cjk(self):
        words = S.words_from_text("你好世界")
        self.assertEqual(len(words), 4)
        self.assertAlmostEqual(words[0].start, 0.0)
        self.assertAlmostEqual(words[0].end, 0.25)
        self.assertAlmostEqual(words[-1].end, 1.0)

    def test_ascii_weighted_rate(self):
        words = S.words_from_text("Hello")
        self.assertEqual(len(words), 1)
        # 5 个 ASCII 字符按 0.5 加权为 2.5 字，每秒 4 字
        self.assertAlmostEqual(words[0].end, 0.625, places=3)

    def test_punctuation_not_timed_and_newline_break(self):
        words = S.words_from_text("你好，\n世界")
        self.assertEqual(len(words), 4)
        self.assertEqual(words[1].punct, "，")
        self.assertTrue(words[1].break_after)
        self.assertAlmostEqual(words[-1].end, 1.0)

    def test_fullwidth_digits_and_spoken_percent_protected(self):
        words = S.words_from_text("第１２３百分之八十七")
        joined = "".join(w.text + w.punct for w in words)
        self.assertIn("123", joined)
        self.assertTrue(any("百分之八十七" in w.text for w in words))


class TestTimeout(unittest.TestCase):
    def test_run_with_timeout_kills_slow_command(self):
        started = time.monotonic()
        res = S.run_with_timeout([sys.executable, "-c", "import time; time.sleep(5)"], 0.3)
        elapsed = time.monotonic() - started
        self.assertTrue(res.timed_out)
        self.assertFalse(res.ok)
        self.assertLess(elapsed, 3.0)

    def test_run_with_timeout_success(self):
        res = S.run_with_timeout([sys.executable, "-c", "print('ok')"], 5.0)
        self.assertTrue(res.ok)
        self.assertEqual(res.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
