import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import script_tool  # noqa: E402


def run_cli(*args):
    stdout = io.StringIO()
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = script_tool.main(list(args))
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    return code, stdout.getvalue(), stderr.getvalue()


def run_build(shotlist, out, *extra, apply=True):
    args = ["build", str(shotlist), "--out", str(out), *extra]
    if apply:
        args.append("--apply")
    return run_cli(*args)


SAMPLE_SHOTLIST = """# 录屏口播脚本怎么写

| 时间 | 口播 | 画面来源 | 画面 | 呈现方式 | 转场 | 字幕 | B-roll 需求 | 标记 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0:00-0:06 | 今天讲录屏口播脚本怎么写。<br>先定主线，再排每一秒的画面。 | 真人口播 | 演示者正对镜头 | 真人口播，近景 | 硬切 | 今天讲录屏口播脚本怎么写。<br>先定主线，再排每一秒的画面。 | 无 | |
| 0:06-0:11 | 开头一句话，先说清观众能带走什么。 | 真人口播 | 标题文字浮现在侧边 | 口播加文字卡 | 硬切 | 开头一句话，先说清观众能带走什么。 | 无 | |
| 0:11-0:16 | 中间只放你确认过的事实和例子。 | 截图 | 三栏分镜表特写 | 图片：分镜表示意 | 硬切 | 中间只放你确认过的事实和例子。 | B-roll：分镜表三栏特写，2 秒，无需人物出镜 | 图片 |
| 0:16-0:21 | 一句话一行，念起来不用换气。 | 录屏 | 脚本行逐条高亮 | 动效：高亮条依次出现 | 叠化 | 一句话一行，念起来不用换气。 | B-roll：脚本行逐条高亮，2 秒 | 分段 |
| 0:21-0:27 | 结尾告诉观众下一步做什么。<br>改好以后，再对着镜头完整念一遍。 | 录屏 | 提词器窗口与录制按钮 | 录屏加字幕 | 淡出 | 结尾告诉观众下一步做什么。<br>改好以后，再对着镜头完整念一遍。 | 无 | |
"""

EXPECTED_SCRIPT = """今天讲录屏口播脚本怎么写。
先定主线，再排每一秒的画面。
开头一句话，先说清观众能带走什么。
中间只放你确认过的事实和例子。
图片
一句话一行，念起来不用换气。
--
结尾告诉观众下一步做什么。
改好以后，再对着镜头完整念一遍。
"""

SIMPLE_ROW = "| 0:00-0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"

EXTENDED_HEADER = (
    "| 时间 | 口播 | 画面来源 | 画面 | 呈现方式 | 转场 | 字幕 | B-roll 需求 | 标记 |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
)


def shotlist_with_rows(rows, header=None, title="# 录屏脚本示例\n\n"):
    if header is None:
        header = (
            "| 时间 | 口播 | 画面 | 呈现方式 | 转场 | 标记 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
        )
    return title + header + "".join(rows)


class BuildCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.shotlist = self.root / "shotlist.md"
        self.shotlist.write_text(SAMPLE_SHOTLIST, encoding="utf-8")
        self.out = self.root / "handoff"

    def test_preview_is_default_and_writes_nothing(self):
        code, out, err = run_build(self.shotlist, self.out, apply=False)
        self.assertEqual(code, 2, err)
        self.assertIn("写入方案（尚未写入任何文件）", out)
        self.assertIn(f"文件：{self.out / 'script.txt'}", out)
        self.assertIn("改动前：不存在（将新建）", out)
        self.assertIn("改动后：", out)
        self.assertIn("影响：", out)
        self.assertIn("确认执行", out)
        self.assertIn("未写入任何文件", out)
        self.assertIn("\n今天讲录屏口播脚本怎么写。\n", out)
        self.assertFalse(self.out.exists())

    def test_preview_reads_existing_files_and_apply_backs_them_up(self):
        code, out, err = run_build(self.shotlist, self.out)
        self.assertEqual(code, 0, err)
        self.assertEqual((self.out / "script.txt").read_text(encoding="utf-8"), EXPECTED_SCRIPT)

        changed = SAMPLE_SHOTLIST.replace(
            "先定主线，再排每一秒的画面。", "先定主线，再排每一秒的镜头。"
        )
        self.shotlist.write_text(changed, encoding="utf-8")
        code, preview, err = run_build(self.shotlist, self.out, apply=False)
        self.assertEqual(code, 2, err)
        self.assertIn("写入方案（尚未写入任何文件）", preview)
        self.assertIn("改动前：存在", preview)
        self.assertIn("与改动后不同", preview)
        self.assertIn("改动前内容：\n今天讲录屏口播脚本怎么写。\n先定主线，再排每一秒的画面。", preview)
        self.assertIn("改动后内容：\n今天讲录屏口播脚本怎么写。\n先定主线，再排每一秒的镜头。", preview)
        self.assertIn("影响：", preview)
        self.assertEqual((self.out / "script.txt").read_text(encoding="utf-8"), EXPECTED_SCRIPT)

        code, applied, err = run_build(self.shotlist, self.out)
        self.assertEqual(code, 0, err)
        self.assertIn("回读校验：通过", applied)
        self.assertIn("备份：", applied)
        self.assertIn("回滚方法：", applied)
        backups = sorted(self.out.glob("*.bak-*"))
        self.assertEqual(len(backups), 2)
        script_backup = next(path for path in backups if path.name.startswith("script.txt.bak-"))
        make_backup = next(path for path in backups if path.name.startswith("make.json.bak-"))
        self.assertEqual(script_backup.read_text(encoding="utf-8"), EXPECTED_SCRIPT)
        self.assertEqual(
            (self.out / "script.txt").read_text(encoding="utf-8"),
            EXPECTED_SCRIPT.replace("先定主线，再排每一秒的画面。", "先定主线，再排每一秒的镜头。"),
        )
        self.assertIn(script_backup.name, applied)
        self.assertIn(make_backup.name, applied)
        self.assertIn(f'cp "{script_backup}" "{self.out / "script.txt"}"', applied)
        self.assertIn(f'cp "{make_backup}" "{self.out / "make.json"}"', applied)

    def test_apply_rolls_back_when_readback_fails(self):
        code, out, err = run_build(self.shotlist, self.out)
        self.assertEqual(code, 0, out + err)
        original_make = json.loads((self.out / "make.json").read_text(encoding="utf-8"))

        changed = SAMPLE_SHOTLIST.replace(
            "先定主线，再排每一秒的画面。", "先定主线，再排每一秒的镜头。"
        )
        self.shotlist.write_text(changed, encoding="utf-8")
        real_write = script_tool.atomic_write_text

        def corrupt_make(target, text):
            if target.name == "make.json":
                real_write(target, text + "broken\n")
            else:
                real_write(target, text)

        with mock.patch.object(script_tool, "atomic_write_text", side_effect=corrupt_make):
            code, out, err = run_build(self.shotlist, self.out)
        self.assertEqual(code, 1, out + err)
        self.assertIn("写入交接文件失败", err)
        self.assertIn("已回滚", err)
        self.assertEqual((self.out / "script.txt").read_text(encoding="utf-8"), EXPECTED_SCRIPT)
        self.assertEqual(
            json.loads((self.out / "make.json").read_text(encoding="utf-8")),
            original_make,
        )

    def test_build_generates_script_and_make_with_options(self):
        code, out, err = run_build(
            self.shotlist,
            self.out,
            "--title",
            "自定义标题",
            "--aspect",
            "16:9",
            "--theme",
            "notebook",
            "--voice",
            "VoiceB",
            "--ref",
            "https://example.com/a",
            "https://example.com/b",
            "--ref",
            "https://example.com/a",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("回读校验：通过", out)
        self.assertIn("备份：", out)
        self.assertIn("回滚方法：", out)
        self.assertNotIn("写入方案（尚未写入任何文件）", out)
        self.assertTrue((self.out / "script.txt").is_file())
        self.assertTrue((self.out / "make.json").is_file())
        self.assertEqual(
            sorted(path.name for path in self.out.iterdir()),
            ["make.json", "script.txt"],
        )

        script = (self.out / "script.txt").read_text(encoding="utf-8")
        self.assertEqual(script, EXPECTED_SCRIPT)
        self.assertTrue(script.endswith("\n"))
        self.assertFalse(script.endswith("--\n"))

        make = json.loads((self.out / "make.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(make),
            {"aspect", "avatar", "kind", "optimize", "refSources", "script", "theme", "title", "voice"},
        )
        self.assertEqual(make["aspect"], "16:9")
        self.assertIs(make["avatar"], False)
        self.assertEqual(make["kind"], "demo")
        self.assertEqual(make["optimize"], "agent")
        self.assertEqual(make["theme"], "notebook")
        self.assertEqual(make["voice"], "VoiceB")
        self.assertEqual(make["title"], "自定义标题")
        self.assertEqual(make["script"], EXPECTED_SCRIPT.rstrip("\n"))
        self.assertEqual(
            [source["value"] for source in make["refSources"]],
            ["https://example.com/a", "https://example.com/b"],
        )
        self.assertEqual(len({source["id"] for source in make["refSources"]}), 2)
        for source in make["refSources"]:
            self.assertEqual(source["kind"], "url")
            self.assertRegex(source["id"], r"^r[0-9a-f]{6}$")

        self.assertIn("镜头：5 个", out)
        self.assertIn("口播：91 字", out)
        self.assertNotIn("提示：", out)

    def test_defaults_and_title_from_heading(self):
        code, out, err = run_build(self.shotlist, self.out)
        self.assertEqual(code, 0, err)
        make = json.loads((self.out / "make.json").read_text(encoding="utf-8"))
        self.assertEqual(make["title"], "录屏口播脚本怎么写")
        self.assertEqual(make["aspect"], "3:4")
        self.assertEqual(make["theme"], "whiteboard")
        self.assertEqual(make["voice"], "Dylan")
        self.assertEqual(make["refSources"], [])
        self.assertIs(make["avatar"], False)

    def test_title_defaults_when_no_heading(self):
        path = self.root / "no-title.md"
        path.write_text(shotlist_with_rows([SIMPLE_ROW], title=""), encoding="utf-8")
        code, out, err = run_build(path, self.out)
        self.assertEqual(code, 0, err)
        make = json.loads((self.out / "make.json").read_text(encoding="utf-8"))
        self.assertEqual(make["title"], "未命名口播")

    def test_unknown_theme_and_aspect_are_accepted_with_hint(self):
        code, out, err = run_build(
            self.shotlist,
            self.out,
            "--theme",
            "custom-theme",
            "--aspect",
            "9:16",
        )
        self.assertEqual(code, 0, err)
        make = json.loads((self.out / "make.json").read_text(encoding="utf-8"))
        self.assertEqual(make["theme"], "custom-theme")
        self.assertEqual(make["aspect"], "9:16")
        self.assertIn("提示：theme「custom-theme」", out)
        self.assertIn("提示：aspect「9:16」", out)

    def test_markers_aliases_and_final_break_omitted(self):
        rows = [
            "| 0:00-0:04 | 今天先讲第一句口播稿。 | 演示者正对镜头 | 真人口播 | 硬切 | 配图+段落 |\n",
            "| 0:04-0:09 | 第二句口播写清观众收益。 | 屏幕文字 | 文字卡 | 硬切 | 分段 |\n",
        ]
        path = self.root / "aliases.md"
        path.write_text(shotlist_with_rows(rows), encoding="utf-8")
        code, out, err = run_build(path, self.out)
        self.assertEqual(code, 0, err)
        script = (self.out / "script.txt").read_text(encoding="utf-8")
        self.assertEqual(
            script,
            "今天先讲第一句口播稿。\n图片\n--\n第二句口播写清观众收益。\n",
        )

    def test_no_marker_column_is_allowed(self):
        header = (
            "| 时间 | 口播 | 画面 | 呈现方式 | 转场 |\n"
            "| --- | --- | --- | --- | --- |\n"
        )
        row = "| 0:00-0:04 | 今天先讲第一句口播稿。 | 演示者正对镜头 | 真人口播 | 硬切 |\n"
        path = self.root / "no-marker.md"
        path.write_text(shotlist_with_rows([row], header=header), encoding="utf-8")
        code, out, err = run_build(path, self.out)
        self.assertEqual(code, 0, err)
        script = (self.out / "script.txt").read_text(encoding="utf-8")
        self.assertEqual(script, "今天先讲第一句口播稿。\n")
        self.assertIn("提示：分镜表未包含画面来源、字幕、B-roll 需求列", out)

    def test_invalid_ref_and_options_return_two(self):
        cases = [
            (["--ref", "ftp://example.com/a"], "URL"),
            (["--aspect", "3x4"], "--aspect"),
            (["--theme", "  "], "--theme"),
            (["--title", "  "], "--title"),
        ]
        for extra, expected in cases:
            with self.subTest(extra=extra):
                code, _, err = run_build(self.shotlist, self.out, *extra)
                self.assertEqual(code, 2)
                self.assertIn(expected, err)

    def test_escaped_pipe_inside_cell_is_supported(self):
        row = "| 0:00-0:05 | 这一句口播刚好十三个字。 | 脚本窗口 \\| 右侧预览 | 真人口播 | 硬切 | |\n"
        path = self.root / "escaped-pipe.md"
        path.write_text(shotlist_with_rows([row]), encoding="utf-8")
        code, out, err = run_build(path, self.out)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(
            (self.out / "script.txt").read_text(encoding="utf-8"),
            "这一句口播刚好十三个字。\n",
        )


class ShotlistErrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "handoff"

    def assert_build_fails(self, content, line_no=None, expected=()):
        path = self.root / "case.md"
        path.write_text(content, encoding="utf-8")
        code, out, err = run_build(path, self.out)
        self.assertEqual(code, 2, out + err)
        if line_no is not None:
            self.assertIn(f"第 {line_no} 行", err)
        for part in expected:
            self.assertIn(part, err)
        self.assertFalse((self.out / "script.txt").exists())

    def test_markdown_table_required(self):
        self.assert_build_fails("# 标题\n\n这里没有表格。\n", expected=("未找到分镜表表头",))

    def test_header_missing_separator(self):
        content = "# 标题\n\n| 时间 | 口播 | 画面 | 呈现方式 | 转场 |\n" + SIMPLE_ROW
        self.assert_build_fails(content, 3, ("不是分隔行",))

    def test_header_missing_required_column(self):
        header = (
            "| 时间 | 口播 | 画面 | 呈现方式 |\n"
            "| --- | --- | --- | --- |\n"
        )
        content = shotlist_with_rows(
            ["| 0:00-0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 |\n"],
            header=header,
        )
        self.assert_build_fails(content, 3, ("缺少必需列", "转场"))

    def test_header_unknown_column(self):
        header = (
            "| 时间 | 口播 | 画面 | 呈现方式 | 转场 | 备注 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
        )
        content = shotlist_with_rows(
            ["| 0:00-0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | 无 |\n"],
            header=header,
        )
        self.assert_build_fails(content, 3, ("无法识别的列", "备注"))

    def test_row_column_count_mismatch(self):
        row = "| 0:00-0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("列数不符", "期望 6 列", "实际 5 列"))

    def test_invalid_time_format(self):
        row = "| 0:00~0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("「时间」格式不对",))

    def test_time_seconds_must_be_under_sixty(self):
        row = "| 0:00-0:65 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("「时间」无法解析",))

    def test_end_must_be_after_start(self):
        row = "| 0:05-0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("必须晚于开始时间",))

    def test_first_shot_must_start_at_zero(self):
        row = "| 0:01-0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("首个镜头必须从 0:00 开始",))

    def test_gap_between_shots(self):
        rows = [
            SIMPLE_ROW,
            "| 0:06-0:10 | 第二句口播写清观众收益。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n",
        ]
        self.assert_build_fails(shotlist_with_rows(rows), 6, ("空了 1 秒",))

    def test_overlap_between_shots(self):
        rows = [
            SIMPLE_ROW,
            "| 0:04-0:08 | 第二句口播写清观众收益。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n",
        ]
        self.assert_build_fails(shotlist_with_rows(rows), 6, ("时间不能重叠",))

    def test_empty_voice_cell(self):
        row = "| 0:00-0:05 |  | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("「口播」不能为空",))

    def test_empty_br_segment(self):
        row = "| 0:00-0:05 | 第一句口播写清楚。<br><br>第三句口播写清楚。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("「口播」中有空行",))

    def test_voice_cannot_contain_markers(self):
        row = "| 0:00-0:05 | 第一句口播写清楚。<br>图片 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("请用「标记」列",))

    def test_invalid_marker(self):
        row = "| 0:00-0:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | 动效 |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("「标记」无法识别", "动效"))

    def test_missing_required_visual_fields(self):
        row = "| 0:00-0:05 | 这一句口播刚好十二个字。 |  | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(shotlist_with_rows([row]), 5, ("「画面」不能为空",))

    def test_no_data_rows(self):
        content = shotlist_with_rows([], title="# 标题\n\n")
        self.assert_build_fails(content, 3, ("没有镜头行",))

    def test_extended_fields_are_parsed_for_downstream(self):
        parsed = script_tool.parse_shotlist(SAMPLE_SHOTLIST)
        self.assertEqual(len(parsed.shots), 5)
        self.assertEqual(parsed.shots[0].screen_source, "真人口播")
        self.assertEqual(parsed.shots[2].screen_source, "截图")
        self.assertEqual(parsed.shots[2].subtitle, "中间只放你确认过的事实和例子。")
        self.assertIn("分镜表三栏特写", parsed.shots[2].broll_need or "")
        self.assertEqual(parsed.shots[3].subtitle, "一句话一行，念起来不用换气。")
        self.assertIn("脚本行逐条高亮", parsed.shots[3].broll_need or "")
        self.assertEqual(parsed.shots[4].broll_need, "无")

    def test_partial_extended_columns_are_rejected(self):
        header = (
            "| 时间 | 口播 | 画面来源 | 画面 | 呈现方式 | 转场 | 标记 |\n"
            "| --- | --- | --- | --- | --- | --- | --- |\n"
        )
        row = "| 0:00-0:05 | 这一句口播刚好十二个字。 | 真人口播 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        self.assert_build_fails(
            shotlist_with_rows([row], header=header),
            3,
            ("扩展列需要同时出现", "字幕", "B-roll 需求"),
        )

    def test_empty_extended_fields_are_rejected(self):
        cases = [
            ("", "这一句口播刚好十二个字。", "无", "画面来源"),
            ("真人口播", "", "无", "字幕"),
            ("真人口播", "这一句口播刚好十二个字。", "", "B-roll 需求"),
        ]
        for source, subtitle, broll, expected in cases:
            with self.subTest(field=expected):
                row = (
                    "| 0:00-0:05 | 这一句口播刚好十二个字。 | "
                    f"{source} | 演示者正对镜头 | 真人口播 | 硬切 | {subtitle} | {broll} | |\n"
                )
                self.assert_build_fails(
                    shotlist_with_rows([row], header=EXTENDED_HEADER),
                    5,
                    (f"「{expected}」不能为空", "写「无」"),
                )

    def test_seconds_format_hh_mm_ss_is_supported(self):
        row = "| 0:00:00-0:00:05 | 这一句口播刚好十二个字。 | 演示者正对镜头 | 真人口播 | 硬切 | |\n"
        path = self.root / "long.md"
        path.write_text(shotlist_with_rows([row]), encoding="utf-8")
        code, out, err = run_build(path, self.out)
        self.assertEqual(code, 0, err)
        self.assertEqual((self.out / "script.txt").read_text(encoding="utf-8"), "这一句口播刚好十二个字。\n")


class ValidateCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.shotlist = self.root / "shotlist.md"
        self.shotlist.write_text(SAMPLE_SHOTLIST, encoding="utf-8")
        self.handoff = self.root / "handoff"
        code, out, err = run_build(self.shotlist, self.handoff)
        self.assertEqual(code, 0, out + err)
        self.make_path = self.handoff / "make.json"
        self.script_path = self.handoff / "script.txt"
        self.make = json.loads(self.make_path.read_text(encoding="utf-8"))

    def write_make(self, data):
        self.make_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_valid_handoff_passes(self):
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 0, out + err)
        self.assertIn("校验通过", out)
        self.assertNotIn("问题：", out)

    def test_trailing_newlines_do_not_break_consistency(self):
        self.script_path.write_text(
            self.script_path.read_text(encoding="utf-8") + "\n\n\n", encoding="utf-8"
        )
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 0, out + err)

    def test_unknown_theme_is_valid_with_warning(self):
        self.make["theme"] = "custom-theme"
        self.write_make(self.make)
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 0, out + err)
        self.assertIn("校验通过", out)
        self.assertIn("提示：", out)
        self.assertIn("theme「custom-theme」不在已知取值内", out)

    def test_missing_files_fail(self):
        self.script_path.unlink()
        self.make_path.unlink()
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 1, err)
        self.assertIn("缺少文件：script.txt", out)
        self.assertIn("缺少文件：make.json", out)
        self.assertIn("校验失败", out)

    def test_missing_directory_returns_two(self):
        code, _, err = run_cli("validate", str(self.root / "missing-dir"))
        self.assertEqual(code, 2)
        self.assertIn("找不到交接目录", err)

    def test_invalid_json(self):
        self.make_path.write_text("{不是 JSON", encoding="utf-8")
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 1, err)
        self.assertIn("make.json 不是合法 JSON", out)
        self.assertIn("第 1 行", out)

    def test_json_null_is_rejected(self):
        self.make_path.write_text("null\n", encoding="utf-8")
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 1, err)
        self.assertIn("顶层必须是 JSON 对象", out)

    def test_missing_field_and_bad_field_types(self):
        bad = dict(self.make)
        del bad["voice"]
        bad["avatar"] = "no"
        bad["aspect"] = "3x4"
        bad["title"] = ""
        bad["refSources"] = [
            {"id": "r000001", "kind": "url", "value": "ftp://example.com/a"},
            {"id": "r000001", "kind": "url", "value": "not a url"},
            "bad-entry",
        ]
        self.write_make(bad)
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 1, err)
        self.assertIn("缺少字段：voice", out)
        self.assertIn("avatar 必须是 true 或 false", out)
        self.assertIn("aspect 必须是「宽:高」形式", out)
        self.assertIn("title 必须是非空字符串", out)
        self.assertIn("refSources[0].value 不是 http 或 https 开头的 URL", out)
        self.assertIn("refSources[1].value 不是 http 或 https 开头的 URL", out)
        self.assertIn("refSources[1].id 重复", out)
        self.assertIn("refSources[2] 必须是对象", out)

    def test_script_mismatch_fails_with_line(self):
        content = self.script_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        lines[1] = "这一行被改掉了。"
        self.script_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 1, err)
        self.assertIn("script.txt 与 make.json 的 script 不一致", out)
        self.assertIn("第 2 行内容不一致", out)

    def test_final_line_mismatch_fails(self):
        content = self.script_path.read_text(encoding="utf-8")
        self.script_path.write_text(content + "多出来的一行。\n", encoding="utf-8")
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 1, err)
        self.assertIn("多出第 10 行", out)

    def test_extra_field_is_warning_only(self):
        self.make["extra"] = "value"
        self.write_make(self.make)
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 0, out + err)
        self.assertIn("未约定字段：extra", out)

    def test_placeholder_is_warning_only(self):
        script = self.script_path.read_text(encoding="utf-8")
        script = script.replace("先定主线，再排每一秒的画面。", "先定主线，再排[待补]画面。")
        self.script_path.write_text(script, encoding="utf-8")
        self.make["script"] = script.rstrip("\n")
        self.write_make(self.make)
        code, out, err = run_cli("validate", str(self.handoff))
        self.assertEqual(code, 0, out + err)
        self.assertIn("仍含 [待补] 占位", out)


class TeleprompterCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "script.txt"
        self.source.write_text(
            "今天讲录屏口播脚本怎么写。\n先定主线，再排每一秒的画面。\n", encoding="utf-8"
        )
        self.target_dir = self.root / "SpaceCut" / "脚本"
        self.target = self.target_dir / "当前脚本.md"

    def backups(self):
        if not self.target_dir.exists():
            return []
        return sorted(self.target_dir.glob("当前脚本.md.bak-*"))

    def test_preview_does_not_write_or_create_directories(self):
        code, out, err = run_cli("teleprompter", str(self.source), "--target", str(self.target))
        self.assertEqual(code, 2, err)
        self.assertIn("写入方案（尚未写入任何文件）", out)
        self.assertIn(f"文件：{self.target}", out)
        self.assertIn("改动前：不存在（将新建）", out)
        self.assertIn("改动后：", out)
        self.assertIn("影响：", out)
        self.assertIn("确认执行", out)
        self.assertIn("未写入任何文件", out)
        self.assertIn("今天讲录屏口播脚本怎么写。", out)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.target_dir.exists())
        self.assertEqual(self.backups(), [])

    def test_preview_does_not_touch_existing_file_or_backup(self):
        self.target_dir.mkdir(parents=True)
        self.target.write_text("旧提词稿。\n", encoding="utf-8")
        code, out, err = run_cli("teleprompter", str(self.source), "--target", str(self.target))
        self.assertEqual(code, 2, err)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "旧提词稿。\n")
        self.assertEqual(self.backups(), [])
        self.assertIn("改动前：存在", out)
        self.assertIn("改动前内容：\n旧提词稿。", out)
        self.assertIn("改动后内容：", out)
        self.assertIn("影响：", out)
        self.assertIn("文件已存在时先备份", out)

    def test_default_path_preview_uses_spacecut_path_without_writing(self):
        fake_target = self.root / "mock-home" / "Movies" / "SpaceCut" / "脚本" / "当前脚本.md"
        with mock.patch.object(script_tool, "default_teleprompter_path", return_value=fake_target):
            code, out, err = run_cli("teleprompter", str(self.source))
        self.assertEqual(code, 2, err)
        self.assertIn(str(fake_target), out)
        self.assertIn("候选目标：全局脚本", out)
        self.assertIn("风格文件", out)
        self.assertIn("工程内 script.md", out)
        self.assertIn("AI 制作草稿目录", out)
        self.assertIn("写入前必须先让用户明确指定写哪一个", out)
        self.assertIn("--apply 必须带 --target", out)
        self.assertFalse(fake_target.exists())
        self.assertFalse(fake_target.parent.exists())

    def test_apply_creates_target_and_normalizes_newlines(self):
        self.source.write_bytes(
            "今天讲录屏口播脚本怎么写。\r\n先定主线，再排每一秒的画面。".encode("utf-8")
        )
        code, out, err = run_cli(
            "teleprompter", str(self.source), "--apply", "--target", str(self.target)
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(self.target.is_file())
        self.assertEqual(
            self.target.read_text(encoding="utf-8"),
            "今天讲录屏口播脚本怎么写。\n先定主线，再排每一秒的画面。\n",
        )
        self.assertEqual(self.backups(), [])
        self.assertIn("原文件不存在，无需备份", out)
        self.assertIn("回读校验：通过", out)
        self.assertIn("回滚方法：", out)
        self.assertIn(f'rm "{self.target}"', out)
        self.assertEqual([path.name for path in self.target_dir.iterdir()], ["当前脚本.md"])

    def test_apply_backs_up_existing_target(self):
        self.target_dir.mkdir(parents=True)
        old_bytes = "旧提词稿。\r\n第二行。\r\n".encode("utf-8")
        self.target.write_bytes(old_bytes)
        code, out, err = run_cli(
            "teleprompter", str(self.source), "--apply", "--target", str(self.target)
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.target.read_text(encoding="utf-8"),
            "今天讲录屏口播脚本怎么写。\n先定主线，再排每一秒的画面。\n",
        )
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), old_bytes)
        self.assertIn("原文件已备份", out)
        self.assertIn(backups[0].name, out)
        self.assertIn("回读校验：通过", out)
        self.assertIn("回滚方法：", out)
        self.assertIn(f'cp "{backups[0]}" "{self.target}"', out)
        self.assertEqual(
            sorted(path.name for path in self.target_dir.iterdir()),
            sorted(["当前脚本.md", backups[0].name]),
        )

    def test_apply_rolls_back_when_readback_fails(self):
        self.target_dir.mkdir(parents=True)
        self.target.write_text("旧提词稿。\n", encoding="utf-8")
        real_write = script_tool.atomic_write_text

        def corrupt(target, text):
            real_write(target, text + "坏了\n")

        with mock.patch.object(script_tool, "atomic_write_text", side_effect=corrupt):
            code, out, err = run_cli(
                "teleprompter", str(self.source), "--apply", "--target", str(self.target)
            )
        self.assertEqual(code, 1, out + err)
        self.assertIn("写入提词稿失败", err)
        self.assertIn("已回滚", err)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "旧提词稿。\n")
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(self.backups()[0].read_text(encoding="utf-8"), "旧提词稿。\n")

    def test_empty_source_is_rejected_without_writing(self):
        self.target_dir.mkdir(parents=True)
        self.target.write_text("旧提词稿。\n", encoding="utf-8")
        self.source.write_text(" \n\n", encoding="utf-8")
        code, out, err = run_cli(
            "teleprompter", str(self.source), "--apply", "--target", str(self.target)
        )
        self.assertEqual(code, 2)
        self.assertIn("口播稿为空", err)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "旧提词稿。\n")
        self.assertEqual(self.backups(), [])

    def test_missing_source_returns_two(self):
        code, _, err = run_cli(
            "teleprompter", str(self.root / "missing.txt"), "--apply", "--target", str(self.target)
        )
        self.assertEqual(code, 2)
        self.assertIn("找不到口播稿", err)
        self.assertFalse(self.target.exists())

    def test_empty_target_is_rejected_without_falling_back_to_default(self):
        fake_target = self.root / "should-not-exist" / "当前脚本.md"
        with mock.patch.object(
            script_tool, "default_teleprompter_path", return_value=fake_target
        ) as patched_default:
            code, out, err = run_cli(
                "teleprompter", str(self.source), "--apply", "--target", "  "
            )
        self.assertEqual(code, 2)
        self.assertIn("--target 不能为空", err)
        patched_default.assert_not_called()
        self.assertFalse(fake_target.exists())

    def test_apply_requires_explicit_target(self):
        fake_target = self.root / "should-not-exist" / "当前脚本.md"
        with mock.patch.object(
            script_tool, "default_teleprompter_path", return_value=fake_target
        ) as patched_default:
            code, out, err = run_cli("teleprompter", str(self.source), "--apply")
        self.assertEqual(code, 2)
        self.assertIn("--apply 必须同时用 --target 明确指定写入文件", err)
        patched_default.assert_not_called()
        self.assertFalse(fake_target.exists())


if __name__ == "__main__":
    unittest.main()
