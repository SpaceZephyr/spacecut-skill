#!/usr/bin/env python3
"""命令行流程测试：只读检查、方案、未确认拒绝、确认写入、导入、回滚与退出码。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import M, RULES, build_plan, call_cli, make_project, read_project, write_plan


class CliTestBase(unittest.TestCase):
    def setUp(self):
        self._running = mock.patch("au_model.is_spacecut_running", return_value=False)
        self._running.start()
        self.addCleanup(self._running.stop)
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.addCleanup(self._td.cleanup)
        self.data_dir = self.root / "data"


class TestReadOnlyCommands(CliTestBase):
    def test_tracks_json_and_common_flag_position(self):
        code, out, err = call_cli(["tracks", "--json"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(len(payload["tracks"]), 5)
        self.assertEqual(payload["tracks"][0]["id"], "lofi")
        self.assertIn("只用有权使用的曲目", payload["license_note"])
        code2, out2, err2 = call_cli(["--json", "tracks"])
        self.assertEqual(code2, 0, err2)
        self.assertEqual(json.loads(out2)["tracks"][0]["id"], "lofi")
        code3, out3, _ = call_cli(["tracks"])
        self.assertEqual(code3, 0)
        self.assertIn("calm", out3)
        self.assertIn("授权提示", out3)

    def test_projects_list(self):
        root = self.root / "SpaceCut"
        pdir = make_project(root, name="2026-01-02-030405.srproj")
        (root / "成片.mp4").write_bytes(b"fake")
        code, out, err = call_cli(["projects", "--root", str(root), "--json"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(len(payload["projects"]), 1)
        self.assertEqual(payload["projects"][0]["path"], str(pdir))
        # list_videos 也会扫 ~/Documents/SpaceCut；这里只要求包含临时根目录里的成片
        names = {v["name"] for v in payload["videos"]}
        self.assertIn("成片.mp4", names)

    def test_status_read_only(self):
        pdir = make_project(self.root, voice=True)
        before = (pdir / "project.json").read_bytes()
        code, out, err = call_cli(["status", "--project", str(pdir), "--json", "--data-dir", str(self.data_dir)])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["music"]["track"], "calm")
        self.assertEqual(payload["summary"]["tracks"]["mic"], True)
        self.assertEqual(payload["summary"]["has_voice"], True)
        self.assertEqual((pdir / "project.json").read_bytes(), before)
        self.assertFalse(self.data_dir.exists())

        code2, out2, err2 = call_cli(["status"])
        self.assertNotEqual(code2, 0)
        self.assertTrue(err2)

    def test_status_reports_errors_as_exit_20(self):
        pdir = make_project(self.root, voice=True)
        data = read_project(pdir)
        data["music"]["volume"] = 9
        (pdir / "project.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out, err = call_cli(["status", "--project", str(pdir), "--json"])
        self.assertEqual(code, 20)
        payload = json.loads(out)
        self.assertTrue(payload["summary"]["errors"])


class TestPlanApplyRollbackCli(CliTestBase):
    def test_plan_writes_plan_file_only(self):
        pdir = make_project(self.root, voice=True)
        before = (pdir / "project.json").read_bytes()
        code, out, err = call_cli(
            [
                "plan",
                "--project",
                str(pdir),
                "--mood",
                "干货",
                "--data-dir",
                str(self.data_dir),
                "--json",
            ]
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        plan_path = Path(payload["plan_path"])
        self.assertTrue(plan_path.exists())
        self.assertEqual(plan_path.parent, (self.data_dir / "plans").resolve())
        self.assertEqual(payload["plan"]["kind"], "spacecut-audio-plan")
        self.assertIn("只用有权使用的曲目", payload["plan"]["license_note"])
        self.assertEqual((pdir / "project.json").read_bytes(), before)
        self.assertFalse(any(p.name.startswith("project.json.bak-") for p in pdir.iterdir()))
        # 文本模式
        code2, out2, err2 = call_cli(
            ["plan", "--project", str(pdir), "--mood", "产品", "--data-dir", str(self.data_dir)]
        )
        self.assertEqual(code2, 0, err2)
        self.assertIn("配乐方案", out2)
        self.assertIn("确认执行", out2)
        self.assertIn("不修改工程", out2)

    def test_apply_requires_confirm_and_is_idempotent_then_rollback(self):
        pdir = make_project(self.root, voice=True, music={"track": "calm", "volume": 0.2, "fade": True})
        original = (pdir / "project.json").read_bytes()
        plan = build_plan(pdir, mood="干货")
        plan_path = write_plan(plan, self.data_dir)

        code, out, err = call_cli(
            ["apply", "--project", str(pdir), "--plan", str(plan_path), "--data-dir", str(self.data_dir), "--json"]
        )
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["confirmed"])
        self.assertTrue(payload["changes"])
        self.assertEqual((pdir / "project.json").read_bytes(), original)
        self.assertFalse(any(p.name.startswith("project.json.bak-") for p in pdir.iterdir()))

        code2, out2, err2 = call_cli(
            [
                "apply",
                "--project",
                str(pdir),
                "--plan",
                str(plan_path),
                "--confirm",
                "--data-dir",
                str(self.data_dir),
                "--json",
            ]
        )
        self.assertEqual(code2, 0, err2)
        payload2 = json.loads(out2)
        self.assertTrue(payload2["changed"])
        backup = Path(payload2["backup"])
        self.assertTrue(backup.exists())
        self.assertTrue(payload2["verification"]["ok"])
        self.assertEqual(read_project(pdir)["music"]["track"], "lofi")
        changed_bytes = (pdir / "project.json").read_bytes()
        self.assertNotEqual(changed_bytes, original)

        code3, out3, err3 = call_cli(
            [
                "apply",
                "--project",
                str(pdir),
                "--plan",
                str(plan_path),
                "--confirm",
                "--data-dir",
                str(self.data_dir),
                "--json",
            ]
        )
        self.assertEqual(code3, 0, err3)
        self.assertFalse(json.loads(out3)["changed"])
        self.assertEqual((pdir / "project.json").read_bytes(), changed_bytes)
        backups = [p.name for p in pdir.iterdir() if p.name.startswith("project.json.bak-")]
        self.assertEqual(len(backups), 1)

        code4, out4, err4 = call_cli(["rollback", "--project", str(pdir), "--backup", str(backup), "--json"])
        self.assertEqual(code4, 2)
        self.assertFalse(json.loads(out4)["confirmed"])
        self.assertEqual((pdir / "project.json").read_bytes(), changed_bytes)

        code5, out5, err5 = call_cli(
            ["rollback", "--project", str(pdir), "--backup", str(backup), "--confirm", "--json"]
        )
        self.assertEqual(code5, 0, err5)
        self.assertTrue(json.loads(out5)["changed"])
        self.assertEqual((pdir / "project.json").read_bytes(), original)

        code6, out6, err6 = call_cli(
            ["rollback", "--project", str(pdir), "--backup", str(backup), "--confirm", "--json"]
        )
        self.assertEqual(code6, 0, err6)
        self.assertFalse(json.loads(out6)["changed"])

    def test_apply_blocked_when_spacecut_running_then_force(self):
        pdir = make_project(self.root, voice=True)
        plan_path = write_plan(build_plan(pdir, mood="干货"), self.data_dir)
        with mock.patch("au_model.is_spacecut_running", return_value=True):
            code, out, err = call_cli(
                ["apply", "--project", str(pdir), "--plan", str(plan_path), "--confirm", "--json"]
            )
            self.assertEqual(code, 3)
            self.assertIn("SpaceCut", err)
            code2, out2, err2 = call_cli(
                ["apply", "--project", str(pdir), "--plan", str(plan_path), "--confirm", "--force", "--json"]
            )
            self.assertEqual(code2, 0, err2)
            self.assertTrue(json.loads(out2)["changed"])

    def test_apply_missing_plan_file_is_input_error(self):
        pdir = make_project(self.root, voice=True)
        code, out, err = call_cli(["apply", "--project", str(pdir), "--plan", str(self.root / "none.json")])
        self.assertEqual(code, 2)
        self.assertIn("找不到方案", err)


class TestImportAndOtherCli(CliTestBase):
    def _src(self, name: str = "bgm.mp3", data: bytes = b"ID3fake") -> Path:
        p = self.root / "downloads" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_import_requires_confirm_then_works_and_rolls_back(self):
        pdir = make_project(self.root, voice=True)
        original = (pdir / "project.json").read_bytes()
        src = self._src()
        code, out, err = call_cli(
            ["import", "--project", str(pdir), "--file", str(src), "--data-dir", str(self.data_dir), "--json"]
        )
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["confirmed"])
        self.assertTrue(payload["plan"]["changes"])
        self.assertFalse((pdir / "media" / "music-bgm.mp3").exists())
        self.assertEqual((pdir / "project.json").read_bytes(), original)

        code2, out2, err2 = call_cli(
            [
                "import",
                "--project",
                str(pdir),
                "--file",
                str(src),
                "--confirm",
                "--data-dir",
                str(self.data_dir),
                "--json",
            ]
        )
        self.assertEqual(code2, 0, err2)
        payload2 = json.loads(out2)
        self.assertTrue(payload2["changed"])
        self.assertTrue(payload2["copied"])
        dst = pdir / "media" / "music-bgm.mp3"
        self.assertTrue(dst.exists())
        self.assertEqual(dst.read_bytes(), src.read_bytes())
        self.assertEqual(read_project(pdir)["music"]["track"], "file:media/music-bgm.mp3")
        self.assertTrue(Path(payload2["project_backup"]).exists())
        self.assertTrue(payload2["verification"]["ok"])

        code3, out3, err3 = call_cli(["status", "--project", str(pdir), "--json"])
        self.assertEqual(code3, 0, err3)
        summary = json.loads(out3)["summary"]
        self.assertEqual(summary["music"]["track_info"]["kind"], "imported")
        self.assertTrue(summary["music"]["track_info"]["ok"])
        self.assertEqual(summary["errors"], [])

        # 回滚只恢复 project.json，不删除 media 里的导入文件
        backup = payload2["project_backup"]
        code4, out4, err4 = call_cli(
            ["rollback", "--project", str(pdir), "--backup", backup, "--confirm", "--json"]
        )
        self.assertEqual(code4, 0, err4)
        self.assertEqual((pdir / "project.json").read_bytes(), original)
        self.assertTrue(dst.exists())
        self.assertIn("media", json.loads(out4)["note"])

    def test_tts_and_mix_and_loudness_input_errors(self):
        code, out, err = call_cli(["tts", "--text-file", str(self.root / "missing.txt"), "--out", str(self.root / "a.mp3")])
        self.assertEqual(code, 2)
        self.assertIn("找不到文本文件", err)
        code2, out2, err2 = call_cli(["tts", "--text", "   ", "--out", str(self.root / "a.mp3")])
        self.assertEqual(code2, 2)

        code3, out3, err3 = call_cli(["mix", "--video", str(self.root / "nope.mp4"), "--bgm", "x.mp3", "--out", str(self.root / "o.mp4")])
        self.assertEqual(code3, 2)
        self.assertIn("找不到输入视频", err3)
        video = self.root / "dummy.mp4"
        video.write_bytes(b"fake")
        code4, out4, err4 = call_cli(["mix", "--video", str(video), "--bgm", "x.mp3", "--out", str(self.root / "o.mp4")])
        self.assertEqual(code4, 2)
        self.assertIn("找不到 BGM", err4)
        bgm = self.root / "bgm.mp3"
        bgm.write_bytes(b"fake")
        code5, out5, err5 = call_cli(["mix", "--video", str(video), "--bgm", str(bgm), "--out", str(self.root / "o.txt")])
        self.assertEqual(code5, 2)
        self.assertIn("扩展名不支持", err5)

        code6, out6, err6 = call_cli(["loudness", str(self.root / "missing.m4a")])
        self.assertEqual(code6, 2)
        self.assertIn("找不到", err6)

    def test_loudness_output_with_mocked_measurement(self):
        media = self.root / "m.m4a"
        media.write_bytes(b"fake")
        fake = {
            "path": str(media),
            "integrated_lufs": -14.2,
            "true_peak_db": -1.2,
            "lra": 3.0,
            "threshold": -24.0,
            "target_offset": 0.1,
            "target_lufs": -14.0,
            "delta_lu": -0.2,
            "tolerance_lu": 1.5,
            "within_tolerance": True,
            "warnings": [],
            "raw": {},
        }
        with mock.patch("audio_tool.X.measure_loudness", return_value=dict(fake)):
            code, out, err = call_cli(["loudness", str(media), "--json"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["integrated_lufs"], -14.2)
        self.assertEqual(payload["exit_code"], 0)
        fake_off = dict(fake, integrated_lufs=-19.0, delta_lu=-5.0, within_tolerance=False, warnings=["偏离目标"])
        with mock.patch("audio_tool.X.measure_loudness", return_value=fake_off):
            code2, out2, err2 = call_cli(["loudness", str(media)])
        self.assertEqual(code2, 10)
        self.assertIn("警告", out2)

    def test_doctor_ok_with_mocked_environment(self):
        mapping = {
            "ffmpeg": "/f/ffmpeg",
            "ffprobe": "/f/ffprobe",
            "yt-dlp": "/f/yt-dlp",
            "uvx": "/f/uvx",
            "say": "/f/say",
        }
        filters = {"loudnorm", "sidechaincompress", "afade", "amix"}
        with mock.patch("audio_tool.shutil.which", side_effect=lambda n: mapping.get(n)), mock.patch(
            "au_tts.shutil.which", side_effect=lambda n: mapping.get(n)
        ), mock.patch("au_mix.ffmpeg_version", return_value="ffmpeg version test"), mock.patch(
            "au_mix.detect_filters", return_value={"ffmpeg": "/f/ffmpeg", "ffprobe": "/f/ffprobe", "filters": filters}
        ), mock.patch.dict(os.environ, {T_env(): ""}, clear=False):
            code, out, err = call_cli(["doctor", "--json", "--data-dir", str(self.data_dir)])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["info"]["missing_filters"], [])
        self.assertEqual(payload["errors"], [])

        with mock.patch("audio_tool.shutil.which", side_effect=lambda n: mapping.get(n)), mock.patch(
            "au_tts.shutil.which", side_effect=lambda n: mapping.get(n)
        ), mock.patch("au_mix.ffmpeg_version", return_value="ffmpeg version test"), mock.patch(
            "au_mix.detect_filters", return_value={"ffmpeg": "/f/ffmpeg", "ffprobe": "/f/ffprobe", "filters": {"amix"}}
        ), mock.patch.dict(os.environ, {T_env(): ""}, clear=False):
            code2, out2, err2 = call_cli(["doctor", "--json", "--data-dir", str(self.data_dir)])
        self.assertEqual(code2, 10)
        self.assertTrue(json.loads(out2)["warnings"])

        with mock.patch("audio_tool.shutil.which", side_effect=lambda n: None), mock.patch(
            "au_tts.shutil.which", side_effect=lambda n: None
        ), mock.patch.dict(os.environ, {T_env(): ""}, clear=False):
            code3, out3, err3 = call_cli(["doctor", "--json", "--data-dir", str(self.data_dir)])
        self.assertEqual(code3, 3)
        self.assertTrue(json.loads(out3)["errors"])


def T_env() -> str:
    return RULES["tts"]["clone_env"]


if __name__ == "__main__":
    unittest.main()
