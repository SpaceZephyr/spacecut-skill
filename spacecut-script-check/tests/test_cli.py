#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命令行测试：退出码、JSON 输出、写报告文件、只读不写工程。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SCRIPTS

CLI = SCRIPTS / "script_check.py"


def run(args, cwd=None):
    return subprocess.run(
        [sys.executable, str(CLI)] + args,
        capture_output=True, text=True, cwd=cwd,
    )


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def base(self, *args):
        return ["--data-dir", self.data_dir] + list(args)

    def test_doctor(self):
        proc = run(self.base("--doctor"))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("环境可用", proc.stdout)

    def test_list_rules(self):
        proc = run(self.base("--list-rules"))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("SC-BLOCK-OFFSITE-DEAL", proc.stdout)

    def test_explain_rule(self):
        proc = run(self.base("--explain", "SC-WARN-AI-RIVAL"))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("原始定义", proc.stdout)

    def test_explain_unknown(self):
        proc = run(self.base("--explain", "SC-NOPE"))
        self.assertEqual(proc.returncode, 2)

    def test_no_input(self):
        proc = run(self.base("--platform", "xiaohongshu"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("没有任何输入", proc.stderr)

    def test_missing_platform(self):
        proc = run(self.base("--title", "标题"))
        self.assertEqual(proc.returncode, 2)

    def test_pass(self):
        proc = run(self.base("--platform", "xiaohongshu", "--title", "用 Agent 剪口播",
                             "--script-text", "今天讲三步。", "--coop", "none"))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("结论：通过", proc.stdout)

    def test_warn(self):
        proc = run(self.base("--platform", "xiaohongshu", "--title", "全网最强工具",
                             "--coop", "none"))
        self.assertEqual(proc.returncode, 10)
        self.assertIn("结论：有警告", proc.stdout)

    def test_block(self):
        proc = run(self.base("--platform", "xiaohongshu",
                             "--script-text", "想要的话加我微信。", "--coop", "none"))
        self.assertEqual(proc.returncode, 20)
        self.assertIn("结论：有硬拦截", proc.stdout)

    def test_json_output(self):
        proc = run(self.base("--platform", "douyin", "--title", "全网最强", "--json",
                             "--coop", "none"))
        self.assertEqual(proc.returncode, 10)
        data = json.loads(proc.stdout)
        self.assertEqual(data["platform"], "douyin")
        self.assertEqual(data["verdict"], "warn")

    def test_out_file(self):
        out = Path(self.data_dir) / "report.txt"
        proc = run(self.base("--platform", "xiaohongshu", "--title", "全网最强",
                             "--coop", "none", "--out", str(out)))
        self.assertEqual(proc.returncode, 10)
        self.assertTrue(out.exists())
        self.assertIn("结论：有警告", out.read_text(encoding="utf-8"))

    def test_script_file_and_tags(self):
        script = Path(self.data_dir) / "script.md"
        script.write_text("# 脚本\n\n第一句。\n第二句。\n", encoding="utf-8")
        proc = run(self.base("--platform", "bilibili", "--script", str(script),
                             "--tags", "AI,剪辑", "--coop", "none"))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("脚本 2 行", proc.stdout)

    def test_project_read_only(self):
        project = Path(self.data_dir) / "demo.srproj"
        project.mkdir()
        (project / "project.json").write_text(json.dumps({
            "version": 1, "name": "演示", "duration": 20.0, "media": {},
            "subtitles": {"cues": [
                {"id": "a1b2c3d4", "start": 0.0, "end": 2.0, "text": "想要的话加我微信"}]},
        }, ensure_ascii=False), encoding="utf-8")
        before = (project / "project.json").read_text(encoding="utf-8")
        proc = run(self.base("--platform", "xiaohongshu", "--project", str(project),
                             "--source", "subtitles", "--coop", "none"))
        self.assertEqual(proc.returncode, 20)
        self.assertEqual((project / "project.json").read_text(encoding="utf-8"), before)

    def test_baseline_override(self):
        script = "今天讲讲涨粉和流量，还有选题和复盘。" * 6
        proc = run(self.base("--platform", "xiaohongshu", "--script-text", script,
                             "--coop", "none", "--baseline", "ops=99", "--json"))
        data = json.loads(proc.stdout)
        self.assertNotIn("SC-WARN-OPS-DENSITY", [f["rule_id"] for f in data["findings"]])
        proc = run(self.base("--platform", "xiaohongshu", "--script-text", script,
                             "--coop", "none", "--json"))
        data = json.loads(proc.stdout)
        self.assertIn("SC-WARN-OPS-DENSITY", [f["rule_id"] for f in data["findings"]])

    def test_bad_baseline(self):
        proc = run(self.base("--platform", "xiaohongshu", "--title", "标题",
                             "--coop", "none", "--baseline", "ops"))
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
