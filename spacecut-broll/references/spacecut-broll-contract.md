# SpaceCut B-roll 字段与流程契约

本文件对照 SpaceCut 源码写清楚 B-roll 的工程字段、beats 代码契约、写入位置和渲染流程，作为本 Skill 的唯一事实依据。源码路径相对 SpaceCut 仓库根目录。

## 源码位置

| 内容 | 位置 |
|---|---|
| `enum Broll`、`BrollLayer`、`BrollSpec` 相关逻辑 | `Sources/SpaceCut/Services/Pipeline.swift` 第 133 行起 |
| `BrollSegment`、`BrollSpec` 定义 | `Sources/SpaceCut/Model/Project.swift` 第 327 行起 |
| `RefSource`、`RefItem`、`Refs` | `Sources/SpaceCut/Services/Refs.swift` 第 12 行起 |
| `Broll.guide`、`Broll.writeBeats`、`Broll.build`、`Broll.render` | `Sources/SpaceCut/Services/Pipeline.swift` |
| MCP 工具 `get_broll_guide`、`set_broll_refs`、`set_broll`、`render_broll`、`broll_status` | `Sources/SpaceCut/Services/MCP.swift` 第 28 行、第 260 行起 |
| CLI `--broll-guide`、`--render-broll` | `Sources/SpaceCut/App/main.swift` 第 33 行、第 39 行 |
| 无 MCP 时给 Agent 的写入与渲染步骤 | `Sources/SpaceCut/Editor/EditorModel.swift` 约第 1615 行 |

## 两层与源目录

| layer | 名称 | `Broll.srcDir` | beats 文件 | 主题 |
|---|---|---|---|---|
| `cover` | 全屏 | `<工程>/broll-src/` | `broll-src/beats.user.mjs` | whiteboard、notebook、chalkboard、blueprint、kraft、inkwash（源码 themeInfo 里另有 mg-cards、mg-kinetic 动效引擎主题） |
| `overlay` | 点缀 | `<工程>/overlay-src/` | `overlay-src/beats.user.mjs` | 固定 `overlay` |

全屏层盖住原画面，只留人像窗和字幕（人像窗和字幕由 App 叠在最上层，beats 不需要挖洞）；点缀层透明，叠在原画面和人像上面。

每层的源目录里有 `status.json`：`{ "state": "running" | "done" | "failed", "message": "...", "updated": ISO8601 }`。

## project.json 的 BrollSpec

`project.json` 里的 `broll` 和 `overlay` 都是 `BrollSpec`：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `visible` | bool | `true` | 这一层是否显示 |
| `theme` | string | `notebook`（overlay 为 `overlay`） | 全屏层取上面六种主题之一；点缀层固定 `overlay` |
| `file` | string 或 null | 无 | 渲染好的层（HEVC 带透明），相对工程目录，如 `broll/broll-20261120-220215.mov` |
| `segments` | `BrollSegment[]` | `[]` | 渲染完成后由 SpaceCut 回写 |
| `canvasW` | int 或 null | 无 | 渲染时画布宽，与当前画布不一致时 SpaceCut 会提示重新渲染 |
| `canvasH` | int 或 null | 无 | 渲染时画布高 |
| `sfx` | bool | `true`（overlay 默认 `false`） | 纸张音效，比人声峰值低 17dB |
| `refSources` | `RefSource[]` | `[]` | 素材清单，每项 `{ id, kind, value }`，`kind` 取 `folder`、`file`、`url` |
| `forms` | string[] | `[]` | 点缀层选用的形式，取值 `headline`、`chip`、`icons`、`sticker`，空数组表示全部 |

`BrollSegment`：`{ id, at, dur, start, title? }`。`at` 是源时间（秒），`dur` 是停多久，`start` 是在渲染出的 B-roll 视频里从哪开始，`title` 可由 beats 里的 `title` / `text` 推出。

六种全屏主题（与 `Broll.themeInfo` 一致）：

| 主题 | 名称 | 纸面 | 墨色 | 强调 | 适合 |
|---|---|---|---|---|---|
| `whiteboard` | 白板 | `#FFFFFF` | `#1F1F22` | `#2456F5` | 产品、工具、大多数口播 |
| `notebook` | 笔记本 | `#FFFFFF` | `#1E3A8A` | `#D7263D` | 学习、方法论、复盘 |
| `chalkboard` | 黑板 | `#22302B` | `#F1EFE6` | `#F7D56E` | 讲原理、课程 |
| `blueprint` | 蓝图 | `#1D4B87` | `#EEF5FF` | `#FFD166` | 架构、流程、技术方案 |
| `kraft` | 牛皮纸 | `#D4B68C` | `#2B2118` | `#C8372D` | 生活方式、轻松话题 |
| `inkwash` | 宣纸 | `#F3EEE2` | `#1A1A1A` | `#B8322A` | 国风、历史、文化 |

点缀层四种形式（与 `Broll.forms` 一致）：

| form | 名称 | 字段 |
|---|---|---|
| `headline` | 大字 | `lines`（1 到 3 行，每行不超过 12 字，可写 `{ text, t }`）、`hl`（高亮词）、`pos`（`bottom` 或 `top`，默认 `bottom`） |
| `chip` | 顶部标签 | `text`（不超过 10 字），`step` 与 `of` 同时出现表示进度，`icon` 可选 |
| `icons` | 漂浮图标 | `icons`（2 到 6 个，字符串或 `{ icon, t }`） |
| `sticker` | 贴纸 | `text`（不超过 8 字），`sub` 可选，`rot` 倾斜角度默认 -6，`pos` 可选 |

点缀图标名以 `Resources/engines/overlay/dsl.md` 为准；手绘图标题和说明以 SpaceCut 的 B-roll skill 文档（`references/dsl.md`）为准。

## beats 代码契约

### 指南要求

`SpaceCut --broll-guide <工程绝对路径>` 输出 `Broll.guide` 的完整文本，`--overlay` 取点缀层。输出格式要求（源码拼出的文本）：

- 全屏层只输出一个 JavaScript 数组字面量：`[ { id, at, dur, kicker, title, draw: (d) => [...] }, ... ]`，不要 export、不要 import、不要代码围栏、不要解释。
- 点缀层只输出一个 JavaScript 数组字面量：`[ { id, at, dur, form, ... }, ... ]`。
- 每段 `id` 字母开头且唯一；`at` 是源时间（秒，照逐字稿抄）；`dur` 停多久；`kicker` 左上角小标签；`title` 一句观点。
- 元素时间：数字是相对本段开始的秒数；`"@39.2"` 是源片绝对时间；不写接在上一个元素后面。动作挂在逐字稿的词上。
- 每段内容出齐后至少再停 3 秒；相邻两段间隔至少 0.2 秒；不重叠。
- 不写 `sfx` 字段（App 自己加音效）；不用 emoji。
- 全屏层卡片坐标系是卡片内部像素：宽 1400，高由 `Broll.layout` 决定，左上角 (0,0)，顶部约 220px 是标题区（指南原文数值，不同画布会变）。
- 工程没有字幕时 MCP `get_broll_guide` 直接拒绝，要求先转写；B-roll 按逐字稿时间排。

### Broll.writeBeats 落盘规则

`Broll.writeBeats(dir, project, code, layer)` 的行为：

1. 创建 `srcDir`（`broll-src` 或 `overlay-src`）。
2. 去掉首尾空白；如果文本里包含 `export default` 就原样写入 `beats.user.mjs`，否则包装成 `export default { beats: <code> };\n` 写入 `beats.user.mjs`。
3. 再生成 `beats.mjs` 外层包装（由 App 生成，不要手改）：
   - 全屏层导出 `{ source, videoDur, frame, safe, theme, accent, pen, full, sfx, beats: user.beats }`，其中 `theme` 取 `project.broll.theme`，`frame` 与 `safe` 取 `Broll.layout`，`full` 包含 `scale`、`top`、`bg`（主题纸面色）。
   - 点缀层导出 `{ frame, avoid, accent, forms, busy, beats: user.beats }`，`avoid` 是人像窗和字幕区域，`busy` 是全屏 B-roll 占用的时间段，`forms` 取 `project.overlay.forms`。

本 Skill 的 `write` 按同一规则写 `beats.user.mjs`，不手写 `beats.mjs`：SpaceCut 的 `render` 在构建前会读回 `beats.user.mjs` 并调用 `writeBeats` 重生成 `beats.mjs`，画布、主题或人像窗变了也能自动对齐。

### 构建与渲染

- `Broll.build(dir, layer)` 调用 node 执行引擎的 `build.mjs`：全屏手绘用 B-roll skill 的 `scripts/build.mjs`，全屏动效用 App 的 `resources/engines/mg/build.mjs`，点缀用 `resources/engines/overlay/build.mjs`。构建输出是检查结果，问题要清零。
- `Broll.render(dir, layer, progress)`：写 `status.json` 为构建、渲染、压缩，调用 `build`，用 HyperFrames 渲染透明 ProRes，转成 HEVC 带透明，输出到 `<工程>/broll/<broll|overlay>-<时间戳>.mov`，读取 `broll/beats.json` 生成 `segments`，回写 `project.json` 的 `file`、`segments`、`canvasW`、`canvasH`，旧文件移到废纸篓，最后 `status.json` 写 `done`。
- CLI：`SpaceCut --render-broll <工程绝对路径> [--overlay]`。
- MCP：`set_broll(beats_js, theme?)` 会写 beats 并立刻构建；`set_broll_refs(sources 或 folder)` 更新 `broll.refSources` 并整理素材；`render_broll` 后台启动渲染；`broll_status` 读 `status.json`。MCP 不是本 Skill 的必需依赖。

## 指南与源码的差异和注意点

1. **卡片顶部数值**：指南文本写「顶部约 220px 是标题区」，这是卡片内部坐标给标题留的区域；`Broll.layout` 里的 `top` 是屏幕像素坐标（3:4 画布为 151）。`plan` 用指南解析出的卡片宽高，按内容区 `280` 到 `卡片高 - 60` 排元素。
2. **主题清单**：源码 `themeInfo` 还有 `mg-cards`、`mg-kinetic` 两种动效引擎主题；本 Skill 按任务约定只写六种手绘主题，工程当前主题是 `mg-*` 时回退到平台推荐主题。
3. **refSources 位置**：`BrollSpec` 在 `broll` 和 `overlay` 里都有 `refSources` 字段，但源码中指南和 `set_broll_refs` 只读/写 `project.broll.refSources`（`Pipeline.swift` 第 233、256 行，`MCP.swift` 第 273、283 行）。本 Skill 两层都统一写 `broll.refSources`，不动 `overlay.refSources`。
4. **beats.mjs 包装**：本 Skill 只写 `beats.user.mjs`；`beats.mjs` 由 SpaceCut 渲染前按当前工程重写。直接 `node` 运行构建脚本前需要先让 SpaceCut 生成包装，否则只有 SpaceCut 自己的渲染链路可用。
5. **CLI 路径解析**：SpaceCut CLI 用 `ProjectStore.resolve`，相对路径会按 `~/Movies/SpaceCut` 解析；本 Skill 调 CLI 时一律传工程绝对路径。
6. **无字幕**：`Broll.guide` 本身不检查字幕，MCP `get_broll_guide` 会拒绝；本 Skill 的 `guide` 与 `plan` 在工程没有字幕时按同样规则拒绝（退出码 20），提示先转写，或由用户提供带时间的脚本。
7. **本地回退指南**：本机找不到 SpaceCut CLI 时，`guide` 按 `Broll.layout` 复刻布局、按主题表和契约在本地拼一份说明，内容比 CLI 指南短，不含完整 dsl、踩坑和示例文件。
8. **画布尺寸复刻**：本地 `layout` 按 `Compositor.canvasSize` 的画布尺寸表和 `Broll.layout` 的人像窗公式计算，用于画布不一致提示和回退布局；有 SpaceCut CLI 时以指南解析值为准。
