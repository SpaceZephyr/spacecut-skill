# spacecut-skill

给 SpaceCut 配套的一组 Agent Skill。每个 Skill 单独安装，装好之后就能在对话里读 SpaceCut 工程、改 SpaceCut 工程里的视频内容。

这些 Skill 不改 SpaceCut 的源码和 App 资源，只通过工程文件（`project.json`、`autocut/analysis.json`、`<工程>/media/`）和 SpaceCut 已有的命令行读写。SpaceCut 没有的能力，这里不会假装有。

## Skill 清单

| 目录 | 中文名 | 做什么 | 会不会写文件 |
|---|---|---|---|
| `spacecut-script` | SpaceCut 脚本编写 | 采访式追问出能对着镜头念的口播稿和精确到秒的分镜表，生成 SpaceCut 能用的交接文件 | 写，需要确认 |
| `spacecut-script-check` | SpaceCut 脚本检测 | 标题、正文、话题和口播脚本的发前文字检测，给硬拦截、警告、观察和改法 | 只读 |
| `spacecut-frame-check` | SpaceCut 抽帧检测 | 抽帧后识别画面文字和二维码，分析画面形态，按规则给结论 | 只读 |
| `spacecut-subtitle` | SpaceCut 字幕 | 词级时间断句，输出 SRT 和 ASS，写回工程字幕 | 写，需要确认 |
| `spacecut-edit` | SpaceCut 剪辑 | 识别口误、停顿、重复和残句，删前保后，写工程剪切 | 写，需要确认 |
| `spacecut-cover` | SpaceCut 封面 | 封面方案、模板和字体、抓帧、缩略图可读性检查 | 写，需要确认 |
| `spacecut-broll` | SpaceCut B-roll | 运动论点、beat 规划，写 beats 给 SpaceCut 自己渲染 | 写，需要确认 |
| `spacecut-audio` | SpaceCut 配乐配音 | 配乐方案、音轨、成片混音、旁白生成 | 写，需要确认 |
| `spacecut-publish` | SpaceCut 发布 | 把成片和文案打成内容包，多平台发布调度，默认停在发布前 | 写任务文件，发布要单独确认 |

## 安装

每个 Skill 自包含，可以只装一个。把目录复制到你的 Agent 的 Skill 目录即可：

```bash
cp -R spacecut-script ~/.claude/skills/        # Claude Code
cp -R spacecut-script ~/.agents/skills/        # 通用
cp -R spacecut-script ~/.codex/skills/         # Codex
```

目录名和 front matter 的 `name` 都是 ASCII，中文名写在标题和描述里。

## 写入前必须确认

会改文件的 Skill 都遵守同一套流程，缺一不可：

1. 先定位：列出候选工程目录、脚本文件或成片，让用户明确指定改哪一个。不猜，不默认选第一个。
2. 先读后改：读出当前值，生成改动方案，逐条列出文件、字段、改动前、改动后、影响。
3. 等确认：方案给用户看，用户明确说「确认执行」之后才写。没有确认就停在方案这一步。
4. 写入：先备份（文件名带时间戳），原子写，写完重新读回校验，并告诉用户备份路径和回滚方法。
5. 只读的检查类（脚本检测、抽帧检测、字幕质量检查、封面可读性检查）只在对话里给结论，不改任何文件。

命令行层面，写操作都要求显式确认参数（`--confirm` 或 `--apply`）。没有确认参数时只输出方案，不写任何文件，并以退出码 `2` 结束。

SpaceCut 主 App 正在运行时，写 `project.json` 的命令默认拒绝（退出码 `3`）：App 每秒读一次工程文件，内存里的状态可能在自动保存时盖掉刚写入的内容。先退出 App，或在明确同意后加 `--force`。带 `--frame`、`--export`、`--mcp` 等参数的 SpaceCut 命令行助手不算主 App 在运行。

## 通用约定

- 用户数据目录默认 `~/.spacecut-skills/`，可以用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖。运行时数据（缓存、抽出的帧、报告、任务文件）都放这里，绝不往 Skill 目录写。
- 退出码：`0` 成功或通过；`10` 成功但有警告；`20` 有必须修的问题或硬拦截；`2` 参数或输入错误；`3` 环境不满足。
- 平台 ID 统一用 `xiaohongshu`、`douyin`、`bilibili`、`wechat-channels`。
- 不保存、不打印任何密码、cookie、令牌。
- 文档和报告一律中文，不用破折号，不用 emoji。

## 环境要求

- Python 3.10 以上，只用标准库。
- Node 18 以上，零依赖（`spacecut-publish` 用）。
- ffmpeg 和 ffprobe（抽帧、混音、封装软字幕）。
- swiftc（画面识别类 Skill 用，macOS 自带；没有时走 `--ocr-json` 之类的降级路径）。
- SpaceCut App（读工程、导出、抓帧、渲染 B-roll）。没有 App 时，只读类 Skill 仍可对纯文本和文件工作。

## 测试

```bash
cd spacecut-script-check && python3 -m unittest discover -s tests
cd spacecut-publish && node --test
```

每个 Skill 的 `SKILL.md` 里写了它自己的命令、输入输出和限制。

## 目录结构

```
spacecut-skill/
├── LICENSE
├── README.md
└── spacecut-*/
    ├── SKILL.md
    ├── scripts/
    ├── references/
    └── tests/
```

## 许可证

MIT，Copyright (c) 2026 SpaceZephyr。
