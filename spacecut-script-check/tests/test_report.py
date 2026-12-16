#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告测试：中文文案、不用破折号、JSON 结构。"""

from __future__ import annotations

import json
import unittest

from helpers import checker, doc, lines, rules_pack

import sc_report as R

DASHES = ("—", "——", "–", "―", "‒")


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.result = checker().check(doc(
            title="全网最强工具",
            script=lines(["别加我微信", "想要的话加我微信"]),
            coop="none",
        ))

    def test_verdict_first_line(self):
        text = R.render(self.result)
        self.assertTrue(text.startswith("结论：有硬拦截（退出码 20）"))

    def test_no_dash_characters(self):
        text = R.render(self.result)
        for dash in DASHES:
            self.assertNotIn(dash, text)

    def test_lists_sections(self):
        text = R.render(self.result)
        self.assertIn("硬拦截（1）", text)
        self.assertIn("已按否定语境忽略", text)
        self.assertIn("没有检查的规则", text)

    def test_confidence_explained(self):
        text = R.render(self.result)
        self.assertIn("置信度：", text)
        self.assertIn("平台原文没有逐条核对", text)

    def test_json_round_trip(self):
        data = json.loads(R.render_json(self.result))
        self.assertEqual(data["schema_version"], "1.0")
        self.assertEqual(data["verdict"], "block")
        self.assertEqual(data["exit_code"], 20)
        self.assertTrue(data["findings"])
        self.assertIn("cap_reason", data["findings"][0])
        self.assertIn("suppressed", data)

    def test_pass_report_has_no_dash(self):
        result = checker().check(doc(title="用 Agent 剪口播"))
        text = R.render(result)
        self.assertTrue(text.startswith("结论：通过"))
        for dash in DASHES:
            self.assertNotIn(dash, text)


class RulesRenderTest(unittest.TestCase):
    def test_render_rules(self):
        text = R.render_rules(rules_pack()["rules"])
        self.assertIn("规则清单", text)
        self.assertIn("SC-BLOCK-OFFSITE-DEAL", text)
        for dash in DASHES:
            self.assertNotIn(dash, text)

    def test_render_rule_detail(self):
        rule = [r for r in rules_pack()["rules"] if r["id"] == "SC-BLOCK-OFFSITE-DEAL"][0]
        text = R.render_rule_detail(rule)
        self.assertIn("为什么：", text)
        self.assertIn("原始定义：", text)


if __name__ == "__main__":
    unittest.main()
