#!/usr/bin/env python3
"""候选识别测试：七类候选、删前保后、风险分层、重叠去重。"""

from __future__ import annotations

import unittest

from helpers import P, W, make_words, seq_phrase

import ed_detect


def run_detect(phrases, duration=None, keep_first=False):
    words, rules = make_words(phrases)
    det = ed_detect.detect(words, rules, duration=duration, keep_first=keep_first)
    return det, words, rules


def only(det, type_):
    return [c for c in det.candidates if c.type == type_]


class SilenceTest(unittest.TestCase):
    def test_edges_and_between_phrases(self):
        phrases = [
            P(0.5, 1.0, [W(0.6, "对")], "p1"),
            P(2.0, 3.0, [W(2.1, "好")], "p2"),
        ]
        det, _, _ = run_detect(phrases, duration=5.0)
        sil = only(det, "silence")
        self.assertEqual(len(sil), 3)
        by_start = sorted(sil, key=lambda c: c.start)
        # 开头：0 到 0.5-0.12
        self.assertAlmostEqual(by_start[0].start, 0.0)
        self.assertAlmostEqual(by_start[0].end, 0.38)
        # 中间：1.0+0.15 到 2.0-0.12
        self.assertAlmostEqual(by_start[1].start, 1.15)
        self.assertAlmostEqual(by_start[1].end, 1.88)
        # 结尾：3.0+0.35 到 5.0
        self.assertAlmostEqual(by_start[2].start, 3.35)
        self.assertAlmostEqual(by_start[2].end, 5.0)
        self.assertEqual(sil[0].risk, "low")
        self.assertEqual(sil[0].kind, "silence")
        self.assertIn("不删话", sil[1].keep_ref)
        self.assertIn("气口", by_start[0].reason)
        self.assertIn("尾音", by_start[2].reason)

    def test_small_gap_and_short_pause_not_cut(self):
        # 词间 0.12 秒停顿不够阈值，短语间 0.25 秒留完气口后没有可剪部分
        phrases = [
            P(0.0, 2.0, [W(0.0, "对"), W(0.3, "好")], "p1"),
            P(2.25, 3.0, [W(2.35, "呀")], "p2"),
        ]
        det, _, _ = run_detect(phrases)
        self.assertEqual(only(det, "silence"), [])

    def test_phrase_gap_compressed(self):
        phrases = [
            P(0.0, 1.0, [W(0.1, "对")], "p1"),
            P(1.6, 2.5, [W(1.7, "好")], "p2"),
        ]
        det, _, _ = run_detect(phrases)
        sil = only(det, "silence")
        self.assertEqual(len(sil), 1)
        self.assertAlmostEqual(sil[0].start, 1.15)
        self.assertAlmostEqual(sil[0].end, 1.48)


class FillerTest(unittest.TestCase):
    def test_single_hesitation_keep_next_content(self):
        phrases = [P(0.5, 2.0, [W(0.5, "嗯"), W(0.9, "我们"), W(1.1, "开始")])]
        det, _, _ = run_detect(phrases)
        fillers = [c for c in det.candidates if c.type in ("filler", "filler_run")]
        self.assertEqual(len(fillers), 1)
        c = fillers[0]
        self.assertEqual(c.type, "filler")
        self.assertEqual(c.text, "嗯")
        self.assertEqual(c.risk, "low")
        self.assertEqual(c.kind, "filler")
        self.assertIn("我们", c.keep_ref)
        self.assertLess(c.end, 0.9)

    def test_contextual_not_filler_when_followed_by_content(self):
        phrases = [P(0.0, 1.0, [W(0.0, "这个"), W(0.2, "工具"), W(0.5, "好")])]
        det, _, _ = run_detect(phrases)
        self.assertEqual([c for c in det.candidates if c.type in ("filler", "filler_run")], [])

    def test_contextual_filler_with_punctuation(self):
        phrases = [P(0.0, 1.5, [W(0.0, "这个", "，"), W(0.6, "工具"), W(0.8, "好")])]
        det, _, _ = run_detect(phrases)
        fillers = [c for c in det.candidates if c.type in ("filler", "filler_run")]
        self.assertEqual(len(fillers), 1)
        self.assertEqual(fillers[0].text, "这个")
        self.assertIn("工具", fillers[0].keep_ref)

    def test_phrase_filler_across_words(self):
        phrases = [P(0.0, 1.2, [W(0.0, "就是"), W(0.2, "说"), W(0.6, "我们")])]
        det, _, _ = run_detect(phrases)
        fillers = [c for c in det.candidates if c.type in ("filler", "filler_run")]
        self.assertEqual(len(fillers), 1)
        self.assertEqual(fillers[0].text, "就是说")
        self.assertEqual(fillers[0].risk, "low")

    def test_filler_run_merged_and_keeps_first_content_word(self):
        phrases = [P(0.0, 1.5, [W(0.0, "嗯"), W(0.2, "啊"), W(0.4, "呃"), W(0.8, "我们"), W(1.0, "开始")])]
        det, _, _ = run_detect(phrases)
        fillers = [c for c in det.candidates if c.type in ("filler", "filler_run")]
        self.assertEqual(len(fillers), 1)
        c = fillers[0]
        self.assertEqual(c.type, "filler_run")
        self.assertEqual(c.text, "嗯啊呃")
        self.assertEqual(c.risk, "low")
        self.assertIn("我们", c.keep_ref)
        self.assertIn("连续 3 个语气词", c.reason)

    def test_long_filler_is_high_risk(self):
        # 四个字以上的纯语气词串按低风险阈值标高风险
        phrases = [P(0.0, 1.6, [W(0.0, "嗯"), W(0.2, "啊"), W(0.4, "呃"), W(0.6, "哦"), W(1.0, "我们")])]
        det, _, _ = run_detect(phrases)
        c = [c for c in det.candidates if c.type == "filler_run"][0]
        self.assertEqual(c.risk, "high")

    def test_long_phrase_filler_high(self):
        phrases = [P(0.0, 1.6, [W(0.0, "你"), W(0.2, "知"), W(0.4, "道"), W(0.6, "吧"), W(1.0, "我们")])]
        det, _, _ = run_detect(phrases)
        fillers = [c for c in det.candidates if c.type in ("filler", "filler_run")]
        self.assertEqual(len(fillers), 1)
        self.assertEqual(fillers[0].text, "你知道吧")
        self.assertEqual(fillers[0].risk, "high")


class StutterTest(unittest.TestCase):
    def test_single_char_triple_keeps_last(self):
        phrases = [P(0.0, 1.0, [W(0.0, "我"), W(0.2, "我"), W(0.4, "我"), W(0.6, "们")])]
        det, _, _ = run_detect(phrases)
        st = only(det, "stutter")
        self.assertEqual(len(st), 1)
        c = st[0]
        self.assertEqual(c.text, "我我")
        self.assertEqual(c.risk, "low")
        self.assertIn("我们", c.keep_ref)
        self.assertAlmostEqual(c.start, 0.0)
        self.assertLessEqual(c.end, 0.38 + 1e-6)

    def test_half_word_stutter(self):
        # 「这这个」删前面单独的「这」，保留「这个」
        phrases = [P(0.0, 1.0, [W(0.0, "这"), W(0.2, "这"), W(0.4, "个")])]
        det, _, _ = run_detect(phrases)
        st = only(det, "stutter")
        self.assertEqual(len(st), 1)
        self.assertEqual(st[0].text, "这")
        self.assertIn("这个", st[0].keep_ref)

    def test_allowed_reduplication_not_stutter(self):
        phrases = [P(0.0, 0.8, [W(0.0, "看"), W(0.2, "看")])]
        det, _, _ = run_detect(phrases)
        self.assertEqual(only(det, "stutter"), [])

    def test_english_word_repeat(self):
        phrases = [P(0.0, 1.2, [W(0.0, "to"), W(0.3, "to"), W(0.6, "go")])]
        det, _, _ = run_detect(phrases)
        st = only(det, "stutter")
        self.assertEqual(len(st), 1)
        self.assertEqual(st[0].text, "to")
        self.assertEqual(st[0].risk, "low")


class DupPhraseTest(unittest.TestCase):
    def test_within_sentence_prefix_repeat_deletes_first_copy(self):
        tokens = list("我把同一句我把同一句话")
        phrases = [seq_phrase(tokens, start=0.0, step=0.2, phrase_end=2.4)]
        det, _, _ = run_detect(phrases)
        dups = only(det, "dup_phrase")
        self.assertEqual(len(dups), 1)
        c = dups[0]
        self.assertEqual(c.text, "我把同一句")
        self.assertEqual(c.risk, "low")  # 被删内容是保留版的逐字开头，低风险
        self.assertIn("我把同一句话", c.keep_ref)
        self.assertEqual(c.kind, "repeat")
        self.assertIn("只删前面重复片段", c.reason)
        # 只删前 5 个字，不删整句
        self.assertAlmostEqual(c.start, 0.0)

    def test_long_tandem_is_high_risk(self):
        tokens = list("一二三四五六七八九一二三四五六七八九")
        phrases = [seq_phrase(tokens, start=0.0, step=0.2)]
        det, _, _ = run_detect(phrases)
        dups = only(det, "dup_phrase")
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0].text, "一二三四五六七八九")
        self.assertEqual(dups[0].risk, "high")

    def test_allowed_tandem_not_flagged(self):
        tokens = list("研究研究")
        phrases = [seq_phrase(tokens, start=0.0, step=0.2)]
        det, _, _ = run_detect(phrases)
        self.assertEqual(only(det, "dup_phrase"), [])
        self.assertEqual(only(det, "stutter"), [])


class SentenceTest(unittest.TestCase):
    def test_truncated_false_start_within_unit(self):
        tokens = list("于是很把于是很容易把它理解成")
        phrases = [seq_phrase(tokens, start=0.0, step=0.2)]
        det, _, _ = run_detect(phrases)
        tr = only(det, "truncated")
        self.assertEqual(len(tr), 1)
        c = tr[0]
        self.assertEqual(c.text, "于是很把")
        self.assertEqual(c.risk, "high")
        self.assertEqual(c.kind, "slip")
        self.assertIn("于是很容易把它理解成", c.keep_ref)
        self.assertIn("删残句保后面完整版", c.reason)

    def test_truncated_across_units(self):
        phrases = [
            P(0.0, 0.9, [W(0.0, "于"), W(0.2, "是"), W(0.4, "很"), W(0.6, "把", "，")], "p1"),
            P(1.0, 3.2, [W(1.0, "于"), W(1.2, "是"), W(1.4, "很"), W(1.6, "容"), W(1.8, "易"),
                         W(2.0, "把"), W(2.2, "它"), W(2.4, "理"), W(2.6, "解"), W(2.8, "成")], "p2"),
        ]
        det, _, _ = run_detect(phrases)
        tr = only(det, "truncated")
        self.assertEqual(len(tr), 1)
        self.assertEqual(tr[0].text, "于是很把")
        self.assertIn("于是很容易把它理解成", tr[0].keep_ref)
        self.assertEqual(tr[0].risk, "high")

    def test_rephrase_exact_delete_first_keep_second(self):
        phrases = [
            P(0.0, 1.2, [W(0.0, "我"), W(0.2, "们"), W(0.4, "开"), W(0.6, "始"), W(0.8, "吧", "。")], "p1"),
            P(1.5, 3.0, [W(1.6, "我"), W(1.8, "们"), W(2.0, "开"), W(2.2, "始"), W(2.4, "吧")], "p2"),
        ]
        det, _, _ = run_detect(phrases)
        rp = only(det, "rephrase")
        self.assertEqual(len(rp), 1)
        c = rp[0]
        self.assertEqual(c.text, "我们开始吧")
        self.assertEqual(c.risk, "high")
        self.assertEqual(c.kind, "repeat")
        self.assertIn("保留后面更完整版", c.keep_ref)
        self.assertIn("1.60 秒起", c.keep_ref)
        self.assertIn("删前保后", c.reason)

    def test_rephrase_near_match_long_sentence(self):
        a = list("我们今天讲这个工具怎么用它很好用")
        b = list("我们今天讲这个工具怎么用它真的很好用")
        phrases = [
            seq_phrase(a, start=0.0, step=0.2, puncts={len(a) - 1: "。"}, phrase_end=len(a) * 0.2, pid="p1"),
            seq_phrase(b, start=len(a) * 0.2 + 0.2, step=0.2, pid="p2"),
        ]
        det, _, _ = run_detect(phrases)
        rp = only(det, "rephrase")
        self.assertEqual(len(rp), 1)
        self.assertEqual(rp[0].text, "".join(a))
        self.assertEqual(rp[0].risk, "high")

    def test_diverged_same_start_not_deleted(self):
        a = list("这个方案超出了预算")
        b = list("这个方案超出了路线规划能力")
        phrases = [
            seq_phrase(a, start=0.0, step=0.2, puncts={len(a) - 1: "。"}, phrase_end=len(a) * 0.2, pid="p1"),
            seq_phrase(b, start=len(a) * 0.2 + 0.3, step=0.2, pid="p2"),
        ]
        det, _, _ = run_detect(phrases)
        self.assertEqual(only(det, "rephrase"), [])
        self.assertEqual(only(det, "truncated"), [])
        self.assertEqual(len(det.notes), 1)
        note = det.notes[0]
        self.assertIn("结尾分叉", note["note"])
        self.assertIn("这个方案超出了预算", note["a_text"])
        self.assertIn("这个方案超出了路线规划能力", note["b_text"])

    def test_keep_first_reverses_direction(self):
        phrases = [
            P(0.0, 1.2, [W(0.0, "我"), W(0.2, "们"), W(0.4, "开"), W(0.6, "始"), W(0.8, "吧", "。")], "p1"),
            P(1.5, 3.0, [W(1.6, "我"), W(1.8, "们"), W(2.0, "开"), W(2.2, "始"), W(2.4, "吧")], "p2"),
        ]
        det, _, _ = run_detect(phrases, keep_first=True)
        rp = only(det, "rephrase")
        self.assertEqual(len(rp), 1)
        c = rp[0]
        self.assertEqual(c.risk, "high")
        self.assertIn("保留前面更顺的一版", c.keep_ref)
        self.assertIn("删后保前", c.reason)
        self.assertGreater(c.start, 1.4)  # 删的是后一句

    def test_sentence_delete_absorbs_inner_filler(self):
        # 第一句里带「嗯」，整句重复删第一句时，句内语气词不再单独列候选
        a = ["今", "天", "嗯", "这", "个", "工", "具", "很", "好"]
        b = ["今", "天", "这", "个", "工", "具", "很", "好"]
        phrases = [
            seq_phrase(a, start=0.0, step=0.2, puncts={len(a) - 1: "。"}, phrase_end=len(a) * 0.2, pid="p1"),
            seq_phrase(b, start=len(a) * 0.2 + 0.3, step=0.2, pid="p2"),
        ]
        det, _, _ = run_detect(phrases)
        types = [c.type for c in det.candidates]
        self.assertIn("rephrase", types)
        self.assertNotIn("filler", types)
        self.assertEqual(types.count("rephrase"), 1)


if __name__ == "__main__":
    unittest.main()
