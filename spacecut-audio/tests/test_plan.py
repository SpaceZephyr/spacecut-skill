#!/usr/bin/env python3
"""配乐方案测试：情绪映射、音量换算、轨道建议、方案文件与不改工程。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import M, P, RULES, build_plan, make_project, read_project, write_plan, write_project


class TestMoodMapping(unittest.TestCase):
    def test_five_moods_map_to_builtin_tracks(self):
        expected = {"干货": "lofi", "产品": "tech", "生活": "warm", "观点": "calm", "盘点": "upbeat"}
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=False)
            for mood, track in expected.items():
                plan = build_plan(pdir, mood=mood)
                self.assertEqual(plan["mood"], mood)
                self.assertEqual(plan["target"]["music"]["track"], track)
                self.assertEqual(plan["kind"], P.PLAN_KIND)
                self.assertEqual(plan["version"], P.PLAN_VERSION)
                self.assertIn(mood, "".join(plan["reasons"]))

    def test_aliases_and_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=False)
            self.assertEqual(build_plan(pdir, mood="教程")["mood"], "干货")
            self.assertEqual(build_plan(pdir, mood="科技")["mood"], "产品")
            self.assertEqual(build_plan(pdir, mood="严肃")["mood"], "观点")
            with self.assertRaises(M.AudioInputError):
                build_plan(pdir, mood="不存在的情绪")

    def test_default_mood(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=False)
            plan = build_plan(pdir, mood=None)
            self.assertEqual(plan["mood"], "干货")
            self.assertTrue(any("默认" in r for r in plan["reasons"]))


class TestVolumePlan(unittest.TestCase):
    def test_with_voice_volume_in_bed_range(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            plan = build_plan(pdir, mood="干货")
            self.assertTrue(plan["has_voice"])
            vol = plan["target"]["music"]["volume"]
            eff = M.compute_effective_music_db(vol, RULES)
            self.assertGreaterEqual(eff, -26.0 - 0.15)
            self.assertLessEqual(eff, -20.0 + 0.15)
            self.assertEqual(plan["target_db"], -23.0)
            json.dumps(plan, ensure_ascii=False)

    def test_no_voice_volume_in_louder_range(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=False)
            plan = build_plan(pdir, mood="生活")
            self.assertFalse(plan["has_voice"])
            vol = plan["target"]["music"]["volume"]
            eff = M.compute_effective_music_db(vol, RULES)
            self.assertGreaterEqual(eff, -16.0 - 0.15)
            self.assertLessEqual(eff, -12.0 + 0.15)
            self.assertEqual(plan["target_db"], -14.0)
            self.assertGreater(vol, plan_voice_vol())
            self.assertTrue(any("公式" in r for r in plan["reasons"]))

    def test_voice_mode_override(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            plan_no = build_plan(pdir, mood="干货", voice_mode="no")
            self.assertFalse(plan_no["has_voice"])
            self.assertEqual(plan_no["target_db"], -14.0)
            pdir2 = make_project(Path(td), name="no-voice.srproj", voice=False)
            plan_yes = build_plan(pdir2, mood="干货", voice_mode="yes")
            self.assertTrue(plan_yes["has_voice"])
            self.assertEqual(plan_yes["target_db"], -23.0)

    def test_manual_volume(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            plan = build_plan(pdir, mood="干货", volume=0.5)
            self.assertEqual(plan["target"]["music"]["volume"], 0.5)
            self.assertEqual(plan["volume_mode"], "手动指定")
            with self.assertRaises(M.AudioInputError):
                build_plan(pdir, mood="干货", volume=1.5)


def plan_voice_vol() -> float:
    return M.volume_for_db(-23.0, RULES)


class TestChangesAndTrackSuggestions(unittest.TestCase):
    def test_changes_have_required_fields(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(
                Path(td),
                music={"track": "calm", "volume": 0.2, "fade": False},
                voice=True,
            )
            plan = build_plan(pdir, mood="干货")
            changes = plan["changes"]
            fields = [c["field"] for c in changes]
            self.assertIn("music.track", fields)
            self.assertIn("music.volume", fields)
            self.assertIn("music.fade", fields)
            for c in changes:
                for key in ("file", "field", "before", "after", "impact"):
                    self.assertIn(key, c, c)
            fade_change = next(c for c in changes if c["field"] == "music.fade")
            self.assertEqual(fade_change["before"], "false")
            self.assertEqual(fade_change["after"], "true")

    def test_tracks_untouched_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=False, with_audio=False)
            plan = build_plan(pdir, mood="干货")
            tracks = plan["target"]["tracks"]
            self.assertTrue(tracks["mic"])
            self.assertTrue(tracks["system"])
            self.assertTrue(tracks["screen"])
            self.assertFalse(plan["tidy_tracks"])
            fields = [c["field"] for c in plan["changes"]]
            self.assertNotIn("tracks.mic", fields)
            self.assertNotIn("tracks.system", fields)

    def test_track_suggestions_for_missing_sources(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=False, with_audio=False)
            plan = build_plan(pdir, mood="干货", tidy_tracks=True)
            tracks = plan["target"]["tracks"]
            self.assertFalse(tracks["mic"])
            self.assertFalse(tracks["system"])
            self.assertTrue(tracks["screen"])
            self.assertTrue(plan["tidy_tracks"])
            fields = [c["field"] for c in plan["changes"]]
            self.assertIn("tracks.mic", fields)
            self.assertIn("tracks.system", fields)
            mic_change = next(c for c in plan["changes"] if c["field"] == "tracks.mic")
            self.assertEqual(mic_change["before"], "true")
            self.assertEqual(mic_change["after"], "false")

    def test_track_suggestions_with_voice_source(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            plan = build_plan(pdir, mood="干货", tidy_tracks=True)
            tracks = plan["target"]["tracks"]
            self.assertTrue(tracks["mic"])
            self.assertFalse(tracks["system"])
            fields = [c["field"] for c in plan["changes"]]
            self.assertNotIn("tracks.mic", fields)
            self.assertIn("tracks.system", fields)

    def test_silent_gain_suggests_track_off(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True, with_audio=False)
            data = read_project(pdir)
            data["audio"] = {"mic": {"gain": -60.0, "splits": [], "parts": []}, "system": {"gain": 0.0, "splits": [], "parts": []}}
            data["tracks"] = {"screen": True, "zoom": True, "camera": True, "mic": True, "system": True}
            write_project(pdir, data)
            self.assertTrue(build_plan(pdir, mood="干货")["target"]["tracks"]["mic"])
            plan = build_plan(pdir, mood="干货", tidy_tracks=True)
            self.assertFalse(plan["target"]["tracks"]["mic"])

    def test_out_of_range_gain_is_normalized_with_warning(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True, with_audio=False)
            data = read_project(pdir)
            data["audio"] = {"mic": {"gain": 30.0, "splits": [], "parts": []}, "system": {"gain": -80.0, "splits": [], "parts": []}}
            write_project(pdir, data)
            plan = build_plan(pdir, mood="干货")
            self.assertEqual(plan["target"]["audio"]["mic"]["gain"], 20.0)
            self.assertEqual(plan["target"]["audio"]["system"]["gain"], -60.0)
            fields = [c["field"] for c in plan["changes"]]
            self.assertIn("audio.mic.gain", fields)
            self.assertIn("audio.system.gain", fields)
            self.assertTrue(any("规整" in w for w in plan["warnings"]))

    def test_track_override(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=False)
            (pdir / "media" / "music-own.mp3").write_bytes(b"abc")
            plan = build_plan(pdir, mood="干货", track="warm")
            self.assertEqual(plan["target"]["music"]["track"], "warm")
            self.assertEqual(plan["track_source"], "用户指定曲目")
            plan2 = build_plan(pdir, mood="干货", track="file:media/music-own.mp3")
            self.assertEqual(plan2["target"]["music"]["track"], "file:media/music-own.mp3")
            with self.assertRaises(M.AudioInputError):
                build_plan(pdir, mood="干货", track="file:media/music-none.mp3")
            with self.assertRaises(M.AudioInputError):
                build_plan(pdir, mood="干货", track="unknown-id")


class TestPlanFileAndText(unittest.TestCase):
    def test_write_plan_file_does_not_touch_project(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            before = (pdir / "project.json").read_bytes()
            plan = build_plan(pdir, mood="干货")
            data_dir = root / "data"
            path = write_plan(plan, data_dir)
            self.assertTrue(path.exists())
            self.assertIn("plans", path.parts)
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["kind"], P.PLAN_KIND)
            self.assertEqual(loaded["version"], P.PLAN_VERSION)
            self.assertIn("music", loaded["target"])
            self.assertIn("audio", loaded["target"])
            self.assertIn("tracks", loaded["target"])
            self.assertEqual((pdir / "project.json").read_bytes(), before)
            self.assertEqual(sorted(p.name for p in pdir.iterdir()), ["media", "project.json"])

    def test_format_plan_text(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            plan = build_plan(pdir, mood="产品")
            lines = P.format_plan_text(plan, "/tmp/plan.json", rules=RULES)
            text = "\n".join(lines)
            self.assertIn("配乐方案", text)
            self.assertIn("music.track", text)
            self.assertIn("改动前" if False else "改为", text)
            self.assertIn("授权提示", text)
            self.assertIn("只用有权使用的曲目", text)
            self.assertIn("/tmp/plan.json", text)
            for bad_seq in ("\u2014", "\u53c2\u8003", "\u501f\u9274", "\u81f4\u8c22"):
                self.assertNotIn(bad_seq, text)


if __name__ == "__main__":
    unittest.main()
