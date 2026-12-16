#!/usr/bin/env python3
"""方案生成测试：文字切分、时间轴、全屏模板、点缀层、脚本与素材清单、方案落盘。"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import helpers as H
import br_model as M
import br_plan as P
from br_write import plan_hash_matches


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="br-plan-"))
        self.stub = H.make_stub_fail(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan_for(self, pdir: Path, **kw) -> dict:
        kw.setdefault("spacecut_bin", str(self.stub))
        return P.build_plan(project_dir=str(pdir), **kw)


class TextHelperTests(unittest.TestCase):
    def test_key_phrases_and_title(self) -> None:
        phrases = P.key_phrases("现在用统一入口把任务路由出去", 8, 6)
        self.assertTrue(phrases)
        self.assertTrue(all(len(p) <= 8 for p in phrases))
        self.assertTrue(all("🚀" not in p and "—" not in p for p in P.key_phrases("🚀关键—步骤", 8, 6)))
        self.assertLessEqual(len(P.key_phrases(" ".join(["很长的一句话"] * 20), 6, 6)), 6)
        title = P.make_title("并且推送到github仓库", 14)
        self.assertTrue(title)
        self.assertLessEqual(len(title), 14)
        self.assertEqual(P.make_title("   ", 14), "本段要点")

    def test_key_phrases_conjunction_split(self) -> None:
        parts = P._split_by_conjunctions("优化一下现在的见面风格并且推送到仓库")
        self.assertEqual(parts, ["优化一下现在的见面风格", "推送到仓库"])
        parts2 = P._split_by_conjunctions("并且推送到github仓库")
        self.assertEqual(parts2, ["推送到github仓库"])

    def test_extract_number(self) -> None:
        self.assertEqual(P.extract_number("数据增长三倍"), None)
        self.assertEqual(P.extract_number("效率提升3倍"), {"to": 3, "suffix": "倍"})
        self.assertEqual(P.extract_number("省下5小时"), {"to": 5, "suffix": "小时"})
        self.assertIsNone(P.extract_number("没有数字"))
        self.assertIsNone(P.extract_number("0 个"))

    def test_estimate_durations(self) -> None:
        el = P._text(0, 0, "四个字啊", 40)
        self.assertAlmostEqual(P.estimate_element_duration(el), max(0.45, 5 * 0.085), places=3)
        el_fx = P._text(0, 0, "四个字啊", 40, fx="fade")
        self.assertEqual(P.estimate_element_duration(el_fx), 0.5)
        el_icon = P._icon("rocket", 100, 100, 200, "标签六个字", 40)
        self.assertGreater(P.estimate_element_duration(el_icon), 0.9)
        self.assertEqual(P.estimate_element_duration(P._focus("a", ["a", "b"])), 0.0)
        self.assertEqual(P.estimate_element_duration(P._arrow([0, 0], [100, 0], 0.1)), 0.6)
        self.assertEqual(P.estimate_element_duration(P._box(0, 0, 100, 100, "", 40)), 0.8)

    def test_build_units_and_partition(self) -> None:
        cues = [
            {"start": 0.0, "end": 1.0, "text": "第一句"},
            {"start": 1.1, "end": 2.0, "text": "接着"},
            {"start": 4.0, "end": 5.0, "text": "第二句。"},
            {"start": 5.1, "end": 6.0, "text": "尾巴"},
        ]
        units = P.build_units(cues)
        self.assertEqual(len(units), 2)
        self.assertEqual(len(units[0]), 2)
        self.assertEqual(P.partition_units(units, 1), [units])
        self.assertEqual(P.partition_units(units, 2), [[u] for u in units])
        self.assertEqual(P.partition_units(units, 5), [[u] for u in units])

    def test_build_chunks_from_groups_keeps_groups(self) -> None:
        groups = [
            [{"start": 2.0, "end": 4.0, "text": "一"}, {"start": 4.0, "end": 6.0, "text": "二"}],
            [{"start": 15.0, "end": 18.0, "text": "三"}],
        ]
        chunks = P.build_chunks_from_groups(groups, 30.0, 0.2, 3.0)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0]["at"], 2.0)
        self.assertEqual(len(chunks[0]["cues"]), 2)
        self.assertGreaterEqual(chunks[1]["at"] - chunks[0]["end"], 0.24)
        self.assertLessEqual(chunks[1]["end"], 30.0 - 0.1)

    def test_parse_refs_arg(self) -> None:
        folder = self.tmp_dir() / "素材夹"
        folder.mkdir()
        f = self.tmp_dir() / "参考.mp4"
        f.write_text("x", encoding="utf-8")
        raw = f"https://example.com/a,{folder},{f},/不存在/的路径.mp4"
        refs = P.parse_refs_arg(raw)
        self.assertEqual([r["kind"] for r in refs], ["url", "folder", "file", "file"])
        self.assertEqual(refs[0]["value"], "https://example.com/a")
        self.assertTrue(all(r["id"].startswith("r") for r in refs))
        self.assertEqual(len({r["id"] for r in refs}), len(refs))
        self.assertEqual(P.parse_refs_arg(None), None)
        self.assertEqual(P.parse_refs_arg("  "), [])

    def tmp_dir(self) -> Path:
        d = Path(tempfile.mkdtemp(prefix="br-refs-"))
        self.addCleanup(shutil.rmtree, d, True)
        return d


class CoverPlanTests(TempCase):
    def test_short_project_cover(self) -> None:
        pdir = H.make_project(self.tmp / "short")
        plan = self.plan_for(pdir, platform="xiaohongshu", layer="cover")
        self.assertEqual(plan["kind"], "spacecut-broll-plan")
        self.assertTrue(plan_hash_matches(plan))
        self.assertEqual(plan["layer"], "cover")
        self.assertEqual(plan["theme"], "notebook")
        self.assertEqual(plan["layout"]["card_w"], 1400)
        self.assertEqual(plan["layout"]["card_h"], 1210)
        self.assertTrue(plan["guide_source"].startswith("本地回退"))
        self.assertEqual(plan["timeline_source"], "工程字幕")
        beats = plan["beats"]
        self.assertEqual(len(beats), 1)
        b = beats[0]
        self.assertEqual(b["id"], "b1")
        self.assertEqual(b["start_s"], 4.3)
        self.assertGreaterEqual(b["hold_s"], 3.0)
        self.assertEqual(b["content_end_s"], round(b["last_action_s"], 2))
        self.assertGreaterEqual(b["element_count"], 3)
        self.assertLessEqual(b["element_count"], 7)
        self.assertGreaterEqual(b["mover_span_px"], 280)
        self.assertIn("title", b)
        code = plan["beats_code"]
        self.assertIn('id: "b1"', code)
        self.assertTrue(plan["write_spec"]["beats_user_mjs"].startswith("export default {"))
        self.assertEqual(plan["write_spec"]["beats_file"], "broll-src/beats.user.mjs")
        self.assertEqual(plan["write_spec"]["beats_code"], code)
        for text in (code, plan["write_spec"]["beats_user_mjs"], json.dumps(plan, ensure_ascii=False)):
            self.assertFalse(M.has_emoji(text))
            self.assertFalse(M.has_forbidden_dash(text))

    def test_long_project_cover_passes_gate(self) -> None:
        pdir = H.make_project(self.tmp / "long", duration=55.0, cues=H.long_cues())
        plan = self.plan_for(pdir, platform="bilibili", layer="cover")
        gate = __import__("br_check")
        rules = M.load_rules()
        res = gate.check_plan(plan, rules)
        self.assertEqual(res["exit_code"], 0, msg=str(res["errors"]) + str(res["warnings"]))
        beats = plan["beats"]
        self.assertEqual(len(beats), 3)
        self.assertEqual([b["job"] for b in beats], ["钩子", "对比", "收尾"])
        cues = plan["transcript_cues"]
        for i, b in enumerate(beats):
            if i > 0:
                self.assertGreaterEqual(round(b["start_s"] - beats[i - 1]["end_s"], 2), 0.2)
            self.assertTrue(any(abs(b["start_s"] - c["start"]) <= 0.35 for c in cues))
            self.assertLessEqual(b["end_s"], 55.0)
            self.assertGreaterEqual(b["hold_s"], 3.0)
            self.assertGreaterEqual(b["mover_span_px"], 280)
            self.assertGreaterEqual(b["mover_ratio"], 0.2)
            self.assertLessEqual(len(b["title"]), 18)
            self.assertTrue(3 <= b["element_count"] <= 7)
            self.assertIn(b["motion_kind"], rules["gate"]["state_change_kinds"])
            self.assertTrue(b["state_change"])
            self.assertGreaterEqual(b["mover_span_px"], 0.2 * plan["layout"]["card_w"])
        # 每个元素的 @时间相对本段开始，且不晚于结束前 0.5 秒
        for b in beats:
            for el in b["elements"]:
                t = el["t"]
                self.assertTrue(str(t).startswith("@"))
                abs_t = float(str(t)[1:])
                self.assertGreaterEqual(abs_t, b["start_s"] - 0.01)
                self.assertLessEqual(abs_t, b["end_s"] - 0.4)

    def test_icon_argument_order_matches_hd_mjs(self) -> None:
        pdir = H.make_project(self.tmp / "icons", duration=55.0, cues=H.long_cues())
        plan = self.plan_for(pdir, platform="bilibili", layer="cover")
        calls = re.findall(r"d\.icon\(([^)]*)\)", plan["beats_code"])
        self.assertTrue(calls)
        for args in calls:
            first = args.split(",")[0].strip()
            self.assertTrue(first.startswith('"'), msg=f"d.icon 第一个参数应是图标名：{args}")
            name = first.strip('"')
            self.assertIn(name, M.load_rules()["cover_icons"])
            rest = [x.strip() for x in args.split(",")[1:]]
            self.assertTrue(rest[0].isdigit() and rest[1].isdigit(), msg=f"cx、cy 应是数字：{args}")

    def test_theme_selection_and_errors(self) -> None:
        pdir = H.make_project(self.tmp / "theme")
        plan = self.plan_for(pdir, platform="bilibili", layer="cover", theme="blueprint")
        self.assertEqual(plan["theme"], "blueprint")
        self.assertEqual(plan["write_spec"]["theme"], "blueprint")
        self.assertEqual(plan["theme_info"]["name"], "蓝图")
        with self.assertRaises(M.InputError):
            self.plan_for(pdir, platform="bilibili", layer="cover", theme="mg-cards")
        with self.assertRaises(M.InputError):
            self.plan_for(pdir, platform="未知平台", layer="cover")
        with self.assertRaises(M.InputError):
            self.plan_for(pdir, platform="bilibili", layer="未知层")
        # 工程里的主题不在六种里时回退平台推荐主题
        pdir2 = H.make_project(self.tmp / "theme2", broll={"visible": True, "theme": "mg-cards", "segments": [], "sfx": True, "refSources": []})
        plan2 = self.plan_for(pdir2, platform="xiaohongshu", layer="cover")
        self.assertEqual(plan2["theme"], "kraft")

    def test_guide_wanted_and_busy(self) -> None:
        pdir = H.make_project(self.tmp / "wanted", duration=55.0, cues=H.long_cues())
        guide_text = (
            "# 任务：给口播录屏写 B-roll 的 beats 数组（手绘风格：白板）\n"
            "风格：白板（黑色马克笔）。每张卡的坐标系是卡片内部像素：宽 1400、高 1210，左上角 (0,0)，顶部约 220px 是标题区。\n"
            "时间一律用逐字稿里的源时间（秒）。整条视频 55 秒，做 5 段左右。\n"
            "## 逐字稿\n"
            + "\n".join(f"[{c['start']:.1f}-{c['end']:.1f}] {c['text']}" for c in H.long_cues())
            + "\n"
        )
        stub = H.make_stub_guide(self.tmp, guide_text)
        plan = self.plan_for(pdir, platform="bilibili", layer="cover", spacecut_bin=str(stub))
        self.assertTrue(plan["guide_source"].startswith("SpaceCut CLI"))
        self.assertEqual(plan["timeline_source"], "SpaceCut 逐字稿")
        self.assertEqual(plan["layout"]["top"], 220)
        self.assertGreaterEqual(len(plan["beats"]), 2)
        self.assertLessEqual(len(plan["beats"]), 5)

    def test_motion_thesis_and_custom(self) -> None:
        pdir = H.make_project(self.tmp / "thesis", duration=55.0, cues=H.long_cues())
        plan = self.plan_for(pdir, platform="bilibili", layer="cover")
        th = plan["motion_thesis"]
        self.assertTrue(th["metaphor"])
        self.assertIn("「", th["sentence"])
        self.assertIn("从", th["sentence"])
        self.assertTrue("证明" in th["sentence"] or "主张" in th["sentence"])
        plan2 = self.plan_for(pdir, platform="bilibili", layer="cover", thesis="用「抽屉」从「打开」变成「合上」来证明收纳能省时间")
        self.assertEqual(plan2["motion_thesis"]["sentence"].rstrip("。"), "用「抽屉」从「打开」变成「合上」来证明收纳能省时间")

    def test_no_cues_raises(self) -> None:
        pdir = H.make_project(self.tmp / "nocues", cues=[])
        data = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
        data["subtitles"]["cues"] = []
        (pdir / "project.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(M.GateError):
            self.plan_for(pdir, platform="bilibili", layer="cover")

    def test_zero_duration_raises(self) -> None:
        pdir = H.make_project(self.tmp / "zero", duration=0.0)
        with self.assertRaises(M.GateError):
            self.plan_for(pdir, platform="bilibili", layer="cover")

    def test_too_short_for_hold_raises(self) -> None:
        pdir = H.make_project(
            self.tmp / "tiny",
            duration=3.0,
            cues=[{"id": "T1", "start": 0.2, "end": 1.0, "text": "太短了"}],
        )
        with self.assertRaises(M.GateError):
            self.plan_for(pdir, platform="bilibili", layer="cover")


class OverlayPlanTests(TempCase):
    def test_overlay_basic(self) -> None:
        pdir = H.make_project(self.tmp / "ov")
        plan = self.plan_for(pdir, platform="xiaohongshu", layer="overlay")
        self.assertEqual(plan["layer"], "overlay")
        self.assertEqual(plan["theme"], "overlay")
        self.assertEqual(plan["write_spec"]["beats_file"], "overlay-src/beats.user.mjs")
        beats = plan["beats"]
        self.assertEqual(len(beats), 3)
        gate = __import__("br_check")
        res = gate.check_plan(plan, M.load_rules())
        self.assertEqual(res["exit_code"], 0, msg=str(res["errors"]) + str(res["warnings"]))
        for b in beats:
            self.assertIn(b["form"], M.load_rules()["overlay_forms"])
            self.assertGreaterEqual(b["dur_s"], 2.0)
            self.assertLessEqual(b["dur_s"], 5.0)
            self.assertGreaterEqual(b["start_s"], 0.0)
        self.assertTrue(plan["beats_code"].lstrip().startswith("["))
        self.assertNotIn("draw:", plan["beats_code"])

    def test_overlay_respects_project_forms_and_long_density(self) -> None:
        overlay = {"visible": True, "theme": "overlay", "segments": [], "forms": ["headline", "chip"], "sfx": False, "refSources": []}
        pdir = H.make_project(self.tmp / "ov2", duration=55.0, cues=H.long_cues(), overlay=overlay)
        plan = self.plan_for(pdir, platform="bilibili", layer="overlay")
        beats = plan["beats"]
        self.assertTrue(beats)
        self.assertTrue(all(b["form"] in ("headline", "chip") for b in beats))
        self.assertEqual(plan["write_spec"]["forms"], ["headline", "chip"])
        gate = __import__("br_check")
        res = gate.check_plan(plan, M.load_rules())
        self.assertEqual(res["exit_code"], 0, msg=str(res["errors"]) + str(res["warnings"]))
        # 同一种形式不连续超过 2 次
        run_form, run_len = None, 0
        for b in beats:
            run_len = run_len + 1 if b["form"] == run_form else 1
            run_form = b["form"]
            self.assertLessEqual(run_len, 2)
        for i, b in enumerate(beats):
            if i > 0:
                self.assertGreaterEqual(round(b["start_s"] - beats[i - 1]["end_s"], 2), 0.2)

    def test_overlay_single_form_capped(self) -> None:
        overlay = {"visible": True, "theme": "overlay", "segments": [], "forms": ["headline"], "sfx": False, "refSources": []}
        pdir = H.make_project(self.tmp / "ov1", duration=55.0, cues=H.long_cues(), overlay=overlay)
        plan = self.plan_for(pdir, platform="bilibili", layer="overlay")
        self.assertLessEqual(len(plan["beats"]), 2)
        self.assertTrue(plan["beats"])
        self.assertTrue(all(b["form"] == "headline" for b in plan["beats"]))
        gate = __import__("br_check")
        res = gate.check_plan(plan, M.load_rules())
        self.assertEqual(res["errors"], [])

    def test_overlay_avoids_busy_broll(self) -> None:
        broll = {
            "visible": True,
            "theme": "notebook",
            "segments": [{"id": "b1", "at": 22.0, "dur": 14.0, "start": 0}],
            "sfx": True,
            "refSources": [],
        }
        pdir = H.make_project(self.tmp / "ov3", duration=55.0, cues=H.long_cues(), broll=broll)
        plan = self.plan_for(pdir, platform="bilibili", layer="overlay")
        self.assertTrue(plan["busy_intervals"])
        bs, be = plan["busy_intervals"][0]
        for b in plan["beats"]:
            self.assertFalse(b["start_s"] < be - 0.01 and b["end_s"] > bs + 0.01, msg=f"与全屏重叠：{b['start_s']}到{b['end_s']}")


class ScriptAndRefsTests(TempCase):
    def test_parse_script_timed_and_untimed(self) -> None:
        timed = self.tmp / "timed.txt"
        timed.write_text("# 注释\n[00:04-00:07] 第一句\n[8.5-10.0] 第二句🚀\n", encoding="utf-8")
        self.assertTrue(P._script_has_times(timed))
        cues = P.parse_script(timed)
        self.assertEqual(cues[0], {"start": 4.0, "end": 7.0, "text": "第一句"})
        self.assertEqual(cues[1]["text"], "第二句")
        untimed = self.tmp / "untimed.txt"
        untimed.write_text("第一段口播内容\n第二段口播内容也比较长一些\n", encoding="utf-8")
        self.assertFalse(P._script_has_times(untimed))
        cues2 = P.parse_script(untimed)
        self.assertEqual(len(cues2), 2)
        self.assertGreater(cues2[1]["start"], cues2[0]["end"])
        with self.assertRaises(M.InputError):
            P.parse_script(self.tmp / "没有.txt")
        empty = self.tmp / "empty.txt"
        empty.write_text("\n# 只有注释\n", encoding="utf-8")
        with self.assertRaises(M.GateError):
            P.parse_script(empty)

    def test_build_plan_with_script(self) -> None:
        pdir = H.make_project(self.tmp / "scripted", duration=55.0, cues=H.long_cues())
        timed = self.tmp / "s.txt"
        lines = []
        for i in range(10):
            st = 2.0 + i * 5.0
            lines.append(f"[{st:.1f}-{st + 3.4:.1f}] {'这是脚本第' + str(i + 1) + '段内容'}")
        timed.write_text("\n".join(lines) + "\n", encoding="utf-8")
        plan = self.plan_for(pdir, platform="bilibili", layer="cover", script=str(timed))
        self.assertEqual(plan["timeline_source"], "script")
        self.assertEqual(len(plan["transcript_cues"]), 10)
        self.assertIn("这是脚本第", json.dumps(plan["beats"], ensure_ascii=False))
        # 无时间标注的脚本且工程有字幕时，时间轴仍跟工程走
        untimed = self.tmp / "u.txt"
        untimed.write_text("随便写一段没有时间的脚本文本\n", encoding="utf-8")
        plan2 = self.plan_for(pdir, platform="bilibili", layer="cover", script=str(untimed))
        self.assertEqual(plan2["timeline_source"], "工程字幕")
        self.assertEqual(
            [(c["start"], c["end"], c["text"]) for c in plan2["transcript_cues"]],
            [(c["start"], c["end"], c["text"]) for c in H.long_cues()],
        )

    def test_refs_preserved_and_overridden(self) -> None:
        refs0 = [{"id": "r000001", "kind": "url", "value": "https://example.com/old"}]
        broll = {"visible": True, "theme": "notebook", "segments": [], "sfx": True, "refSources": refs0}
        pdir = H.make_project(self.tmp / "refs", duration=55.0, cues=H.long_cues(), broll=broll)
        plan = self.plan_for(pdir, platform="bilibili", layer="cover")
        self.assertEqual(plan["write_spec"]["refSources"], refs0)
        plan2 = self.plan_for(pdir, platform="bilibili", layer="cover", refs="https://example.com/a,https://example.com/b")
        refs2 = plan2["write_spec"]["refSources"]
        self.assertEqual([r["kind"] for r in refs2], ["url", "url"])
        self.assertEqual([r["value"] for r in refs2], ["https://example.com/a", "https://example.com/b"])

    def test_overlay_refs_written_to_broll_refsources(self) -> None:
        pdir = H.make_project(self.tmp / "ovrefs")
        plan = self.plan_for(pdir, platform="xiaohongshu", layer="overlay", refs="https://example.com/x")
        self.assertEqual(plan["write_spec"]["refSources"][0]["value"], "https://example.com/x")
        self.assertEqual(plan["write_spec"]["layer"], "overlay")


class PlanPersistenceTests(TempCase):
    def test_save_plan_and_summary(self) -> None:
        pdir = H.make_project(self.tmp / "save", duration=55.0, cues=H.long_cues())
        plan = self.plan_for(pdir, platform="bilibili", layer="cover")
        data_dir = self.tmp / "data"
        p1 = P.save_plan(plan, data_dir)
        p2 = P.save_plan(plan, data_dir)
        self.assertTrue(p1.exists() and p2.exists())
        self.assertNotEqual(p1, p2)
        self.assertEqual(p1.parent, data_dir / "broll" / "plans")
        loaded = json.loads(p1.read_text(encoding="utf-8"))
        self.assertEqual(loaded["plan_hash"], plan["plan_hash"])
        self.assertTrue(plan_hash_matches(loaded))
        summary = P.plan_summary(plan)
        self.assertIn("方案编号", summary)
        self.assertIn("运动论点", summary)
        self.assertIn("beat 图", summary)
        self.assertIn("完整 beats 代码", summary)
        self.assertIn("```js", summary)

    def test_wrap_beats_user(self) -> None:
        raw = wrap = P.wrap_beats_user("[ { id: 'b1' } ]")
        self.assertEqual(wrap, "export default { beats: [ { id: 'b1' } ] };\n")
        already = "export default { beats: [] };\n"
        self.assertEqual(P.wrap_beats_user(already), already)
        self.assertEqual(raw, wrap)

    def test_js_value_roundtrip(self) -> None:
        self.assertEqual(P.js_value({"a": 1, "b": True, "c": None}), "{ a: 1, b: true, c: null }")
        self.assertEqual(P.js_value([1, 2.5, "字"]), '[1, 2.5, "字"]')
        self.assertEqual(P.js_value({"x": P.Raw("d.ACC")}), "{ x: d.ACC }")
        self.assertEqual(P.js_value({"中文键": 1}), '{ "中文键": 1 }')
        self.assertEqual(P._fmt_num(2.0), "2")
        self.assertEqual(P._fmt_num(-0.0), "0")


if __name__ == "__main__":
    unittest.main()
