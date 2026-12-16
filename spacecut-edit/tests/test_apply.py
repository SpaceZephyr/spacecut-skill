#!/usr/bin/env python3
"""写入测试：确认、备份、原子写、回读校验、回滚、幂等、恢复。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from helpers import P, W, base_project, cleanup_dir, tmp_dir, write_project

import ed_apply
import ed_model
import ed_plan


def make_low_case():
    phrases = [
        P(0.0, 1.2, [W(0.0, "嗯"), W(0.6, "我们"), W(0.9, "开始", "。")], "p1"),
        P(2.0, 3.2, [W(2.1, "我们"), W(2.4, "开始"), W(2.7, "吧", "。")], "p2"),
        P(5.0, 6.0, [W(5.0, "我"), W(5.2, "我"), W(5.4, "们")], "p3"),
    ]
    root = tmp_dir()
    project = base_project(
        duration=10.0,
        speed=2.0,
        cuts=[{"start": 3.5, "end": 3.8}],
        auto_cuts=[
            {"id": "c1", "kind": "repeat", "ranges": [{"start": 3.5, "end": 3.8}], "text": "旧", "reason": "旧记录", "applied": True},
            {"id": "s2", "kind": "silence", "ranges": [{"start": 3.5, "end": 3.8}], "text": "旧", "reason": "旧记录", "applied": True},
        ],
        from_words=True,
        splits=[1.6],
    )
    pdir = write_project(root, project, {"version": 2, "duration": 10.0, "phrases": phrases})
    proj = ed_model.load_project(str(pdir))
    rules = ed_model.load_rules()
    words, _ = ed_model.load_words(proj.dir, rules)
    plan = ed_plan.build_plan(proj, words, rules)
    plan_path = root / "plan.json"
    ed_apply.atomic_write_json(plan_path, plan)
    return root, pdir, plan_path, plan


def make_high_case():
    phrases = [
        P(0.0, 1.2, [W(0.0, "我"), W(0.2, "们"), W(0.4, "开"), W(0.6, "始"), W(0.8, "吧", "。")], "p1"),
        P(1.5, 3.0, [W(1.6, "我"), W(1.8, "们"), W(2.0, "开"), W(2.2, "始"), W(2.4, "吧")], "p2"),
    ]
    root = tmp_dir()
    project = base_project(duration=4.0, speed=1.0, from_words=False,
                           cues=[{"id": "bbbbbbbb", "start": 0.0, "end": 1.0, "text": "手动字幕"}])
    pdir = write_project(root, project, {"version": 2, "duration": 4.0, "phrases": phrases})
    proj = ed_model.load_project(str(pdir))
    rules = ed_model.load_rules()
    words, _ = ed_model.load_words(proj.dir, rules)
    plan = ed_plan.build_plan(proj, words, rules, kinds=["rephrase"])
    plan_path = root / "plan-high.json"
    ed_apply.atomic_write_json(plan_path, plan)
    return root, pdir, plan_path, plan


def backups(pdir: Path) -> list[Path]:
    return sorted(pdir.glob("project.json.bak-*"))


class BaseApplyTest(unittest.TestCase):
    """默认把 App 运行状态视为未运行，避免宿主环境干扰；专门用例再单独打开。"""

    def setUp(self):
        self._app_patch = mock.patch.object(ed_apply, "app_running", return_value=False)
        self._app_patch.start()
        self.addCleanup(self._app_patch.stop)


class ApplyFlowTest(BaseApplyTest):
    def test_apply_requires_confirm(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            original = (pdir / "project.json").read_bytes()
            res = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=False)
            self.assertEqual(res["exit_code"], ed_model.EXIT_USAGE)
            self.assertFalse(res["written"])
            self.assertEqual((pdir / "project.json").read_bytes(), original)
            self.assertEqual(backups(pdir), [])
            self.assertTrue(any("未加 --confirm" in line for line in res["lines"]))
        finally:
            cleanup_dir(root)

    def test_apply_writes_backup_atomic_validates(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            original = (pdir / "project.json").read_bytes()
            res = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_OK, res["lines"])
            self.assertTrue(res["written"])
            self.assertTrue(backups(pdir))
            self.assertEqual(len(backups(pdir)), 1)
            self.assertEqual(backups(pdir)[0].read_bytes(), original)

            written = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            self.assertTrue(ed_model.is_canonical_cuts(written["cuts"], 10.0))
            self.assertEqual(written["cuts"], plan["merged_cuts"])
            # 追加了 6 条自动剪记录，原有记录保留，其它字段不变
            self.assertEqual(len(written["autoCuts"]), 2 + 6)
            self.assertEqual([it["id"] for it in written["autoCuts"][2:]], [ch["id"] for ch in plan["changes"]])
            self.assertTrue(all(it["applied"] is True for it in written["autoCuts"][2:]))
            self.assertEqual(written["keepMe"], {"note": "写入时必须原样保留"})
            self.assertEqual(written["subtitles"]["fromWords"], True)
            self.assertEqual(written["subtitles"]["cues"], json.loads(original)["subtitles"]["cues"])
            # 落在剪切内的分割点被移除
            self.assertEqual(written["splits"], [])
            # 成片时长重算正确
            tm = ed_model.build_time_map(written["cuts"], 10.0, 2.0)
            self.assertAlmostEqual(tm.output_duration, plan["expected"]["output_duration"], places=2)
            self.assertAlmostEqual(res["output_duration_after"], plan["expected"]["output_duration"], places=2)
            self.assertEqual(list(pdir.glob("project.json.tmp-*")), [])
            self.assertIn('cp "', res["rollback"])
            self.assertIn(res["backup"], res["lines"][-1] + res["lines"][-3] + " ".join(res["lines"]))
        finally:
            cleanup_dir(root)

    def test_apply_idempotent(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            res1 = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            self.assertEqual(res1["exit_code"], ed_model.EXIT_OK)
            after1 = (pdir / "project.json").read_bytes()
            res2 = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            self.assertEqual(res2["exit_code"], ed_model.EXIT_OK)
            self.assertTrue(res2.get("idempotent"))
            self.assertFalse(res2["written"])
            self.assertEqual((pdir / "project.json").read_bytes(), after1)
            self.assertEqual(len(backups(pdir)), 1)
        finally:
            cleanup_dir(root)

    def test_stale_plan_rejected(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            pj = pdir / "project.json"
            data = json.loads(pj.read_text(encoding="utf-8"))
            data["name"] = "被别处改过了"
            pj.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            changed = pj.read_bytes()
            res = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_USAGE)
            self.assertFalse(res["written"])
            self.assertEqual(pj.read_bytes(), changed)
            self.assertEqual(backups(pdir), [])
        finally:
            cleanup_dir(root)

    def test_mismatched_project_rejected(self):
        root, pdir, plan_path, plan = make_low_case()
        root2 = tmp_dir()
        try:
            other = write_project(root2, base_project(duration=10.0), {"version": 2, "duration": 10.0, "phrases": []})
            res = ed_apply.apply_plan(str(other), str(plan_path), confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_USAGE)
            self.assertFalse(res["written"])
        finally:
            cleanup_dir(root)
            cleanup_dir(root2)

    def test_validation_failure_rolls_back(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            original = (pdir / "project.json").read_bytes()
            plan["expected"]["output_duration"] += 100.0
            ed_apply.atomic_write_json(plan_path, plan)
            res = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_PROBLEM)
            self.assertFalse(res["written"])
            self.assertTrue(res.get("rolled_back"))
            self.assertEqual((pdir / "project.json").read_bytes(), original)
            self.assertEqual(len(backups(pdir)), 1)
            self.assertTrue(any("校验失败" in line for line in res["lines"]))
        finally:
            cleanup_dir(root)

    def test_app_running_blocks_unless_force(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            original = (pdir / "project.json").read_bytes()
            with mock.patch.object(ed_apply, "app_running", return_value=True):
                res = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
                self.assertEqual(res["exit_code"], ed_model.EXIT_ENV)
                self.assertFalse(res["written"])
                self.assertEqual((pdir / "project.json").read_bytes(), original)
                self.assertEqual(backups(pdir), [])
                res2 = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True, force=True)
                self.assertEqual(res2["exit_code"], ed_model.EXIT_WARN)
                self.assertTrue(res2["written"])
                self.assertTrue(any("App" in w or "运行" in w for w in res2["warnings"]))
        finally:
            cleanup_dir(root)


class HighRiskApplyTest(BaseApplyTest):
    def test_high_risk_requires_allow_flag(self):
        root, pdir, plan_path, plan = make_high_case()
        try:
            original = (pdir / "project.json").read_bytes()
            res = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_USAGE)
            self.assertFalse(res["written"])
            self.assertTrue(res.get("needs_allow_high_risk"))
            self.assertEqual((pdir / "project.json").read_bytes(), original)
            self.assertEqual(backups(pdir), [])
            self.assertTrue(any("--allow-high-risk" in line for line in res["lines"]))

            res2 = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True, allow_high_risk=True)
            self.assertEqual(res2["exit_code"], ed_model.EXIT_WARN)  # 手动字幕需要重新对齐，成功但有警告
            self.assertTrue(res2["written"])
            written = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            self.assertEqual(written["cuts"], plan["merged_cuts"])
            self.assertEqual(written["autoCuts"][-1]["kind"], "repeat")
            self.assertTrue(any("不会自动重排" in w for w in res2["warnings"]))
        finally:
            cleanup_dir(root)


class RestoreFlowTest(BaseApplyTest):
    def test_restore_requires_ids_and_confirm(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            after = (pdir / "project.json").read_bytes()
            res = ed_apply.restore_cuts(str(pdir), ids=[], all_flag=False, confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_USAGE)
            res2 = ed_apply.restore_cuts(str(pdir), ids=["c3"], confirm=False)
            self.assertEqual(res2["exit_code"], ed_model.EXIT_USAGE)
            self.assertFalse(res2["written"])
            self.assertTrue(any("未加 --confirm" in line for line in res2["lines"]))
            self.assertEqual((pdir / "project.json").read_bytes(), after)
            res3 = ed_apply.restore_cuts(str(pdir), ids=["zz9"], confirm=True)
            self.assertEqual(res3["exit_code"], ed_model.EXIT_USAGE)
            self.assertIn("找不到", res3["lines"][0])
            res4 = ed_apply.restore_cuts(str(pdir), ids=["c3"], all_flag=True, confirm=True)
            self.assertEqual(res4["exit_code"], ed_model.EXIT_USAGE)
        finally:
            cleanup_dir(root)

    def test_restore_ids_then_all_and_idempotent(self):
        root, pdir, plan_path, plan = make_low_case()
        try:
            applied = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True)
            self.assertEqual(applied["exit_code"], ed_model.EXIT_OK)
            before_restore = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            stutter_change = [ch for ch in plan["changes"] if ch["type"] == "stutter"][0]

            res = ed_apply.restore_cuts(str(pdir), ids=[stutter_change["id"]], confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_OK, res["lines"])
            self.assertTrue(res["written"])
            self.assertEqual(res["restored_ids"], [stutter_change["id"]])
            self.assertGreater(res["output_duration_after"], res["output_duration_before"])
            restored = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            rec = [it for it in restored["autoCuts"] if it["id"] == stutter_change["id"]][0]
            self.assertFalse(rec["applied"])
            self.assertTrue(ed_model.is_canonical_cuts(restored["cuts"], 10.0))
            # 该记录的区间不再在 cuts 里
            for r in stutter_change["new_ranges"]:
                self.assertFalse(any(c["start"] <= r["start"] + 0.001 and c["end"] >= r["end"] - 0.001 for c in restored["cuts"]))
            self.assertEqual(len(backups(pdir)), 2)

            # 重复恢复同一记录：幂等，不写、不新增备份
            after1 = (pdir / "project.json").read_bytes()
            res2 = ed_apply.restore_cuts(str(pdir), ids=[stutter_change["id"]], confirm=True)
            self.assertEqual(res2["exit_code"], ed_model.EXIT_OK)
            self.assertFalse(res2["written"])
            self.assertTrue(res2.get("idempotent"))
            self.assertEqual((pdir / "project.json").read_bytes(), after1)
            self.assertEqual(len(backups(pdir)), 2)

            # 恢复全部：所有 applied 变 false，cuts 清空
            res3 = ed_apply.restore_cuts(str(pdir), all_flag=True, confirm=True)
            self.assertEqual(res3["exit_code"], ed_model.EXIT_OK)
            self.assertTrue(res3["written"])
            restored_all = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            self.assertTrue(all(it["applied"] is False for it in restored_all["autoCuts"]))
            self.assertEqual(restored_all["cuts"], [])
            self.assertAlmostEqual(res3["output_duration_after"], 5.0, places=2)  # 10 秒，倍速 2
            self.assertEqual(len(backups(pdir)), 3)
            self.assertGreater(len(before_restore["cuts"]), 0)
        finally:
            cleanup_dir(root)

    def test_restore_manual_subtitle_warns(self):
        root, pdir, plan_path, plan = make_high_case()
        try:
            app = ed_apply.apply_plan(str(pdir), str(plan_path), confirm=True, allow_high_risk=True)
            self.assertTrue(app["written"])
            rid = plan["changes"][0]["id"]
            res = ed_apply.restore_cuts(str(pdir), ids=[rid], confirm=True)
            self.assertEqual(res["exit_code"], ed_model.EXIT_WARN)
            self.assertTrue(res["written"])
            self.assertTrue(any("不会自动重排" in w for w in res["warnings"]))
        finally:
            cleanup_dir(root)


if __name__ == "__main__":
    unittest.main()
