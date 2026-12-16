#!/usr/bin/env python3
"""SpaceCut 工程写回与备份模块单元测试。"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sub_segment as G
import sub_spacecut as SC


def make_project(root: Path, name: str = "2026-01-01-000000.srproj") -> Path:
    pdir = root / name
    pdir.mkdir(parents=True, exist_ok=True)
    data = {
        "name": "测试项目",
        "duration": 10.0,
        "canvas": {"aspect": "16:9"},
        "media": {"screenWidth": 1920, "screenHeight": 1080},
        "subtitles": {
            "visible": True,
            "cues": [
                {"id": "OLDID001", "start": 0.0, "end": 1.0, "text": "旧字幕"}
            ],
            "size": 0.036,
            "color": "#FFE14A",
            "stroke": "#141414",
            "fromWords": True,
            "position": "bottom",
        },
    }
    (pdir / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return pdir


class TestProjectWrite(unittest.TestCase):
    def test_build_cues_stable_ids(self):
        cues = [G.Cue(0.0, 1.5, "你好"), G.Cue(1.6, 3.0, "世界")]
        first = SC.build_project_cues(cues)
        second = SC.build_project_cues(cues)
        self.assertEqual(first, second)
        for item in first:
            self.assertRegex(item["id"], r"^[0-9A-F]{8}$")
        changed = SC.build_project_cues([G.Cue(0.0, 1.5, "你好"), G.Cue(1.6, 3.0, "世界！")])
        self.assertNotEqual(first[1]["id"], changed[1]["id"])
        self.assertEqual(first[0]["id"], changed[0]["id"])

    def test_write_backup_verify_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td))
            cues = [G.Cue(0.5, 1.2, "第一条"), G.Cue(1.3, 2.5, "第二条")]
            res1 = SC.write_cues_direct(pdir, cues, check_running=False)
            self.assertTrue(res1.changed)
            self.assertEqual(res1.mode, "json")
            backup = Path(res1.backup)
            self.assertTrue(backup.exists())
            self.assertIn("project.json.bak-", backup.name)
            data = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            subs = data["subtitles"]
            self.assertFalse(subs["fromWords"])
            self.assertEqual(subs["color"], "#FFE14A")
            self.assertEqual(subs["stroke"], "#141414")
            self.assertEqual(subs["size"], 0.036)
            self.assertEqual(len(subs["cues"]), 2)
            self.assertEqual(subs["cues"][0]["text"], "第一条")
            self.assertEqual(subs["cues"][0]["start"], 0.5)
            self.assertEqual(subs["cues"][0]["end"], 1.2)
            self.assertRegex(subs["cues"][0]["id"], r"^[0-9A-F]{8}$")
            backups_before = list(pdir.glob("project.json.bak-*"))
            self.assertEqual(len(backups_before), 1)

            res2 = SC.write_cues_direct(pdir, cues, check_running=False)
            self.assertFalse(res2.changed)
            self.assertIsNone(res2.backup)
            data2 = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data2["subtitles"]["cues"]), 2)
            self.assertEqual(list(pdir.glob("project.json.bak-*")), backups_before)
            # 备份内容是写回前的旧值
            old = json.loads(backup.read_text(encoding="utf-8"))
            self.assertEqual(old["subtitles"]["cues"][0]["text"], "旧字幕")
            self.assertTrue(old["subtitles"]["fromWords"])

    def test_write_refuses_when_app_running_unless_force(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = make_project(Path(td))
            cues = [G.Cue(0.5, 1.2, "新字幕")]
            orig = SC.is_spacecut_running
            SC.is_spacecut_running = lambda: True
            try:
                with self.assertRaises(SC.AppRunningError):
                    SC.write_cues_direct(pdir, cues, check_running=True)
                res = SC.write_cues_direct(pdir, cues, check_running=True, force=True)
                self.assertTrue(res.changed)
            finally:
                SC.is_spacecut_running = orig

    def test_missing_subtitles_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "bad.srproj"
            pdir.mkdir()
            (pdir / "project.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
            with self.assertRaises(SC.SpaceCutError):
                SC.write_cues_direct(pdir, [G.Cue(0.0, 1.0, "你好")], check_running=False)

    def test_project_resolution_requires_explicit_choice(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root, "2026-02-02-020202.srproj")
            self.assertEqual(SC.resolve_project("2026-02-02-020202.srproj", root=root), pdir.resolve())
            self.assertEqual(SC.resolve_project(str(pdir), root=root), pdir.resolve())
            with self.assertRaises(SC.SpaceCutError):
                SC.resolve_project(None, root=root)

    def test_backup_file_with_timestamp(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.srt"
            p.write_text("原始内容", encoding="utf-8")
            b1 = SC.backup_file_with_timestamp(p)
            self.assertTrue(b1.exists())
            self.assertTrue(re.match(r"x\.srt\.bak-\d{8}-\d{6}", b1.name))
            self.assertEqual(b1.read_text(encoding="utf-8"), "原始内容")


if __name__ == "__main__":
    unittest.main()
