#!/usr/bin/env python3
"""写入测试：改动清单、方案哈希校验、备份、原子写、回读校验与回滚信息。"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers as H
import br_model as M
import br_plan as P
import br_write as W
from br_check import check_plan


class WriteCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="br-write-"))
        self.stub = H.make_stub_fail(self.tmp)
        self.rules = M.load_rules()
        self._real_spacecut_running = W._spacecut_running
        patcher = mock.patch.object(W, "_spacecut_running", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, name: str = "proj", **kw) -> Path:
        pdir = H.make_project(self.tmp / name, **kw)
        return pdir

    def plan(self, pdir: Path, **kw) -> dict:
        kw.setdefault("platform", "bilibili")
        kw.setdefault("layer", "cover")
        kw.setdefault("spacecut_bin", str(self.stub))
        return P.build_plan(project_dir=str(pdir), **kw)

    def raw(self, pdir: Path) -> dict:
        return json.loads((pdir / "project.json").read_text(encoding="utf-8"))

    def leftovers(self, pdir: Path) -> list[str]:
        out = []
        for p in pdir.rglob("*"):
            if p.is_file() and (".tmp-" in p.name or p.name.endswith(".tmp")):
                out.append(str(p))
        return out


class CoverWriteTests(WriteCase):
    def test_cover_write_happy_path(self) -> None:
        pdir = self.make()
        before = self.raw(pdir)
        plan = self.plan(pdir)
        res = W.apply_write(pdir, plan, self.rules)
        self.assertTrue(res["ok"])
        self.assertTrue(res["changed"])
        self.assertEqual(res["project_dir"], str(pdir.resolve()))
        after = self.raw(pdir)

        # 允许改的字段
        self.assertEqual(after["broll"]["theme"], plan["theme"])
        self.assertEqual(after["broll"]["refSources"], plan["write_spec"]["refSources"])
        # 其它字段原样
        b_after = copy.deepcopy(after)
        b_before = copy.deepcopy(before)
        for d in (b_after, b_before):
            d["broll"].pop("theme", None)
            d["broll"].pop("refSources", None)
        self.assertEqual(b_before, b_after)
        self.assertEqual(after["subtitles"], before["subtitles"])
        self.assertEqual(after["cuts"], before["cuts"])
        self.assertEqual(after["broll"]["segments"], before["broll"]["segments"])
        self.assertEqual(after["canvas"], before["canvas"])

        # beats 文件
        beats = pdir / "broll-src" / "beats.user.mjs"
        self.assertTrue(beats.exists())
        self.assertEqual(beats.read_text(encoding="utf-8"), plan["write_spec"]["beats_user_mjs"])
        self.assertTrue(beats.read_text(encoding="utf-8").startswith("export default {"))
        self.assertEqual(res["beats_file"], str(beats.resolve()))
        self.assertEqual(res["beats_count"], len(plan["beats"]))
        ver = res["verification"]
        self.assertIn("其它字段未变", ver["project_json"])
        self.assertIn("内容一致", ver["beats_file"])
        self.assertIn(ver["js_syntax_ok"], (True, None))
        self.assertEqual(self.leftovers(pdir), [])

        # 备份与回滚
        self.assertEqual(len(res["backups"]), 1)
        backup = Path(res["backups"][0]["backup"])
        self.assertEqual(backup.parent, pdir.resolve())
        self.assertEqual(itemgetter_json(backup), before)
        self.assertEqual(len(res["rollback"]), 2)
        self.assertIn("cp -p", res["rollback"][0]["command"])
        self.assertIn("rm -f", res["rollback"][1]["command"])
        self.assertIsNone(res["rollback"][1]["backup"])
        self.assertTrue(any("render-broll" in s for s in res["next_steps"]))

        # 改动清单字段完整
        changes = W.build_change_list(before, plan, pdir)
        fields = [c["field"] for c in changes]
        self.assertIn("broll.theme", fields)
        self.assertIn("broll.refSources", fields)
        self.assertIn("文件内容（beats.user.mjs）", fields)
        for c in changes:
            self.assertIn("file", c)
            self.assertIn("before", c)
            self.assertIn("after", c)
            self.assertIn("impact", c)
            self.assertIn("changed", c)

    def test_second_write_is_noop(self) -> None:
        pdir = self.make()
        plan = self.plan(pdir)
        W.apply_write(pdir, plan, self.rules)
        res2 = W.apply_write(pdir, plan, self.rules)
        self.assertTrue(res2["ok"])
        self.assertFalse(res2["changed"])
        self.assertEqual(res2["backups"], [])
        self.assertIn("没有需要写入的改动", res2["message"])

    def test_write_over_existing_beats_and_rollback(self) -> None:
        pdir = self.make()
        beats = pdir / "broll-src" / "beats.user.mjs"
        beats.parent.mkdir(parents=True, exist_ok=True)
        beats.write_text("export default { beats: [] };\n", encoding="utf-8")
        before = self.raw(pdir)
        plan = self.plan(pdir)
        res = W.apply_write(pdir, plan, self.rules)
        self.assertEqual(len(res["backups"]), 2)
        targets = [b["target"] for b in res["backups"]]
        self.assertIn(str((pdir / "project.json").resolve()), targets)
        self.assertIn(str(beats.resolve()), targets)
        self.assertEqual(len(res["rollback"]), 2)
        self.assertTrue(all("cp -p" in r["command"] for r in res["rollback"]))
        # 按回滚命令恢复
        for r in res["rollback"]:
            src = Path(r["backup"])
            dst = Path(r["target"])
            dst.write_bytes(src.read_bytes())
        self.assertEqual(self.raw(pdir), before)
        self.assertEqual(beats.read_text(encoding="utf-8"), "export default { beats: [] };\n")

    def test_missing_broll_key_created(self) -> None:
        pdir = self.make()
        data = self.raw(pdir)
        data.pop("broll")
        (pdir / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        plan = self.plan(pdir)
        res = W.apply_write(pdir, plan, self.rules)
        self.assertTrue(res["changed"])
        after = self.raw(pdir)
        self.assertEqual(after["broll"]["theme"], plan["theme"])
        self.assertTrue(after["broll"]["visible"])
        self.assertEqual(after["broll"]["segments"], [])

    def test_tampered_plan_rejected(self) -> None:
        pdir = self.make()
        plan = self.plan(pdir)
        before_text = (pdir / "project.json").read_text(encoding="utf-8")
        bad = copy.deepcopy(plan)
        bad["beats"][0]["title"] = "改过的标题"
        with self.assertRaises(M.GateError):
            W.apply_write(pdir, bad, self.rules)
        self.assertEqual((pdir / "project.json").read_text(encoding="utf-8"), before_text)
        self.assertFalse((pdir / "broll-src" / "beats.user.mjs").exists())

        bad2 = copy.deepcopy(plan)
        bad2["plan_hash"] = "0" * 64
        with self.assertRaises(M.GateError):
            W.apply_write(pdir, bad2, self.rules)

    def test_gate_errors_reject_write(self) -> None:
        pdir = self.make()
        plan = self.plan(pdir)
        bad = copy.deepcopy(plan)
        bad["beats"][0]["title"] = "带🚀的标题"
        bad["plan_hash"] = W.compute_plan_hash(bad)
        self.assertTrue(W.plan_hash_matches(bad))
        res = check_plan(bad, self.rules)
        self.assertTrue(res["errors"])
        before_text = (pdir / "project.json").read_text(encoding="utf-8")
        with self.assertRaises(M.GateError) as ctx:
            W.apply_write(pdir, bad, self.rules)
        self.assertIn("质量门未通过", str(ctx.exception))
        self.assertEqual((pdir / "project.json").read_text(encoding="utf-8"), before_text)
        self.assertFalse((pdir / "broll-src" / "beats.user.mjs").exists())

    def test_warnings_allowed_through(self) -> None:
        # 14 秒工程只有 1 段，质量门有段数警告，写入允许通过
        pdir = self.make(name="short")
        plan = self.plan(pdir, platform="xiaohongshu")
        res = check_plan(plan, self.rules)
        self.assertEqual(res["exit_code"], 10)
        self.assertEqual(res["errors"], [])
        out = W.apply_write(pdir, plan, self.rules)
        self.assertTrue(out["changed"])
        self.assertTrue((pdir / "broll-src" / "beats.user.mjs").exists())

    def test_invalid_write_spec_and_missing_code(self) -> None:
        pdir = self.make()
        plan = self.plan(pdir)
        bad = copy.deepcopy(plan)
        bad["write_spec"]["beats_file"] = "broll-src/other.mjs"
        bad["plan_hash"] = W.compute_plan_hash(bad)
        with self.assertRaises(M.InputError):
            W.apply_write(pdir, bad, self.rules)

        bad2 = copy.deepcopy(plan)
        bad2["write_spec"]["beats_code"] = ""
        bad2["beats_code"] = ""
        bad2["write_spec"]["beats_user_mjs"] = ""
        bad2["plan_hash"] = W.compute_plan_hash(bad2)
        with self.assertRaises(M.GateError):
            W.apply_write(pdir, bad2, self.rules)

        bad3 = copy.deepcopy(plan)
        bad3["layer"] = "other"
        with self.assertRaises(M.InputError):
            W.apply_write(pdir, bad3, self.rules)

    def test_refs_written(self) -> None:
        pdir = self.make()
        plan = self.plan(pdir, refs="https://example.com/a,https://example.com/b")
        refs = plan["write_spec"]["refSources"]
        W.apply_write(pdir, plan, self.rules)
        self.assertEqual(self.raw(pdir)["broll"]["refSources"], refs)


class OverlayWriteTests(WriteCase):
    def test_overlay_creates_section(self) -> None:
        pdir = self.make()
        before = self.raw(pdir)
        plan = self.plan(pdir, layer="overlay", platform="xiaohongshu")
        res = W.apply_write(pdir, plan, self.rules)
        self.assertTrue(res["changed"])
        after = self.raw(pdir)
        ov = after["overlay"]
        self.assertEqual(ov["theme"], "overlay")
        self.assertEqual(ov["forms"], plan["write_spec"]["forms"])
        self.assertTrue(ov["visible"])
        self.assertFalse(ov["sfx"])
        self.assertEqual(ov["segments"], [])
        self.assertEqual(after["broll"]["refSources"], plan["write_spec"]["refSources"])
        # broll 其它字段不动
        self.assertEqual(after["broll"]["theme"], before["broll"]["theme"])
        self.assertEqual(after["broll"]["segments"], before["broll"]["segments"])
        self.assertEqual(after["subtitles"], before["subtitles"])
        beats = pdir / "overlay-src" / "beats.user.mjs"
        self.assertTrue(beats.exists())
        self.assertIn("export default", beats.read_text(encoding="utf-8"))
        self.assertEqual(res["beats_file"], str(beats.resolve()))
        self.assertTrue(any("--overlay" in s for s in res["next_steps"]))
        self.assertEqual(self.leftovers(pdir), [])
        changes = W.build_change_list(before, plan, pdir)
        fields = [c["field"] for c in changes]
        self.assertIn("overlay.theme", fields)
        self.assertIn("overlay.forms", fields)
        self.assertIn("broll.refSources", fields)
        self.assertEqual(changes[-1]["file"], "overlay-src/beats.user.mjs")

    def test_overlay_preserves_existing_fields(self) -> None:
        overlay = {
            "visible": False,
            "theme": "overlay",
            "segments": [{"id": "o9", "at": 1.0, "dur": 2.5, "start": 0, "form": "headline"}],
            "sfx": True,
            "refSources": [],
            "forms": ["headline"],
            "custom_keep": "保留",
        }
        pdir = self.make(overlay=overlay)
        plan = self.plan(pdir, layer="overlay", platform="bilibili")
        W.apply_write(pdir, plan, self.rules)
        after = self.raw(pdir)
        self.assertEqual(after["overlay"]["visible"], False)
        self.assertEqual(after["overlay"]["sfx"], True)
        self.assertEqual(after["overlay"]["custom_keep"], "保留")
        self.assertEqual(len(after["overlay"]["segments"]), 1)
        self.assertEqual(after["overlay"]["theme"], "overlay")
        self.assertEqual(after["overlay"]["forms"], plan["write_spec"]["forms"])

    def test_overlay_missing_broll_section(self) -> None:
        pdir = self.make()
        data = self.raw(pdir)
        data.pop("broll")
        (pdir / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        plan = self.plan(pdir, layer="overlay", platform="xiaohongshu", refs="https://example.com/x")
        res = W.apply_write(pdir, plan, self.rules)
        self.assertTrue(res["changed"])
        after = self.raw(pdir)
        self.assertEqual(after["broll"]["refSources"][0]["value"], "https://example.com/x")
        self.assertEqual(after["overlay"]["theme"], "overlay")


class PlanHashAndFormatTests(unittest.TestCase):
    def test_plan_hash(self) -> None:
        plan = {"layer": "cover", "beats": [1, 2]}
        h = W.compute_plan_hash(plan)
        plan["plan_hash"] = h
        self.assertTrue(W.plan_hash_matches(plan))
        self.assertEqual(W.compute_plan_hash(plan), h)
        plan["beats"] = [1, 3]
        self.assertFalse(W.plan_hash_matches(plan))
        self.assertFalse(W.plan_hash_matches({"beats": []}))

    def test_format_value_and_changes(self) -> None:
        self.assertEqual(W.format_value(None), "（无）")
        self.assertEqual(W.format_value(True), "true")
        self.assertEqual(W.format_value(False), "false")
        self.assertEqual(W.format_value("白板"), "白板")
        self.assertEqual(W.format_value([]), "空")
        self.assertIn("a", W.format_value({"a": 1}))
        self.assertIn("x", W.format_value(["x", "y"]))
        text = W.format_changes([
            {"file": "project.json", "field": "broll.theme", "before": "notebook", "after": "whiteboard", "impact": "影响", "changed": True},
            {"file": "project.json", "field": "broll.sfx", "before": True, "after": True, "impact": "影响", "changed": False},
        ])
        self.assertIn("改动清单:", text)
        self.assertIn("broll.theme", text)
        self.assertIn("（无变化）", text)


class AppRunningGuardTests(WriteCase):
    def test_refuses_when_main_app_running_without_force(self) -> None:
        pdir = self.make()
        before = (pdir / "project.json").read_bytes()
        plan = self.plan(pdir)
        with mock.patch.object(W, "_spacecut_running", return_value=True):
            with self.assertRaises(M.EnvError) as ctx:
                W.apply_write(pdir, plan, self.rules)
        self.assertIn("--force", str(ctx.exception))
        self.assertEqual((pdir / "project.json").read_bytes(), before)
        self.assertFalse((pdir / "broll-src" / "beats.user.mjs").exists())

    def test_force_writes_with_warning(self) -> None:
        pdir = self.make()
        plan = self.plan(pdir)
        with mock.patch.object(W, "_spacecut_running", return_value=True):
            res = W.apply_write(pdir, plan, self.rules, force=True)
        self.assertTrue(res["changed"])
        self.assertTrue(any("--force" in w for w in res["warnings"]))
        self.assertTrue((pdir / "broll-src" / "beats.user.mjs").exists())

    def test_main_app_detection_ignores_cli_helpers(self) -> None:
        def fake_run(cmd, **kwargs):
            if "pgrep" in cmd[0]:
                return subprocess.CompletedProcess(cmd, 0, stdout="123\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout=cmd_out[0], stderr="")

        cmd_out = ["/Applications/SpaceCut.app/Contents/MacOS/SpaceCut --frame a b c"]
        with mock.patch.object(W.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
                mock.patch.object(W.subprocess, "run", side_effect=fake_run):
            detect = self._real_spacecut_running
            self.assertFalse(detect())
            cmd_out[0] = "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut -psn_0_12345"
            self.assertTrue(detect())
            cmd_out[0] = "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut"
            self.assertTrue(detect())


def itemgetter_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
