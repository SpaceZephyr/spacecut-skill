#!/usr/bin/env python3
"""旁白测试：长稿分段、后端选择、命令拼装、超时、自动降级与分段拼接（用假可执行文件）。"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import RULES, T

FAKE_UVX = r'''#!{python}
import os, sys, time
from pathlib import Path
args = sys.argv[1:]
mode = os.environ.get("FAKE_UVX_MODE", "ok")
if mode == "fail":
    print("fake uvx failure", file=sys.stderr)
    sys.exit(1)
if mode == "sleep":
    time.sleep(5)
if not args or args[0] != "edge-tts":
    print("expected edge-tts", file=sys.stderr)
    sys.exit(2)
out = args[args.index("--write-media") + 1]
text = args[args.index("--text") + 1]
Path(out).write_bytes(text.encode("utf-8"))
'''

FAKE_SAY = r'''#!{python}
import os, sys
from pathlib import Path
args = sys.argv[1:]
mode = os.environ.get("FAKE_SAY_MODE", "ok")
if mode == "fail":
    print("fake say failure", file=sys.stderr)
    sys.exit(1)
out = args[args.index("-o") + 1]
text = args[-1]
Path(out).write_bytes(text.encode("utf-8"))
'''

FAKE_FFMPEG = r'''#!{python}
import re, sys
from pathlib import Path
args = sys.argv[1:]
lst = args[args.index("-i") + 1]
out = args[-1]
data = b""
for line in Path(lst).read_text(encoding="utf-8").splitlines():
    line = line.strip()
    m = re.match(r"file '(.*)'$", line)
    if m:
        p = m.group(1).replace("'\\''", "'")
        data += Path(p).read_bytes()
Path(out).write_bytes(data)
'''

FAKE_CLONE = r'''#!{python}
import sys
from pathlib import Path
text_file, out = sys.argv[1], sys.argv[2]
Path(out).write_bytes(Path(text_file).read_text(encoding="utf-8").encode("utf-8"))
'''


def make_fake(root: Path, name: str, body: str) -> Path:
    p = root / name
    p.write_text(body.format(python=sys.executable), encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


class TestSplitText(unittest.TestCase):
    def test_short_and_empty(self):
        self.assertEqual(T.split_text("你好世界", 20), ["你好世界"])
        self.assertEqual(T.split_text("   \n\n  ", 20), [])
        with self.assertRaises(Exception):
            T.split_text("abc", 0)

    def test_sentence_chunks_preserve_text(self):
        text = "第一句。第二句！第三句？第四句；第五句…"
        chunks = T.split_text(text, 6)
        self.assertEqual("".join(chunks), text)
        for c in chunks:
            self.assertLessEqual(len(c), 6)
            self.assertTrue(c)
        self.assertEqual(len(chunks), 5)

    def test_soft_punctuation_split(self):
        text = "一二三，四五六，七八九。"
        chunks = T.split_text(text, 5)
        self.assertEqual("".join(chunks), text)
        self.assertEqual(chunks, ["一二三，", "四五六，", "七八九。"])
        for c in chunks:
            self.assertLessEqual(len(c), 5)

    def test_hard_split_without_punctuation(self):
        text = "abcdefghij"
        chunks = T.split_text(text, 4)
        self.assertEqual(chunks, ["abcd", "efgh", "ij"])
        for c in chunks:
            self.assertLessEqual(len(c), 4)

    def test_paragraphs_and_space_normalization(self):
        text = "  第一句。\n\n第二句。  "
        chunks = T.split_text(text, 20)
        self.assertEqual("".join(chunks), "第一句。第二句。")


class TestBackendSelectionAndCommands(unittest.TestCase):
    def _which(self, mapping):
        def fake(name):
            return mapping.get(name)
        return mock.patch("au_tts.shutil.which", side_effect=fake)

    def test_auto_order_and_fallbacks(self):
        with self._which({"uvx": "/x/uvx", "say": "/x/say"}):
            cands = T.select_candidates("auto", RULES, clone_cmd="")
            self.assertEqual([c[0] for c in cands], ["edge", "say"])
            cands2 = T.select_candidates("auto", RULES, clone_cmd="/x/clone {out} {text_file}")
            self.assertEqual([c[0] for c in cands2], ["clone", "edge", "say"])
        with self._which({}):
            with self.assertRaises(Exception) as ctx:
                T.select_candidates("auto", RULES, clone_cmd="")
            self.assertIn("没有可用", str(ctx.exception))
            with self.assertRaises(Exception):
                T.select_candidates("edge", RULES, clone_cmd="")
            with self.assertRaises(Exception):
                T.select_candidates("say", RULES, clone_cmd="")
            with self.assertRaises(Exception):
                T.select_candidates("clone", RULES, clone_cmd="")
            with self.assertRaises(Exception):
                T.select_candidates("unknown", RULES, clone_cmd="")

    def test_backend_extensions(self):
        self.assertEqual(T.backend_ext("edge", RULES), ".mp3")
        self.assertEqual(T.backend_ext("say", RULES), ".aiff")
        self.assertEqual(T.backend_ext("clone", RULES), ".wav")

    def test_edge_command(self):
        cmd = T.build_backend_command(
            "edge", "你好", "/tmp/a.mp3", None, rules=RULES, config={"uvx": "/fake/uvx"}
        )
        self.assertEqual(
            cmd,
            [
                "/fake/uvx",
                "edge-tts",
                "--voice",
                "zh-CN-YunxiNeural",
                "--rate=+8%",
                "--text",
                "你好",
                "--write-media",
                "/tmp/a.mp3",
            ],
        )
        cmd2 = T.build_backend_command(
            "edge", "hi", "/tmp/b.mp3", None, rules=RULES, voice="zh-CN-XiaoxiaoNeural", rate="+15%", config={"uvx": "/u"}
        )
        self.assertIn("zh-CN-XiaoxiaoNeural", cmd2)
        self.assertIn("--rate=+15%", cmd2)

    def test_say_command(self):
        cmd = T.build_backend_command("say", "你好", "/tmp/a.aiff", None, rules=RULES, config={"say_bin": "/fake/say"})
        self.assertEqual(cmd, ["/fake/say", "-v", "Tingting", "-o", "/tmp/a.aiff", "你好"])
        cmd2 = T.build_backend_command("say", "你好", "/tmp/a.aiff", None, rules=RULES, voice="Meijia", config={"say_bin": "/s"})
        self.assertEqual(cmd2[2], "Meijia")

    def test_clone_command_and_placeholder_errors(self):
        tpl = "/fake/clone --out {out} --text {text_file} --voice {voice} --rate {rate}"
        cmd = T.build_backend_command(
            "clone", "你好", "/tmp/a.wav", "/tmp/a.txt", rules=RULES, voice="myvoice", rate="+5%", config={"template": tpl}
        )
        self.assertIn("/tmp/a.wav", cmd)
        self.assertIn("/tmp/a.txt", cmd)
        self.assertIn("myvoice", cmd)
        self.assertIn("+5%", cmd)
        with self.assertRaises(Exception):
            T.build_backend_command("clone", "x", "/o", "/t", rules=RULES, config={"template": "/fake/clone {text_file}"})
        with self.assertRaises(Exception):
            T.build_backend_command("clone", "x", "/o", "/t", rules=RULES, config={"template": "/fake/clone {out}"})
        with self.assertRaises(Exception):
            T.build_backend_command("clone", "x", "/o", "/t", rules=RULES, config={"template": "/fake/out {out} 'unclosed"})


class TestSynthesize(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.uvx = make_fake(self.bin, "uvx", FAKE_UVX)
        self.say = make_fake(self.bin, "say", FAKE_SAY)
        self.ffmpeg = make_fake(self.bin, "ffmpeg", FAKE_FFMPEG)
        self.clone = make_fake(self.bin, "clone_tool", FAKE_CLONE)
        self.data_dir = self.root / "data"
        self.out_dir = self.root / "out"
        self.out_dir.mkdir()
        self.addCleanup(self._td.cleanup)

    def tearDown(self):
        # 临时目录中不应遗留 tts- 工作目录
        tmp_root = self.data_dir / "tmp"
        if tmp_root.exists():
            left = [p.name for p in tmp_root.iterdir()]
            self.assertEqual(left, [], f"遗留临时目录：{left}")

    def _which(self, mapping):
        def fake(name):
            return mapping.get(name)
        return mock.patch("au_tts.shutil.which", side_effect=fake)

    def test_edge_single_chunk(self):
        out = self.out_dir / "voice.mp3"
        text = "你好世界，这是一段测试旁白。"
        with self._which({"uvx": str(self.uvx)}):
            res = T.synthesize(text, out, rules=RULES, data_dir=self.data_dir, backend="edge", timeout=5)
        self.assertEqual(res["backend"], "edge")
        self.assertEqual(res["chunks"], 1)
        self.assertEqual(res["assemble"], "copy_single")
        self.assertEqual(out.read_bytes(), text.encode("utf-8"))
        self.assertEqual(res["voice"], "zh-CN-YunxiNeural")
        self.assertEqual(res["rate"], "+8%")
        self.assertIsNone(res["duration"])
        self.assertEqual(res["warnings"], [])

    def test_edge_multi_chunk_concat_with_fake_ffmpeg(self):
        out = self.out_dir / "voice.mp3"
        text = "第一句。第二句。第三句。"
        with self._which({"uvx": str(self.uvx), "ffmpeg": str(self.ffmpeg)}):
            res = T.synthesize(
                text, out, rules=RULES, data_dir=self.data_dir, backend="edge", timeout=5, max_chars=4
            )
        self.assertEqual(res["chunks"], 3)
        self.assertEqual(res["assemble"], "ffmpeg_concat")
        self.assertEqual(out.read_bytes(), text.encode("utf-8"))

    def test_auto_falls_back_to_say(self):
        out = self.out_dir / "voice.aiff"
        text = "自动降级测试。"
        env = {"FAKE_UVX_MODE": "fail", "FAKE_SAY_MODE": "ok"}
        with self._which({"uvx": str(self.uvx), "say": str(self.say), "ffmpeg": str(self.ffmpeg)}), mock.patch.dict(
            os.environ, env, clear=False
        ):
            res = T.synthesize(text, out, rules=RULES, data_dir=self.data_dir, backend="auto", timeout=5)
        self.assertEqual(res["backend"], "say")
        self.assertEqual(res["assemble"], "copy_single")
        self.assertEqual(out.read_bytes(), text.encode("utf-8"))
        self.assertTrue(any("edge 失败" in w for w in res["warnings"]))
        self.assertTrue(any(e.startswith("edge：") for e in res["errors"]))

    def test_auto_all_backends_fail(self):
        out = self.out_dir / "voice.aiff"
        env = {"FAKE_UVX_MODE": "fail", "FAKE_SAY_MODE": "fail"}
        with self._which({"uvx": str(self.uvx), "say": str(self.say)}), mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(Exception) as ctx:
                T.synthesize("测试。", out, rules=RULES, data_dir=self.data_dir, backend="auto", timeout=5)
        self.assertIn("所有配音后端都失败", str(ctx.exception))
        self.assertFalse(out.exists())

    def test_explicit_backend_does_not_fall_back(self):
        out = self.out_dir / "voice.mp3"
        env = {"FAKE_UVX_MODE": "fail", "FAKE_SAY_MODE": "ok"}
        with self._which({"uvx": str(self.uvx), "say": str(self.say)}), mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(Exception) as ctx:
                T.synthesize("测试。", out, rules=RULES, data_dir=self.data_dir, backend="edge", timeout=5)
        self.assertIn("配音后端 edge 失败", str(ctx.exception))
        self.assertFalse(out.exists())

    def test_timeout_is_hard(self):
        out = self.out_dir / "voice.mp3"
        env = {"FAKE_UVX_MODE": "sleep"}
        started = time.monotonic()
        with self._which({"uvx": str(self.uvx)}), mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(Exception) as ctx:
                T.synthesize("超时测试。", out, rules=RULES, data_dir=self.data_dir, backend="edge", timeout=0.25)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0)
        self.assertIn("超时", str(ctx.exception))
        self.assertFalse(out.exists())

    def test_clone_backend(self):
        out = self.out_dir / "clone.wav"
        text = "克隆音色测试。"
        tpl = f"{sys.executable} {self.clone} {{text_file}} {{out}}"
        with self._which({}):
            res = T.synthesize(
                text, out, rules=RULES, data_dir=self.data_dir, backend="clone", timeout=5, clone_cmd=tpl
            )
        self.assertEqual(res["backend"], "clone")
        self.assertEqual(out.read_bytes(), text.encode("utf-8"))
        self.assertEqual(res["assemble"], "copy_single")

    def test_multi_chunk_without_ffmpeg_errors(self):
        out = self.out_dir / "voice.mp3"
        text = "第一句。第二句。第三句。"
        with self._which({"uvx": str(self.uvx)}):
            with self.assertRaises(Exception) as ctx:
                T.synthesize(
                    text, out, rules=RULES, data_dir=self.data_dir, backend="edge", timeout=5, max_chars=4
                )
        self.assertIn("ffmpeg", str(ctx.exception))
        self.assertFalse(out.exists())

    def test_overwrite_and_validation(self):
        out = self.out_dir / "voice.mp3"
        out.write_bytes(b"old-content")
        with self._which({"uvx": str(self.uvx)}):
            with self.assertRaises(Exception) as ctx:
                T.synthesize("新内容。", out, rules=RULES, data_dir=self.data_dir, backend="edge", timeout=5)
            self.assertIn("已存在", str(ctx.exception))
            self.assertEqual(out.read_bytes(), b"old-content")
            res = T.synthesize(
                "新内容。", out, rules=RULES, data_dir=self.data_dir, backend="edge", timeout=5, overwrite=True
            )
        self.assertEqual(res["backend"], "edge")
        self.assertEqual(out.read_bytes(), "新内容。".encode("utf-8"))

        with self.assertRaises(Exception):
            T.synthesize("文本。", self.out_dir / "voice.txt", rules=RULES, data_dir=self.data_dir, backend="edge")
        with self.assertRaises(Exception):
            T.synthesize("   ", out, rules=RULES, data_dir=self.data_dir, backend="edge", overwrite=True)
        adir = self.out_dir / "dir.mp3"
        adir.mkdir()
        with self.assertRaises(Exception):
            T.synthesize("文本。", adir, rules=RULES, data_dir=self.data_dir, backend="edge")


if __name__ == "__main__":
    unittest.main()
