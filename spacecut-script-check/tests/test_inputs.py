#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输入解析测试：文本清洗、字幕、工程 JSON、话题和工程目录。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from helpers import SCRIPTS  # noqa: F401  保证 sys.path 已加好

import sc_inputs as I


class CleanLinesTest(unittest.TestCase):
    def test_skips_markers_and_markdown(self):
        text = "\n".join([
            "# 标题",
            "",
            "第一句口播。",
            "图片",
            "--",
            "| 时间 | 口播 |",
            "- 第二句口播。",
            "1. 第三句口播。",
            "> 第四句口播。",
            "```",
            "代码里的字不算口播",
            "```",
            "……",
        ])
        out = I.clean_script_lines(text)
        self.assertEqual(out, ["第一句口播。", "第二句口播。", "第三句口播。", "第四句口播。"])

    def test_estimate_lines_are_contiguous(self):
        lines = I.estimate_lines(["四个汉字", "四个汉字"])
        self.assertEqual(lines[0].start, 0.0)
        self.assertAlmostEqual(lines[0].end, 1.0)
        self.assertAlmostEqual(lines[1].start, 1.0)
        self.assertAlmostEqual(lines[1].end, 2.0)


class SubtitleTest(unittest.TestCase):
    def test_parse_srt(self):
        srt = (
            "1\n00:00:01,000 --> 00:00:02,500\n第一句\n\n"
            "2\n00:00:03,000 --> 00:00:04,000\n第二句\n"
        )
        lines = I.parse_subtitles(srt)
        self.assertEqual(len(lines), 2)
        self.assertAlmostEqual(lines[0].start, 1.0)
        self.assertAlmostEqual(lines[0].end, 2.5)
        self.assertEqual(lines[1].text, "第二句")

    def test_parse_vtt_multiline(self):
        vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n上半句\n下半句\n"
        lines = I.parse_subtitles(vtt)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].text, "上半句下半句")


class JsonTest(unittest.TestCase):
    def test_parse_analysis(self):
        data = {
            "version": 1,
            "duration": 12.0,
            "phrases": [
                {"id": "p1", "start": 0.5, "end": 2.0,
                 "words": [{"t": 0.5, "text": "今天", "p": 0.9}, {"t": 1.2, "text": "讲讲", "p": 0.8}]},
                {"id": "p2", "start": 2.5, "end": 4.0,
                 "words": [{"t": 2.5, "text": "剪辑", "p": 0.9}]},
            ],
        }
        lines = I.parse_analysis(data)
        self.assertEqual([l.text for l in lines], ["今天讲讲", "剪辑"])
        self.assertAlmostEqual(lines[0].start, 0.5)
        self.assertAlmostEqual(lines[1].end, 4.0)

    def test_parse_analysis_without_phrase_times(self):
        data = {"phrases": [{"id": "p1", "words": [{"t": 1.0, "text": "你好"}]}]}
        lines = I.parse_analysis(data)
        self.assertAlmostEqual(lines[0].start, 1.0)
        self.assertAlmostEqual(lines[0].end, 1.2)

    def test_parse_cues_from_project(self):
        data = {"subtitles": {"cues": [
            {"id": "a1b2c3d4", "start": 0.0, "end": 1.0, "text": "第一句"},
            {"id": "e5f6a7b8", "start": 1.2, "end": 2.0, "text": "第二句"},
        ]}}
        lines = I.parse_cues(data)
        self.assertEqual([l.text for l in lines], ["第一句", "第二句"])

    def test_parse_cues_bare_list(self):
        lines = I.parse_cues([{"start": 0, "end": 1, "text": "只有一条"}])
        self.assertEqual(len(lines), 1)

    def test_parse_analysis_rejects_wrong_shape(self):
        with self.assertRaises(I.InputError):
            I.parse_analysis({"nope": []})


class TagsTest(unittest.TestCase):
    def test_comma_and_hash(self):
        self.assertEqual(I.parse_tags("AI, 剪辑，#效率"), ["AI", "剪辑", "效率"])

    def test_space_separated(self):
        self.assertEqual(I.parse_tags("AI 剪辑 效率"), ["AI", "剪辑", "效率"])

    def test_empty(self):
        self.assertEqual(I.parse_tags(""), [])


class FileTest(unittest.TestCase):
    def test_load_markdown_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "script.md"
            p.write_text("# 脚本\n\n第一句。\n第二句。\n", encoding="utf-8")
            lines, kind = I.load_script_file(p)
            self.assertEqual(kind, "estimate")
            self.assertEqual(len(lines), 2)

    def test_load_srt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.srt"
            p.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
            lines, kind = I.load_script_file(p)
            self.assertEqual(kind, "srt")
            self.assertAlmostEqual(lines[0].end, 1.0)

    def test_missing_file(self):
        with self.assertRaises(I.InputError):
            I.load_script_file(Path("/不存在的文件.md"))

    def test_read_project_script_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "project.json").write_text(json.dumps({
                "version": 1, "name": "测试", "duration": 30.0,
                "media": {}, "subtitles": {"cues": [
                    {"id": "a1b2c3d4", "start": 0.0, "end": 1.0, "text": "字幕句"}]},
            }, ensure_ascii=False), encoding="utf-8")
            (d / "script.md").write_text("口播第一句。\n口播第二句。\n", encoding="utf-8")
            lines, kind, duration, notes = I.read_project(d, "script")
            self.assertEqual(kind, "estimate")
            self.assertEqual(len(lines), 2)
            self.assertEqual(duration, 30.0)

            lines, kind, duration, notes = I.read_project(d, "subtitles")
            self.assertEqual(kind, "cues")
            self.assertEqual(lines[0].text, "字幕句")

    def test_read_project_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "autocut").mkdir()
            (d / "autocut" / "analysis.json").write_text(json.dumps({
                "version": 1, "duration": 8.0,
                "phrases": [{"id": "p1", "start": 0.0, "end": 1.5,
                             "words": [{"t": 0.0, "text": "测试"}]}],
            }, ensure_ascii=False), encoding="utf-8")
            lines, kind, duration, notes = I.read_project(d, "analysis")
            self.assertEqual(kind, "analysis")
            self.assertEqual(duration, 8.0)
            self.assertEqual(lines[0].text, "测试")

    def test_read_project_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(I.InputError):
                I.read_project(Path(tmp) / "不存在")


if __name__ == "__main__":
    unittest.main()
