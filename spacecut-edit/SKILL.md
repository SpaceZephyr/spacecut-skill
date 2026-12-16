---
name: spacecut-edit
description: SpaceCut 剪辑（spacecut-edit）：在对话里识别 SpaceCut 工程里的停顿、语气词、卡顿、逐字重复、残句和整句重复，按删前保后和风险分层生成剪切方案，用户确认后写入 project.json 的 cuts 与 autoCuts，并支持恢复自动剪记录。当用户说「剪一下这条 SpaceCut 工程」「删掉口误」「去掉语气词和停顿」「处理重复和残句」「把剪切写进工程」「恢复刚才剪掉的那段」时使用。
---

# SpaceCut 剪辑

在对话里改 SpaceCut 工程里的剪切：读出当前剪切配置，从词级时间识别可删除的停顿、语气词、卡顿、逐字重复、残句和整句重复，套用删前保后与风险分层生成改动方案，用户明确确认后写入 `project.json` 的 `cuts` 和 `autoCuts`，并支持把自动剪记录恢复。

本 Skill 只读写工程文件（`project.json`、`autocut/analysis.json`），不改 SpaceCut 源码和 App 资源。不会用 ffmpeg 直接剪出成片：剪切写进工程，导出交给 SpaceCut。

## 重要：写入前必须确认

所有会改文件的动作都要走下面五步，缺一不可：

1. 先定位：列出候选工程目录，让用户明确指定改哪一个。不要猜，不要默认选第一个。可用命令：
   `python3 scripts/edit_tool.py projects`
   也可以用环境变量 `SPACECUT_ROOT` 或 `--root` 指定工程根目录。
2. 先读后改：读出当前剪切配置，生成改动方案，逐条列出「文件、字段、改动前、改动后、影响」。可用命令：
   `python3 scripts/edit_tool.py status --project <工程>`
   `python3 scripts/edit_tool.py candidates --project <工程>`
   `python3 scripts/edit_tool.py plan --project <工程>`
3. 等确认：把方案给用户看，用户明确说「确认执行」之后才写。没有确认就停在方案这一步。方案文件会保存到数据目录，方案编号与出方案时的 `project.json` 内容绑定。
4. 写入：先备份（文件名带时间戳），原子写，写完重新读回校验（JSON 合法、剪切区间已排序合并、成片时长重算一致），并告诉用户备份路径和回滚方法。命令：
   `python3 scripts/edit_tool.py apply --project <工程> --plan <方案文件> --confirm`
   方案里有高风险删除时，必须逐条复核，用户明确同意后加 `--allow-high-risk`，否则拒绝写入。
5. 只读检查不改工程文件：`projects`、`status`、`candidates`、不带 `--confirm` 的 `plan` / `apply` / `restore` 都不碰 `project.json`。`candidates` 和 `plan` 生成的候选、方案 JSON 属于运行时数据，只写到数据目录。

命令行层面：`apply`、`restore` 没有 `--confirm` 时只输出方案并以退出码 `2` 结束；高风险删除没有 `--allow-high-risk` 时同样只输出高风险清单并以退出码 `2` 结束。

## 快速开始

先列出候选工程，让用户指定：

```bash
python3 scripts/edit_tool.py projects
```

对选定的工程做只读检查与候选识别：

```bash
python3 scripts/edit_tool.py status --project <工程目录>
python3 scripts/edit_tool.py candidates --project <工程目录>
```

生成方案（只写方案文件，不碰工程）：

```bash
python3 scripts/edit_tool.py plan --project <工程目录>
python3 scripts/edit_tool.py plan --project <工程目录> --only low --kinds silence,filler
python3 scripts/edit_tool.py plan --project <工程目录> --out <方案文件.json>
```

把方案给用户确认后执行：

```bash
python3 scripts/edit_tool.py apply --project <工程目录> --plan <方案文件.json> --confirm
python3 scripts/edit_tool.py apply --project <工程目录> --plan <方案文件.json> --confirm --allow-high-risk
```

恢复自动剪记录（先看方案，确认后写入）：

```bash
python3 scripts/edit_tool.py restore --project <工程目录> --ids c12,s30
python3 scripts/edit_tool.py restore --project <工程目录> --ids c12,s30 --confirm
python3 scripts/edit_tool.py restore --project <工程目录> --all --confirm
```

所有只读和写入命令都支持 `--json`，便于在对话里读回结构化结果。

## 子命令

| 子命令 | 做什么 | 是否写工程 |
|---|---|---|
| `projects` | 列出候选工程目录、名称、剪切段数、成片时长、是否有逐字稿 | 否 |
| `status` | 当前剪切、倍速、剪后时长、成片时长、自动剪记录统计、字幕是否自动重排、逐字稿概况 | 否 |
| `candidates` | 从词级时间识别删除候选，输出中文审核表和候选 JSON | 否 |
| `plan` | 套用删前保后和风险分层，生成剪切方案文件，列出逐条改动方案 | 否 |
| `apply` | 按方案写入 `project.json`，需要 `--confirm`，高风险需要 `--allow-high-risk` | 是 |
| `restore` | 把自动剪记录标成已恢复并从 `cuts` 减去对应区间，需要 `--confirm` | 是 |

常用参数：

- `--only low|high`：只保留低风险或高风险候选。
- `--kinds`：按候选类型筛选，逗号分隔，候选类型有 `silence`、`filler`、`filler_run`、`stutter`、`dup_phrase`、`truncated`、`rephrase`；也接受 SpaceCut 的 `kind`：`repeat`、`slip`。
- `--keep-first`：删后保前。只有用户明确说前面更顺时才用，默认一律删前保后。
- `--out`：方案或候选 JSON 的输出路径。
- `--data-dir`：数据目录，也可用环境变量 `SPACECUT_SKILLS_HOME` 指定。
- `--rules`：自定义规则文件，默认 `scripts/rules/detect_rules.json`。
- `--force`：SpaceCut 主 App 正在运行时仍强制写入。只在用户明确同意、并了解可能被 App 覆盖时使用。

## 识别哪些删除候选

完整规则见 `references/删除检测规则.md`，方法见 `references/删前保后.md` 和 `references/删除风险分层.md`，阈值在 `scripts/rules/detect_rules.json`。

在 `autocut/analysis.json` 的词级时间上逐类扫描，每条候选记 `start`、`end`、`type`、`text`、`risk`、`keep_ref`、`reason`：

1. 静音段：相邻词间隔达到阈值（默认 0.2 秒）算可压缩停顿，两端留气口，删停顿不删话；开头和结尾的过长停顿也会列出。
2. 语气词和填充词：嗯、啊、呃、这个、那个、就是说、然后就这类无信息填充。「这个」「那个」只有在后面有停顿、标点、换段或另一个语气词时才算填充，避免误删「这个工具」里的实指。
3. 连续语气词：多个语气词连在一起，整串算一处，保留后面第一个实词。
4. 卡顿和结巴：同一个字或词的即时重复，删前面重复，保最后一次。「看看」「研究研究」这类正常叠词在规则文件里有白名单。
5. 句内逐字重复：后半是前半的逐字延续，只删前面重复片段，不删整句；前句是后句逐字开头时归这一类。
6. 残句：说了一半就重起，删残句保后面完整版。整句级，高风险。
7. 重说纠正和整句重复：整句说完又说一遍，删前句保后句。开头相同但结尾语义分叉的不算重复，两句都保留，只在候选审核表里列出说明。

两条铁律：

- 删前保后，优先级最高。后说的通常更完整，删前面的口误、残句、重复的第一次；句内重复只删重复片段，不删整句。只有用户明确说前面更顺时，才用 `--keep-first` 删后保前。
- 删字安全，删意思危险。低风险（静音、逐字子集重复、不超过 3 个字的纯卡壳或语气词）可以批量；高风险（整句删除、开头撞结尾岔的相近句、达到长度阈值的长片段重复）必须逐条复核。

## SpaceCut 工程事实

已核对 SpaceCut 源码 `Sources/SpaceCut/Model/Project.swift` 和 `Services/MCP.swift`。所有时间都是源时间（秒）：

- `duration`：录制总时长。
- `cuts`：剪掉的区间，已合并、已排序。SpaceCut 读入时会 normalize：夹到 0 到 `duration`，丢掉长度不超过 0.001 的区间，合并重叠或间隔不超过 0.001 的区间；剪完剩余不足 0.2 秒时会整段清空 `cuts`。本 Skill 写入前按同样规则计算，如果会导致清空 `cuts` 则拒绝写入。
- `splits`：分割点，只影响时间轴片段划分，不删内容。落在剪切区间里的分割点会在写入时移除，与 SpaceCut 自身行为一致。
- `speed`：全局倍速，0.25 到 4。剪后时长等于保留区间长度之和，成片时长等于剪后时长除以 `speed`。
- `autoCuts`：自动剪记录数组，每项 `{id, kind, ranges, text, reason, applied}`。`kind` 取值：`silence` 停顿、`repeat` 重复、`slip` 口误、`filler` 语气词、`noise` 杂音、`other` 多余。`applied` 为 `false` 表示已恢复。本 Skill 新增记录按 `c` 或 `s` 续号，不与已有编号冲突。
- `subtitles.fromWords`：字幕由自动剪逐字稿生成时 `true`，剪切变化时跟着重排；手动改过字幕后变成 `false`，不再自动覆盖。方案、审核表和写入结果都会提示：手动改过字幕的工程，加剪切后字幕不会自动重排，需要重新对齐或重新生成字幕。本 Skill 不修改 `subtitles`。
- `autocut/analysis.json`：`{version, duration, phrases:[{id, start, end, words:[{t, text, p}]}], energy, threshold}`。已用真实工程核对：`words[].t` 是该词的开始时间（不是中心时间），`words[].p` 是紧跟在词后面的标点。非末词的结束时间按字数估算并夹在下一个词开始时间之前，短语末词取 `phrases[].end`。

SpaceCut 的 MCP 工具（`cut`、`auto_cut_analyze`、`apply_auto_cut`、`restore_cut`、`get_auto_cut`、`set_speed`）本机默认没有注册，本 Skill 不依赖 MCP，直接读写工程文件即可工作。剪切写进工程后，导出由用户在 SpaceCut 里完成，或用 SpaceCut 已有 CLI / MCP 的导出能力，本 Skill 不导出成片。

SpaceCut App 每秒轮询 `project.json`。检测到 SpaceCut 主 App 正在运行时，`apply` 和 `restore` 会拒绝直接写入（退出码 3），提示先退出 App 或明确同意后加 `--force`。带 `--frame`、`--export`、`--mcp`、`--transcribe` 参数的 SpaceCut 命令行助手不算主 App 在运行。

## 写入行为

- 备份：写入前复制为 `project.json.bak-YYYYMMDD-HHMMSS`，同秒冲突追加序号。
- 原子写：同目录临时文件加 `os.replace`，写坏不会留下半个 `project.json`。
- 回读校验：重新读取 `project.json`，检查 JSON 合法、`cuts` 排序合并且与方案一致、`duration` 和 `speed` 未被改动、`autoCuts` 已追加、`splits` 不落在剪切内、成片时长重算与方案一致。校验失败自动从备份恢复并返回退出码 20。
- 幂等：同一方案重复 `apply` 会识别为已应用，不再备份、不再写入、不重复追加 `autoCuts`，返回退出码 0。
- 过期方案：`project.json` 在出方案后发生变化时拒绝写入（退出码 2），需要重新出方案。
- 回滚：输出备份路径和回滚命令，形如 `cp "<备份>" "<project.json>"`。
- 只改 `cuts`、`autoCuts`、必要的 `splits`；其余字段原样保留。

字段细节与方案文件结构见 `references/写入字段说明.md`。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功，无警告 |
| 10 | 成功但有警告，例如手动字幕不会自动重排、加 `--force` 在 App 运行时写入 |
| 20 | 有必须修的问题，例如写入后校验失败已回滚、工程文件损坏、写入会导致清空全部 `cuts` |
| 2 | 参数或输入错误，或缺少 `--confirm`、`--allow-high-risk`、方案过期或与工程不匹配 |
| 3 | 环境不满足，例如找不到工程、缺少 `autocut/analysis.json`、SpaceCut 主 App 正在运行 |

## 数据目录与文件结构

```
spacecut-edit/
├── SKILL.md
├── scripts/
│   ├── edit_tool.py
│   ├── ed_model.py
│   ├── ed_detect.py
│   ├── ed_plan.py
│   ├── ed_apply.py
│   └── rules/detect_rules.json
├── references/
│   ├── 删前保后.md
│   ├── 删除检测规则.md
│   ├── 删除风险分层.md
│   └── 写入字段说明.md
└── tests/
```

- 用户数据目录默认 `~/.spacecut-skills/`，可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖；不允许把数据目录放在 Skill 目录里。
- 运行时的方案与候选 JSON 写到数据目录下的 `spacecut-edit/out/`；绝不往 Skill 目录写运行时数据。
- 不保存、不打印任何密码、cookie、令牌。
- 环境要求：Python 3.10 以上，只用标准库，不需要 ffmpeg 或 SpaceCut App。

## 测试

```bash
cd spacecut-edit && python3 -m unittest discover -s tests
```

单元测试使用合成词级数据，不依赖真实工程和 SpaceCut App。测试写入时只操作临时目录；对真实工程只做只读检查，任何写入验证都在工程副本上进行。

## 限制

- 候选识别基于词级时间和字数估算，不读音频能量，停顿边界是估算值；转写错字会影响重复和残句判断，所以高风险项必须人工复核。
- 叠词白名单和语气词表在 `scripts/rules/detect_rules.json` 里，可按用户习惯调整。
- 不修改 `splits` 以外的画面特效条、B-roll、字幕内容；不导出成片。
- 手动改过字幕（`fromWords=false`）的工程只提示重新对齐字幕，不自动重排。
