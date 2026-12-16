# 写入字段、备份与校验

写入只碰 `project.json` 的 `cover` 字段。SpaceCut 的封面每次现画，工程里只存取哪一帧和哪些字。

## `cover` 字段

```text
cover: { time, image, ratio, template, texts: [CoverText], shade, border }
```

| 字段 | 类型 | 范围与含义 |
|---|---|---|
| time | 数字 | 源时间，秒，不能小于 0，不能超过工程总时长；允许落在剪掉的区间，封面仍能取到这一帧，抓帧预览会吸附到剪切点 |
| image | 字符串 | 留空表示用工程帧画面；非空时是工程里的相对路径，不能是绝对路径或含 `..` |
| ratio | 数字 | 0.2 到 5，必须与 `canvas.aspect` 算出的画布比例一致（误差不超过 0.005） |
| template | 字符串 | 20 个模板 id 之一，或空字符串 |
| texts | 数组 | 字块列表；超过 4 块提醒，超过 8 块必须修 |
| shade | 字符串 | 空、`top`、`bottom`、`all`；分别表示不压暗、压暗顶部、压暗底部、整体压暗 |
| border | 字符串 | 空或 `#RRGGBB` 四周边框颜色 |

## `CoverText` 字段

| 字段 | 类型 | 范围与含义 |
|---|---|---|
| id | 字符串 | `t` 加 6 位小写十六进制，例如 `t1a2b3c`；同封面内不能重复 |
| slot | 整数 | 本 Skill 新增的字块从 100 起；主标题 100，副标题 101 |
| edited | 布尔 | 字块文案是否已经确认；方案里为 true |
| text | 字符串 | 非空，可含换行，建议最多 3 行；主标题 6 到 14 字，副标题不超过 22 字 |
| font | 字符串 | 8 个字体 id 之一：hei、smiley、butter、happy、brush、song、script、mono |
| size | 数字 | 0.02 到 1，占画布短边的比例；小于 0.045 会提醒偏小 |
| maxW | 数字 | 0.05 到 2，最宽占画布宽度的比例；超过自动缩小字号，超过 0.9 会提醒可能贴边 |
| cx | 数字 | -0.5 到 1.5，画布横向锚点比例，左上角原点；超出 0 到 1 会提醒可能被裁 |
| cy | 数字 | -0.5 到 1.5，画布纵向锚点比例；`align` 决定 `cx` 是左边、中间还是右边 |
| align | 字符串 | `center`、`left`、`right` |
| angle | 数字 | -180 到 180，旋转角度；超过 30 度绝对值会提醒阅读吃力 |
| spacing | 数字 | -0.3 到 1，字距或竖排行距偏移 |
| vertical | 布尔 | 是否竖排 |
| style | 对象 | 见下面的 `CoverStyle` |

## `CoverStyle` 字段

| 字段 | 类型 | 规则 |
|---|---|---|
| color | 颜色 | 必填，`#RRGGBB` |
| color2 | 颜色 | 空或 `#RRGGBB`，非空表示从上到下渐变到该色 |
| stroke | 颜色 | 空或 `#RRGGBB`，文字描边色 |
| strokeW | 数字 | 0 到 1，描边宽度，以字号为单位 |
| outer | 颜色 | 空或 `#RRGGBB`，描边外再套一圈的颜色 |
| outerW | 数字 | 0 到 1 |
| depth | 颜色 | 空或 `#RRGGBB`，立体的厚度颜色 |
| depthX | 数字 | -1 到 1，立体横向偏移 |
| depthY | 数字 | -1 到 1，立体纵向偏移 |
| shadow | 数字 | 0 到 1，柔和阴影深浅 |
| glow | 颜色 | 空或 `#RRGGBB`，发光色 |
| plate | 字符串 | 空、`box`、`round`、`skew`、`marker`、`tape` |
| plateColor | 颜色 | 空或 `#RRGGBB`，底色块颜色 |

方案里的每块字都会把这 13 个样式字段写全，避免读回时落到默认值。

## 方案文件结构

`plan` 写出的 JSON 有这些顶层字段：`schema`（`spacecut-cover-plan/1`）、`generated_at`、`project`、`platform`、`copy`、`design`、`ratio_adjustment`、`cover`、`changes`、`preview`、`issues`、`status`、`apply`。

- `cover` 是准备写入的完整规格，可以手动改文案、字号、位置之后再 `apply`。
- `changes` 每条包含 `file`、`field`、`before`、`after`、`impact`，对应人看的改动清单。
- `project.context_sha256` 是工程除 `cover` 之外内容的指纹。`apply` 会重新计算，如果出方案后工程的画布、时长、剪切、倍速等变了，会拒绝写入并要求重新 `plan`。
- `apply` 还会重新校验 `cover` 的字段范围和主标题、副标题字数，手改方案绕过检查也会被拦下。

## 幂等规则

`apply` 写 `cover.texts` 时按 `slot` 和文案匹配已有字块：同 `slot` 同文案复用已有 `id`，所以重复应用同一份方案不会新增重复块，`project.json` 内容保持一致。方案里没有的旧字块不会保留在封面上，旧配置在备份里。

## 写入与校验流程

1. 校验方案与工程的目录一致、`context_sha256` 一致、`cover` 字段全部合法、文案字数合法。任何必须修的问题都以退出码 20 结束，不备份、不写文件。
2. 没有 `--confirm`：只输出改动清单和待确认提示，退出码 2，不备份也不写文件。
3. SpaceCut 主 App 正在运行且没有 `--force`：拒绝写入，退出码 3，不备份也不写文件。带参数的 SpaceCut 命令行助手不算主 App 在运行。
4. 有 `--confirm`：把原 `project.json` 原样复制到 `<数据目录>/backups/<工程目录名>/project-<时间戳>.json`。
5. 在同一目录写临时文件并 `fsync`，再 `os.replace` 原子替换 `project.json`，权限沿用原文件。
6. 重新读回 `project.json`，检查 JSON 合法、`cover` 与方案一致、cover 以外字段未变、字段范围合法。任何一项失败就自动用备份还原，退出码 20。
7. 成功时打印备份路径、回滚命令和改动用到的备份提示；有提醒时退出码 10，否则 0。

## 回滚

两种方式：

```bash
python3 scripts/cover_tool.py rollback --project <工程.srproj> --backup <备份文件> --confirm
```

或直接把备份文件复制回 `<工程.srproj>/project.json`。

`rollback` 同样要求 `--confirm`。执行前会校验备份是合法 SpaceCut 工程 JSON，备份里的 `cover` 若存在也要通过字段校验；写入前先把当前状态另存为 `pre-rollback-<时间戳>.json`，写入后读回校验，失败则还原回滚前状态。

## 退出码

- 0：成功。
- 10：成功，但有提醒（例如画布与平台比例不一致已换算、封面 `time` 在剪切区间、字号偏小）。
- 20：有必须修的问题，或方案与工程不匹配。
- 2：参数或输入错误（缺参数、平台或比例不支持、工程不存在、方案或图片文件不存在或格式不对），或 `apply` / `rollback` 未带 `--confirm` 停在方案阶段。
- 3：环境不满足（找不到 swiftc、编译或运行探针失败、找不到 SpaceCut 可执行文件或抓帧失败、SpaceCut 主 App 正在运行且未加 `--force`）。
