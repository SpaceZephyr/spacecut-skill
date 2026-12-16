#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""引擎单元测试：归一化、否定语境、短行拼接、各类检测器、置信度和结论。"""

from __future__ import annotations

import unittest

from helpers import checker, doc, ids, lines, rules_pack

import sc_engine as E


class TextUtilsTest(unittest.TestCase):
    def test_normalize_fullwidth_and_case(self):
        self.assertEqual(E.normalize("ＡＢＣ　１２"), "abc 12")

    def test_weighted_len_ascii_half(self):
        self.assertEqual(E.weighted_len("abcd"), 2.0)
        self.assertEqual(E.weighted_len("中文"), 2.0)
        self.assertAlmostEqual(E.weighted_len("AI剪辑"), 3.0)

    def test_spoken_units_english_word_counts_two(self):
        self.assertEqual(E.spoken_units("你好"), 2)
        self.assertEqual(E.spoken_units("用 Agent 剪辑"), 1 + 2 + 2)

    def test_estimate_seconds_uses_cps(self):
        self.assertAlmostEqual(E.estimate_seconds("四个汉字"), 1.0)

    def test_fmt_time(self):
        self.assertEqual(E.fmt_time(65.25), "01:05.2")
        self.assertEqual(E.fmt_time(None), "无时间")


class NegationTest(unittest.TestCase):
    def test_tail_negated_basic(self):
        self.assertTrue(E.tail_negated("别"))
        self.assertTrue(E.tail_negated("不要"))
        self.assertTrue(E.tail_negated("千万别"))
        self.assertTrue(E.tail_negated("我不是"))

    def test_tail_negated_false_friends(self):
        self.assertFalse(E.tail_negated("这个特别"))
        self.assertFalse(E.tail_negated("这个工具不是一般的强"))
        self.assertFalse(E.tail_negated(""))

    def test_tail_negated_strips_conjunction(self):
        # 转折词后面的命中不算否定：「别加我微信，但加我微信」第二处要算。
        self.assertFalse(E.tail_negated("别加我微信，但"))
        self.assertTrue(E.tail_negated("别加，但"))

    def test_match_negated_examples(self):
        seg = "别加我微信"
        self.assertTrue(E.match_negated(seg, 1, 5))
        seg = "不要扫码付款"
        self.assertTrue(E.match_negated(seg, 2, 6))
        seg = "新用户可以免费试用"
        self.assertFalse(E.match_negated(seg, 0, 8))
        seg = "这个特别好用"
        self.assertFalse(E.match_negated(seg, 2, 6))

    def test_in_match_negation(self):
        self.assertTrue(E.match_negated("请不要扫码付款", 0, 7))
        self.assertFalse(E.match_negated("扫码免费试用", 0, 6))


class SegmentTest(unittest.TestCase):
    def test_short_lines_join(self):
        d = doc(script=lines(["加我", "微信"]))
        segs = checker().segments(d, "script", True)
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].text, "加我微信")

    def test_long_line_not_joined(self):
        long_line = "这" * 60
        d = doc(script=lines([long_line, "加我微信"]))
        segs = checker().segments(d, "script", True)
        self.assertEqual(len(segs), 2)

    def test_far_apart_lines_not_joined(self):
        d = doc(script=lines(["加我", "微信"], start=0.0, step=1.0))
        d.script[1].start = 10.0
        d.script[1].end = 11.0
        segs = checker().segments(d, "script", True)
        self.assertEqual(len(segs), 2)

    def test_cross_line_hit(self):
        d = doc(script=lines(["加我", "微信"]))
        result = checker().check(d)
        self.assertIn("SC-BLOCK-OFFSITE-DEAL", ids(result))
        finding = [f for f in result.findings if f.rule_id == "SC-BLOCK-OFFSITE-DEAL"][0]
        self.assertTrue(finding.evidence[0]["spans_lines"])
        self.assertEqual(len(finding.evidence), 2)


class PatternTest(unittest.TestCase):
    def test_block_offsite_deal(self):
        result = checker().check(doc(script=lines(["想要的话加我微信"])))
        self.assertEqual(result.verdict, "block")
        self.assertEqual(result.exit_code, 20)

    def test_negated_hit_goes_to_suppressed(self):
        result = checker().check(doc(script=lines(["别加我微信"])))
        self.assertEqual(result.verdict, "pass")
        self.assertTrue(any(s["rule_id"] == "SC-BLOCK-OFFSITE-DEAL" for s in result.suppressed))

    def test_min_hits_threshold(self):
        result = checker().check(doc(script=lines(["今天聊商单", "顺便说报价"])))
        self.assertNotIn("SC-WARN-COMMERCE-TALK", ids(result))

    def test_absolute_claims(self):
        result = checker().check(doc(title="全网最强工具"))
        self.assertIn("SC-WARN-ABSOLUTE-CLAIMS", ids(result))

    def test_absolute_claims_exception(self):
        result = checker().check(doc(title="第一步先做这个"))
        self.assertNotIn("SC-WARN-ABSOLUTE-CLAIMS", ids(result))

    def test_ordinal_words_not_absolute(self):
        for text in ("第一句先说结论。", "第一段讲背景。", "第一版先跑通。"):
            result = checker().check(doc(script=lines([text])))
            self.assertNotIn("SC-WARN-ABSOLUTE-CLAIMS", ids(result), text)

    def test_industry_first_is_absolute(self):
        result = checker().check(doc(title="行业第一的剪辑工具"))
        self.assertIn("SC-WARN-ABSOLUTE-CLAIMS", ids(result))

    def test_contact_info(self):
        result = checker().check(doc(desc="有问题发我 13800138000"))
        self.assertIn("SC-WARN-CONTACT-INFO", ids(result))

    def test_ai_rival_only_xiaohongshu(self):
        r1 = checker().check(doc(script=lines(["我用豆包试过"]), platform="xiaohongshu"))
        self.assertIn("SC-WARN-AI-RIVAL", ids(r1))
        r2 = checker().check(doc(script=lines(["我用豆包试过"]), platform="bilibili"))
        self.assertNotIn("SC-WARN-AI-RIVAL", ids(r2))

    def test_ai_rival_skipped_when_reported(self):
        result = checker().check(doc(script=lines(["我用豆包试过"]), coop="reported"))
        self.assertNotIn("SC-WARN-AI-RIVAL", ids(result))

    def test_ai_rival_english_false_friend(self):
        result = checker().check(doc(script=lines(["my buddy is here"])))
        self.assertNotIn("SC-WARN-AI-RIVAL", ids(result))


class ComboTest(unittest.TestCase):
    def test_promo_cta_fires(self):
        result = checker().check(doc(script=lines(["有优惠码", "赶紧去试试"])))
        self.assertIn("SC-WARN-PROMO-CTA-COMBO", ids(result))

    def test_only_one_group_no_fire(self):
        result = checker().check(doc(script=lines(["有优惠码"])))
        self.assertNotIn("SC-WARN-PROMO-CTA-COMBO", ids(result))

    def test_window_blocks_far_apart(self):
        d = doc(script=lines(["有优惠码", "赶紧去试试"], start=0.0, step=1.0))
        d.script[1].start = 200.0
        d.script[1].end = 201.0
        result = checker().check(d)
        self.assertNotIn("SC-WARN-PROMO-CTA-COMBO", ids(result))

    def test_timeless_channel_counts(self):
        result = checker().check(doc(title="有优惠码", script=lines(["赶紧去试试"])))
        self.assertIn("SC-WARN-PROMO-CTA-COMBO", ids(result))

    def test_negated_group_ignored(self):
        result = checker().check(doc(script=lines(["不要乱放优惠码", "赶紧去试试"])))
        self.assertNotIn("SC-WARN-PROMO-CTA-COMBO", ids(result))

    def test_three_groups_needed_for_automation(self):
        result = checker().check(doc(script=lines(["自动生产", "自动发布"])))
        self.assertNotIn("SC-WARN-AUTOMATION-PIPELINE", ids(result))
        result = checker().check(doc(script=lines(["自动生产", "自动发布", "爆款调研"])))
        self.assertIn("SC-WARN-AUTOMATION-PIPELINE", ids(result))


class DensityOpeningTest(unittest.TestCase):
    def test_density_needs_long_script(self):
        result = checker().check(doc(script=lines(["讲讲涨粉和流量"])))
        self.assertNotIn("SC-WARN-OPS-DENSITY", ids(result))
        self.assertTrue(any("不评估密度" in n for n in result.notes))

    def test_density_fires_on_long_script(self):
        text = ["今天讲讲涨粉和流量，还有选题和复盘。"] * 6
        d = doc(script=lines(text, step=10.0))
        result = checker().check(d)
        self.assertIn("SC-WARN-OPS-DENSITY", ids(result))

    def test_density_baseline_override(self):
        text = ["今天讲讲涨粉和流量，还有选题和复盘。"] * 6
        d = doc(script=lines(text, step=10.0))
        c = checker(profile={"baselines": {"ops": {"per_min": 99}}})
        self.assertNotIn("SC-WARN-OPS-DENSITY", ids(c.check(d)))

    def test_opening_ops_only(self):
        d = doc(script=lines(["今天讲涨粉", "讲流量", "讲选题", "讲复盘"], step=5.0))
        result = checker().check(d)
        self.assertIn("SC-WARN-OPENING-OPS", ids(result))

    def test_opening_with_tech_words_no_fire(self):
        d = doc(script=lines(["今天讲涨粉", "讲流量", "讲选题", "讲复盘", "讲代码", "讲部署"], step=5.0))
        result = checker().check(d)
        self.assertNotIn("SC-WARN-OPENING-OPS", ids(result))


class LimitInputTest(unittest.TestCase):
    def test_title_weighted_limit(self):
        result = checker().check(doc(title="这" * 21))
        self.assertIn("SC-WARN-TITLE-LENGTH", ids(result))

    def test_title_weighted_ok(self):
        result = checker().check(doc(title="这" * 20))
        self.assertNotIn("SC-WARN-TITLE-LENGTH", ids(result))

    def test_title_chars_limit_bilibili(self):
        result = checker().check(doc(title="这" * 81, platform="bilibili"))
        self.assertIn("SC-WARN-TITLE-LENGTH", ids(result))

    def test_unreported_coop_blocks(self):
        result = checker().check(doc(title="分享", coop="unreported"))
        self.assertIn("SC-BLOCK-UNDECLARED-SPONSOR", ids(result))
        self.assertEqual(result.verdict, "block")

    def test_missing_coop_adds_note(self):
        result = checker().check(doc(title="分享", coop=None))
        self.assertTrue(any("没有声明是否商单" in n for n in result.notes))


class ProfileTest(unittest.TestCase):
    def test_brand_rule_skipped_without_profile(self):
        result = checker().check(doc(script=lines(["我们 SpaceCut 见"])))
        self.assertNotIn("SC-WARN-BRAND-BLOCKED", ids(result))
        self.assertTrue(any(s["rule_id"] == "SC-WARN-BRAND-BLOCKED" for s in result.skipped_rules))

    def test_brand_rule_fires_on_blocked_platform(self):
        profile = {"brands": ["SpaceCut"], "blocked_platforms": ["xiaohongshu"]}
        result = checker(profile).check(doc(script=lines(["我们 SpaceCut 见"])))
        self.assertIn("SC-WARN-BRAND-BLOCKED", ids(result))

    def test_brand_rule_silent_on_other_platform(self):
        profile = {"brands": ["SpaceCut"], "blocked_platforms": ["xiaohongshu"]}
        result = checker(profile).check(doc(script=lines(["我们 SpaceCut 见"]), platform="bilibili"))
        self.assertNotIn("SC-WARN-BRAND-BLOCKED", ids(result))

    def test_own_site_allow_hit(self):
        profile = {"brands": ["SpaceCut"]}
        result = checker(profile).check(doc(script=lines(["我们 SpaceCut 见"])))
        self.assertTrue(any(a["rule_id"] == "SC-ALLOW-OWN-SITE" for a in result.allow_hits))
        self.assertEqual(result.verdict, "pass")

    def test_allow_conflicts_with_trade(self):
        profile = {"brands": ["SpaceCut"]}
        result = checker(profile).check(doc(script=lines(["去 SpaceCut 官网购买会员"])))
        self.assertTrue(any(f.kind == "conflict" for f in result.findings))
        self.assertEqual(result.verdict, "block")


class ConfidenceTest(unittest.TestCase):
    def test_platform_policy_cap_without_verification(self):
        result = checker().check(doc(script=lines(["加我微信"])))
        finding = [f for f in result.findings if f.rule_id == "SC-BLOCK-OFFSITE-DEAL"][0]
        self.assertEqual(finding.confidence_cap, 50)
        self.assertLessEqual(finding.confidence, 50)

    def test_verified_platform_raises_cap(self):
        profile = {"platform_text_verified": ["xiaohongshu"]}
        result = checker(profile).check(doc(script=lines(["加我微信"])))
        finding = [f for f in result.findings if f.rule_id == "SC-BLOCK-OFFSITE-DEAL"][0]
        self.assertEqual(finding.confidence_cap, 85)

    def test_own_data_verified_raises_observation_cap(self):
        result = checker({"own_data_verified": True}).check(
            doc(script=lines(["有优惠码", "赶紧去试试"])))
        finding = [f for f in result.findings if f.rule_id == "SC-WARN-PROMO-CTA-COMBO"][0]
        self.assertEqual(finding.provenance, "observation")
        self.assertEqual(finding.confidence_cap, 70)

    def test_rule_cap_only_lowers(self):
        result = checker().check(doc(script=lines(["我用豆包试过"])))
        finding = [f for f in result.findings if f.rule_id == "SC-WARN-AI-RIVAL"][0]
        self.assertLessEqual(finding.confidence, 50)


class VerdictTest(unittest.TestCase):
    def test_script_duration_prefers_line_times(self):
        d = doc(script=lines(["一二三四"], step=1.0), duration=100.0)
        self.assertAlmostEqual(d.script_duration, 1.0)

    def test_script_duration_falls_back_to_project(self):
        d = doc(duration=42.0)
        self.assertAlmostEqual(d.script_duration, 42.0)

    def test_pass(self):
        result = checker().check(doc(title="用 Agent 剪口播", script=lines(["今天讲三步。"])))
        self.assertEqual(result.verdict, "pass")
        self.assertEqual(result.exit_code, 0)

    def test_warn(self):
        result = checker().check(doc(title="全网最强"))
        self.assertEqual(result.verdict, "warn")
        self.assertEqual(result.exit_code, 10)

    def test_observe_does_not_warn(self):
        result = checker().check(doc(title="十万粉之后我换了赛道"))
        self.assertEqual(result.verdict, "pass")
        self.assertIn("SC-OBS-MILESTONE-TITLE", ids(result))

    def test_allow_layer_not_in_findings(self):
        result = checker().check(doc(script=lines(["我用 Claude 写代码"])))
        self.assertNotIn("SC-ALLOW-MODEL-NAMES", ids(result))
        self.assertTrue(any(a["rule_id"] == "SC-ALLOW-MODEL-NAMES" for a in result.allow_hits))


class RulesPackTest(unittest.TestCase):
    def test_pack_loads(self):
        pack = rules_pack()
        self.assertGreaterEqual(len(pack["rules"]), 20)
        for rule in pack["rules"]:
            self.assertIn(rule["layer"], E.LAYERS)
            self.assertTrue(rule.get("why"))
            self.assertTrue(rule.get("fix"))

    def test_bad_rules_raise(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.json"
            p.write_text(json.dumps({"rules": [{"id": "X", "layer": "warn", "title": "t",
                                               "detector": "pattern", "patterns": ["("]}]}),
                         encoding="utf-8")
            with self.assertRaises(E.RulesError):
                E.load_rules(p)


if __name__ == "__main__":
    unittest.main()
