#!/usr/bin/env python3
"""SRT / ASS 渲染模块单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sub_render as R
import sub_segment as G


class TestSrt(unittest.TestCase):
    def test_srt_time_format_and_rounding(self):
        self.assertEqual(R.srt_time(0), "00:00:00,000")
        self.assertEqual(R.srt_time(1.23), "00:00:01,230")
        self.assertEqual(R.srt_time(3661.9996), "01:01:02,000")
        self.assertEqual(R.srt_time(-1.0), "00:00:00,000")

    def test_render_srt(self):
        cues = [G.Cue(1.23, 2.34, "你好"), G.Cue(3.0, 4.5, "世界？")]
        text = R.render_srt(cues)
        self.assertEqual(
            text,
            "1\n00:00:01,230 --> 00:00:02,340\n你好\n\n"
            "2\n00:00:03,000 --> 00:00:04,500\n世界？\n",
        )
        self.assertFalse(text.encode("utf-8").startswith(b"\xef\xbb\xbf"))

    def test_render_srt_empty(self):
        self.assertEqual(R.render_srt([]), "")


class TestAss(unittest.TestCase):
    def test_ass_time(self):
        self.assertEqual(R.ass_time(0), "0:00:00.00")
        self.assertEqual(R.ass_time(1.236), "0:00:01.24")
        self.assertEqual(R.ass_time(3661.5), "1:01:01.50")

    def test_ass_color(self):
        self.assertEqual(R.ass_color("#FFE14A"), "&H004AE1FF")
        self.assertEqual(R.ass_color("坏值", "#FFFFFF"), "&H00FFFFFF")

    def test_ass_escape(self):
        self.assertEqual(R.ass_escape("a{b}\\c\nd"), "a｛b｝＼c\\Nd")

    def test_aspect_resolution(self):
        self.assertEqual(R.aspect_resolution("16:9"), (1920, 1080))
        self.assertEqual(R.aspect_resolution("9:16"), (1080, 1920))
        self.assertEqual(R.aspect_resolution("3:4"), (1080, 1440))
        self.assertEqual(R.aspect_resolution("1:1"), (1080, 1080))
        w, h = R.aspect_resolution("source", {"screenWidth": 2760, "screenHeight": 1836})
        self.assertLessEqual(max(w, h), 1920)
        self.assertGreater(w, h)
        self.assertEqual(R.aspect_resolution("source", {}), (1920, 1080))

    def test_render_ass_sections_and_dialogues(self):
        cues = [G.Cue(0.0, 1.0, "你好"), G.Cue(1.1, 2.0, "世界{测试}")]
        text = R.render_ass(cues, width=1920, height=1080, color="#FFE14A", stroke="#141414")
        for section in ("[Script Info]", "[V4+ Styles]", "[Events]"):
            self.assertIn(section, text)
        self.assertIn("PlayResX: 1920", text)
        self.assertIn("PlayResY: 1080", text)
        self.assertIn("Style: Default,PingFang SC,", text)
        self.assertIn("&H004AE1FF", text)
        dialogues = [ln for ln in text.splitlines() if ln.startswith("Dialogue:")]
        self.assertEqual(len(dialogues), 2)
        self.assertIn("Dialogue: 0,0:00:00.00,0:00:01.00,Default", dialogues[0])
        self.assertIn("世界｛测试｝", dialogues[1])

    def test_vertical_safe_area_margin(self):
        cues = [G.Cue(0.0, 1.0, "你好")]
        vertical = R.render_ass(cues, width=1080, height=1920)
        horizontal = R.render_ass(cues, width=1920, height=1080)
        v_style = [ln for ln in vertical.splitlines() if ln.startswith("Style: Default,")][0]
        h_style = [ln for ln in horizontal.splitlines() if ln.startswith("Style: Default,")][0]
        v_fields = v_style.split(",")
        h_fields = h_style.split(",")
        v_margin_v = int(v_fields[21])
        h_margin_v = int(h_fields[21])
        self.assertGreaterEqual(v_margin_v, int(round(1920 * 0.20)))
        self.assertLess(h_margin_v, int(round(1080 * 0.20)))


if __name__ == "__main__":
    unittest.main()
