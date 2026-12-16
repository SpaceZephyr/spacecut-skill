---
name: spacecut-broll
description: SpaceCut B-roll：从运动论点出发排 beat 图，按 SpaceCut 契约生成 beats 代码，过 Anti-PPT 质量门，确认后写入工程由 SpaceCut 自己构建和渲染。当用户提到 SpaceCut B-roll、全屏 B-roll、点缀层、beats、动效字幕卡片、beat 图、运动论点或给口播配画面时使用。
---

# SpaceCut B-roll

给 SpaceCut 工程排 B-roll：先定运动论点，再排连续 beat 图，最后写成 SpaceCut 能构建的 beats 代码，渲染交给 SpaceCut。

本 Skill 不自己把画面渲成 MP4，不修改 SpaceCut 源码和 App 资源，只读工程文件、调用 SpaceCut 已有的命令行（优先）和工程字段约定，可单独安装到 Agent 使用。

## 写入前必须确认

所有会改文件的动作都走这五步，缺一不可：

1. **先定位**：列出候选工程，让用户明确指定改哪一个。不猜，不默认选第一个。用：
   `python3 scripts/broll_tool.py list-projects`
2. **先读后改出方案**：先 `guide` 和 `status` 读当前配置与逐字稿，再 `plan` 生成运动论点、beat 图和完整 beats 代码；`write` 不带 `--confirm` 时只输出「文件、字段、改动前、改动后、影响」和完整代码，不改任何文件。
3. **等确认**：把方案、改动清单和完整代码给用户看，用户明确回复「确认执行」后才写。没有确认就停在方案这一步。
4. **执行写入**：用 `write --confirm` 执行。脚本先备份（文件名带时间戳）、原子写、写完回读校验（JSON 合法、目标字段一致、其它字段未变、beats.user.mjs 一致且 `node --check` 通过），并给出备份路径和回滚命令；校验失败自动从备份恢复。
5. **检查类不写入**：`guide`、`status`、`check`、`list-projects` 都只读，只在对话里给结论，不改任何文件。

命令行层面：`write` 没有 `--confirm` 时只输出方案并以退出码 2 结束。

## 快速开始

```bash
# 0. 定位工程（只读）
python3 scripts/broll_tool.py list-projects

# 1. 取 SpaceCut 的 B-roll 指南（只读；优先 CLI --broll-guide，没有 CLI 时本地按契约拼）
python3 scripts/broll_tool.py guide --project <工程目录> --layer cover

# 2. 看当前 B-roll 与点缀层配置、渲染状态（只读）
python3 scripts/broll_tool.py status --project <工程目录>

# 3. 生成方案：运动论点、beat 图、完整 beats 代码（写到数据目录，不碰工程）
python3 scripts/broll_tool.py plan --project <工程目录> --platform xiaohongshu --layer cover

# 4. 质量门检查（只读）
python3 scripts/broll_tool.py check --plan <方案.json>

# 5. 把方案和完整代码给用户看，用户说「确认执行」后写入
python3 scripts/broll_tool.py write --project <工程目录> --plan <方案.json>
python3 scripts/broll_tool.py write --project <工程目录> --plan <方案.json> --confirm
```

所有命令支持 `--json` 输出结构化结果，`plan` 支持 `--script`、`--theme`、`--thesis`、`--refs`、`--data-dir`。

## 方法论的硬要求

- **运动论点先于场景**：一句话写死「这条视频靠什么视觉隐喻，从什么状态变成什么状态，证明什么主张」。找不到能动的隐喻就停下来先发明一个，不排场景。
- **连续 beat 图，不是翻页**：每个 beat 写清起止秒、任务（钩子、揭示、对比、机制、结果、证明、收尾）、承载运动的主对象、屏幕上物理上发生了什么变化、镜头、屏幕文字、素材。
- **Anti-PPT 质量门**：至少 80% 的 beat 必须有淡入滑入以外的可见状态变化（生长、聚合、坍缩、路径绘制、替换、变形、点亮）；不满足退回重排。
- **主对象要够大**：主对象在最显眼那一帧的跨度至少 280 像素（卡片宽 1400 的 20%）。
- **文字是锚点不是主角**：一段要考读一大段字才成立，就改成运动、结构或图形；每段画面文字不超过 60 字，必须有非文字的主对象。
- **无 emoji**：图标用几何形状、数字、SVG 线性图标、SpaceCut 自带的 d.icon 或文字 chip。文档、输出、beats 代码里都不出现 emoji 和破折号。
- **时间踩在嘴上**：beats 的开始时间落在字幕或脚本的时间上；元素出现时刻写 `"@源秒数"`；相邻两段间隔至少 0.2 秒；内容出齐后至少再停 3 秒。

细则见 `references/methodology.md`，SpaceCut 字段和 beats 契约见 `references/spacecut-broll-contract.md`，写入流程见 `references/workflow.md`。

## 两层 B-roll

| 层 | layer | 源目录 | 主题 | 形式 |
|---|---|---|---|---|
| 全屏 B-roll | `cover` | `broll-src/` | whiteboard、notebook、chalkboard、blueprint、kraft、inkwash | 手绘组件 d.icon、d.box、d.arrow 等 |
| 点缀层 | `overlay` | `overlay-src/` | 固定 `overlay` | headline、chip、icons、sticker |

`theme` 由平台和内容选；工程当前主题合法时默认沿用，可用 `--theme` 指定。点缀层 `forms` 空数组表示四种形式全部可用。

## 平台 ID

`xiaohongshu`、`douyin`、`bilibili`、`wechat-channels`。各平台的节奏、段数上下限、标题字数、推荐主题在 `scripts/rules/broll_rules.json`。

## 写入哪些文件

`write --confirm` 只做三件事：

1. 写 `project.json` 的 B-roll 字段：全屏层写 `broll.theme`；点缀层写 `overlay.theme`（固定 `overlay`）和 `overlay.forms`；两层都写 `broll.refSources`。
2. 写 `broll-src/beats.user.mjs` 或 `overlay-src/beats.user.mjs`，格式与 SpaceCut `Broll.writeBeats` 一致：`export default { beats: [...] };`。
3. 先备份 `project.json`（以及已存在的 beats.user.mjs）为带时间戳的 `.bak-时间戳` 文件，原子写，写完回读校验。

不做的事：不写 `beats.mjs` 外层包装（SpaceCut 渲染时会按当前画布和主题自动重写）、不改 `segments`、`file`、`canvasW`、`canvasH`（由 SpaceCut 渲染完成后回写）、不渲染成片。

写完之后用 SpaceCut 渲染这一层：

```bash
/Applications/SpaceCut.app/Contents/MacOS/SpaceCut --render-broll <工程目录>
# 点缀层加 --overlay
```

有 MCP 时也可以调用 `render_broll`（layer 取 `cover` 或 `overlay`）再用 `broll_status` 查进度。SpaceCut 主 App 正在运行时，`write --confirm` 会拒绝写入（退出码 3）：App 内存里的工程状态可能在自动保存时覆盖刚写入的字段。请先退出 App，或在确认风险后加 `--force`，也可以改用 MCP。带 `--frame`、`--export`、`--mcp`、`--render-broll` 等参数的 SpaceCut 命令行助手不算主 App 在运行。

## 限制

- 本 Skill 不调用模型写画面，`plan` 是确定性的规则生成器：从逐字稿切分意群、选视觉隐喻、按任务套版式模板、按字幕时间定时。它给出的是能构建的初版 beats，需要更复杂的画面时，用户在方案基础上改 `beats_code` 后重新 `check` 和 `write`。
- 当前只支持任务约定的六种手绘全屏主题；SpaceCut 源码里还有 `mg-cards`、`mg-kinetic` 两种动效引擎主题，遇到时会回退到平台推荐主题，并在方案说明里提示。
- 没有 SpaceCut CLI 时 `guide` 使用本地回退指南（工程推算布局、理论说明、逐字稿），比 CLI 指南短，不含完整 dsl 和踩坑清单。
- 不保存、不打印任何密码、cookie、令牌、API Key。
- 只在副本工程上做写入验证，真实工程 `~/Movies/SpaceCut/*.srproj` 由用户确认后才改。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功，无警告 |
| 10 | 成功但有警告 |
| 20 | 有必须修的问题（质量门未通过、无字幕、写入校验失败等） |
| 2 | 参数或输入错误（包括 write 未带 --confirm） |
| 3 | 环境不满足（找不到工程、工程无法解析、SpaceCut 主 App 正在运行且未加 `--force`） |

## 环境与数据目录

- Python 3.10 以上，只用标准库。`node` 可选，用于写入后 `node --check` 校验 beats 语法。
- 用户数据目录默认 `~/.spacecut-skills/`，可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖。方案文件放在 `<数据目录>/broll/plans/`，绝不往 Skill 目录写运行时数据。
- 所有写入用原子写（同目录临时文件 + `os.replace`）。

## 目录结构

```
spacecut-broll/
├── SKILL.md
├── scripts/
│   ├── broll_tool.py
│   ├── br_model.py
│   ├── br_plan.py
│   ├── br_check.py
│   ├── br_write.py
│   └── rules/broll_rules.json
├── references/
│   ├── methodology.md
│   ├── spacecut-broll-contract.md
│   └── workflow.md
└── tests/
```
