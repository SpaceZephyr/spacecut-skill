#!/usr/bin/env python3
"""命令行端到端测试：status、candidates、plan、apply、restore 的退出码与输出。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import P, W, SCRIPTS, base_project, cleanup_dir, tmp_dir, write_project

TOOL = SCRIPTS / "edit_tool.py"


def run_cli(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    e = os.environ.copy()
    # 测试里屏蔽宿主机的 App 运行状态，保证退出码可复现
    e["PATH"] = "/nonexistent-spacecut-edit-test"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(TOOL)] + args, capture_output=True, text=True, env=e, timeout=60)


def low_project(root: Path) -> Path:
    phrases = [
        P(0.0, 1.2, [W(0.0, "嗯"), W(0.6, "我们"), W(0.9, "开始", "。")], "p1"),
        P(2.0, 3.2, [W(2.1, "我们"), W(2.4, "开始"), W(2.7, "吧", "。")], "p2"),
        P(5.0, 6.0, [W(5.0, "我"), W(5.2, "我"), W(5.4, "们")], "p3"),
    ]
    project = base_project(
        duration=10.0,
        speed=2.0,
        cuts=[{"start": 3.5, "end": 3.8}],
        auto_cuts=[{"id": "c1", "kind": "repeat", "ranges": [{"start": 3.5, "end": 3.8}], "text": "旧", "reason": "旧记录", "applied": True}],
        from_words=True,
        splits=[1.6],
    )
    return write_project(root, project, {"version": 2, "duration": 10.0, "phrases": phrases})


class CliFlowTest(unittest.TestCase):
    def setUp(self):
        self.root = tmp_dir()
        self.pdir = low_project(self.root)
        self.env = {"SPACECUT_SKILLS_HOME": str(self.root / "data")}

    def tearDown(self):
        cleanup_dir(self.root)

    def test_projects_lists_candidates(self):
        r = run_cli(["projects", "--root", str(self.root), "--json"], self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["count"], 1)
        row = data["projects"][0]
        self.assertTrue(row["readable"])
        self.assertTrue(row["has_analysis"])
        self.assertEqual(row["cuts_count"], 1)
        r2 = run_cli(["projects", "--root", str(self.root)], self.env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("候选工程列表", r2.stdout)
        r3 = run_cli(["projects", "--root", str(self.root / "no-such-dir")], self.env)
        self.assertEqual(r3.returncode, 3)

    def test_status_and_candidates_json(self):
        r = run_cli(["status", "--project", str(self.pdir), "--json"], self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads(r.stdout)
        self.assertEqual(st["project"]["name"], "测试工程")
        self.assertEqual(st["cuts"]["count"], 1)
        self.assertAlmostEqual(st["output_duration"], round((10 - 0.3) / 2, 3), places=2)
        self.assertTrue(st["subtitles"]["fromWords"])
        self.assertEqual(st["analysis"]["phrases"], 3)
        self.assertGreater(st["analysis"]["words"], 5)

        r = run_cli(["candidates", "--project", str(self.pdir), "--json"], self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        cd = json.loads(r.stdout)
        self.assertGreater(cd["count"], 0)
        for key in ("start", "end", "type", "text", "risk", "keep_ref", "reason"):
            self.assertIn(key, cd["candidates"][0])
        self.assertEqual(len(cd["candidates"]), cd["count"])

        # 非 JSON 模式：中文审核表，并写出候选 JSON 文件
        r = run_cli(["candidates", "--project", str(self.pdir)], self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("候选审核表", r.stdout)
        self.assertIn("候选 JSON：", r.stdout)
        self.assertTrue(Path(str(self.root / "data")).exists())

    def test_plan_apply_confirm_restore(self):
        plan_file = self.root / "plan.json"
        r = run_cli(["plan", "--project", str(self.pdir), "--out", str(plan_file)], self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(plan_file.exists())
        self.assertIn("逐条改动方案", r.stdout)
        self.assertIn("未写入工程", r.stdout)
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        self.assertEqual(plan["plan_id"], json.loads(run_cli(["plan", "--project", str(self.pdir), "--out", str(plan_file), "--json"], self.env).stdout)["plan_id"])

        # 不带 --confirm：非零退出，不改工程
        before = (self.pdir / "project.json").read_bytes()
        r = run_cli(["apply", "--project", str(self.pdir), "--plan", str(plan_file)], self.env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("未加 --confirm", r.stdout)
        self.assertEqual((self.pdir / "project.json").read_bytes(), before)
        self.assertEqual(list(self.pdir.glob("project.json.bak-*")), [])

        # 带 --confirm：写入成功、备份存在
        r = run_cli(["apply", "--project", str(self.pdir), "--plan", str(plan_file), "--confirm", "--json"], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = json.loads(r.stdout)
        self.assertTrue(res["written"])
        self.assertTrue(Path(res["backup"]).exists())
        self.assertTrue(Path(res["backup"]).read_bytes() == before)
        written = json.loads((self.pdir / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(written["cuts"], plan["merged_cuts"])
        self.assertEqual(len(written["autoCuts"]), 1 + len(plan["changes"]))

        # 重复 apply：幂等
        r = run_cli(["apply", "--project", str(self.pdir), "--plan", str(plan_file), "--confirm", "--json"], self.env)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(json.loads(r.stdout).get("idempotent"))

        # restore：不带 --confirm 被拒；带 --confirm 恢复一条
        target = [ch["id"] for ch in plan["changes"] if ch["type"] == "stutter"][0]
        after_apply = (self.pdir / "project.json").read_bytes()
        r = run_cli(["restore", "--project", str(self.pdir), "--ids", target], self.env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("未加 --confirm", r.stdout)
        self.assertEqual((self.pdir / "project.json").read_bytes(), after_apply)
        r = run_cli(["restore", "--project", str(self.pdir), "--ids", target, "--confirm", "--json"], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(json.loads(r.stdout)["written"])
        restored = json.loads((self.pdir / "project.json").read_text(encoding="utf-8"))
        rec = [it for it in restored["autoCuts"] if it["id"] == target][0]
        self.assertFalse(rec["applied"])

    def test_high_risk_cli_requires_flag(self):
        root = tmp_dir()
        try:
            phrases = [
                P(0.0, 1.2, [W(0.0, "我"), W(0.2, "们"), W(0.4, "开"), W(0.6, "始"), W(0.8, "吧", "。")], "p1"),
                P(1.5, 3.0, [W(1.6, "我"), W(1.8, "们"), W(2.0, "开"), W(2.2, "始"), W(2.4, "吧")], "p2"),
            ]
            pdir = write_project(root, base_project(duration=4.0, speed=1.0, from_words=True),
                                 {"version": 2, "duration": 4.0, "phrases": phrases})
            plan_file = root / "plan-high.json"
            r = run_cli(["plan", "--project", str(pdir), "--kinds", "rephrase", "--out", str(plan_file)], self.env)
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
            self.assertEqual(plan["risk_summary"]["high"], 1)
            before = (pdir / "project.json").read_bytes()
            r = run_cli(["apply", "--project", str(pdir), "--plan", str(plan_file), "--confirm"], self.env)
            self.assertEqual(r.returncode, 2)
            self.assertIn("--allow-high-risk", r.stdout)
            self.assertEqual((pdir / "project.json").read_bytes(), before)
            r = run_cli(["apply", "--project", str(pdir), "--plan", str(plan_file), "--confirm", "--allow-high-risk"], self.env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotEqual((pdir / "project.json").read_bytes(), before)
        finally:
            cleanup_dir(root)

    def test_errors_exit_codes(self):
        r = run_cli(["status", "--project", str(self.root / "不存在.srproj")], self.env)
        self.assertEqual(r.returncode, 3)

        # 没有 analysis.json 的工程：candidates 返回 3
        root2 = tmp_dir()
        try:
            pdir = write_project(root2, base_project(), None)
            r = run_cli(["candidates", "--project", str(pdir)], self.env)
            self.assertEqual(r.returncode, 3)
            self.assertIn("analysis.json", r.stderr)
            # 数据目录放到 Skill 目录里：拒绝
            skill_dir = SCRIPTS.parent
            r = run_cli(["plan", "--project", str(self.pdir), "--data-dir", str(skill_dir)], self.env)
            self.assertEqual(r.returncode, 2)
            # 参数错误
            r = run_cli(["plan", "--project", str(self.pdir), "--only", "bad"], self.env)
            self.assertEqual(r.returncode, 2)
        finally:
            cleanup_dir(root2)


if __name__ == "__main__":
    unittest.main()
