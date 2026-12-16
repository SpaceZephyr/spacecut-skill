import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
import cv_apply
import cv_model


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.rules = helpers.rules()
        self.data_dir = self.tmp / "data"
        self.project_dir = helpers.make_project(self.tmp, name="apply-demo", duration=20.0,
                                                cuts=[{"start": 2.0, "end": 4.0}], speed=1.25, aspect="3:4")
        self.project = json.loads((self.project_dir / "project.json").read_text(encoding="utf-8"))
        self.plan_path = self.tmp / "plan.json"
        self.plan, self.plan_issues = helpers.write_plan(
            self.plan_path, self.project_dir, self.project, self.rules,
            platform_id="xiaohongshu", title="剪视频别再熬夜", subtitle="三步搞定口播封面")
        self.assertEqual(cv_model.exit_level(self.plan_issues), 0, self.plan_issues)
        self._real_spacecut_running = cv_apply._spacecut_running
        patcher = mock.patch.object(cv_apply, "_spacecut_running", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def raw(self):
        return (self.project_dir / "project.json").read_bytes()

    def backups(self):
        bdir = self.data_dir / "backups"
        return sorted(bdir.rglob("*.json")) if bdir.exists() else []

    def test_without_confirm_shows_plan_and_writes_nothing(self):
        before = self.raw()
        res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=False)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 2)
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.backups(), [])
        self.assertTrue(res["changes"])
        self.assertTrue(any("--confirm" in m for m in res["messages"]))
        self.assertEqual(res["planned_cover"]["template"], self.plan["cover"]["template"])

    def test_confirm_writes_backup_and_valid_cover(self):
        before = self.raw()
        res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        self.assertTrue(res["written"], res["messages"])
        self.assertEqual(res["exit_code"], 0)
        bk = Path(res["backup"])
        self.assertTrue(bk.is_file())
        self.assertEqual(bk.read_bytes(), before)
        data = json.loads(self.raw().decode("utf-8"))
        self.assertIn("cover", data)
        self.assertEqual(data["cover"], self.plan["cover"])
        # cover 以外的字段未变
        before_data = json.loads(before.decode("utf-8"))
        self.assertEqual({k: v for k, v in data.items() if k != "cover"},
                         {k: v for k, v in before_data.items() if k != "cover"})
        issues = cv_model.validate_cover(data["cover"], self.rules, data)
        self.assertEqual([x for x in issues if x["severity"] == "error"], [])
        self.assertEqual(len(data["cover"]["texts"]), 2)
        for t in data["cover"]["texts"]:
            self.assertGreaterEqual(t["slot"], 100)
            self.assertRegex(t["id"], r"^t[0-9a-f]{6}$")
        self.assertTrue(any("读回校验通过" in m for m in res["messages"]))
        self.assertTrue(any("备份路径" in m for m in res["messages"]))
        self.assertTrue(any("rollback" in m for m in res["messages"]))

    def test_repeat_apply_is_idempotent(self):
        r1 = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        self.assertTrue(r1["written"])
        cov1 = json.loads(self.raw().decode("utf-8"))["cover"]
        ids1 = [t["id"] for t in cov1["texts"]]
        r2 = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        self.assertTrue(r2["written"], r2["messages"])
        cov2 = json.loads(self.raw().decode("utf-8"))["cover"]
        ids2 = [t["id"] for t in cov2["texts"]]
        self.assertEqual(len(cov2["texts"]), len(cov1["texts"]))
        self.assertEqual(ids1, ids2)
        self.assertEqual(cov1, cov2)
        self.assertTrue(any("幂等" in m for m in r2["messages"]))
        self.assertEqual(len(self.backups()), 2)

    def test_reuses_existing_id_for_same_text_and_slot(self):
        # 先写入一次，再手动把其中一块的样式改掉，重新 apply 应保持原 id 且覆盖样式
        r = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        data = json.loads(self.raw().decode("utf-8"))
        old_ids = [t["id"] for t in data["cover"]["texts"]]
        data["cover"]["texts"][0]["size"] = 0.11
        (self.project_dir / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        merged = cv_apply.merge_texts(data["cover"]["texts"], self.plan["cover"]["texts"])
        self.assertEqual([t["id"] for t in merged], old_ids)
        self.assertEqual(len(merged), len(self.plan["cover"]["texts"]))
        self.assertEqual([t["size"] for t in merged],
                         [t["size"] for t in self.plan["cover"]["texts"]])

    def test_context_change_after_plan_blocks_apply(self):
        data = json.loads(self.raw().decode("utf-8"))
        data["duration"] = 25.0
        (self.project_dir / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        before = self.raw()
        res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 20)
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.backups(), [])
        self.assertTrue(any("方案" in m["message"] and "重新" in m["message"]
                            for m in res["issues"] if m["severity"] == "error"))

    def test_plan_for_other_project_is_rejected(self):
        other = helpers.make_project(self.tmp, name="other")
        res = cv_apply.apply_plan(other, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 20)
        self.assertTrue(any("不一致" in m["message"] for m in res["issues"]))

    def test_invalid_cover_and_copy_are_blocked_without_write(self):
        before = self.raw()
        bad = json.loads(self.plan_path.read_text(encoding="utf-8"))
        bad["cover"]["texts"][0]["size"] = 1.5
        bad_path = self.tmp / "bad.json"
        bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        res = cv_apply.apply_plan(self.project_dir, str(bad_path), self.data_dir, self.rules, confirm=True)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 20)
        self.assertEqual(self.raw(), before)
        # 手改方案文案超长
        bad2 = json.loads(self.plan_path.read_text(encoding="utf-8"))
        bad2["cover"]["texts"][0]["text"] = "这是一个明显超过十四个字上限的封面标题"
        bad2_path = self.tmp / "bad2.json"
        bad2_path.write_text(json.dumps(bad2, ensure_ascii=False), encoding="utf-8")
        res = cv_apply.apply_plan(self.project_dir, str(bad2_path), self.data_dir, self.rules, confirm=True)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 20)
        self.assertEqual(self.raw(), before)

    def test_ratio_mismatch_in_plan_is_blocked(self):
        bad = json.loads(self.plan_path.read_text(encoding="utf-8"))
        bad["cover"]["ratio"] = 0.9
        p = self.tmp / "bad-ratio.json"
        p.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        res = cv_apply.apply_plan(self.project_dir, str(p), self.data_dir, self.rules, confirm=True)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 20)
        self.assertTrue(any("与画布比例" in x["message"] for x in res["issues"]))

    def test_bad_plan_file_raises_input_error(self):
        p = self.tmp / "bad-schema.json"
        p.write_text(json.dumps({"schema": "wrong", "cover": {}}), encoding="utf-8")
        with self.assertRaises(cv_model.InputError):
            cv_apply.apply_plan(self.project_dir, str(p), self.data_dir, self.rules, confirm=True)
        with self.assertRaises(cv_model.InputError):
            cv_apply.apply_plan(self.project_dir, str(self.tmp / "missing.json"), self.data_dir, self.rules, confirm=True)

    def test_rollback_requires_confirm_and_restores_exact_bytes(self):
        before = self.raw()
        res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        backup = res["backup"]
        changed = self.raw()
        self.assertNotEqual(changed, before)
        r0 = cv_apply.rollback(self.project_dir, backup, self.data_dir, self.rules, confirm=False)
        self.assertFalse(r0["written"])
        self.assertEqual(r0["exit_code"], 2)
        self.assertEqual(self.raw(), changed)
        r1 = cv_apply.rollback(self.project_dir, backup, self.data_dir, self.rules, confirm=True)
        self.assertTrue(r1["written"], r1["messages"])
        self.assertEqual(r1["exit_code"], 0)
        self.assertEqual(self.raw(), before)
        # 恢复前的状态另存了一份 pre-rollback 备份
        self.assertTrue(any("pre-rollback" in m for m in r1["messages"]))
        self.assertTrue(any(p.name.startswith("pre-rollback-") for p in self.backups()))

    def test_rollback_rejects_non_project_backup(self):
        p = self.tmp / "junk.json"
        p.write_text("{\"a\": 1}", encoding="utf-8")
        with self.assertRaises(cv_model.InputError):
            cv_apply.rollback(self.project_dir, str(p), self.data_dir, self.rules, confirm=True)

    def test_verification_failure_restores_backup(self):
        before = self.raw()
        with mock.patch.object(cv_apply, "_verify_written", return_value=(False, ["模拟校验失败"])):
            res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 20)
        self.assertEqual(self.raw(), before)
        self.assertTrue(any("自动还原" in m for m in res["messages"]))


class AppRunningGuardTests(unittest.TestCase):
    # 只复用 ApplyTests 的夹具，不继承它的用例
    setUp = ApplyTests.setUp
    raw = ApplyTests.raw
    backups = ApplyTests.backups

    def test_apply_refuses_when_main_app_running(self):
        before = self.raw()
        with mock.patch.object(cv_apply, "_spacecut_running", return_value=True):
            res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        self.assertFalse(res["written"])
        self.assertEqual(res["exit_code"], 3)
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.backups(), [])
        self.assertTrue(any("--force" in m for m in res["messages"]))

    def test_apply_force_writes_with_warning(self):
        with mock.patch.object(cv_apply, "_spacecut_running", return_value=True):
            res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules,
                                      confirm=True, force=True)
        self.assertTrue(res["written"], res["messages"])
        self.assertEqual(res["exit_code"], 10)
        self.assertTrue(any("--force" in x["message"] for x in res["issues"]))

    def test_rollback_refuses_when_main_app_running(self):
        res = cv_apply.apply_plan(self.project_dir, str(self.plan_path), self.data_dir, self.rules, confirm=True)
        backup = res["backup"]
        changed = self.raw()
        with mock.patch.object(cv_apply, "_spacecut_running", return_value=True):
            r0 = cv_apply.rollback(self.project_dir, backup, self.data_dir, self.rules, confirm=True)
        self.assertFalse(r0["written"])
        self.assertEqual(r0["exit_code"], 3)
        self.assertEqual(self.raw(), changed)

    def test_main_app_detection_ignores_cli_helpers(self):
        import subprocess

        def fake_run(cmd, **kwargs):
            if "pgrep" in cmd[0]:
                return subprocess.CompletedProcess(cmd, 0, stdout="123\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout=cmd_out[0], stderr="")

        cmd_out = ["/Applications/SpaceCut.app/Contents/MacOS/SpaceCut --frame a b c"]
        with mock.patch.object(cv_apply.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
                mock.patch.object(cv_apply.subprocess, "run", side_effect=fake_run):
            detect = self._real_spacecut_running
            self.assertFalse(detect())
            cmd_out[0] = "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut -psn_0_12345"
            self.assertTrue(detect())
            cmd_out[0] = "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut"
            self.assertTrue(detect())


if __name__ == "__main__":
    unittest.main()
