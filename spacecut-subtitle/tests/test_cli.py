#!/usr/bin/env python3
"""CLI 方案与确认写入流程测试（不需要真实 SpaceCut 工程）。"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import subtitle


def make_project(root: Path) -> Path:
    pdir = root / "2026-03-03-030303.srproj"
    (pdir / "autocut").mkdir(parents=True, exist_ok=True)
    project = {
        "name": "合成测试工程",
        "duration": 5.0,
        "canvas": {"aspect": "16:9"},
        "media": {"screenWidth": 1920, "screenHeight": 1080},
        "subtitles": {
            "visible": True,
            "cues": [],
            "size": 0.036,
            "color": "#FFE14A",
            "stroke": "#141414",
            "fromWords": True,
            "position": "bottom",
        },
    }
    (pdir / "project.json").write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    analysis = {
        "version": 2,
        "duration": 5.0,
        "phrases": [
            {
                "id": "p1",
                "start": 0.5,
                "end": 1.5,
                "words": [
                    {"t": 0.5, "text": "今天"},
                    {"t": 1.0, "text": "天气", "p": "。"},
                ],
            }
        ],
    }
    (pdir / "autocut" / "analysis.json").write_text(
        json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return pdir


def call_cli(argv):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = subtitle.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestCliPlanConfirm(unittest.TestCase):
    def test_plan_does_not_write_and_confirm_executes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root)
            out_dir = root / "out"
            data_dir = root / "data"
            before_project = (pdir / "project.json").read_bytes()
            base = ["--project", str(pdir), "--out-dir", str(out_dir), "--data-dir", str(data_dir), "--write-back"]
            code, out, err = call_cli(base + ["--json"])
            self.assertEqual(code, 0, err)
            plan = json.loads(out)
            token = plan["token"]
            self.assertEqual(plan["mode"], "plan")
            self.assertFalse(out_dir.exists(), "方案阶段不应写出文件")
            self.assertFalse(data_dir.exists(), "方案阶段不应创建数据目录")
            self.assertEqual((pdir / "project.json").read_bytes(), before_project)
            self.assertEqual(list(pdir.glob("project.json.bak-*")), [])
            fields = [e["field"] for e in plan["entries"]]
            self.assertIn("subtitles.cues", fields)
            self.assertIn("字幕内容（SRT）", fields)
            self.assertIn("字幕内容（ASS）", fields)
            for e in plan["entries"]:
                for key in ("file", "field", "before", "after", "impact"):
                    self.assertTrue(e[key])

            # 错误方案编号不写入
            bad_code, _, bad_err = call_cli(base + ["--json", "--confirm", "BADTOKEN0000"])
            self.assertEqual(bad_code, 2)
            self.assertIn("不匹配", bad_err)
            self.assertFalse(out_dir.exists())

            # 确认后执行，带 --force 跳过 App 运行检测
            code2, out2, err2 = call_cli(base + ["--json", "--confirm", token, "--force"])
            self.assertEqual(code2, 0, err2)
            result = json.loads(out2)
            self.assertEqual(result["mode"], "execute")
            self.assertTrue(result["write_back"]["changed"])
            self.assertTrue(Path(result["write_back"]["backup"]).exists())
            self.assertTrue((out_dir / "2026-03-03-030303.srt").exists())
            self.assertTrue((out_dir / "2026-03-03-030303.ass").exists())
            self.assertTrue((out_dir / "2026-03-03-030303.report.txt").exists())
            data = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            subs = data["subtitles"]
            self.assertFalse(subs["fromWords"])
            self.assertEqual(subs["color"], "#FFE14A")
            self.assertEqual(len(subs["cues"]), 1)
            self.assertEqual(subs["cues"][0]["text"], "今天天气")
            self.assertRegex(subs["cues"][0]["id"], r"^[0-9A-F]{8}$")
            self.assertEqual(len(list(pdir.glob("project.json.bak-*"))), 1)

            # 旧方案编号因文件已变化而失效
            stale_code, _, _ = call_cli(base + ["--json", "--confirm", token, "--force"])
            self.assertEqual(stale_code, 2)
            self.assertEqual(len(list(pdir.glob("project.json.bak-*"))), 1)

            # 重复运行：方案编号更新，第二次写回幂等不新增工程备份
            code3, out3, _ = call_cli(base + ["--json"])
            self.assertEqual(code3, 0)
            token2 = json.loads(out3)["token"]
            code4, out4, err4 = call_cli(base + ["--json", "--confirm", token2, "--force"])
            self.assertEqual(code4, 0, err4)
            result2 = json.loads(out4)
            self.assertFalse(result2["write_back"]["changed"])
            self.assertIsNone(result2["write_back"]["backup"])
            self.assertEqual(len(list(pdir.glob("project.json.bak-*"))), 1)
            data2 = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data2["subtitles"]["cues"]), 1)

    def test_check_mode_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srt = root / "in.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n今天天气\n", encoding="utf-8")
            data_dir = root / "data"
            code, out, _ = call_cli(["--srt-in", str(srt), "--check", "--json", "--data-dir", str(data_dir)])
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["mode"], "check")
            self.assertEqual(payload["errors"], 0)
            self.assertFalse(data_dir.exists())
            # 重叠在检查模式返回 20 且不写文件
            srt2 = root / "bad.srt"
            srt2.write_text(
                "1\n00:00:00,000 --> 00:00:02,000\n第一句\n\n"
                "2\n00:00:01,000 --> 00:00:03,000\n第二句\n",
                encoding="utf-8",
            )
            code2, out2, _ = call_cli(["--srt-in", str(srt2), "--check", "--json", "--data-dir", str(data_dir)])
            self.assertEqual(code2, 20)
            self.assertEqual(json.loads(out2)["errors"], 1)

    def test_no_project_write_back_without_explicit_project(self):
        code, _, err = call_cli(["--write-back", "--text", "你好", "--data-dir", "/tmp/does-not-matter"])
        self.assertEqual(code, 2)
        self.assertIn("--project", err)

    def test_transcribe_project_plan_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdir = make_project(root)
            before = (pdir / "project.json").read_bytes()
            code, out, _ = call_cli(["--project", str(pdir), "--transcribe-project", "--json"])
            self.assertEqual(code, 0)
            plan = json.loads(out)
            self.assertEqual(plan["mode"], "plan")
            self.assertIn("token", plan)
            self.assertEqual((pdir / "project.json").read_bytes(), before)
            self.assertEqual(list(pdir.glob("project.json.bak-*")), [])

    def test_doctor_list_mutually_exclusive(self):
        code, _, err = call_cli(["--doctor", "--check"])
        self.assertEqual(code, 2)
        self.assertIn("--doctor", err)


if __name__ == "__main__":
    unittest.main()
