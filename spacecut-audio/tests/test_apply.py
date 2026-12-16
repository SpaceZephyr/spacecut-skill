#!/usr/bin/env python3
"""写入模块测试：备份、原子写、回读校验、幂等、回滚与导入音乐。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import A, M, RULES, build_plan, make_project, read_project, write_project


class ApplyTestBase(unittest.TestCase):
    def setUp(self):
        self._running = mock.patch("au_model.is_spacecut_running", return_value=False)
        self._running.start()
        self.addCleanup(self._running.stop)


class TestApplyPlan(ApplyTestBase):
    def test_apply_writes_backup_verifies_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            original = (pdir / "project.json").read_bytes()
            plan = build_plan(pdir, mood="干货", tidy_tracks=True)
            result = A.apply_plan(pdir, plan, RULES)
            self.assertTrue(result["changed"])
            self.assertTrue(result["verification"]["ok"])
            backup = Path(result["backup"])
            self.assertTrue(backup.exists())
            self.assertRegex(backup.name, r"^project\.json\.bak-\d{8}-\d{6}")
            self.assertEqual(backup.read_bytes(), original)
            self.assertIn("rollback", result["rollback_hint"])

            data = read_project(pdir)
            self.assertEqual(data["music"]["track"], "lofi")
            self.assertAlmostEqual(data["music"]["volume"], plan["target"]["music"]["volume"])
            self.assertIs(data["music"]["fade"], True)
            self.assertIs(data["tracks"]["system"], False)
            self.assertIs(data["tracks"]["mic"], True)
            self.assertEqual(data["audio"]["mic"]["gain"], 0.0)
            self.assertEqual(data["audio"]["system"]["gain"], 0.0)
            self.assertEqual(M.validate_project_audio(data, pdir, RULES)["errors"], [])

            # 第二次 apply 幂等：不写文件也不新建备份
            after_first = (pdir / "project.json").read_bytes()
            backups_before = [p.name for p in pdir.iterdir() if p.name.startswith("project.json.bak-")]
            result2 = A.apply_plan(pdir, plan, RULES)
            self.assertFalse(result2["changed"])
            self.assertIsNone(result2["backup"])
            self.assertEqual((pdir / "project.json").read_bytes(), after_first)
            backups_after = [p.name for p in pdir.iterdir() if p.name.startswith("project.json.bak-")]
            self.assertEqual(backups_before, backups_after)
            self.assertEqual(result2["changes"], [])
            self.assertTrue(result2["verification"]["ok"])

    def test_apply_preserves_audio_parts_and_splits(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            data = read_project(pdir)
            parts = [
                {"start": 1.0, "end": 2.5, "gain": -3.0, "muted": False, "removed": False},
                {"start": 4.0, "end": 5.0, "gain": 0.0, "muted": True, "removed": False},
            ]
            data["audio"]["mic"]["splits"] = [1.0, 2.5, 4.0]
            data["audio"]["mic"]["parts"] = parts
            data["audio"]["system"]["splits"] = [9.0]
            write_project(pdir, data)
            plan = build_plan(pdir, mood="干货")
            # 方案只改 gain，不带 parts 与 splits
            self.assertEqual(set(plan["target"]["audio"]["mic"].keys()), {"gain"})
            result = A.apply_plan(pdir, plan, RULES)
            self.assertTrue(result["changed"])
            self.assertTrue(any("parts" in c for c in result["verification"]["checks"]))
            after = read_project(pdir)
            self.assertEqual(after["audio"]["mic"]["parts"], parts)
            self.assertEqual(after["audio"]["mic"]["splits"], [1.0, 2.5, 4.0])
            self.assertEqual(after["audio"]["system"]["splits"], [9.0])

    def test_apply_plan_change_list_matches_target(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True, music={"track": "calm", "volume": 0.2, "fade": True})
            plan = build_plan(pdir, mood="盘点", tidy_tracks=True)
            result = A.apply_plan(pdir, plan, RULES)
            fields = [c["field"] for c in result["changes"]]
            self.assertIn("music.track", fields)
            self.assertIn("music.volume", fields)
            self.assertIn("tracks.system", fields)
            self.assertNotIn("tracks.mic", fields)
            self.assertEqual(read_project(pdir)["music"]["track"], "upbeat")

    def test_preview_does_not_write(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            before = (pdir / "project.json").read_bytes()
            plan = build_plan(pdir, mood="干货")
            preview = A.preview_apply(pdir, plan, RULES)
            self.assertFalse(preview["confirmed"])
            self.assertTrue(preview["changes"])
            self.assertEqual((pdir / "project.json").read_bytes(), before)
            self.assertFalse(any(p.name.startswith("project.json.bak-") for p in pdir.iterdir()))

    def test_invalid_target_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            before = (pdir / "project.json").read_bytes()
            plan = build_plan(pdir, mood="干货")
            for mutate in (
                lambda t: t["music"].__setitem__("volume", 1.5),
                lambda t: t["music"].__setitem__("volume", "0.2"),
                lambda t: t["music"].__setitem__("fade", "yes"),
                lambda t: t["music"].__setitem__("track", "file:media/music-missing.mp3"),
                lambda t: t["music"].__setitem__("track", "nope"),
                lambda t: t["music"].__setitem__("extra", 1),
                lambda t: t["audio"]["mic"].__setitem__("gain", 30),
                lambda t: t["audio"].__setitem__("other", {"gain": 0}),
                lambda t: t["tracks"].__setitem__("mic", "no"),
                lambda t: t["tracks"].__setitem__("bad", True),
                lambda t: t["music"].clear() or t["audio"].clear() or t["tracks"].clear(),
            ):
                bad = json.loads(json.dumps(plan))
                mutate(bad["target"])
                with self.assertRaises(M.AudioInputError):
                    A.apply_plan(pdir, bad, RULES)
                self.assertEqual((pdir / "project.json").read_bytes(), before)
                self.assertFalse(any(p.name.startswith("project.json.bak-") for p in pdir.iterdir()))

    def test_plan_project_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            other = make_project(root, name="other.srproj", voice=True)
            plan = build_plan(other, mood="干货")
            before = (pdir / "project.json").read_bytes()
            with self.assertRaises(M.AudioInputError):
                A.apply_plan(pdir, plan, RULES)
            self.assertEqual((pdir / "project.json").read_bytes(), before)

    def test_blocks_when_spacecut_running_unless_forced(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            before = (pdir / "project.json").read_bytes()
            plan = build_plan(pdir, mood="干货")
            with mock.patch("au_model.is_spacecut_running", return_value=True):
                with self.assertRaises(M.AudioEnvError):
                    A.apply_plan(pdir, plan, RULES)
                self.assertEqual((pdir / "project.json").read_bytes(), before)
                self.assertFalse(any(p.name.startswith("project.json.bak-") for p in pdir.iterdir()))
                result = A.apply_plan(pdir, plan, RULES, force=True)
                self.assertTrue(result["changed"])
                self.assertFalse(any("SpaceCut 正在运行" in w for w in result["warnings"]))

    def test_verify_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            original = (pdir / "project.json").read_bytes()
            plan = build_plan(pdir, mood="干货")
            with mock.patch("au_apply.verify_project_after_write", side_effect=M.AudioVerifyError("模拟校验失败")):
                with self.assertRaises(M.AudioVerifyError):
                    A.apply_plan(pdir, plan, RULES)
            self.assertEqual((pdir / "project.json").read_bytes(), original)
            # 备份仍保留，可供人工检查
            backups = [p for p in pdir.iterdir() if p.name.startswith("project.json.bak-")]
            self.assertEqual(len(backups), 1)

    def test_load_plan_errors(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = root / "bad.json"
            bad.write_text("not json", encoding="utf-8")
            with self.assertRaises(M.AudioInputError):
                A.load_plan(bad)
            wrong = root / "wrong.json"
            wrong.write_text(json.dumps({"kind": "other", "version": 1, "target": {}}), encoding="utf-8")
            with self.assertRaises(M.AudioInputError):
                A.load_plan(wrong)
            missing = root / "missing.json"
            with self.assertRaises(M.AudioInputError):
                A.load_plan(missing)
            no_target = root / "no_target.json"
            no_target.write_text(json.dumps({"kind": A.PLAN_KIND, "version": 1}), encoding="utf-8")
            with self.assertRaises(M.AudioInputError):
                A.load_plan(no_target)


class TestRollback(ApplyTestBase):
    def test_rollback_restores_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            original = (pdir / "project.json").read_bytes()
            plan = build_plan(pdir, mood="干货")
            applied = A.apply_plan(pdir, plan, RULES)
            self.assertTrue(applied["changed"])
            backup = applied["backup"]

            preview = A.preview_rollback(pdir, backup)
            self.assertFalse(preview["confirmed"])
            self.assertTrue(preview["changes"])
            self.assertEqual([c["field"] for c in preview["changes"]][:2], ["music.track", "music.volume"])

            result = A.rollback_project(pdir, backup)
            self.assertTrue(result["changed"])
            self.assertEqual((pdir / "project.json").read_bytes(), original)
            self.assertTrue(Path(result["safety_backup"]).exists())
            self.assertTrue(result["verification"]["ok"])
            self.assertIn("media", result["note"])

            # 再回滚同一备份：内容一致，不再写入
            again = A.rollback_project(pdir, backup)
            self.assertFalse(again["changed"])
            self.assertIsNone(again["safety_backup"])
            self.assertEqual((pdir / "project.json").read_bytes(), original)

    def test_rollback_with_relative_backup_name(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td), voice=True)
            plan = build_plan(pdir, mood="干货")
            applied = A.apply_plan(pdir, plan, RULES)
            name = Path(applied["backup"]).name
            result = A.rollback_project(pdir, name)
            self.assertTrue(result["changed"])

    def test_rollback_invalid_backup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            with self.assertRaises(M.AudioInputError):
                A.preview_rollback(pdir, root / "missing.json")
            bad = root / "bad.json"
            bad.write_text("[]", encoding="utf-8")
            with self.assertRaises(M.AudioInputError):
                A.preview_rollback(pdir, bad)
            bad2 = root / "bad2.json"
            bad2.write_text('{"foo": 1}', encoding="utf-8")
            with self.assertRaises(M.AudioInputError):
                A.preview_rollback(pdir, bad2)


class TestImport(ApplyTestBase):
    def _src(self, root: Path, name: str = "bgm.mp3", data: bytes = b"ID3fake-audio") -> Path:
        p = root / "downloads" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_import_plan_copies_and_updates_track(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            src = self._src(root)
            data_dir = root / "data"
            data = read_project(pdir)
            plan = A.build_import_plan(pdir, src, data, RULES)
            self.assertEqual(plan["kind"], A.IMPORT_KIND)
            self.assertTrue(plan["copy_needed"])
            self.assertTrue(plan["track_changed"])
            self.assertEqual(plan["track"], "file:media/music-bgm.mp3")
            self.assertEqual(plan["destination"], str(pdir.resolve() / "media" / "music-bgm.mp3"))
            fields = [c["field"] for c in plan["changes"]]
            self.assertIn("music.track", fields)
            self.assertTrue(any("媒体文件" in f for f in fields))
            for c in plan["changes"]:
                for key in ("file", "field", "before", "after", "impact"):
                    self.assertIn(key, c, c)

            result = A.execute_import(pdir, src, RULES, data_dir=data_dir)
            self.assertTrue(result["changed"])
            self.assertTrue(result["copied"])
            dst = pdir / "media" / "music-bgm.mp3"
            self.assertTrue(dst.exists())
            self.assertEqual(dst.read_bytes(), src.read_bytes())
            after = read_project(pdir)
            self.assertEqual(after["music"]["track"], "file:media/music-bgm.mp3")
            self.assertEqual(after["music"]["volume"], 0.2)
            self.assertIs(after["music"]["fade"], True)
            self.assertTrue(Path(result["project_backup"]).exists())
            self.assertTrue(result["verification"]["ok"])
            self.assertTrue(any("SpaceCut 按 track" in c for c in result["verification"]["checks"]))
            resolved = M.resolve_track("file:media/music-bgm.mp3", pdir, RULES)
            self.assertTrue(resolved["ok"])
            self.assertEqual(Path(resolved["path"]), dst.resolve())
            self.assertEqual(M.resolve_project(pdir), pdir.resolve())
            # SpaceCut 的读取规则：去掉 file: 后拼到工程目录
            self.assertEqual(pdir.resolve() / "media/music-bgm.mp3", dst.resolve())
            self.assertEqual(M.validate_project_audio(after, pdir, RULES)["errors"], [])

            # 重复导入幂等，不再复制也不新建备份
            before_bytes = (pdir / "project.json").read_bytes()
            backups_before = sorted(p.name for p in pdir.iterdir() if p.name.startswith("project.json.bak-"))
            result2 = A.execute_import(pdir, src, RULES, data_dir=data_dir)
            self.assertFalse(result2["changed"])
            self.assertFalse(result2["copied"])
            self.assertEqual((pdir / "project.json").read_bytes(), before_bytes)
            self.assertEqual(
                sorted(p.name for p in pdir.iterdir() if p.name.startswith("project.json.bak-")),
                backups_before,
            )

    def test_import_overwrites_different_existing_with_backup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            src = self._src(root, data=b"NEW-AUDIO")
            (pdir / "media").mkdir(exist_ok=True)
            existing = pdir / "media" / "music-bgm.mp3"
            existing.write_bytes(b"OLD-AUDIO")
            data_dir = root / "data"
            plan = A.build_import_plan(pdir, src, read_project(pdir), RULES)
            self.assertTrue(plan["overwrite_existing"])
            self.assertTrue(any("备份" in w for w in plan["warnings"]))
            result = A.execute_import(pdir, src, RULES, data_dir=data_dir)
            self.assertTrue(result["copied"])
            self.assertEqual(existing.read_bytes(), b"NEW-AUDIO")
            self.assertTrue(Path(result["media_backup"]).exists())
            self.assertEqual(Path(result["media_backup"]).read_bytes(), b"OLD-AUDIO")
            self.assertEqual(Path(result["media_backup"]).parent, (data_dir / "backups").resolve())

    def test_import_same_content_existing_only_updates_track(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            src = self._src(root, data=b"SAME")
            (pdir / "media").mkdir(exist_ok=True)
            (pdir / "media" / "music-bgm.mp3").write_bytes(b"SAME")
            data_dir = root / "data"
            plan = A.build_import_plan(pdir, src, read_project(pdir), RULES)
            self.assertFalse(plan["copy_needed"])
            self.assertTrue(plan["track_changed"])
            result = A.execute_import(pdir, src, RULES, data_dir=data_dir)
            self.assertTrue(result["changed"])
            self.assertFalse(result["copied"])
            self.assertIsNone(result["media_backup"])
            self.assertTrue(Path(result["project_backup"]).exists())
            self.assertEqual(read_project(pdir)["music"]["track"], "file:media/music-bgm.mp3")

    def test_import_already_imported_name_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            src = self._src(root, name="music-loop.mp3", data=b"LOOP")
            result = A.execute_import(pdir, src, RULES, data_dir=root / "data")
            self.assertEqual(result["track"], "file:media/music-music-loop.mp3")
            self.assertTrue((pdir / "media" / "music-music-loop.mp3").exists())

    def test_import_input_errors(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            data = read_project(pdir)
            with self.assertRaises(M.AudioInputError):
                A.build_import_plan(pdir, root / "missing.mp3", data, RULES)
            txt = self._src(root, name="notes.txt", data=b"hello")
            with self.assertRaises(M.AudioInputError):
                A.build_import_plan(pdir, txt, data, RULES)
            empty = self._src(root, name="empty.mp3", data=b"")
            with self.assertRaises(M.AudioInputError):
                A.build_import_plan(pdir, empty, data, RULES)
            directory = root / "dir.mp3"
            directory.mkdir()
            with self.assertRaises(M.AudioInputError):
                A.build_import_plan(pdir, directory, data, RULES)
            (pdir / "media" / "music-bgm.mp3").mkdir()
            good = self._src(root, name="bgm.mp3")
            with self.assertRaises(M.AudioInputError):
                A.build_import_plan(pdir, good, data, RULES)

    def test_import_verify_failure_rolls_back_file_and_project(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            src = self._src(root, data=b"ROLLBACK-ME")
            original = (pdir / "project.json").read_bytes()
            with mock.patch("au_model.resolve_track", return_value={"ok": False, "reason": "模拟不可读"}):
                with self.assertRaises(M.AudioVerifyError):
                    A.execute_import(pdir, src, RULES, data_dir=root / "data")
            self.assertEqual((pdir / "project.json").read_bytes(), original)
            self.assertFalse((pdir / "media" / "music-bgm.mp3").exists())

    def test_import_blocks_when_spacecut_running_unless_forced(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, voice=True)
            src = self._src(root)
            original = (pdir / "project.json").read_bytes()
            with mock.patch("au_model.is_spacecut_running", return_value=True):
                with self.assertRaises(M.AudioEnvError):
                    A.execute_import(pdir, src, RULES, data_dir=root / "data")
                self.assertEqual((pdir / "project.json").read_bytes(), original)
                self.assertFalse((pdir / "media" / "music-bgm.mp3").exists())
                result = A.execute_import(pdir, src, RULES, data_dir=root / "data", force=True)
                self.assertTrue(result["changed"])


if __name__ == "__main__":
    unittest.main()
