---
name: spacecut-cover
description: 直接改 SpaceCut 工程封面（project.json 的 cover 字段）。按平台比例、家族气质和可读性规则生成封面方案，列出文件、字段、改动前、改动后和影响；只有用户明确确认后才备份、原子写并读回校验；还能抓帧换算源时间与成片时间，并只读检查封面图的标题正确性、缩略图可读性、安全边距和字数。当用户说「给 SpaceCut 工程设封面」「改封面」「换封面标题」「封面怎么排」「封面检查」「封面可读性」「cover」时触发。
---

# SpaceCut 封面（spacecut-cover）

给 SpaceCut 工程写封面，只改 `project.json` 里的 `cover` 字段，只调用 SpaceCut 已有的命令行（`--frame`），不改 SpaceCut 源码和 App 资源。

SpaceCut 工程里只存「取哪一帧」和「放哪些字」，封面图每次现画。所以这个 Skill 的产物是一份可读可手改的方案，用户确认后写进工程。

## 绝对边界

- 不修改 SpaceCut 源码、App 资源和任何真实工程，除非用户明确指定了那个工程并说了「确认执行」。
- 只写 `project.json` 的 `cover` 字段。其他字段、其他工程文件一概不动。
- 不往 Skill 目录写运行时数据；数据目录默认 `~/.spacecut-skills/`，可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖。
- 不保存、不打印任何密码、cookie、令牌。
- 文档和输出用中文；不写外部项目的署名段落。

## 写入前必须走的五步

所有会改文件的动作缺一不可：

1. 先定位：运行 `projects` 列出候选工程目录，或在对话里列出候选，让用户明确指定改哪一个。不要猜，不要默认选第一个。
2. 先读后改：运行 `status` 读出当前封面和画布比例，再运行 `plan` 生成方案。方案逐条列出「文件、字段、改动前、改动后、影响」。这一步只写方案文件，不碰工程。
3. 等确认：把方案给用户看。只有用户明确说「确认执行」或等价的话，才进入写入；没说就停在方案。
4. 写入：运行 `apply --confirm`。它先备份原 `project.json`（文件名带时间戳），再原子写，写完重新读回校验（JSON 合法、字段范围、关键值、cover 以外字段未变），最后打印备份路径和回滚命令。
5. 只读检查：`check` 只给结论，不改图片也不写报告文件。抓帧预览用 `frame`。

命令行层同样守住这条线：`apply` 和 `rollback` 没有 `--confirm` 时只输出方案，以退出码 2 结束，不备份也不改文件。

SpaceCut 主 App 正在运行时，`apply --confirm` 和 `rollback --confirm` 会拒绝写入（退出码 3）：App 内存里的工程状态可能在自动保存时覆盖刚写入的封面。请先退出 App，或在确认风险后加 `--force`。带 `--frame`、`--export`、`--mcp` 等参数的 SpaceCut 命令行助手不算主 App 在运行。

## 快速开始

```bash
# 看目录和工具
python3 scripts/cover_tool.py templates
python3 scripts/cover_tool.py fonts
python3 scripts/cover_tool.py projects

# 只读看工程当前封面与画布
python3 scripts/cover_tool.py status --project <工程.srproj>

# 出方案（只写方案 JSON，不碰工程）
python3 scripts/cover_tool.py plan --project <工程.srproj> --platform xiaohongshu \
  --title "剪视频别再熬夜" --script "三步搞定口播封面，新手也能学会。" \
  --out /path/plan.json

# 用户看过方案并明确确认后
python3 scripts/cover_tool.py apply --project <工程.srproj> --plan /path/plan.json --confirm

# 只读检查一张封面图
python3 scripts/cover_tool.py check /path/cover.png --title "剪视频别再熬夜"

# 回滚（用户确认后）
python3 scripts/cover_tool.py rollback --project <工程.srproj> --backup <备份路径> --confirm
```

`plan` 不填 `--out` 时写到 `<数据目录>/plans/<平台>-<工程目录名>.json`。`plan` 只写这个方案文件，绝不修改工程。

## 平台比例

先把平台定下来，再排字。平台 ID 统一用 `xiaohongshu`、`douyin`、`bilibili`、`wechat-channels`；另外支持两个发布位 `youtube` 和 `wechat-official`（公众号首图）。

| 平台 ID | 平台 | 比例 | 建议尺寸 |
|---|---|---|---|
| xiaohongshu | 小红书 | 3:4 | 1080×1440 |
| douyin | 抖音 | 3:4 或 9:16 | 1080×1440 / 1080×1920 |
| wechat-channels | 视频号 | 3:4 或 9:16 | 1080×1440 / 1080×1920 |
| bilibili | B站 | 16:10 | 1280×800 |
| youtube | YouTube | 16:9 | 1280×720 |
| wechat-official | 公众号首图 | 2.35:1 | 1175×500 |

抖音和视频号默认 3:4，要全屏竖版用 `--ratio 9:16`。

工程 `canvas.aspect` 算出的画布比例和平台比例不一致时，`plan` 会按 SpaceCut 的拟合规则换算每块字的 `cx`、`cy`，把 `cover.ratio` 设成画布比例，并在方案和输出里写明换算；`apply` 一定会检查 `cover.ratio` 与画布比例一致。

## 方案管住的事

- 文案：主标题 6 到 14 字，1 到 3 行；副标题不超过 22 字；一个封面只讲一个核心点。主标题可用 `|` 或 `/` 手动分行。封面文案不是视频标题，要更短更钩。
- 排版：安全边距约 10%，画面留至少约 20% 呼吸空间；字块宽高和锚点由排版器算好，标题放在上方、下方或中部留白区，不压人脸、手和产品名。
- 家族气质：按内容归入干货、观点、科技、生活四个家族，家族有固定的主色、辅色、主字体和标题位置区；每条视频在同一家族里轮换模板构图、画面取帧、强调色和字号层级，不十条长成一个模子。需要绝对统一时用 `--template` 和 `--font` 锁定。
- 模板和字体：只能从 SpaceCut 的 20 个模板 id 和 8 个字体 id 里选。字块 `slot` 从 100 起，`id` 是 `t` 加 6 位小写十六进制，按文案和位置稳定生成。重复 `apply` 同文案同位置不新增块字。
- 取帧：`cover.time` 是源时间。`plan` 默认取成片前段代表帧，也可用 `--time` 指定源时间。方案里同时给出对应的成片时间和抓帧命令。

模板与字体对照见 [references/templates-fonts.md](references/templates-fonts.md)，平台与拟合细节见 [references/platforms.md](references/platforms.md)，文案与可读性见 [references/copy-readability.md](references/copy-readability.md)，写入字段与回滚见 [references/write-fields.md](references/write-fields.md)。

## 可读性检查

`check` 调用 Swift 探针（Vision，accurate，`zh-Hans` 加 `en-US`，关闭语言纠正）做两次识别：

1. 整图识别每行文字、置信度和归一化框。
2. 缩到 200 像素宽再识别一次，看主标题在缩略图下还能不能认出来。

然后给出四条中文结论：

- 主标题是否逐字正确（提供 `--title` 时逐字比对）。只差 1 个字（标题达到 12 字时放宽到 2 个）时给提醒并列出预期字和识别字，差异更多才判必须修。
- 缩略图下是否仍可读（完全认出、部分认出、认不出）。
- 是否有文字压到四边 10% 安全边距之外。
- 是否塞了太多字。

探针按源码哈希编译后缓存在数据目录 `cache/` 下，源码变了才重编。图片和工程都不会被改。

## 抓帧换算

SpaceCut 抓帧命令是：

```bash
"/Applications/SpaceCut.app/Contents/MacOS/SpaceCut" --frame <工程目录> <成片秒数> <输出.png>
```

第二个参数是成片秒数，而 `cover.time` 是源时间。中间隔着剪切和倍速：保留区间是 `cuts` 的补集，成片时间等于映射到保留区间后的累计时间除以 `speed`。`plan` 已经在方案的 `preview` 里写好换算结果；也可以用 `frame --source-time <源时间> --out <输出.png>` 自动换算并调用 SpaceCut，加 `--dry-run` 只算不抓。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 10 | 成功但有警告或提醒 |
| 20 | 有必须修的问题 |
| 2 | 参数或输入错误，或 `apply` / `rollback` 未带 `--confirm` 停在方案阶段 |
| 3 | 环境不满足（例如找不到 swiftc 或 SpaceCut 可执行文件、SpaceCut 主 App 正在运行且未加 `--force`） |

## 数据目录与回滚

- 方案默认写到 `<数据目录>/plans/`。
- 备份写到 `<数据目录>/backups/<工程目录名>/project-<时间戳>.json`，`rollback` 前的当前状态另存为 `pre-rollback-<时间戳>.json`。
- 回滚优先用 `rollback --project <工程> --backup <备份> --confirm`；也可以把备份文件复制回 `<工程>/project.json`。
- 探针编译产物在 `<数据目录>/cache/`。

## 限制

- 不生成 AI 封面图，也不改 SpaceCut 的 Canvas 设置；`cover.image` 留空时用工程帧画面，要换图需在 SpaceCut 里加图或手工把工程内相对路径写进方案。
- 不会自动识别人脸、手和产品位置；取帧后请人工确认标题有没有压住主体，必要时换 `--time` 或换模板。
- 平台比例和字号阈值是经验规则，不是平台官方规范；规则阈值在 `scripts/rules/cover_rules.json`，想改先复制一份再改。
- `check` 的判断依赖 macOS Vision 的识别结果；识别失败或缩略图识别为空会如实报告，不会假装通过。描边叠加多、渐变或花哨字体会让识别偶发把字认错，竖排文字 Vision 可能读不出来，此时应换模板或字体再查或人工复核。
