import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers

TOOL = helpers.SKILL_DIR / "scripts" / "cover_tool.py"


def run_tool(args, env_extra=None):
    import os
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, "-B", str(TOOL)] + list(args),
                          capture_output=True, text=True, env=env)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data_dir = self.tmp / "data"
        self.project_dir = helpers.make_project(self.tmp, name="cli-demo", duration=20.0,
                                                cuts=[{"start": 2.0, "end": 4.0}], speed=1.0, aspect="3:4")
        self.pj = self.project_dir / "project.json"

    def digest(self):
        return hashlib.sha256(self.pj.read_bytes()).hexdigest()

    def test_templates_and_fonts_json(self):
        cp = run_tool(["templates", "--json"])
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(len(json.loads(cp.stdout)), 20)
        cp = run_tool(["fonts", "--json"])
        self.assertEqual(cp.returncode, 0)
        data = json.loads(cp.stdout)
        self.assertEqual(len(data), 8)
        self.assertEqual({f["id"] for f in data},
                         {"hei", "smiley", "butter", "happy", "brush", "song", "script", "mono"})

    def test_projects_lists_candidates_without_choosing(self):
        root = self.tmp / "root"
        root.mkdir()
        helpers.make_project(root, name="one")
        helpers.make_project(root, name="two")
        cp = run_tool(["projects", "--root", str(root)])
        self.assertEqual(cp.returncode, 0)
        self.assertIn("one.srproj", cp.stdout)
        self.assertIn("two.srproj", cp.stdout)
        self.assertIn("不替你选", cp.stdout)
        self.assertIn("明确指定", cp.stdout)

    def test_status_readonly_and_json(self):
        before = self.digest()
        cp = run_tool(["status", "--project", str(self.project_dir)])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("当前封面: 未设置", cp.stdout)
        self.assertIn("3:4", cp.stdout)
        self.assertIn("只读", cp.stdout)
        cp2 = run_tool(["status", "--project", str(self.project_dir), "--json"])
        self.assertEqual(cp2.returncode, 0)
        obj = json.loads(cp2.stdout)
        self.assertIsNone(obj["cover"])
        self.assertAlmostEqual(obj["canvas"]["ratio"], 0.75)
        self.assertEqual(obj["timemap"]["speed"], 1.0)
        self.assertEqual(self.digest(), before)

    def test_plan_writes_plan_file_only_and_apply_gate(self):
        before = self.digest()
        plan_path = self.tmp / "plan.json"
        cp = run_tool(["plan", "--project", str(self.project_dir), "--platform", "xiaohongshu",
                       "--title", "剪视频别再熬夜", "--script", "三步搞定口播封面，新手也能学会。",
                       "--out", str(plan_path), "--data-dir", str(self.data_dir)])
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("未写入工程", cp.stdout)
        self.assertIn("改动清单", cp.stdout)
        self.assertTrue(plan_path.is_file())
        self.assertEqual(self.digest(), before)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["schema"], "spacecut-cover-plan/1")
        self.assertIn(str(plan_path), plan["apply"]["command"])
        self.assertTrue(plan["apply"]["command"].strip().endswith("--confirm"))
        self.assertTrue(plan["cover"]["texts"])
        # 不带 --confirm
        cp2 = run_tool(["apply", "--project", str(self.project_dir), "--plan", str(plan_path),
                        "--data-dir", str(self.data_dir)])
        self.assertEqual(cp2.returncode, 2)
        self.assertIn("未带 --confirm", cp2.stdout)
        self.assertEqual(self.digest(), before)
        # 带 --confirm
        cp3 = run_tool(["apply", "--project", str(self.project_dir), "--plan", str(plan_path),
                        "--data-dir", str(self.data_dir), "--confirm"])
        self.assertEqual(cp3.returncode, 0, cp3.stdout + cp3.stderr)
        self.assertIn("备份路径", cp3.stdout)
        self.assertIn("回滚", cp3.stdout)
        after = json.loads(self.pj.read_text(encoding="utf-8"))
        self.assertIn("cover", after)
        self.assertEqual(len(after["cover"]["texts"]), len(plan["cover"]["texts"]))
        # 重复 apply 不新增字块
        cp4 = run_tool(["apply", "--project", str(self.project_dir), "--plan", str(plan_path),
                        "--data-dir", str(self.data_dir), "--confirm"])
        self.assertEqual(cp4.returncode, 0)
        self.assertIn("幂等", cp4.stdout)
        again = json.loads(self.pj.read_text(encoding="utf-8"))
        self.assertEqual(len(again["cover"]["texts"]), len(plan["cover"]["texts"]))
        self.assertEqual([t["id"] for t in again["cover"]["texts"]],
                         [t["id"] for t in after["cover"]["texts"]])
        # 状态能看到封面
        cp5 = run_tool(["status", "--project", str(self.project_dir)])
        self.assertEqual(cp5.returncode, 0)
        self.assertIn("当前封面:", cp5.stdout)
        self.assertNotIn("未设置", cp5.stdout)
        # 回滚需要确认，确认后恢复原字节
        backups = sorted((self.data_dir / "backups").rglob("project-*.json"))
        self.assertTrue(backups)
        cp6 = run_tool(["rollback", "--project", str(self.project_dir), "--backup", str(backups[0]),
                        "--data-dir", str(self.data_dir)])
        self.assertEqual(cp6.returncode, 2)
        self.assertNotEqual(self.digest(), before)
        cp7 = run_tool(["rollback", "--project", str(self.project_dir), "--backup", str(backups[0]),
                        "--data-dir", str(self.data_dir), "--confirm"])
        self.assertEqual(cp7.returncode, 0, cp7.stdout + cp7.stderr)
        self.assertEqual(self.digest(), before)

    def test_plan_needs_fix_exit_code_and_file_written(self):
        plan_path = self.tmp / "badtitle.json"
        cp = run_tool(["plan", "--project", str(self.project_dir), "--platform", "xiaohongshu",
                       "--title", "这是一个明显超过十四个字上限的封面标题",
                       "--out", str(plan_path), "--data-dir", str(self.data_dir)])
        self.assertEqual(cp.returncode, 20)
        self.assertTrue(plan_path.is_file())
        self.assertIn("必须修的问题", cp.stdout)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["status"], "needs_fix")
        # 未修改的错误方案 apply 会被拦下
        cp2 = run_tool(["apply", "--project", str(self.project_dir), "--plan", str(plan_path),
                        "--data-dir", str(self.data_dir), "--confirm"])
        self.assertEqual(cp2.returncode, 20)
        self.assertNotIn("cover", json.loads(self.pj.read_text(encoding="utf-8")))

    def test_plan_default_output_uses_data_dir_and_env_override(self):
        env_data = self.tmp / "envdata"
        cp = run_tool(["plan", "--project", str(self.project_dir), "--platform", "douyin",
                       "--ratio", "9:16", "--title", "剪视频别再熬夜"],
                      env_extra={"SPACECUT_SKILLS_HOME": str(env_data)})
        # 工程画布 3:4 选抖音 9:16，会给出比例换算提醒（退出码 10）
        self.assertEqual(cp.returncode, 10, cp.stdout + cp.stderr)
        plans = list((env_data / "plans").glob("*.json"))
        self.assertEqual(len(plans), 1)
        plan = json.loads(plans[0].read_text(encoding="utf-8"))
        self.assertEqual(plan["platform"]["ratio_id"], "9:16")
        self.assertEqual(plan["platform"]["size"], [1080, 1920])

    def test_argument_and_input_errors_return_2(self):
        cp = run_tool(["plan", "--project", str(self.project_dir), "--platform", "bilibili",
                       "--ratio", "3:4", "--title", "剪视频别再熬夜", "--data-dir", str(self.data_dir)])
        self.assertEqual(cp.returncode, 2)
        self.assertIn("不支持比例", cp.stderr)
        cp2 = run_tool(["plan", "--project", str(self.tmp / "nope"), "--platform", "xiaohongshu",
                        "--title", "剪视频别再熬夜"])
        self.assertEqual(cp2.returncode, 2)
        cp3 = run_tool(["status"])
        self.assertEqual(cp3.returncode, 2)
        cp4 = run_tool(["check", str(self.tmp / "nope.png"), "--data-dir", str(self.data_dir)])
        self.assertEqual(cp4.returncode, 2)

    def test_frame_dry_run_converts_source_to_output(self):
        out_png = self.tmp / "frame.png"
        cp = run_tool(["frame", "--project", str(self.project_dir), "--source-time", "6.0",
                       "--out", str(out_png), "--dry-run"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("源时间 6.000s -> 成片时间 4.000s", cp.stdout)
        self.assertIn("--frame", cp.stdout)
        self.assertFalse(out_png.exists())

    def test_rollback_rejects_bad_backup_input_error(self):
        junk = self.tmp / "junk.json"
        junk.write_text("{}", encoding="utf-8")
        cp = run_tool(["rollback", "--project", str(self.project_dir), "--backup", str(junk),
                       "--data-dir", str(self.data_dir), "--confirm"])
        self.assertEqual(cp.returncode, 2)


if __name__ == "__main__":
    unittest.main()
