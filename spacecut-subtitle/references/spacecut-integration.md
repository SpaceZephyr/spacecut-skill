# SpaceCut 对接说明

## 工程位置

- 默认工程根目录：`~/Movies/SpaceCut/`，每个工程是 `<yyyy-MM-dd-HHmmss>.srproj/` 目录。
- 环境变量 `SPACECUT_ROOT` 可以覆盖工程根目录。
- `project.json` 是唯一真相，SpaceCut App 每秒轮询它。本 Skill 只读写工程文件和调用已有 CLI / MCP，不修改 SpaceCut 源码和 App 资源，所以可以单独安装使用。
- 工程里常见文件：`project.json`、`autocut/analysis.json`、`autocut/cuts.json`、`media/`（`mic.m4a`、`screen.mov`、`camera.mov` 等）、`script.md`、`exports/`。

**所有时间都是源时间（秒）**，不是剪后或变速后的成片时间。

## project.json 字幕字段

已用真实工程核对，`project.json` 的 `subtitles` 结构为：

```
subtitles {
  visible, cues[{id, start, end, text}], size, color, stroke, effect,
  color2, position, cx, cy, fromWords
}
```

- `cues[].id`：8 位十六进制字符串。本 Skill 写回时用 `sha1("起始|结束|文字")` 前 8 位大写十六进制，由文本和时间稳定生成。
- `cues[].start` / `cues[].end`：源时间（秒）。本 Skill 写到毫秒（3 位小数）。
- `subtitles.size`：字号占画布宽度比例，真实工程里常见 `0.036`。
- `subtitles.color` / `stroke`：`#RRGGBB`。
- `subtitles.position`：`bottom` 或 `top`。
- `subtitles.fromWords`：逐词生成模式开关。写回固定字幕条目时必须置为 `false`。
- 写回只改 `subtitles.cues` 和 `subtitles.fromWords`，其他字段原样保留。

画幅：`canvas.aspect` 可能是 `16:9`、`9:16`、`3:4`、`1:1` 或 `source`。`source` 时按 `media.screenWidth` 和 `media.screenHeight` 推算 ASS 画幅；没有分辨率时退回 `1920x1080`。高度大于宽度视为竖屏。

字幕样式预设 id 共 9 个：`yellow`、`white`、`mint`、`pink`、`card`、`box-black`、`box-yellow`、`double`、`gold`。SpaceCut 没有通用的 SRT / ASS 导入导出，所以 SRT / ASS 由本 Skill 自己生成；写回走 `project.json` 或 MCP。

## autocut/analysis.json

真实工程里 `analysis.json` 结构为：

```
{
  "version": 2,
  "duration": 373.574,
  "phrases": [
    {
      "id": "p1",
      "start": 1.93,
      "end": 5.79,
      "words": [{"t": 2.04, "text": "Hello", "p": ","}, {"t": 2.28, "text": "今天"}]
    }
  ],
  "energy": [...],
  "threshold": -44.36
}
```

已从真实工程确认的字段语义：

- `words[].t`：该词的**开始时间**（源时间，秒），整体单调不减。不是中心时间。真实工程对照：`2026-11-30-050317.srproj` 第一条 cue 从 1.93 到 2.23，首词 `Hello` 的 `t` 是 2.04，下一词 `今天` 的 `t` 是 2.28；后续 cue 的切点与词开始时间对齐。
- `words[].p`：可选字段，表示附着在该词**后面**的标点，真实值见过 `,`、`。`、`、`、`:`、`.`、`&`。通常没有 `p` 键。
- `phrases[].start` / `end`：短语起止时间。脚本把非末词的结束时间按字数估算并夹在下一个词开始时间之前，用来检测词间停顿；短语最后一个词的结束时间取短语 `end`。

## 写入前必须确认（五步）

脚本把五步做成了流程，任何会改文件的命令都默认只出方案：

1. **定位候选**：`python3 scripts/subtitle.py --list-projects` 列出候选工程目录、`project.json`、字幕条数、是否有 `analysis.json`。必须由用户明确指定 `--project <工程目录>`，脚本不默认选最近或第一个工程。字幕文件、成片也由用户明确给出路径。
2. **先读后改出方案**：不带 `--confirm` 的命令只读当前值，逐条输出「文件、字段、改动前、改动后、影响」，并给出质量与校对报告。
3. **等用户确认**：用户明确回复「确认执行」之后才进入下一步；方案编号与当前文件内容绑定。
4. **执行写入**：同一条命令加 `--confirm <方案编号>`。执行时先备份（`<文件名>.bak-YYYYMMDD-HHMMSS`，同秒重复则追加序号），原子写（临时文件 + `os.replace`），写完回读校验，并输出每一项的备份路径和回滚命令（形如 `mv "<备份>" "<目标>"` 或新建文件的 `rm "<目标>"`）。
5. **检查类不写入**：`--check`、`--doctor`、`--list-projects` 和不带 `--confirm` 的方案模式不改任何文件。

## 直接写 project.json（--via json）

`scripts/sub_spacecut.py` 的 `write_cues_direct`：

- 先校验：工程存在、`project.json` 可解析、存在 `subtitles` 对象。
- 用 `os.access` 之外的方式检测运行中的 App：`pgrep -x SpaceCut`。检测到 SpaceCut 正在运行时**拒绝直接写**，提示先退出 App，或改用 `--via mcp`，或在用户确认后加 `--force` 承担被 App 覆盖的风险。
- 备份 `project.json` 后修改 `subtitles.cues` 与 `fromWords=false`，其余字段不动，原子写。
- 写完重新读取 `project.json` 校验：JSON 合法、`fromWords` 为 `false`、cue 数量一致、首末条时间与文字一致。校验失败自动从备份恢复并返回退出码 20。
- 幂等：若现有 `subtitles.cues` 的时间、文字和稳定 id 与生成结果一致且 `fromWords` 已是 `false`，则不备份不写入，返回“无需写回”。

## MCP（--via mcp）

SpaceCut MCP 是 stdio JSON-RPC：`"/Applications/SpaceCut.app/Contents/MacOS/SpaceCut" --mcp`。相关工具：`transcribe`、`get_subtitles`、`fix_subtitles`、`set_subtitles`、`set_subtitle_style`、`get_project`。

本 Skill 内置最小 stdio JSON-RPC 客户端（`initialize`、`notifications/initialized`、`tools/list`、`tools/call`），带超时和进程组清理：

- `set_subtitles` 参数：`project`（工程路径）和 `cues`（数组，每项 `{src_start, src_end, text}`，`src_` 为源时间秒）。MCP 服务端会自己生成 cue id。
- 写前同样备份 `project.json`；MCP 模式按时间和文字比较幂等（忽略服务端生成的 id），重复运行不会重复写。
- 写完重新读取 `project.json` 校验；失败时从备份恢复。
- 编写环境已在一份工程副本上实测 `--via mcp` 可写回并生成备份。若用户机器上找不到 SpaceCut、MCP 连接失败或工具报错，会明确返回退出码 3 并保留备份；此时不加 `--via mcp` 用默认的 `--via json` 即可，没有 MCP 也能完整工作。
- `--doctor` 会实际启动 `--mcp` 探测工具列表。

## SpaceCut 自己的转写（--transcribe-project）

- CLI 用法（从二进制文档与参数串确认）：`"/Applications/SpaceCut.app/Contents/MacOS/SpaceCut" --transcribe "<工程目录>"`。MCP 对应工具 `transcribe`，参数 `project`。
- 转写会改工程文件（字幕与 `autocut/analysis.json`），因此不自动执行，单独提供 `--transcribe-project`：
  1. 不带 `--confirm`：出方案，列出工程、`project.json`、`analysis.json` 的改动前状态与影响，不运行转写。
  2. 带 `--confirm <方案编号>`：先备份 `project.json` 和已有 `analysis.json`，再带硬超时（默认 60 秒，`--transcribe-timeout`）调用 CLI 或 MCP。
  3. 超时或失败：终止进程并从备份恢复工程文件；成功后回读校验 `project.json` 和 `analysis.json`，报告词数、备份与回滚命令。
- 验证状态：CLI `--transcribe` 的完整成功转写在本编写环境**未验证成功**（依赖的本机 whisper 不可靠，实际执行会超时）；已在工程副本上实测超时后自动从备份恢复 `project.json` 与 `analysis.json`、清理新产生的锁文件并返回退出码 3。脚本按二进制文档实现并带硬超时与恢复。MCP `transcribe` 用法已从工具列表确认，但未执行转写。工程已有 `autocut/analysis.json` 时完全不需要这条路径。

## 单独安装与数据目录

- 把整个 `spacecut-subtitle/` 目录复制到 Agent 的 skills 目录即可使用；脚本只依赖 Python 3.10+ 标准库、SpaceCut 工程文件，以及可选的 SpaceCut CLI / MCP 和 ffmpeg。
- 数据目录默认 `~/.spacecut-skills/`，可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖；脚本拒绝把数据目录放在 Skill 目录里，绝不往 Skill 目录写运行时数据。
- 不保存、不打印任何密码、cookie、令牌；日志和备份只包含工程与字幕文本。
