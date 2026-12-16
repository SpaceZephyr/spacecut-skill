#!/usr/bin/env python3
"""工程模型测试：路径解析、原子写、布局复刻、BrollSpec 校验、指南解析。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import helpers as H
import br_model as M


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="br-model-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class PathTests(TempCase):
    def test_resolve_data_dir_rejects_inside_skill(self) -> None:
        with self.assertRaises(M.InputError):
            M.resolve_data_dir(str(H.SKILL / "data"))
        with self.assertRaises(M.InputError):
            M.resolve_data_dir(str(H.SKILL))

    def test_resolve_data_dir_env_and_arg(self) -> None:
        env_dir = self.tmp / "env-data"
        arg_dir = self.tmp / "arg-data"
        old = os.environ.get("SPACECUT_SKILLS_HOME")
        os.environ["SPACECUT_SKILLS_HOME"] = str(env_dir)
        try:
            self.assertEqual(M.resolve_data_dir(None), env_dir.resolve())
            self.assertEqual(M.resolve_data_dir(str(arg_dir)), arg_dir.resolve())
        finally:
            if old is None:
                os.environ.pop("SPACECUT_SKILLS_HOME", None)
            else:
                os.environ["SPACECUT_SKILLS_HOME"] = old

    def test_resolve_project_requires_explicit(self) -> None:
        with self.assertRaises(M.InputError):
            M.resolve_project(None)
        with self.assertRaises(M.InputError):
            M.resolve_project("   ")

    def test_resolve_project_by_path_and_root_name(self) -> None:
        root = self.tmp / "SpaceCut"
        pdir = H.make_project(root, name="2026-03-03-030303.srproj")
        self.assertEqual(M.resolve_project(str(pdir)), pdir.resolve())
        self.assertEqual(M.resolve_project(str(pdir / "project.json")), pdir.resolve())
        old = os.environ.get("SPACECUT_ROOT")
        os.environ["SPACECUT_ROOT"] = str(root)
        try:
            self.assertEqual(M.resolve_project("2026-03-03-030303.srproj"), pdir.resolve())
            self.assertEqual(M.resolve_project("2026-03-03-030303"), pdir.resolve())
            with self.assertRaises(M.EnvError):
                M.resolve_project("不存在的工程")
        finally:
            if old is None:
                os.environ.pop("SPACECUT_ROOT", None)
            else:
                os.environ["SPACECUT_ROOT"] = old

    def test_resolve_project_errors(self) -> None:
        empty = self.tmp / "空目录"
        empty.mkdir()
        with self.assertRaises(M.EnvError):
            M.resolve_project(str(empty))
        f = self.tmp / "note.txt"
        f.write_text("x", encoding="utf-8")
        with self.assertRaises(M.InputError):
            M.resolve_project(str(f))
        with self.assertRaises(M.EnvError):
            M.resolve_project(str(self.tmp / "没有这个目录.srproj"))

    def test_load_project_errors(self) -> None:
        with self.assertRaises(M.EnvError):
            M.load_project(self.tmp / "不存在")
        bad = self.tmp / "bad"
        bad.mkdir()
        (bad / "project.json").write_text("{不是 json", encoding="utf-8")
        with self.assertRaises(M.InputError):
            M.load_project(bad)
        arr = self.tmp / "arr"
        arr.mkdir()
        (arr / "project.json").write_text("[1,2]", encoding="utf-8")
        with self.assertRaises(M.InputError):
            M.load_project(arr)

    def test_list_projects(self) -> None:
        root = self.tmp / "SpaceCut"
        H.make_project(root, name="2026-01-01-000000.srproj", title="第一个")
        H.make_project(root, name="2026-01-02-000000.srproj", title="第二个")
        (root / "无关目录").mkdir()
        broken = root / "2026-01-03-000000.srproj"
        broken.mkdir()
        (broken / "project.json").write_text("{坏", encoding="utf-8")
        items = M.list_projects(root=root)
        names = [x["name"] for x in items]
        self.assertEqual(names, ["2026-01-01-000000.srproj", "2026-01-02-000000.srproj", "2026-01-03-000000.srproj"])
        self.assertEqual(items[0]["title"], "第一个")
        self.assertEqual(items[0]["cues"], 3)
        self.assertEqual(items[0]["broll_segments"], 0)
        self.assertEqual(items[1]["overlay_segments"], 0)
        self.assertIn("error", items[2])
        self.assertEqual(M.list_projects(root=self.tmp / "没有目录"), [])


class AtomicTests(TempCase):
    def test_atomic_write_and_backup(self) -> None:
        target = self.tmp / "sub" / "data.json"
        M.atomic_write_json(target, {"b": 1, "中文": "值"})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"b": 1, "中文": "值"})
        leftovers = [p.name for p in target.parent.iterdir() if ".tmp-" in p.name]
        self.assertEqual(leftovers, [])

        b1 = M.backup_file(target)
        b2 = M.backup_file(target)
        self.assertTrue(b1.name.startswith("data.json.bak-"))
        self.assertNotEqual(b1, b2)
        self.assertEqual(b1.read_text(encoding="utf-8"), target.read_text(encoding="utf-8"))
        self.assertEqual(b2.read_text(encoding="utf-8"), target.read_text(encoding="utf-8"))
        self.assertTrue(b2.name.endswith("-2"))

        M.atomic_write_text(target, "新内容")
        self.assertEqual(target.read_text(encoding="utf-8"), "新内容")
        self.assertNotEqual(b1.read_text(encoding="utf-8"), "新内容")
        self.assertEqual(json.loads(b1.read_text(encoding="utf-8")), {"b": 1, "中文": "值"})

    def test_backup_missing_raises(self) -> None:
        with self.assertRaises(M.EnvError):
            M.backup_file(self.tmp / "没有.txt")


class TextTests(unittest.TestCase):
    def test_emoji_and_dash(self) -> None:
        self.assertTrue(M.has_emoji("你好🚀"))
        self.assertFalse(M.has_emoji("你好，世界"))
        self.assertTrue(M.has_forbidden_dash("A—B"))
        self.assertTrue(M.has_forbidden_dash("A–B"))
        self.assertFalse(M.has_forbidden_dash("A，B"))
        self.assertEqual(M.sanitize_text("  🚀关键——步骤  "), "关键，步骤")
        self.assertEqual(M.clip_text("优化一下现在的见面风格", 8), "优化一下现在的见")
        self.assertEqual(M.clip_text("内容", 0), "")

    def test_canonical_hash_stable(self) -> None:
        a = {"x": 1, "y": [1, 2]}
        b = {"y": [1, 2], "x": 1}
        self.assertEqual(M.canonical_hash(a), M.canonical_hash(b))
        self.assertNotEqual(M.canonical_hash(a), M.canonical_hash({"x": 2, "y": [1, 2]}))

    def test_project_subtitles(self) -> None:
        cues = [
            {"start": 8.0, "end": 9.0, "text": "第二条"},
            {"start": 2.0, "end": 3.0, "text": "第一条🚀"},
            {"start": "坏", "end": 4, "text": "跳过"},
            {"start": 5.0, "end": 6.0, "text": "   "},
            {"start": 6.0, "end": 6.0, "text": "同刻"},
        ]
        out = M.project_subtitles({"subtitles": {"cues": cues}})
        self.assertEqual([c["text"] for c in out], ["第一条", "同刻", "第二条"])


class LayoutTests(TempCase):
    def _project(self, **kw) -> dict:
        pdir = H.make_project(self.tmp / "p", **kw)
        return json.loads((pdir / "project.json").read_text(encoding="utf-8"))

    def test_canvas_size_variants(self) -> None:
        self.assertEqual(M.canvas_size({"canvas": {"aspect": "3:4"}}), (1620.0, 2160.0))
        self.assertEqual(M.canvas_size({"canvas": {"aspect": "9:16"}}), (1080.0, 1920.0))
        self.assertEqual(M.canvas_size({"canvas": {"aspect": "16:9"}, "media": {"screenWidth": 1920, "screenHeight": 1080}}), (1920.0, 1080.0))
        self.assertEqual(M.canvas_size({"canvas": {"aspect": "16:9"}, "media": {"screenWidth": 2560, "screenHeight": 1440}}), (2560.0, 1440.0))
        self.assertEqual(M.canvas_size({"canvas": {"aspect": "1:1"}}), (1440.0, 1440.0))
        self.assertEqual(M.canvas_size({"canvas": {"aspect": "4:3"}}), (1920.0, 1440.0))
        self.assertEqual(M.canvas_size({"canvas": {"aspect": "4:5"}}), (1440.0, 1800.0))
        self.assertEqual(
            M.canvas_size({"canvas": {"aspect": "source"}, "media": {"screenWidth": 3420, "screenHeight": 2214}}),
            (3420.0, 2214.0),
        )

    def test_layout_with_camera_and_without(self) -> None:
        with_cam = self._project(with_camera=True)
        lay = M.layout(with_cam)
        self.assertEqual(lay, {"w": 1620, "h": 2160, "safeW": 1400, "safeH": 1210, "scale": 1.111, "top": 151})
        self.assertIsNotNone(M.camera_rect_topleft(with_cam))
        without_cam = self._project(name="2026-01-01-000001.srproj", with_camera=False)
        self.assertIsNone(M.camera_rect_topleft(without_cam))
        lay2 = M.layout(without_cam)
        self.assertEqual(lay2["safeH"], 1614)
        self.assertEqual(lay2["top"], 151)

    def test_camera_hidden_ignored(self) -> None:
        pdir = H.make_project(self.tmp / "p2")
        data = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
        data["camera"] = {"visible": False}
        self.assertIsNone(M.camera_rect_topleft(data))
        self.assertEqual(M.layout(data)["safeH"], 1614)


class SpecTests(TempCase):
    def setUp(self) -> None:
        super().setUp()
        self.rules = M.load_rules()

    def test_valid_specs(self) -> None:
        cover = {"visible": True, "theme": "notebook", "segments": [], "sfx": True, "refSources": []}
        self.assertEqual([x for x in M.validate_spec(cover, "cover", self.rules) if x["severity"] == "error"], [])
        overlay = {"visible": True, "theme": "overlay", "segments": [], "sfx": False, "forms": ["headline", "chip"], "refSources": []}
        self.assertEqual([x for x in M.validate_spec(overlay, "overlay", self.rules) if x["severity"] == "error"], [])
        seg = {"id": "b1", "at": 1.0, "dur": 5.0, "start": 0, "title": "标题"}
        cover2 = dict(cover, segments=[seg], canvasW=1620, canvasH=2160)
        self.assertEqual([x for x in M.validate_spec(cover2, "cover", self.rules) if x["severity"] == "error"], [])

    def test_invalid_cover_fields(self) -> None:
        bad = {
            "visible": "yes",
            "theme": "mg-cards",
            "segments": [{"id": "b1", "at": 1, "dur": 2, "start": 0}, {"id": "b1", "at": 3, "dur": -1, "start": 2}],
            "canvasW": 0,
            "canvasH": "高",
            "sfx": "开",
            "refSources": [{"id": "", "kind": "ftp", "value": " "}],
        }
        issues = M.validate_spec(bad, "cover", self.rules)
        fields = {x["field"] for x in issues if x["severity"] == "error"}
        for f in ("broll.visible", "broll.theme", "broll.segments[1].id", "broll.segments[1].dur", "broll.canvasW", "broll.canvasH", "broll.sfx", "broll.refSources[0].id", "broll.refSources[0].kind", "broll.refSources[0].value"):
            self.assertIn(f, fields)
        self.assertIn("broll.refSources", {x["field"] for x in M.validate_spec({"refSources": {}}, "cover", self.rules)})
        self.assertIn("broll.segments", {x["field"] for x in M.validate_spec({"segments": {}}, "cover", self.rules)})

    def test_invalid_overlay_and_none(self) -> None:
        issues = M.validate_spec({"theme": "whiteboard", "forms": ["headline", "banner"]}, "overlay", self.rules)
        fields = {x["field"] for x in issues if x["severity"] == "error"}
        self.assertIn("overlay.theme", fields)
        self.assertIn("overlay.forms", fields)
        none_issues = M.validate_spec(None, "cover", self.rules)
        self.assertEqual(none_issues[0]["severity"], "warning")
        self.assertIn("broll", none_issues[0]["field"])
        self.assertEqual(M.validate_spec("x", "cover", self.rules)[0]["severity"], "error")


GUIDE_COVER = """# 任务：给口播录屏写 B-roll 的 beats 数组（手绘风格：白板）
风格：白板（黑色马克笔）。每张卡的坐标系是卡片内部像素：宽 1400、高 1210，左上角 (0,0)，顶部约 220px 是标题区。
时间一律用逐字稿里的源时间（秒）。整条视频 14 秒，做 3 段左右，不是每句话都配。
## 逐字稿
[4.3-6.8] 优化一下现在的见面风
[8.2-10.2] 改成notion的设计形式
[10.5-12.7] 并且推送到github仓库
"""

GUIDE_OVERLAY = """# 任务：给口播录屏写「点缀」B-roll 的 beats 数组
这条视频只用这几种形式：headline（大字）、chip（顶部标签）
时间一律用逐字稿里的源时间（秒）。整条视频 55 秒，做 6 处左右。
已经有全屏 B-roll 的时间段（点缀不要和它们重叠）：2.0到20.4、22.0到35.4
## 逐字稿
[2.0-5.4] 第一步先把整个流程拆开
[12.0-15.4] 现在用统一入口把任务路由出去
"""


class GuideTests(TempCase):
    def test_parse_guide(self) -> None:
        parsed = M.parse_guide(GUIDE_COVER)
        self.assertEqual(parsed["card_w"], 1400)
        self.assertEqual(parsed["card_h"], 1210)
        self.assertEqual(parsed["top"], 220)
        self.assertEqual(parsed["wanted"], 3)
        self.assertEqual(parsed["theme_name"], "白板")
        self.assertEqual([c["start"] for c in parsed["cues"]], [4.3, 8.2, 10.5])
        self.assertEqual(parsed["cues"][1]["text"], "改成notion的设计形式")
        self.assertFalse(parsed["is_overlay"])
        p2 = M.parse_guide(GUIDE_OVERLAY)
        self.assertTrue(p2["is_overlay"])
        self.assertEqual(p2["wanted"], 6)
        self.assertEqual(p2["allowed_forms"], ["headline", "chip"])
        self.assertEqual(p2["busy"], [[2.0, 20.4], [22.0, 35.4]])
        self.assertEqual(len(p2["cues"]), 2)

    def test_parse_guide_busy_none(self) -> None:
        p = M.parse_guide(GUIDE_OVERLAY.replace("已经有全屏 B-roll 的时间段（点缀不要和它们重叠）：2.0到20.4、22.0到35.4", "已经有全屏 B-roll 的时间段（点缀不要和它们重叠）：没有"))
        self.assertEqual(p["busy"], [])

    def test_get_guide_cli(self) -> None:
        pdir = H.make_project(self.tmp / "cli", duration=14.0)
        stub = H.make_stub_guide(self.tmp, GUIDE_COVER)
        info = M.get_guide(pdir, layer="cover", spacecut_bin=stub)
        self.assertTrue(info["from_cli"])
        self.assertIn("--broll-guide", info["source"])
        self.assertEqual(info["wanted"], 3)
        self.assertEqual(info["layout"]["safeH"], 1210)
        self.assertEqual(info["layout"]["safeW"], 1400)
        self.assertEqual(info["layout"]["top"], 220)
        self.assertEqual(len(info["cues"]), 3)
        self.assertIsNone(info["cli_error"])

    def test_get_guide_cli_overlay(self) -> None:
        pdir = H.make_project(self.tmp / "cli2", duration=55.0, cues=H.long_cues())
        stub = H.make_stub_guide(self.tmp, GUIDE_OVERLAY)
        info = M.get_guide(pdir, layer="overlay", spacecut_bin=stub)
        self.assertTrue(info["from_cli"])
        self.assertEqual(info["wanted"], 6)
        self.assertEqual(info["allowed_forms"], ["headline", "chip"])
        self.assertEqual(info["busy"], [[2.0, 20.4], [22.0, 35.4]])
        self.assertEqual(len(info["cues"]), 2)

    def test_get_guide_fallback(self) -> None:
        pdir = H.make_project(self.tmp / "fb", duration=14.0)
        stub = H.make_stub_fail(self.tmp)
        info = M.get_guide(pdir, layer="cover", spacecut_bin=stub)
        self.assertFalse(info["from_cli"])
        self.assertIn("本地回退", info["source"])
        self.assertTrue(info["cli_error"])
        self.assertIn("宽 1400、高 1210", info["text"])
        self.assertIn("优化一下现在的见面风", info["text"])
        self.assertEqual(info["layout"]["safeH"], 1210)
        self.assertGreaterEqual(info["wanted"], 3)
        self.assertEqual(len(info["cues"]), 3)

    def test_get_guide_fallback_overlay_forms_and_busy(self) -> None:
        broll = {
            "visible": True,
            "theme": "notebook",
            "segments": [{"id": "b1", "at": 2.0, "dur": 5.0, "start": 0}],
            "sfx": True,
            "refSources": [],
        }
        overlay = {"visible": True, "theme": "overlay", "segments": [], "forms": ["headline", "sticker"], "sfx": False, "refSources": []}
        pdir = H.make_project(self.tmp / "fb2", duration=40.0, cues=H.long_cues(), broll=broll, overlay=overlay)
        stub = H.make_stub_fail(self.tmp)
        info = M.get_guide(pdir, layer="overlay", spacecut_bin=stub)
        self.assertEqual(info["allowed_forms"], ["headline", "sticker"])
        self.assertEqual(info["busy"], [[2.0, 7.0]])
        self.assertIn("headline", info["text"])
        self.assertIn("2.0到7.0", info["text"])
        self.assertTrue(info["source"].startswith("本地回退"))

    def test_get_guide_bad_layer(self) -> None:
        pdir = H.make_project(self.tmp / "badlayer")
        with self.assertRaises(M.InputError):
            M.get_guide(pdir, layer="other", spacecut_bin=H.make_stub_fail(self.tmp))

    def test_find_spacecut_bin_explicit_missing(self) -> None:
        with self.assertRaises(M.InputError):
            M.find_spacecut_bin(self.tmp / "没有这个可执行文件")


if __name__ == "__main__":
    unittest.main()
