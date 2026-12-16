#!/usr/bin/env python3
"""工程模型、字段范围、曲目解析、导入规则与硬超时工具测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import M, RULES, make_project, read_project

import sys as _sys


class TestTracksAndMoods(unittest.TestCase):
    def test_builtin_tracks(self):
        rows = M.builtin_tracks(RULES)
        self.assertEqual([r["id"] for r in rows], ["lofi", "warm", "calm", "tech", "upbeat"])
        for r in rows:
            self.assertTrue(r["name"])
            self.assertTrue(r["desc"])
            self.assertTrue(r["scenes"])
        self.assertTrue(M.is_builtin_track("lofi", RULES))
        self.assertFalse(M.is_builtin_track("nope", RULES))
        self.assertFalse(M.is_builtin_track(None, RULES))

    def test_rules_have_all_five_moods_and_tracks(self):
        self.assertEqual(set(RULES["moods"].keys()), {"干货", "产品", "生活", "观点", "盘点"})
        for mood, spec in RULES["moods"].items():
            self.assertIn(spec["track"], RULES["tracks"], mood)

    def test_rules_no_duplicate_keys(self):
        raw = M.RULES_PATH.read_text(encoding="utf-8")
        self.assertEqual(raw.count('"tracks"'), 1)
        self.assertIn('"track_switches"', raw)


class TestImportRules(unittest.TestCase):
    def test_import_file_name_and_track(self):
        self.assertEqual(M.import_file_name("bgm.mp3"), "music-bgm.mp3")
        self.assertEqual(M.import_file_name("/tmp/My Song.m4a"), "music-My Song.m4a")
        self.assertEqual(M.import_file_name("music-already.mp3"), "music-music-already.mp3")
        self.assertEqual(M.import_track_value("bgm.mp3", RULES), "file:media/music-bgm.mp3")
        self.assertEqual(M.import_track_value("/a/b/c.wav", RULES), "file:media/music-c.wav")

    def test_empty_name_rejected(self):
        with self.assertRaises(M.AudioInputError):
            M.import_file_name("")

    def test_resolve_track(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td))
            (pdir / "media" / "music-bg.mp3").write_bytes(b"abc")
            builtin = M.resolve_track("lofi", pdir, RULES)
            self.assertTrue(builtin["ok"])
            self.assertEqual(builtin["kind"], "builtin")
            self.assertEqual(builtin["name"], "轻松 Lo-fi")

            imported = M.resolve_track("file:media/music-bg.mp3", pdir, RULES)
            self.assertTrue(imported["ok"])
            self.assertEqual(imported["kind"], "imported")
            self.assertEqual(Path(imported["path"]), (pdir / "media" / "music-bg.mp3").resolve())
            self.assertEqual(
                M.spacecut_track_path("file:media/music-bg.mp3", pdir),
                pdir.resolve() / "media" / "music-bg.mp3",
            )

            missing = M.resolve_track("file:media/music-nope.mp3", pdir, RULES)
            self.assertFalse(missing["ok"])
            self.assertIn("找不到", missing["reason"])

            unsafe = M.resolve_track("file:../outside.mp3", pdir, RULES)
            self.assertFalse(unsafe["ok"])
            self.assertIsNone(M.spacecut_track_path("file:../outside.mp3", pdir))

            unknown = M.resolve_track("whatever", pdir, RULES)
            self.assertFalse(unknown["ok"])
            self.assertEqual(unknown["kind"], "unknown")

            none = M.resolve_track(None, pdir, RULES)
            self.assertTrue(none["ok"])
            self.assertEqual(none["kind"], "none")


class TestVolumeConversion(unittest.TestCase):
    def test_formula_and_roundtrip(self):
        factor = float(RULES["music"]["spacecut_gain_factor"])
        self.assertAlmostEqual(factor, 1.2)
        # volume 0.2 对应 volume^2 * 1.2，再转 dB
        expected = 40 * __import__("math").log10(0.2) + 20 * __import__("math").log10(1.2)
        self.assertAlmostEqual(M.compute_effective_music_db(0.2, RULES), expected, places=6)
        for db in (-26.0, -23.0, -20.0, -16.0, -14.0, -12.0):
            v = M.volume_for_db(db, RULES)
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 1.0)
            eff = M.compute_effective_music_db(v, RULES)
            self.assertLess(abs(eff - db), 0.15, f"{db} -> {v} -> {eff}")
        self.assertAlmostEqual(M.volume_for_db(-23.0, RULES), 0.243, places=3)
        self.assertAlmostEqual(M.volume_for_db(-14.0, RULES), 0.408, places=3)
        self.assertEqual(M.compute_effective_music_db(0, RULES), float("-inf"))
        self.assertIsNone(M.compute_effective_music_db("bad", RULES))


class TestValidation(unittest.TestCase):
    def test_music_bounds(self):
        self.assertEqual(M.validate_music({"track": "calm", "volume": 0.2, "fade": True}, RULES), [])
        self.assertEqual(M.validate_music({"track": None, "volume": 1.0, "fade": False}, RULES), [])
        self.assertTrue(M.validate_music({"track": "calm", "volume": 1.5, "fade": True}, RULES))
        self.assertTrue(M.validate_music({"track": "calm", "volume": -0.1, "fade": True}, RULES))
        self.assertTrue(M.validate_music({"track": "calm", "volume": "0.2", "fade": True}, RULES))
        self.assertTrue(M.validate_music({"track": "calm", "volume": 0.2, "fade": "yes"}, RULES))
        self.assertTrue(M.validate_music({"track": 5, "volume": 0.2, "fade": True}, RULES))

    def test_audio_bounds_and_parts(self):
        good = {"gain": 0.0, "splits": [1.0], "parts": [{"start": 1.0, "end": 2.0, "gain": -3.0, "muted": False, "removed": False}]}
        self.assertEqual(M.validate_audio_edit(good, RULES, "audio.mic"), [])
        for bad, needle in [
            ({"gain": -61}, "超出范围"),
            ({"gain": 21}, "超出范围"),
            ({"gain": "0"}, "必须是数字"),
            ({"gain": 0, "splits": [-1]}, "splits"),
            ({"gain": 0, "parts": [{"start": 2, "end": 2}]}, "end 必须大于 start"),
            ({"gain": 0, "parts": [{"start": -1, "end": 2}]}, "start"),
            ({"gain": 0, "parts": [{"start": 0, "end": 2, "gain": 30}]}, "超出范围"),
            ({"gain": 0, "parts": [{"start": 0, "end": 2, "muted": "no"}]}, "muted"),
        ]:
            errors = M.validate_audio_edit(bad, RULES, "audio.mic")
            self.assertTrue(errors, bad)
            self.assertTrue(any(needle in e for e in errors), (bad, errors))

    def test_tracks_validation(self):
        errors, warnings = M.validate_tracks({"mic": True, "unknown": False}, RULES)
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)
        errors, _ = M.validate_tracks({"mic": "yes"}, RULES)
        self.assertTrue(errors)

    def test_project_audio_summary_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), with_audio=False)
            data = read_project(pdir)
            check = M.validate_project_audio(data, pdir, RULES)
            self.assertEqual(check["errors"], [])
            summary = M.project_audio_summary(pdir, data, RULES)
            self.assertEqual(summary["music"]["track"], "calm")
            self.assertEqual(summary["music"]["track_info"]["kind"], "builtin")
            self.assertTrue(summary["has_voice"])
            self.assertEqual(summary["tracks"], {k: True for k in M.TRACK_KEYS})
            self.assertAlmostEqual(summary["music"]["effective_db"], M.compute_effective_music_db(0.2, RULES), places=2)

            data["music"]["volume"] = 3.0
            check = M.validate_project_audio(data, pdir, RULES)
            self.assertTrue(any("music.volume" in e for e in check["errors"]))

            data2 = read_project(pdir)
            data2["music"]["track"] = "file:media/music-missing.mp3"
            check = M.validate_project_audio(data2, pdir, RULES)
            self.assertTrue(any("找不到导入" in e for e in check["errors"]))

            data3 = read_project(pdir)
            (pdir / "media" / "mic.m4a").unlink()
            check = M.validate_project_audio(data3, pdir, RULES)
            self.assertTrue(any("mic" in w and "找不到" in w for w in check["warnings"]))

    def test_defaults(self):
        music = M.read_music({})
        self.assertEqual(music, {"track": None, "volume": 0.2, "fade": True})
        self.assertEqual(M.read_audio_edit({}, "mic"), {"gain": 0.0, "splits": [], "parts": []})
        self.assertEqual(M.read_tracks({}), {k: True for k in M.TRACK_KEYS})

    def test_has_voice_source(self):
        base = {"media": {"mic": "media/mic.m4a"}, "tracks": {"mic": True}, "audio": {"mic": {"gain": 0}}}
        self.assertTrue(M.has_voice_source(base))
        self.assertFalse(M.has_voice_source({"media": {}, "tracks": {"mic": True}}))
        self.assertFalse(M.has_voice_source({"media": {"mic": "m.m4a"}, "tracks": {"mic": False}}))
        self.assertFalse(M.has_voice_source({"media": {"mic": "m.m4a"}, "tracks": {"mic": True}, "audio": {"mic": {"gain": -60}}}))


class TestProjectListAndLocate(unittest.TestCase):
    def test_resolve_project_explicit_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root)
            self.assertEqual(M.resolve_project(str(pdir)), pdir.resolve())
            self.assertEqual(M.resolve_project(pdir.name, root), pdir.resolve())
            with self.assertRaises(M.AudioInputError):
                M.resolve_project(None, root)
            with self.assertRaises(M.AudioInputError):
                M.resolve_project("missing.srproj", root)

    def test_list_projects_and_videos(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "SpaceCut"
            pdir = make_project(root, name="2026-01-02-030405.srproj")
            (root / "成片.mp4").write_bytes(b"fake")
            (pdir / "工程成片.mov").write_bytes(b"fake")
            items = M.list_projects(root)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["path"], str(pdir))
            self.assertEqual(items[0]["name"], "合成测试工程")
            videos = M.list_videos(root, export_root=None)
            names = {v["name"] for v in videos}
            self.assertIn("成片.mp4", names)
            self.assertIn("工程成片.mov", names)


class TestAtomicAndTimeout(unittest.TestCase):
    def test_atomic_json_and_backup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "project.json"
            M.atomic_write_json(target, {"a": 1, "中文": True})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 1, "中文": True})
            backup = M.backup_file_with_timestamp(target)
            self.assertRegex(backup.name, r"^project\.json\.bak-\d{8}-\d{6}")
            self.assertEqual(backup.read_bytes(), target.read_bytes())
            # 备份两次不覆盖
            backup2 = M.backup_file_with_timestamp(target)
            self.assertNotEqual(backup, backup2)
            src = root / "src.bin"
            src.write_bytes(b"hello")
            dst = root / "sub" / "dst.bin"
            M.atomic_copy_file(src, dst)
            self.assertEqual(dst.read_bytes(), b"hello")

    def test_run_with_timeout_success_and_timeout(self):
        res = M.run_with_timeout([sys.executable, "-c", "print('ok')"], 5.0)
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(res["stdout"].strip(), "ok")
        started = time.monotonic()
        with self.assertRaises(M.AudioEnvError) as ctx:
            M.run_with_timeout([sys.executable, "-c", "import time; time.sleep(5)"], 0.2)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.5)
        self.assertIn("超时", str(ctx.exception))
        with self.assertRaises(M.AudioEnvError):
            M.run_with_timeout(["/definitely/not/a/command-xyz"], 1.0)
        with self.assertRaises(M.AudioInputError):
            M.run_with_timeout([sys.executable, "-c", "print(1)"], 0)


if __name__ == "__main__":
    unittest.main()
