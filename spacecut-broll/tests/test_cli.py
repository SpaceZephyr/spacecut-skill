#!/usr/bin/env python3
"""命令行测试：子进程调用 broll_tool.py，全部使用临时工程、假 SpaceCut 与临时数据目录。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers as H

TOOL = H.SCRIPTS / "broll_tool.py"


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="br-cli-"))
        self.root = self.tmp / "SpaceCut"
        self.data = self.tmp / "data"
        self.stub_fail = H.make_stub_fail(self.tmp)
        self.env = H.env_for_cli(self.stub_fail, self.data, {"SPACECUT_ROOT": str(self.root)})

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args: str, env: dict | None = None, expect: int | None = None) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            cwd=str(H.SKILL),
            env=env or self.env,
            timeout=180,
        )
        if expect is not None:
            self.assertEqual(proc.returncode, expect, msg=f"args={args}\nstdout={proc.stdout}\nstderr={proc.stderr}")
        return proc

    def make(self, name: str = "proj", **kw) -> Path:
        return H.make_project(self.root, name=name, **kw)

    def raw(self, pdir: Path) -> dict:
        return json.loads((pdir / "project.json").read_text(encoding="utf-8"))


class BasicCliTests(CliCase):
    def test_no_command_is_input_error(self) -> None:
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 2)

    def test_list_projects(self) -> None:
        self.make("2026-01-01-000000.srproj", title="甲")
        self.make("2026-01-02-000000.srproj", title="乙")
        proc = self.run_cli("list-projects", "--json", expect=0)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["projects"]), 2)
        self.assertEqual([p["title"] for p in data["projects"]], ["甲", "乙"])
        proc2 = self.run_cli("list-projects", expect=0)
        self.assertIn("候选工程", proc2.stdout)
        self.assertIn("甲", proc2.stdout)

    def test_list_projects_empty(self) -> None:
        proc = self.run_cli("list-projects", "--json", expect=0)
        self.assertEqual(json.loads(proc.stdout), {"projects": []})

    def test_unknown_project_and_missing_project(self) -> None:
        self.run_cli("status", "--project", str(self.tmp / "不存在.srproj"), expect=3)
        self.run_cli("status", expect=2)


class GuideCliTests(CliCase):
    def test_guide_fallback(self) -> None:
        pdir = self.make()
        proc = self.run_cli("guide", "--project", str(pdir), "--json", expect=0)
        data = json.loads(proc.stdout)
        self.assertFalse(data["from_cli"])
        self.assertTrue(data["source"].startswith("本地回退"))
        self.assertIn("宽 1400、高 1210", data["text"])
        self.assertEqual(data["layout"]["safeH"], 1210)
        self.assertEqual(data["cues_count"], 3)
        proc2 = self.run_cli("guide", "--project", str(pdir), expect=0)
        self.assertIn("指南来源", proc2.stdout)
        self.assertIn("逐字稿", proc2.stdout)

    def test_guide_from_cli_stub(self) -> None:
        pdir = self.make()
        guide_text = (
            "# 任务：给口播录屏写 B-roll 的 beats 数组（手绘风格：白板）\n"
            "风格：白板（黑色马克笔）。每张卡的坐标系是卡片内部像素：宽 1400、高 1180，左上角 (0,0)，顶部约 220px 是标题区。\n"
            "时间一律用逐字稿里的源时间（秒）。整条视频 14 秒，做 4 段左右。\n"
            "## 逐字稿\n[4.3-6.8] 优化一下现在的见面风\n"
        )
        stub = H.make_stub_guide(self.tmp, guide_text)
        env = H.env_for_cli(stub, self.data, {"SPACECUT_ROOT": str(self.root)})
        proc = self.run_cli("guide", "--project", str(pdir), "--json", env=env, expect=0)
        data = json.loads(proc.stdout)
        self.assertTrue(data["from_cli"])
        self.assertEqual(data["wanted"], 4)
        self.assertEqual(data["layout"]["safeH"], 1180)
        self.assertEqual(data["layout"]["top"], 220)
        self.assertEqual(data["cues_count"], 1)

    def test_guide_overlay(self) -> None:
        pdir = self.make()
        proc = self.run_cli("guide", "--project", str(pdir), "--layer", "overlay", "--json", expect=0)
        data = json.loads(proc.stdout)
        self.assertEqual(data["layer"], "overlay")
        self.assertIn("点缀", data["text"])
        self.assertEqual(data["allowed_forms"], ["headline", "chip", "icons", "sticker"])

    def test_guide_no_subtitles(self) -> None:
        pdir = self.make(cues=[])
        data = self.raw(pdir)
        data["subtitles"]["cues"] = []
        (pdir / "project.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        proc = self.run_cli("guide", "--project", str(pdir), "--json", expect=20)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["error"], "no_subtitles")
        self.assertIn("还没有字幕", payload["message"])
        proc2 = self.run_cli("guide", "--project", str(pdir), expect=20)
        self.assertIn("还没有字幕", proc2.stderr)


class StatusCliTests(CliCase):
    def test_status_fresh_project(self) -> None:
        pdir = self.make()
        proc = self.run_cli("status", "--project", str(pdir), "--json", expect=0)
        data = json.loads(proc.stdout)
        self.assertEqual(data["duration"], 14.0)
        self.assertEqual(data["subtitles"]["count"], 3)
        self.assertEqual(set(data["layers"].keys()), {"cover", "overlay"})
        cover = data["layers"]["cover"]
        self.assertTrue(cover["exists"])
        self.assertFalse(cover["issues"])
        self.assertEqual(cover["spec"]["theme"], "notebook")
        self.assertFalse(cover["beats_user_exists"])
        self.assertIsNone(cover["render_status"])
        self.assertEqual(cover["current_layout"]["safeH"], 1210)
        self.assertFalse(data["layers"]["overlay"]["exists"])
        self.assertEqual(data["errors_count"], 0)
        self.assertEqual(data["warnings_count"], 0)
        proc2 = self.run_cli("status", "--project", str(pdir), expect=0)
        self.assertIn("字幕: 3 条", proc2.stdout)
        self.assertIn("[cover]", proc2.stdout)
        self.assertIn("未创建", proc2.stdout)
        # 只看一层
        proc3 = self.run_cli("status", "--project", str(pdir), "--layer", "cover", "--json", expect=0)
        self.assertEqual(list(json.loads(proc3.stdout)["layers"].keys()), ["cover"])

    def test_status_invalid_config_exit_20(self) -> None:
        broll = {"visible": True, "theme": "mg-cards", "segments": [], "sfx": True, "refSources": []}
        pdir = self.make(broll=broll)
        proc = self.run_cli("status", "--project", str(pdir), "--json", expect=20)
        data = json.loads(proc.stdout)
        self.assertEqual(data["errors_count"], 1)
        self.assertTrue(data["layers"]["cover"]["issues"])
        proc2 = self.run_cli("status", "--project", str(pdir), expect=20)
        self.assertIn("错误:", proc2.stdout)

    def test_status_warnings_exit_10(self) -> None:
        # 有渲染产物但没有 canvasW/canvasH 记录
        broll = {
            "visible": True,
            "theme": "notebook",
            "segments": [],
            "sfx": True,
            "refSources": [],
            "file": "broll/旧输出.mov",
        }
        pdir = self.make(broll=broll)
        proc = self.run_cli("status", "--project", str(pdir), "--json", expect=10)
        data = json.loads(proc.stdout)
        self.assertEqual(data["errors_count"], 0)
        self.assertGreaterEqual(data["warnings_count"], 1)
        cover = data["layers"]["cover"]
        self.assertEqual(cover["output_file"], "broll/旧输出.mov")
        self.assertFalse(cover["output_exists"])
        # 渲染失败状态同样给警告
        src = pdir / "broll-src"
        src.mkdir()
        (src / "status.json").write_text(json.dumps({"state": "failed", "message": "构建失败"}), encoding="utf-8")
        proc2 = self.run_cli("status", "--project", str(pdir), "--json", expect=10)
        data2 = json.loads(proc2.stdout)
        self.assertEqual(data2["layers"]["cover"]["render_status"]["state"], "failed")

    def test_status_successful_render(self) -> None:
        broll = {
            "visible": True,
            "theme": "notebook",
            "segments": [{"id": "b1", "at": 2.0, "dur": 8.0, "start": 0, "title": "标题"}],
            "sfx": True,
            "refSources": [],
            "file": "broll/broll-1.mov",
            "canvasW": 1620,
            "canvasH": 2160,
        }
        pdir = self.make(broll=broll)
        (pdir / "broll").mkdir()
        (pdir / "broll" / "broll-1.mov").write_bytes(b"x" * 16)
        src = pdir / "broll-src"
        src.mkdir()
        (src / "status.json").write_text(json.dumps({"state": "done", "message": "1 段"}), encoding="utf-8")
        (src / "beats.user.mjs").write_text("export default { beats: [] };\n", encoding="utf-8")
        (src / "beats.mjs").write_text("export default { beats: [] };\n", encoding="utf-8")
        proc = self.run_cli("status", "--project", str(pdir), "--json", expect=0)
        data = json.loads(proc.stdout)
        cover = data["layers"]["cover"]
        self.assertEqual(cover["render_status"]["state"], "done")
        self.assertTrue(cover["beats_user_exists"])
        self.assertTrue(cover["beats_wrapper_exists"])
        self.assertEqual(cover["output_exists"], True)
        self.assertEqual(cover["output_bytes"], 16)
        self.assertEqual(cover["segment_count"], 1)
        self.assertEqual(cover["segments"][0]["id"], "b1")
        self.assertEqual(cover["warnings"], [])


class PlanCheckCliTests(CliCase):
    def test_plan_short_cover_warn_and_check(self) -> None:
        pdir = self.make(duration=14.0)
        before = (pdir / "project.json").read_text(encoding="utf-8")
        proc = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "xiaohongshu", "--layer", "cover",
            "--data-dir", str(self.data), "--json", expect=10,
        )
        self.assertEqual((pdir / "project.json").read_text(encoding="utf-8"), before)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["check"]["exit_code"], 10)
        self.assertEqual(payload["plan"]["layer"], "cover")
        self.assertEqual(len(payload["plan"]["beats"]), 1)
        plan_path = Path(payload["plan_path"])
        self.assertTrue(plan_path.exists())
        self.assertEqual(plan_path.parent, (self.data / "broll" / "plans").resolve())
        # 非 json 输出
        proc_text = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "xiaohongshu", "--layer", "cover",
            "--data-dir", str(self.data), expect=10,
        )
        self.assertIn("方案编号", proc_text.stdout)
        self.assertIn("质量门检查结果", proc_text.stdout)
        self.assertIn("方案已保存", proc_text.stdout)
        # check 同一方案
        proc_check = self.run_cli("check", "--plan", str(plan_path), "--json", expect=10)
        res = json.loads(proc_check.stdout)["result"]
        self.assertEqual(res["exit_code"], 10)
        self.assertIn("beats_count", {w["code"] for w in res["warnings"]})
        proc_check2 = self.run_cli("check", "--plan", str(plan_path), expect=10)
        self.assertIn("质量门检查结果", proc_check2.stdout)

    def test_plan_long_cover_clean(self) -> None:
        pdir = self.make(name="long", duration=55.0, cues=H.long_cues())
        env = H.env_for_cli(self.stub_fail, self.data, {"SPACECUT_ROOT": str(self.root)})
        env.pop("SPACECUT_SKILLS_HOME")
        proc = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "bilibili", "--layer", "cover",
            "--data-dir", str(self.data), "--json", env=env, expect=0,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["check"]["exit_code"], 0)
        self.assertEqual(payload["check"]["errors"], [])
        self.assertEqual(payload["check"]["warnings"], [])
        self.assertEqual(len(payload["plan"]["beats"]), 3)
        self.assertEqual(payload["plan"]["theme"], "notebook")
        self.assertEqual(payload["plan"]["timeline_source"], "工程字幕")

    def test_plan_uses_skills_home_env(self) -> None:
        pdir = self.make(name="envdata", duration=55.0, cues=H.long_cues())
        proc = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "bilibili", "--layer", "cover", "--json", expect=0
        )
        payload = json.loads(proc.stdout)
        self.assertTrue(Path(payload["plan_path"]).resolve().is_relative_to((self.data / "broll" / "plans").resolve()))

    def test_plan_overlay_cli(self) -> None:
        pdir = self.make(name="ovlong", duration=55.0, cues=H.long_cues())
        proc = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "bilibili", "--layer", "overlay",
            "--data-dir", str(self.data), "--json", expect=0,
        )
        payload = json.loads(proc.stdout)
        plan = payload["plan"]
        self.assertEqual(plan["layer"], "overlay")
        self.assertEqual(plan["theme"], "overlay")
        self.assertTrue(plan["beats"])
        self.assertTrue({b["form"] for b in plan["beats"]} <= {"headline", "chip", "icons", "sticker"})
        self.assertEqual(payload["check"]["exit_code"], 0)
        self.assertNotIn("draw:", plan["beats_code"])

    def test_plan_errors(self) -> None:
        pdir = self.make(name="errs")
        # 未知平台 -> 退出码 2
        proc = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "myspace", "--data-dir", str(self.data), "--json", expect=2
        )
        self.assertEqual(json.loads(proc.stdout)["error"], "input")
        # 非法主题 -> 退出码 2
        self.run_cli(
            "plan", "--project", str(pdir), "--platform", "bilibili", "--theme", "mg-cards",
            "--data-dir", str(self.data), expect=2,
        )
        # 未知层 -> argparse 退出码 2
        self.assertEqual(self.run_cli(
            "plan", "--project", str(pdir), "--platform", "bilibili", "--layer", "other",
            "--data-dir", str(self.data),
        ).returncode, 2)
        # 缺少 --platform -> argparse 退出码 2
        self.assertEqual(self.run_cli("plan", "--project", str(pdir), "--data-dir", str(self.data)).returncode, 2)
        # 数据目录放在 Skill 目录里 -> 退出码 2
        proc2 = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "bilibili",
            "--data-dir", str(H.SKILL / "data"), "--json", expect=2,
        )
        self.assertIn("Skill 目录", json.loads(proc2.stdout)["message"])
        # 无字幕 -> 退出码 20
        p2 = self.make(name="nocue", cues=[])
        d = self.raw(p2)
        d["subtitles"]["cues"] = []
        (p2 / "project.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        proc3 = self.run_cli(
            "plan", "--project", str(p2), "--platform", "bilibili", "--data-dir", str(self.data), "--json", expect=20
        )
        self.assertEqual(json.loads(proc3.stdout)["error"], "gate")

    def test_plan_with_script_and_refs(self) -> None:
        pdir = self.make(name="scr", duration=55.0, cues=H.long_cues())
        script = self.tmp / "script.txt"
        lines = [f"[{2.0 + i * 5.0:.1f}-{5.4 + i * 5.0:.1f}] 脚本第{i + 1}段内容" for i in range(10)]
        script.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = self.run_cli(
            "plan", "--project", str(pdir), "--platform", "bilibili", "--script", str(script),
            "--refs", "https://example.com/a,https://example.com/b", "--thesis", "用「抽屉」从「打开」变成「合上」来证明收纳能省时间",
            "--data-dir", str(self.data), "--json", expect=0,
        )
        payload = json.loads(proc.stdout)
        plan = payload["plan"]
        self.assertEqual(plan["timeline_source"], "script")
        self.assertEqual(plan["motion_thesis"]["sentence"].rstrip("。"), "用「抽屉」从「打开」变成「合上」来证明收纳能省时间")
        self.assertEqual([r["value"] for r in plan["write_spec"]["refSources"]], ["https://example.com/a", "https://example.com/b"])

    def test_check_missing_plan(self) -> None:
        self.run_cli("check", "--plan", str(self.tmp / "没有.json"), expect=2)
        bad = self.tmp / "bad.json"
        bad.write_text("{坏", encoding="utf-8")
        self.run_cli("check", "--plan", str(bad), expect=2)


class WriteCliTests(CliCase):
    def make_plan(self, pdir: Path, platform: str = "bilibili", layer: str = "cover", expect: int = 0) -> Path:
        proc = self.run_cli(
            "plan", "--project", str(pdir), "--platform", platform, "--layer", layer,
            "--data-dir", str(self.data), "--json", expect=expect,
        )
        return Path(json.loads(proc.stdout)["plan_path"])

    def test_write_requires_confirm(self) -> None:
        pdir = self.make(name="w1", duration=55.0, cues=H.long_cues())
        plan_path = self.make_plan(pdir)
        before = (pdir / "project.json").read_text(encoding="utf-8")
        proc = self.run_cli("write", "--project", str(pdir), "--plan", str(plan_path), expect=2)
        self.assertIn("未提供 --confirm", proc.stdout)
        self.assertIn("改动清单", proc.stdout)
        self.assertIn("export default", proc.stdout)
        self.assertEqual((pdir / "project.json").read_text(encoding="utf-8"), before)
        self.assertFalse((pdir / "broll-src").exists())
        proc2 = self.run_cli("write", "--project", str(pdir), "--plan", str(plan_path), "--json", expect=2)
        payload = json.loads(proc2.stdout)
        self.assertFalse(payload["confirmed"])
        self.assertFalse(payload["written"])
        self.assertTrue(payload["changes"])
        self.assertIn("--confirm", payload["next_command"])

    def test_write_confirm_and_idempotent(self) -> None:
        pdir = self.make(name="w2", duration=55.0, cues=H.long_cues())
        plan_path = self.make_plan(pdir)
        proc = self.run_cli("write", "--project", str(pdir), "--plan", str(plan_path), "--confirm", "--json")
        self.assertIn(proc.returncode, (0, 10), msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["changed"])
        self.assertTrue(payload["backups"])
        self.assertTrue(payload["rollback"])
        after = self.raw(pdir)
        self.assertEqual(after["broll"]["theme"], "notebook")
        beats = pdir / "broll-src" / "beats.user.mjs"
        self.assertTrue(beats.exists())
        self.assertIn("export default", beats.read_text(encoding="utf-8"))
        self.assertIn(payload["verification"]["js_syntax_ok"], (True, None))
        self.assertEqual(after["subtitles"]["cues"], H.long_cues())
        # 非 json 输出
        proc_text = self.run_cli("write", "--project", str(pdir), "--plan", str(plan_path), "--confirm")
        self.assertIn(proc_text.returncode, (0, 10))
        self.assertIn("没有需要写入的改动", proc_text.stdout)

    def test_write_text_output(self) -> None:
        pdir = self.make(name="w3")
        plan_path = self.make_plan(pdir, platform="xiaohongshu", expect=10)
        proc = self.run_cli("write", "--project", str(pdir), "--plan", str(plan_path), "--confirm")
        self.assertIn(proc.returncode, (0, 10))
        self.assertIn("已写入工程", proc.stdout)
        self.assertIn("写入后校验", proc.stdout)
        self.assertIn("回滚方法", proc.stdout)
        self.assertIn("cp -p", proc.stdout)
        self.assertIn("broll-src/beats.user.mjs", proc.stdout)

    def test_write_overlay(self) -> None:
        pdir = self.make(name="w4", duration=55.0, cues=H.long_cues())
        plan_path = self.make_plan(pdir, layer="overlay", platform="bilibili", expect=0)
        proc = self.run_cli("write", "--project", str(pdir), "--plan", str(plan_path), "--confirm", "--json")
        self.assertIn(proc.returncode, (0, 10))
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["changed"])
        after = self.raw(pdir)
        self.assertEqual(after["overlay"]["theme"], "overlay")
        self.assertTrue((pdir / "overlay-src" / "beats.user.mjs").exists())
        self.assertFalse((pdir / "broll-src" / "beats.user.mjs").exists())
        self.assertTrue(payload["verification"]["project_json"].startswith("JSON 合法"))

    def test_write_tampered_plan_rejected(self) -> None:
        pdir = self.make(name="w5")
        plan_path = self.make_plan(pdir, platform="xiaohongshu", expect=10)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["beats"][0]["title"] = "手工改过的标题"
        plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        before = (pdir / "project.json").read_text(encoding="utf-8")
        proc = self.run_cli("write", "--project", str(pdir), "--plan", str(plan_path), "--confirm", "--json", expect=20)
        self.assertEqual(json.loads(proc.stdout)["error"], "gate")
        self.assertEqual((pdir / "project.json").read_text(encoding="utf-8"), before)
        self.assertFalse((pdir / "broll-src").exists())

    def test_write_missing_plan_and_project(self) -> None:
        pdir = self.make(name="w6")
        self.run_cli("write", "--project", str(pdir), "--plan", str(self.tmp / "没有.json"), "--confirm", expect=2)
        plan_path = self.make_plan(pdir, platform="xiaohongshu", expect=10)
        self.run_cli("write", "--project", str(self.tmp / "没有.srproj"), "--plan", str(plan_path), "--confirm", expect=3)


if __name__ == "__main__":
    unittest.main()
