# 写入前确认流程与工具说明

## 五步流程

所有会改文件的动作必须按下面五步走，命令行参数 `--confirm` 是最后一道闸：

1. **先定位候选工程**
   ```bash
   python3 scripts/broll_tool.py list-projects
   ```
   列出 `~/Movies/SpaceCut` 下（或 `SPACECUT_ROOT` 指定目录）的 `.srproj` 工程、时长、字幕数、现有全屏与点缀段数。让用户明确指定改哪一个，不猜，不默认选第一个。`--project` 可以传工程目录、`~/Movies/SpaceCut` 下的文件夹名，或 `.srproj` 名称。

2. **先读后改，出方案**
   ```bash
   python3 scripts/broll_tool.py guide --project <工程> [--layer cover|overlay]
   python3 scripts/broll_tool.py status --project <工程> [--layer cover|overlay]
   python3 scripts/broll_tool.py plan --project <工程> --platform <平台> [--layer cover|overlay] [--script 脚本] [--theme 主题] [--thesis 运动论点] [--refs 素材清单]
   ```
   - `guide`：优先调用 SpaceCut CLI `--broll-guide`（绝对路径）；没有 CLI 或失败时按工程字段和源码契约在本地拼指南，并在输出里说明来源和回退原因。工程没有字幕时退出码 20，提示先转写。
   - `status`：显示 `project.json` 里 `broll` 与 `overlay` 的字段、渲染画布是否与当前画布一致、`status.json` 渲染状态、`beats.user.mjs` 与 `beats.mjs` 是否存在、渲染结果文件是否存在。只读。
   - `plan`：生成运动论点、beat 图、完整 `beats_code` 和写入规格，方案 JSON 保存到数据目录，不碰工程。终端输出完整 beats 代码和 beat 图表格。
   - `write` 不带 `--confirm` 时也会根据当前工程算出逐条改动清单并展示完整代码，退出码 2，不改任何文件。

3. **等用户确认**
   把方案里的运动论点、beat 图、转换后的改动清单（文件、字段、改动前、改动后、影响）和**完整 beats 代码**完整展示给用户。用户明确说「确认执行」之后才执行第 4 步；没有确认就停在方案这一步。

4. **确认后写入**
   ```bash
   python3 scripts/broll_tool.py write --project <工程> --plan <方案.json> --confirm
   ```
   写入只做三件事：更新 `project.json` 的约定字段、写 `beats.user.mjs`、备份和校验。流程：
   - 校验方案哈希：方案文件在生成后被改动或损坏就拒绝写入（退出码 20），要求重新 `plan`。
   - 先跑质量门：有错误就拒绝写入；只有警告可以写，成功后退出码 10。
   - 先备份：`project.json` 备份为 `project.json.bak-YYYYmmdd-HHMMSS`；如果 `beats.user.mjs` 已存在也备份；不存在则回滚信息里记为删除新文件。
   - 原子写：同目录临时文件加 `os.replace`，保留原文件权限。
   - 写完回读校验：`project.json` 是合法 JSON、目标字段与方案一致、本次允许改动之外的字段完全未变（包括 `subtitles`）、`beats.user.mjs` 内容一致且包含 `export default` 与 `beats`、本机有 node 时跑 `node --check`。任意一项失败自动从备份恢复并退出 20。
   - 输出备份路径、每个备份的回滚命令（`cp -p 备份 目标` 或删除新建文件）、校验结果和下一步渲染命令。
   - 检测到 SpaceCut 主 App 正在运行时拒绝写入（退出码 3），因为 App 内存里的工程状态可能覆盖刚写入的字段；请先退出 App，或在确认风险后加 `--force`，或改用 MCP。带参数的 SpaceCut 命令行助手不算主 App 在运行。

5. **检查类不写入**
   `guide`、`status`、`check`、`list-projects` 都只读；`write` 不带 `--confirm` 也不写。`render_broll` 等渲染状态查询用 SpaceCut 自己的命令或 MCP `broll_status`。

## 回滚

写入成功后输出里每一条备份都对应一条可直接执行的命令，例如：

```bash
cp -p "/path/project.json.bak-20261216-013317" "/path/project.json"
rm -f "/path/broll-src/beats.user.mjs"
```

恢复后再运行 `status` 确认字段和渲染状态。没有自动删除备份的命令：备份留在原地由用户决定何时清理。

## 写入目标字段

| layer | project.json 字段 | beats 文件 |
|---|---|---|
| `cover` | `broll.theme`、`broll.refSources` | `broll-src/beats.user.mjs` |
| `overlay` | `overlay.theme`（固定 `overlay`）、`overlay.forms`、`broll.refSources` | `overlay-src/beats.user.mjs` |

- 工程里缺少 `broll` 时按 `BrollSpec` 默认值创建（`visible: true`、`segments: []`、`sfx: true`、`forms: []` 等）。
- 工程里缺少 `overlay` 时按 `overlayDefault` 创建（`theme: "overlay"`、`sfx: false`、`segments: []` 等）。
- `segments`、`file`、`canvasW`、`canvasH`、`visible`、`sfx` 和旧 `forms` 里的其他键不会被本工具改动，由 SpaceCut 渲染时回写。
- `beats.user.mjs` 内容格式与 `Broll.writeBeats` 一致：如果 `beats_code` 里没有 `export default`，写成 `export default { beats: <代码> };` 加换行；否则原样保留。

## 渲染交给 SpaceCut

写入完成后不要在本 Skill 里渲染。让用户用 SpaceCut 渲染：

```bash
/Applications/SpaceCut.app/Contents/MacOS/SpaceCut --render-broll <工程绝对路径>
# 点缀层加 --overlay
```

或者通过 MCP：`render_broll(layer)` 后轮询 `broll_status(layer)`，或先用 `set_broll(beats_js, theme?)` 让 SpaceCut 写入并立刻构建。SpaceCut 渲染前会读 `beats.user.mjs` 重写 `beats.mjs` 外层包装，然后构建、渲染透明 ProRes、转 HEVC 带透明、写回 `project.json` 的 `file`、`segments`、`canvasW`、`canvasH`，并更新源目录里的 `status.json`。

## 数据目录

- 默认 `~/.spacecut-skills/`；可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖。
- 方案文件：`<数据目录>/broll/plans/<工程目录名>-<layer>-<platform>-<时间戳>.json`。
- 拒绝把数据目录放在 Skill 目录内部。运行时数据绝不写进 Skill 目录。

## 方案文件结构

```json
{
  "version": 1,
  "kind": "spacecut-broll-plan",
  "created": "2026-12-16T01:33:09",
  "project": { "dir": "...", "name": "...", "duration": 24.91, "subtitles": 5, "canvas_w": 3420, "canvas_h": 2214 },
  "layer": "cover",
  "platform": "bilibili",
  "platform_name": "哔哩哔哩",
  "theme": "notebook",
  "theme_info": { "name": "笔记本", "paper": "#FFFFFF", "ink": "#1E3A8A", "accent": "#D7263D", "desc": "..." },
  "motion_thesis": { "sentence": "这条视频靠「...」从「...」变成「...」，来证明：...", "metaphor": "...", "from_state": "...", "to_state": "...", "claim": "..." },
  "layout": { "card_w": 1400, "card_h": 783, "top": 220, "canvas_w": 3420, "canvas_h": 2214 },
  "guide_source": "SpaceCut CLI --broll-guide",
  "timeline_source": "SpaceCut 逐字稿",
  "transcript_cues": [ { "start": 2.86, "end": 6.71, "text": "..." } ],
  "busy_intervals": [],
  "allowed_forms": [],
  "beats": [ { "id": "b1", "start_s": 2.9, "end_s": 11.6, "dur_s": 8.7, "job": "钩子", "mover": "...", "change": "...", "motion_kind": "grow", "state_change": true, "mover_span_px": 300, "mover_ratio": 0.214, "text_chars": 20, "element_count": 5, "content_end_s": 7.3, "hold_s": 3.85, "elements": [ ... ] } ],
  "beats_code": "[ ... 完整 JavaScript 数组字面量 ... ]",
  "write_spec": { "layer": "cover", "theme": "notebook", "refSources": [], "forms": [], "beats_file": "broll-src/beats.user.mjs", "beats_code": "[ ... ]", "beats_user_mjs": "export default { beats: [ ... ] };\n" },
  "plan_hash": "sha256..."
}
```

`plan_hash` 是除自身以外全部内容按规范化 JSON 算出的 SHA-256，`write` 会重新计算比对。手工改完 `beats_code` 或 beat 字段后，必须重新 `check`，并重新生成方案或用脚本重算哈希，否则 `write` 会拒绝。稳妥做法是改完重新 `plan`，或者把修改作为新方案重新生成。

## 退出码与错误处理

| 退出码 | 触发场景 |
|---|---|
| 0 | 成功，无警告 |
| 10 | 成功但质量门有警告、写入有运行中警告 |
| 20 | 无字幕、方案没有 beat、质量门错误、哈希不匹配、写入校验失败（已自动回滚） |
| 2 | 参数错误、未知平台或主题、`write` 未带 `--confirm`、方案 JSON 无法解析 |
| 3 | 找不到工程、工程缺 `project.json`、规则文件缺失 |

所有异常在命令行入口统一转成中文错误信息和对应退出码；`--json` 模式下错误也输出为 JSON。

## 安全与限制

- 不保存、不打印密码、cookie、令牌、API Key；方案里只出现字幕文本、运动论点和生成的代码。
- `beats_file` 固定为层对应的 `broll-src/beats.user.mjs` 或 `overlay-src/beats.user.mjs`，不接受方案文件里的任意相对路径。
- `beats_code` 通过 `node --check` 只做语法检查，不执行方案里的代码；材质与图标名约束由质量门静态检查，完整组件校验由 SpaceCut 构建完成。
- 写入验证只在副本工程上做，真实工程必须经用户确认。
