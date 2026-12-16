---
name: spacecut-subtitle
description: SpaceCut 字幕：把口播视频的语音变成可直接使用的 SRT 和 ASS 字幕，校对并写回 SpaceCut 工程，提供字幕质量检查与竖屏安全区提示。当用户提到 SpaceCut 字幕、口播字幕、断句、SRT、ASS、字幕校对、术语表、同音字、字幕质量检查或写回 project.json 时使用。
---

# SpaceCut 字幕

把一条口播视频的语音变成可直接使用的字幕，与 SpaceCut 工程对接，并做校对与质量检查。

本 Skill 只通过工程文件（`project.json`、`autocut/analysis.json`）和 SpaceCut 已有的 CLI / MCP 读写，不改 SpaceCut 源码和 App 资源，可单独安装到 Agent 使用。

## 重要：写入前必须确认

所有会改文件的动作都要走下面五步，缺一不可：

1. **先定位候选**：列出候选目标（工程目录、`project.json`、字幕文件、成片），让用户明确指定要改哪一个。不要猜，不要默认选第一个工程。可用命令：
   `python3 scripts/subtitle.py --list-projects`
2. **先读后改出方案**：运行不带 `--confirm` 的命令，脚本只读当前值并生成方案，逐条列出「文件、字段、改动前、改动后、影响」，同时给出质量与校对报告。
3. **等用户确认**：把方案给用户看，用户明确回复「确认执行」之后才写。没有确认就停在方案这一步，方案本身可以先给。
4. **执行写入**：用户确认后，用同一条命令加 `--confirm <方案编号>` 执行。脚本会先备份（文件名带时间戳）、原子写、写完回读校验（JSON 合法、cue 数量、关键值和 SRT/ASS 格式），并告诉用户备份路径和回滚方法。
5. **检查类不写入**：`--check`、`--doctor`、`--list-projects` 以及不带 `--confirm` 的方案模式都只在对话里给结论，不改任何文件。

方案编号与当前文件内容绑定：文件或输入在确认前发生变化，旧编号会失效，必须重新出方案，不会误写。

## 快速开始

先定位工程并明确选择：

```bash
python3 scripts/subtitle.py --list-projects
```

对选定的工程做方案（不写文件）：

```bash
python3 scripts/subtitle.py --project <工程目录> --write-back
```

把方案给用户确认后执行：

```bash
python3 scripts/subtitle.py --project <工程目录> --write-back --confirm <方案编号>
```

只检查现有字幕（不写文件）：

```bash
python3 scripts/subtitle.py --project <工程目录> --check
```

也可以用外部输入：

```bash
python3 scripts/subtitle.py --srt-in <已有字幕.srt> --out-dir <输出目录>
python3 scripts/subtitle.py --text "口播稿全文" --video <视频文件> --out-dir <输出目录>
python3 scripts/subtitle.py --project <工程目录> --write-back --via mcp
python3 scripts/subtitle.py --doctor
```

所有写入命令支持 `--json`，便于在对话里读回结构化方案与校验结果。

## 时间源优先级

脚本按优先级自动探测，并在方案和报告里说明用了哪一种：

1. 工程 `autocut/analysis.json` 的词级时间（源时间，秒）。已实测 `words[].t` 是词开始时间，`words[].p` 是可选的后置标点。
2. SpaceCut 自己的转写（CLI `--transcribe` 或 MCP `transcribe`）：因为会改工程文件，不自动执行；先运行 `--transcribe-project` 出方案，用户确认后执行，带硬超时，失败或超时会从备份恢复。之后重新生成字幕即可使用新的 `analysis.json`。
3. 已有的 SRT 或 VTT（`--srt-in`）。
4. 纯文本口播稿（`--text` 或 `--text-file`），按每秒 4.0 字估算时间，与 SpaceCut 的「字数除以 4」一致。
5. 工程现有 `subtitles.cues`（仅在缺少 `analysis.json` 时作为回落）。
6. 本机 ASR 可插拔降级（`whisper`，带硬超时，默认 20 秒）。本机 `whisper` 不可靠时会明确报告降级或不可用，不会卡住主流程。

## 断句规则摘要

完整规则见 `references/segment-rules.md`，规则参数在 `scripts/rules/segment_rules.json`：

- 句号、问号、叹号、分号等是硬边界，一定切开；逗号、顿号、冒号等是软边界，超长时优先在软边界切。
- 词间停顿超过 0.35 秒视为换气边界。
- 每条加权长度上限 16（汉字和全角符号算 1，ASCII 算 0.5）；数字、英文单词、书名号内容、口播百分比「百分之八十七」不切碎。
- 每条最短 0.7 秒、最长 5.0 秒；相邻字幕不重叠，间隔不小于 0.04 秒；终点最多延长 0.25 秒且不越过下一条起点。
- 行尾去掉句号、逗号等，保留问号、叹号和引号；全角数字统一为半角数字；行首行尾去空格。
- 每秒字符数上限默认 9，超了给警告并给出拆分或延长建议。

## 输出

- `SRT`：UTF-8 无 BOM，序号从 1，时间使用逗号毫秒。
- `ASS`：带 `[Script Info]`、`[V4+ Styles]`、`[Events]`，画幅按工程 `canvas.aspect` 推算（`source` 时用素材分辨率推算），样式名 `Default`，默认字体 `PingFang SC`，可用 `--font` 修改，也可直接改 Style 行的 Fontname 列。
- 质量与校对报告：中文，逐条列出时间码、问题、建议。

竖屏（高度大于宽度）时，ASS 输出的字幕底部默认留出至少 20% 高度的安全区，避免被平台界面挡住；质量检查会给出 `vertical_safe_area` 提示。

## 写回 SpaceCut

默认直接写 `project.json` 的 `subtitles.cues`：

- `id` 为 8 位十六进制，由文本和时间稳定生成，重复运行不产生重复 cue。
- `fromWords` 置为 `false`，保留 `subtitles` 里其他样式字段不动。
- 写入前备份 `project.json` 为 `project.json.bak-时间戳`，原子写，写后回读校验；校验失败自动从备份恢复。
- 检测到 SpaceCut 正在运行时会阻止直接写，提示先退出 App，或改用 `--via mcp`，或确认后加 `--force` 承担被 App 覆盖的风险。

`--via mcp`：通过最小 stdio JSON-RPC 客户端调用 SpaceCut MCP 的 `set_subtitles`（参数 `project` 和 `cues[{src_start, src_end, text}]`）。编写环境已在一份工程副本上实测通过；若用户机器上找不到 SpaceCut 或 MCP 调用失败会明确报错并保留备份，也可改用默认的 `--via json`，没有 MCP 也能完整工作。

SpaceCut 没有通用的 SRT / ASS 导入导出，因此本 Skill 自己生成 SRT / ASS，并用工程文件或 MCP 写回字幕。

## 字幕校对

校对方法见 `references/proofreading.md`：

- **术语表**：ASR 初稿必错，先建术语表（人名、产品名、英文缩写，例如 SpaceCut、MCP、Qoder），同一集统一写法。默认读取数据目录下的 `glossary.json`，可用 `--glossary` 指定，可跨集复用。脚本会提示写法不一致的术语。
- **同音字**：在/再、的/得、做/作、账号/帐号等中文 ASR 高发错误，逐条列出（条号、时间码、疑似片段与建议写法），只提示不静默改写原意。
- **标点与数字**：行尾去句号逗号、保留问号叹号；全角数字统一半角；口播里的「百分之八十七」可用 `--normalize-numbers` 按需规整成「87%」，每一处改动都会列入方案；全片百分比写法混用会给出警告。
- **竖屏安全区**：竖屏字幕位置压在画面下方五分之一以上，见 `references/proofreading.md`。

更新术语表也是改文件，同样遵循上面的五步：给用户看文件路径、字段、改动前、改动后、影响，确认后备份并原子写。

## 质量检查与退出码

`--check` 检查：每秒字符数、时长、重叠、相邻间隔、空格、标点、括号与引号配对、全角数字、术语写法、同音字、数字写法、竖屏安全区提示。

退出码：

| 退出码 | 含义 |
|---|---|
| 0 | 成功，无警告 |
| 10 | 成功但有质量警告（方案或报告里有警告） |
| 20 | 有必须修复的问题，例如时间轴重叠、写入后校验失败 |
| 2 | 参数或输入错误，或方案编号不匹配 |
| 3 | 环境不满足，例如找不到工程、MCP 失败、转写超时、缺少 ffmpeg |

## 环境与限制

- 本机 ffmpeg 8.1 没有 libass（没有 `subtitles` / `ass` 滤镜），不能用 ffmpeg 烧录字幕；默认走 `-c:s mov_text` 软字幕封装，或提示用 SpaceCut 的 `--export` 导出烧录。`--mux-out` 默认软字幕，加 `--burn` 时若缺 libass 会自动改用软字幕并在方案里说明。
- 本机 `whisper` 命令行不可靠，所以只作为可插拔降级：硬超时、`--doctor` 冒烟测试、失败明确报告。详见 `references/ffmpeg-notes.md` 与 `references/spacecut-integration.md`。
- 数据目录默认 `~/.spacecut-skills/`，可用 `--data-dir` 或 `SPACECUT_SKILLS_HOME` 覆盖；绝不往 Skill 目录写运行时数据。所有写入均为原子写（临时文件 + `os.replace`）。
- 不保存、不打印任何密码、cookie、令牌。

## 数据目录与文件结构

```
spacecut-subtitle/
├── SKILL.md
├── scripts/
│   ├── subtitle.py
│   ├── sub_sources.py
│   ├── sub_segment.py
│   ├── sub_render.py
│   ├── sub_check.py
│   ├── sub_spacecut.py
│   └── rules/segment_rules.json
├── references/
│   ├── segment-rules.md
│   ├── spacecut-integration.md
│   ├── ffmpeg-notes.md
│   └── proofreading.md
└── tests/
```

数据目录内容：`out/` 默认输出、`glossary.json` 术语表、`tmp/` 临时文件（用完清理）。

详细说明见：

- `references/segment-rules.md`：断句与时间规则
- `references/spacecut-integration.md`：SpaceCut 工程字段、写回流程、MCP 与转写
- `references/ffmpeg-notes.md`：ffmpeg 字幕能力与软字幕封装
- `references/proofreading.md`：术语表、同音字、标点数字与竖屏安全区
