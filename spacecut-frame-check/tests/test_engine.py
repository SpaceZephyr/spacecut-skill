"""规则判定测试：纯 Python，不依赖 ffmpeg、swiftc 与真实视频。"""

import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from helpers import (  # noqa: E402
    PROFILE, band, default_rules, deep_copy, desktop, findings_by_rule, frame, line, qr,
    rule_ids, run_eval, visual,
)
import fc_engine  # noqa: E402


class RulesFileTest(unittest.TestCase):
    def test_rules_file_is_valid_and_complete(self):
        doc = default_rules()
        self.assertEqual(doc.get("schema_version"), "1.0")
        self.assertTrue(doc.get("version"))
        self.assertGreaterEqual(len(doc["rules"]), 12)
        for r in doc["rules"]:
            for field in ("id", "layer", "title", "platforms", "detector", "thresholds",
                          "provenance", "evidence", "why", "fix", "counterexamples"):
                self.assertIn(field, r, "规则 {} 缺字段 {}".format(r.get("id"), field))
            self.assertIn(r["layer"], ("block", "warn", "observe", "allow"))
            self.assertIn(r["provenance"], ("platform_policy", "observation", "heuristic",
                                            "convention", "user_declared"))
            self.assertTrue(r["counterexamples"])
        layers = {r["layer"] for r in doc["rules"]}
        self.assertEqual(layers, {"block", "warn", "observe", "allow"})

    def test_validate_rejects_broken_rule(self):
        doc = default_rules()
        broken = deep_copy(doc)
        del broken["rules"][0]["why"]
        with self.assertRaises(fc_engine.RuleError):
            fc_engine.validate_rules(broken)
        broken2 = deep_copy(doc)
        broken2["rules"][0]["layer"] = "fatal"
        with self.assertRaises(fc_engine.RuleError):
            fc_engine.validate_rules(broken2)
        broken3 = deep_copy(doc)
        broken3["rules"][1]["id"] = broken3["rules"][0]["id"]
        with self.assertRaises(fc_engine.RuleError):
            fc_engine.validate_rules(broken3)
        broken4 = deep_copy(doc)
        broken4["rules"][0]["patterns"] = ["(unclosed"]
        broken4["rules"][0]["detector"] = "text_regex"
        with self.assertRaises(fc_engine.RuleError):
            fc_engine.validate_rules(broken4)


class BlockRulesTest(unittest.TestCase):
    def test_domain_and_convert_same_frame_blocks(self):
        frames = [
            frame(0.0, lines=[line("访问 shop.example.com 立即购买")]),
            frame(3.0, lines=[line("下一段画面")]),
        ]
        res = run_eval(frames)
        self.assertEqual(rule_ids(res), ["FC-BLOCK-DOMAIN-CONVERT"])
        f = res["findings"][0]
        self.assertEqual(f["layer"], "block")
        self.assertEqual(res["verdict"]["code"], "block")
        self.assertEqual(res["verdict"]["exit_code"], 20)
        self.assertIn("shop.example.com", f["hits"][0]["text"])
        self.assertIn("购买", f["hits"][0]["text"])

    def test_domain_only_or_split_frames_do_not_block(self):
        frames = [
            frame(0.0, lines=[line("访问 shop.example.com 看文档")]),
            frame(3.0, lines=[line("这里只写立即购买")]),
        ]
        res = run_eval(frames)
        self.assertNotIn("FC-BLOCK-DOMAIN-CONVERT", rule_ids(res))
        # 购买单独出现只命中价格优惠规则里的优惠词检查？购买不在价格促销词里
        self.assertEqual(res["verdict"]["exit_code"], 0)

    def test_convert_without_domain_does_not_block(self):
        res = run_eval([frame(0.0, lines=[line("立即下载完整教程")])])
        self.assertNotIn("FC-BLOCK-DOMAIN-CONVERT", rule_ids(res))

    def test_qr_barcode_blocks(self):
        frames = [frame(3.5, barcodes=[qr(payload="https://shop.example.com/pay", box=(0.4, 0.4, 0.2, 0.2))])]
        res = run_eval(frames)
        self.assertEqual(rule_ids(res), ["FC-BLOCK-QRCODE"])
        f = res["findings"][0]
        self.assertEqual(f["layer"], "block")
        self.assertEqual(res["verdict"]["exit_code"], 20)
        self.assertIn("QR", f["hits"][0]["text"])
        self.assertIn("https://shop.example.com/pay", f["hits"][0]["text"])
        self.assertEqual(f["hits"][0]["timecode"], "00:03.5")
        self.assertEqual(f["hits"][0]["region"].split(" ")[0], "画面中央")

    def test_barcode_symbology_normalized_and_filtered(self):
        frames = [frame(0.0, barcodes=[
            qr(sym="VNBarcodeSymbologyQR", payload="hello"),
            {"sym": "UNKNOWN", "payload": "x", "conf": 1.0, "box": [0, 0, 0.1, 0.1]},
            {"sym": "QR", "payload": "low", "conf": 0.1, "box": [0, 0, 0.1, 0.1]},
        ])]
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-BLOCK-QRCODE")[0]
        self.assertEqual(f["count"], 1)
        self.assertIn("hello", f["hits"][0]["text"])


class TextWarnRulesTest(unittest.TestCase):
    def test_contact_phone_email_wechat(self):
        frames = [
            frame(0.0, lines=[line("电话 13800138000 咨询", box=(0.1, 0.4, 0.4, 0.1))]),
            frame(1.0, lines=[line("合作邮箱 hello@example.com", box=(0.1, 0.4, 0.4, 0.1))]),
            frame(2.0, lines=[line("联系微信：spacecut_888", box=(0.1, 0.4, 0.4, 0.1))]),
        ]
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-WARN-CONTACT")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["layer"], "warn")
        self.assertEqual(res["verdict"]["exit_code"], 10)
        self.assertEqual(f[0]["count"], 3)

    def test_contact_negation_and_order_number(self):
        frames = [
            frame(0.0, lines=[line("不要把手机号写在画面里 13800138000")]),
            frame(1.0, lines=[line("订单号 13800138000")]),
            frame(2.0, lines=[line("教程里出现「微信号：」是空的")]),
        ]
        res = run_eval(frames)
        self.assertEqual(findings_by_rule(res, "FC-WARN-CONTACT"), [])
        self.assertEqual(res["verdict"]["exit_code"], 0)

    def test_absolute_terms_and_counterexamples(self):
        frames = [
            frame(0.0, lines=[line("本工具是全网第一的视频助手")]),
            frame(1.0, lines=[line("第一步先整理素材")]),
            frame(2.0, lines=[line("避免使用「最好」这种说法")]),
            frame(3.0, lines=[line("不要错过最好用的工具")]),
            frame(4.0, lines=[line("保证有效，包过")]),
        ]
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-WARN-ABSOLUTE-TERMS")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["count"], 3)  # 帧 0、帧 3、帧 4
        self.assertEqual(f[0]["layer"], "warn")

    def test_price_and_promo(self):
        frames = [
            frame(0.0, lines=[line("限时优惠 仅需 99 元")]),
            frame(1.0, lines=[line("本项目免费开源")]),
            frame(2.0, lines=[line("示例价格 ¥199 仅作演示")]),
            frame(3.0, lines=[line("售价 ¥59")]),
        ]
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-WARN-PRICE-PROMO")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["count"], 2)  # 帧 0 与帧 3
        self.assertEqual(f[0]["provenance"], "heuristic")

    def test_source_label_and_negation(self):
        frames = [
            frame(0.0, lines=[line("来源：某某影视")]),
            frame(1.0, lines=[line("例如：来源：某网站，这里只是示例")]),
        ]
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-WARN-SOURCE-LABEL")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["count"], 1)

    def test_competitor_is_convention_warn_with_capped_confidence(self):
        res = run_eval([frame(0.0, lines=[line("用豆包写代码")])])
        f = findings_by_rule(res, "FC-WARN-AI-COMPETITOR")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["layer"], "warn")
        self.assertEqual(f[0]["provenance"], "convention")
        self.assertLessEqual(f[0]["confidence"], 0.6)
        self.assertEqual(res["verdict"]["exit_code"], 10)

    def test_competitor_rule_only_applies_to_xiaohongshu(self):
        res = run_eval([frame(0.0, lines=[line("用豆包写代码")])], platform="bilibili")
        self.assertEqual(findings_by_rule(res, "FC-WARN-AI-COMPETITOR"), [])

    def test_other_platform_watermark_vs_platform_whitelist(self):
        res = run_eval([frame(0.0, lines=[line("抖音号：123456")])])
        f = findings_by_rule(res, "FC-WARN-OTHER-PLATFORM-WATERMARK")
        self.assertEqual(len(f), 1)
        self.assertEqual(res["stats"]["allow_matches"], 0)

        res2 = run_eval([frame(0.0, lines=[line("适合发小红书和抖音")])])
        self.assertEqual(findings_by_rule(res2, "FC-WARN-OTHER-PLATFORM-WATERMARK"), [])
        self.assertGreaterEqual(res2["stats"]["allow_matches"], 2)
        self.assertEqual(res2["findings"], [])


class WhitelistAndProfileTest(unittest.TestCase):
    def test_model_name_alone_is_whitelisted(self):
        res = run_eval([frame(0.0, lines=[line("用 DeepSeek 写脚本")])])
        self.assertEqual(res["findings"], [])
        self.assertGreaterEqual(res["stats"]["allow_matches"], 1)
        self.assertEqual(res["verdict"]["exit_code"], 0)

    def test_model_and_vendor_names_are_whitelisted(self):
        for text in ("用 Claude 写代码", "ChatGPT 和 Gemini 对比", "用 DeepSeek 写脚本",
                     "可灵和即梦都能出视频", "Claude Code、Codex 还是 Cursor"):
            res = run_eval([frame(0.0, lines=[line(text)])])
            self.assertEqual(findings_by_rule(res, "FC-WARN-AI-COMPETITOR"), [], text)
            self.assertGreaterEqual(res["stats"]["allow_matches"], 1, text)
            self.assertEqual(res["findings"], [], text)

    def test_whitelist_conflict_with_transaction_signal_warns(self):
        res = run_eval([frame(0.0, lines=[line("用 DeepSeek 写脚本 立即购买")])])
        self.assertEqual(rule_ids(res), ["FC-ALLOW-MODEL-NAMES"])
        f = res["findings"][0]
        self.assertEqual(f["layer"], "warn")
        self.assertEqual(f["rule_layer"], "allow")
        self.assertTrue(f.get("conflict"))
        self.assertNotIn("FC-BLOCK-DOMAIN-CONVERT", rule_ids(res))

    def test_topic_nouns_do_not_trigger_whitelist_conflict(self):
        frames = [frame(0.0, lines=[
            line("Claude、Opus"),
            line("模型费用由你出，所以从第一天起就要有付费"),
            line("这期聊用户与付费，预约下期再讲试用"),
        ])]
        res = run_eval(frames)
        self.assertEqual(res["findings"], [])
        self.assertGreaterEqual(res["stats"]["allow_matches"], 1)
        self.assertEqual(res["verdict"]["exit_code"], 0)

    def test_dev_address_masked_from_block_and_conflict_warns(self):
        res = run_eval([frame(0.0, lines=[line("打开 http://localhost:3000")])])
        self.assertEqual(res["findings"], [])
        self.assertGreaterEqual(res["stats"]["allow_matches"], 1)

        res2 = run_eval([frame(0.0, lines=[line("打开 http://localhost:3000 立即下载")])])
        self.assertNotIn("FC-BLOCK-DOMAIN-CONVERT", rule_ids(res2))
        self.assertIn("FC-ALLOW-DEV-ADDRESS", rule_ids(res2))
        f = findings_by_rule(res2, "FC-ALLOW-DEV-ADDRESS")[0]
        self.assertTrue(f.get("conflict"))
        self.assertEqual(res2["verdict"]["exit_code"], 10)

    def test_no_profile_skips_profile_rules_with_reason(self):
        frames = [frame(0.0, lines=[line("来源：某处")])]
        res = run_eval(frames, profile=None)
        skipped = {s["id"]: s["reason"] for s in res["skipped_rules"]}
        self.assertIn("FC-WARN-ADDRESS-BAR-EXTERNAL", skipped)
        self.assertIn("FC-ALLOW-BRAND-OWNED", skipped)
        self.assertIn("profile", skipped["FC-ALLOW-BRAND-OWNED"])
        # 没有 profile 时自有域名不被遮蔽，域名加转化入口会直接拦截
        res2 = run_eval([frame(0.0, lines=[line("SpaceCut 官网 spacecut.cn 立即下载")])], profile=None)
        self.assertIn("FC-BLOCK-DOMAIN-CONVERT", rule_ids(res2))
        self.assertEqual(res2["verdict"]["exit_code"], 20)

    def test_profile_brand_masks_domain_and_conflicts(self):
        res = run_eval(
            [frame(0.0, lines=[line("SpaceCut 官网 spacecut.cn 立即下载", box=(0.05, 0.04, 0.5, 0.06))])],
            profile=PROFILE)
        self.assertNotIn("FC-BLOCK-DOMAIN-CONVERT", rule_ids(res))
        self.assertIn("FC-ALLOW-BRAND-OWNED", rule_ids(res))
        self.assertEqual(res["verdict"]["exit_code"], 10)

    def test_external_domain_in_address_bar_region(self):
        frame_top = frame(0.0, lines=[line("https://docs.example.com/guide", box=(0.2, 0.04, 0.5, 0.03))])
        res = run_eval([frame_top], profile=PROFILE, platform="xiaohongshu")
        f = findings_by_rule(res, "FC-WARN-ADDRESS-BAR-EXTERNAL")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["layer"], "warn")
        self.assertEqual(f[0]["provenance"], "platform_policy")

        # 不在 profile 的禁止外链平台清单里：规则不适用并说明
        res_bili = run_eval([frame_top], profile=PROFILE, platform="bilibili")
        self.assertEqual(findings_by_rule(res_bili, "FC-WARN-ADDRESS-BAR-EXTERNAL"), [])
        skipped = {s["id"]: s["reason"] for s in res_bili["skipped_rules"]}
        self.assertIn("FC-WARN-ADDRESS-BAR-EXTERNAL", skipped)
        self.assertIn("no_external_link_platforms", skipped["FC-WARN-ADDRESS-BAR-EXTERNAL"])

    def test_external_domain_excludes_own_local_and_bottom(self):
        cases = [
            frame(0.0, lines=[line("spacecut.cn", box=(0.2, 0.04, 0.3, 0.03))]),
            frame(0.0, lines=[line("http://192.168.1.8:8080", box=(0.2, 0.04, 0.3, 0.03))]),
            frame(0.0, lines=[line("https://docs.example.com/guide", box=(0.2, 0.8, 0.5, 0.03))]),
        ]
        for fr in cases:
            res = run_eval([fr], profile=PROFILE, platform="xiaohongshu")
            self.assertEqual(findings_by_rule(res, "FC-WARN-ADDRESS-BAR-EXTERNAL"), [])

    def test_own_domain_in_text_is_masked(self):
        res = run_eval(
            [frame(0.0, lines=[line("访问 spacecut.cn 了解更多")])], profile=PROFILE, platform="xiaohongshu")
        self.assertEqual(res["findings"], [])
        self.assertGreaterEqual(res["stats"]["allow_matches"], 1)


class VisualRulesTest(unittest.TestCase):
    def _band_frames(self, count, text="立即下载完整教程", in_band=True, color=(20, 40, 120)):
        frames = []
        for i in range(count):
            y_box = 0.02 if in_band else 0.5
            frames.append(frame(
                i * 1.0,
                lines=[line(text, box=(0.05, y_box, 0.5, 0.04))],
                v=visual(bands=[band("top", 0.0, 0.08, color)]),
            ))
        return frames

    def test_persistent_band_with_entry_keywords_warns(self):
        frames = self._band_frames(5)
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-WARN-PERSISTENT-NAV")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["layer"], "warn")
        self.assertEqual(res["verdict"]["exit_code"], 10)
        self.assertEqual(f[0]["count"], 5)
        self.assertEqual(f[0]["hits"][0]["region"].split(" ")[0], "顶部居中")
        self.assertIn("覆盖 5/5 帧", f[0]["hits"][0]["detail"])

    def test_persistent_band_needs_enough_frames_and_keywords(self):
        self.assertEqual(findings_by_rule(run_eval(self._band_frames(2)), "FC-WARN-PERSISTENT-NAV"), [])
        self.assertEqual(findings_by_rule(run_eval(self._band_frames(5, text="产品介绍")),
                                         "FC-WARN-PERSISTENT-NAV"), [])
        self.assertEqual(findings_by_rule(run_eval(self._band_frames(5, in_band=False)),
                                         "FC-WARN-PERSISTENT-NAV"), [])

    def test_persistent_band_requires_same_position_and_color(self):
        # 3 帧顶部条带高度各不相同（互不成簇），2 帧底部条带同类但不足 3 帧
        frames = []
        for i in range(5):
            if i % 2 == 0:
                b = band("top", 0.0, [0.08, 0.15, 0.22][i // 2], (20, 40, 120))
            else:
                b = band("bottom", 0.9, 1.0, (240, 240, 240))
            frames.append(frame(
                i * 1.0,
                lines=[line("立即下载", box=(0.05, 0.02, 0.4, 0.04))],
                v=visual(bands=[b]),
            ))
        res = run_eval(frames)
        self.assertEqual(findings_by_rule(res, "FC-WARN-PERSISTENT-NAV"), [])

        # 颜色差异过大时也不成簇
        frames2 = []
        for i in range(5):
            color = (20, 40, 120) if i < 3 else (240, 240, 240)
            frames2.append(frame(
                i * 1.0,
                lines=[line("立即下载", box=(0.05, 0.02, 0.4, 0.04))],
                v=visual(bands=[band("top", 0.0, 0.08, color)]),
            ))
        res2 = run_eval(frames2)
        # 前 3 帧同色同位置：达到 min_frames=3 与 0.6 覆盖率（3/5）
        self.assertEqual(len(findings_by_rule(res2, "FC-WARN-PERSISTENT-NAV")), 1)

    def test_desktop_untrimmed_is_observe_only(self):
        d = desktop(0.72, True, menubar=0.8, dock=0.6, border=0.5, wallpaper=0.4)
        frames = [frame(i * 1.0, v=visual(desktop_info=d)) for i in range(3)]
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-OBSERVE-UNTRIMMED-DESKTOP")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["layer"], "observe")
        self.assertEqual(res["verdict"]["exit_code"], 0)
        self.assertEqual(res["verdict"]["code"], "pass")

        # 只有一帧且不足最小帧数，不报
        frames1 = [frame(0.0, v=visual(desktop_info=d)),
                   frame(1.0, v=visual(desktop_info=desktop(0.1, False)))]
        res1 = run_eval(frames1)
        self.assertEqual(findings_by_rule(res1, "FC-OBSERVE-UNTRIMMED-DESKTOP"), [])

    def test_solid_and_black_frames_are_observe_only(self):
        frames = [
            frame(0.0, v=visual(is_black=True, black_ratio=0.99, mean_luma=0.01)),
            frame(1.0, v=visual(is_solid=True, dominant_ratio=0.99)),
            frame(2.0, v=visual()),
        ]
        res = run_eval(frames)
        f = findings_by_rule(res, "FC-OBSERVE-SOLID-BLACK")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["layer"], "observe")
        self.assertEqual(f[0]["count"], 2)
        self.assertEqual(res["verdict"]["exit_code"], 0)

    def test_missing_visual_and_barcodes_skip_rules_and_report_gaps(self):
        frames = [frame(0.0, lines=[line("普通字幕")])]
        res = run_eval(frames, has_barcodes=False, has_visual=False)
        skipped = {s["id"] for s in res["skipped_rules"]}
        for rid in ("FC-BLOCK-QRCODE", "FC-WARN-PERSISTENT-NAV",
                    "FC-OBSERVE-UNTRIMMED-DESKTOP", "FC-OBSERVE-SOLID-BLACK"):
            self.assertIn(rid, skipped)
        gaps = " ".join(res["coverage_gaps"])
        self.assertIn("barcodes", gaps)
        self.assertIn("visual", gaps)
        self.assertEqual(res["verdict"]["exit_code"], 0)

    def test_verdict_block_dominates_warn(self):
        frames = [frame(0.0, lines=[line("联系微信：spacecut_888")], barcodes=[qr()])]
        res = run_eval(frames)
        self.assertIn("FC-BLOCK-QRCODE", rule_ids(res))
        self.assertIn("FC-WARN-CONTACT", rule_ids(res))
        self.assertEqual(res["verdict"]["exit_code"], 20)
        self.assertEqual(res["verdict"]["code"], "block")
        # 排序：硬拦截在前
        self.assertEqual(res["findings"][0]["layer"], "block")

    def test_platform_filter_and_rule_metadata_present_in_findings(self):
        doc = default_rules()
        for r in doc["rules"]:
            if r["id"] == "FC-WARN-CONTACT":
                r["platforms"] = ["douyin"]
        frames = [frame(0.0, lines=[line("电话 13800138000", box=(0.05, 0.05, 0.3, 0.05))])]
        res = run_eval(frames, platform="xiaohongshu", rules=doc)
        self.assertEqual(findings_by_rule(res, "FC-WARN-CONTACT"), [])
        skipped = {s["id"]: s["reason"] for s in res["skipped_rules"]}
        self.assertIn("FC-WARN-CONTACT", skipped)
        res2 = run_eval(frames, platform="douyin", rules=doc)
        f = findings_by_rule(res2, "FC-WARN-CONTACT")
        self.assertEqual(len(f), 1)
        for key in ("rule_id", "layer", "rule_layer", "title", "provenance", "confidence",
                    "count", "evidence", "why", "fix", "hits"):
            self.assertIn(key, f[0])
        hit = f[0]["hits"][0]
        self.assertEqual(hit["timecode"], "00:00.0")
        self.assertTrue(hit["region"].startswith("左上"))
        self.assertEqual(len(hit["box"]), 4)

    def test_timecode_and_region_formatting(self):
        self.assertEqual(fc_engine.fmt_timecode(0), "00:00.0")
        self.assertEqual(fc_engine.fmt_timecode(3.54), "00:03.5")
        self.assertEqual(fc_engine.fmt_timecode(65.34), "01:05.3")
        self.assertEqual(fc_engine.fmt_timecode(3599.96), "60:00.0")
        self.assertEqual(fc_engine.region_name([0.4, 0.02, 0.2, 0.06]), "顶部居中")
        self.assertEqual(fc_engine.region_name([0.02, 0.02, 0.1, 0.05]), "左上")
        self.assertEqual(fc_engine.region_name([0.8, 0.85, 0.15, 0.08]), "右下")
        self.assertEqual(fc_engine.region_name([0.4, 0.45, 0.2, 0.1]), "画面中央")
        self.assertEqual(fc_engine.region_name([0.02, 0.4, 0.1, 0.1]), "左侧中部")
        self.assertEqual(fc_engine.region_name([0.3, 0.8, 0.1, 0.08]), "底部居中")
        self.assertEqual(fc_engine.format_region([0.4, 0.02, 0.2, 0.06]),
                         "顶部居中 (x=0.400, y=0.020, w=0.200, h=0.060)")


if __name__ == "__main__":
    unittest.main()
