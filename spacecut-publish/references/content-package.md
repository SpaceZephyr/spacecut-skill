# 内容包与批准闸门

内容包是本 Skill 唯一的内容输入。`prepare` 读取草稿、校验、规范化并计算批准哈希；`run` 只接受带有效 `approval` 的内容包。发布过程不会从文件名、页面标题或已有草稿推断内容。

## 草稿字段

顶层只允许以下字段。出现未知字段会导致校验失败。

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `video` | 字符串 | 是 | 成片绝对路径。扩展名支持 `.mp4`、`.mov`、`.m4v`、`.gif`。文件必须存在、可读且大小大于 0 |
| `title` | 字符串 | 是 | 非空标题。不会自动改写，超限只给建议或阻塞 |
| `description` | 字符串 | 否 | 缺省或 `null` 视为空字符串。字数按可见字符计算，空白不计 |
| `topics` | 字符串数组 | 是 | 数量 4 到 6 个；每项非空；去首尾空白后不得重复 |
| `covers` | 对象 | 是 | 键只能是 `3x4`、`4x3`、`16x9`，值为封面绝对路径。格式支持 PNG 与 JPEG，比例偏差不得超过 2% |
| `platforms` | 字符串数组 | 是 | 非空，且每项必须是有效平台 ID。重复项按首次出现去重 |
| `declarations` | 对象 | 是 | 至少包含一项声明。每项必须有 `basis` 非空字符串，以及布尔值或非空字符串的 `value` |
| `commercial` | 字符串 | 是 | 只能是 `none`、`reported`、`unreported` |
| `approval` | 对象 | `run` 时必填 | 批准信息，不参与哈希计算 |

### 声明依据

`declarations` 中的每项都必须显式提供 `basis`。缺失依据会直接报错，不允许根据内容自行推断。示例：

```json
{
  "declarations": {
    "original": { "value": true, "basis": "素材由本人拍摄并剪辑" },
    "ai_generated": { "value": false, "basis": "未使用生成式人工智能生成内容" }
  }
}
```

平台契约要求 `original` 声明为必填。缺少该声明只阻塞对应平台，不阻塞整个内容包。

### 商业内容

- `none`：无商业内容。
- `reported`：有商业内容且已在平台完成相关声明。
- `unreported`：有商业内容但尚未声明。校验通过，但会给出警告，发布前不得跳过平台声明步骤。

## 校验规则

### 视频

- 必须是绝对路径，扩展名必须在允许列表内。
- 必须存在、可读、大小大于 0。
- 计算文件大小和 SHA-256，并记录到内容包结果与任务中。
- 优先调用 `ffprobe` 读取时长、分辨率与编码。`ffprobe` 不可用时降级为只校验文件大小与扩展名，并产生降级警告。
- 如果 `ffprobe` 可用但执行失败，校验失败。

### 标题

不同平台使用不同标题规则：

- 小红书：加权长度上限 20。ASCII 字符权重 0.5，其他 Unicode 字符权重 1。超出时产生 `title_over_limit` 平台阻塞，并给出截断建议，但不改写原标题。
- 抖音：字符数提示上限 30。
- B站：字符数提示上限 80。
- 微信视频号：字符数提示上限 16。

除小红书外，其他平台标题超限只给出警告和截断建议，不阻塞平台。展示与填写时始终使用用户原标题，不静默截断。

### 描述

描述字数按可见字符统计，空白、控制字符与格式字符不计。超过平台提示上限时给出警告，不阻塞。

### 话题

- 总数量必须在 4 到 6 之间。
- 每项去首尾空白后保存。
- 重复话题会导致校验失败。
- 话题需要从平台候选列表点选，候选不唯一时停止并交给用户。

### 封面

- 只接受 `3x4`、`4x3`、`16x9` 三个画幅键。
- 路径必须是绝对路径。
- 文件必须是可解析的 PNG 或 JPEG。
- 声明画幅与实际宽高比例偏差不得超过 2%。例如声明 `3x4` 时，300x397 通过，300x390 失败。
- 缺失文件、不可读、空文件或比例不符会记录具体原因。

平台按契约中的 `coverRatios` 顺序选择第一个可用封面：

| 平台 | 封面画幅顺序 |
| --- | --- |
| 小红书 | `3x4` |
| 抖音 | `3x4` 优先，其次 `4x3` |
| B站 | `4x3` |
| 微信视频号 | `3x4` 优先，其次 `4x3` |

某个平台没有可用封面时，只阻塞该平台，产生 `cover_missing`。其他不依赖该画幅的平台继续。

### 平台阻塞与警告

内容包校验通过后，仍会按平台产生阻塞项。平台阻塞只冻结该平台：

- `title_over_limit`：仅小红书加权标题超限。
- `cover_missing`：该平台所需画幅全部不可用。
- `declaration_missing`：缺少该平台要求的声明，当前为 `original`。

警告不阻塞，包括：`ffprobe` 降级、非小红书标题超过提示上限、描述超过提示上限、商业内容为 `unreported`。

## 规范化与批准哈希

`prepare` 会生成规范化内容包，并写出到 `--out` 指定路径或 `<state-dir>/prepared/<文件名>-<哈希前 8 位>.json`。规范化规则：

- 固定字段：`video`、`title`、`description`、`topics`、`covers`、`platforms`、`declarations`、`commercial`。
- `description` 缺省或 `null` 规范为 `""`。
- `topics` 每项去首尾空白。
- `platforms` 去重并保持首次出现顺序。
- `covers` 只保留提供且为绝对路径的画幅键。
- 声明保留全部附加字段，`basis` 与字符串 `value` 去首尾空白。
- `approval` 不写入 `prepare` 输出，也不参与哈希。

哈希计算方式：对去掉 `approval` 后的规范化对象按键排序，使用无多余空白的规范 JSON 进行 SHA-256，输出 64 位十六进制字符串。

## 批准闸门

`run` 使用 `requireApproval` 校验内容包：

- 缺少 `approval` 或缺少 `approval.package_sha256`：抛出 `ApprovalError`，错误码 `approval_missing`，退出码 2。
- `approval.package_sha256` 与当前规范化内容包哈希不一致：错误码 `approval_mismatch`，退出码 2。
- 批准字段的其他附加内容不参与哈希，可包含 `approved_at`、`note` 等说明。

标准流程：

1. `prepare` 生成预览和哈希。
2. 将预览完整展示给用户，取得明确同意。
3. 在生成的 content package 中加入：

```json
{
  "approval": {
    "package_sha256": "<prepare 返回的 hash>",
    "approved_at": "<取得同意的时间>",
    "note": "用户已明确同意发布本次内容"
  }
}
```

4. 运行 `run`。内容一旦修改，哈希变化，必须重新 `prepare` 并向用户重新确认。

`approval` 需要写入 `prepare` 生成的内容包文件，不能只写回草稿。`prepare` 输出中已包含全部规范化字段。

## 预览输出

人可读预览包含：

- 成片路径、文件名、时长、分辨率、大小、SHA-256 与探测方式
- 目标平台
- 标题及各平台标题变体、截断建议
- 描述可见字数
- 话题列表
- 三个画幅的封面状态与比例偏差
- 声明键、值与依据
- 商业内容状态
- 内容包哈希与批准状态
- 各平台内容包层面的就绪或阻塞原因
- 提示与警告
- 批准信息写入示例

`prepare --json` 会同时返回 `normalized`、`hash`、`preparedPath`、`video`、`covers`、`titleVariants`、`descriptionChars`、`platforms`、`warnings` 与 `preview`。

## 使用工程定位成片与封面

`prepare --project <工程目录>` 可根据 SpaceCut 工程名查找导出的成片与封面。规则：

- 工程目录必须存在且包含 `project.json`。
- 工程名取目录名，去掉 `.srproj` 后缀。
- 查找目录：`~/Documents/SpaceCut` 与 `<工程目录>/exports`。
- 成片候选：`<目录>/<工程名>/<工程名>.mp4`、`<目录>/<工程名>.mp4`。找不到时在同样目录内按最近修改时间查找名称匹配的 `.mp4`。
- 封面候选：`<目录>/<工程名>-封面.jpg`、`<目录>/<工程名>/<工程名>-封面.jpg`。
- 草稿中 `video` 为空或 `@project` 时自动填入成片路径。
- 草稿中 `covers` 的 `@project-cover` 占位会替换为导出封面路径。
- 草稿未提供任何封面时，自动解析导出封面的画幅并写入对应 `covers` 键；封面比例不符合任何画幅时直接报错，需手动提供封面。
- 已显式提供的成片或封面路径不会被覆盖。

## 示例草稿

```json
{
  "video": "/Users/example/Documents/SpaceCut/demo/demo.mp4",
  "title": "三条剪辑习惯让成片更干净",
  "description": "本期分享三个可复用的剪辑习惯。\n欢迎在评论区补充你的做法。",
  "topics": ["效率工具", "录屏剪辑", "开源软件", "工作流"],
  "covers": {
    "3x4": "/Users/example/covers/demo-3x4.png",
    "4x3": "/Users/example/covers/demo-4x3.png",
    "16x9": "/Users/example/covers/demo-16x9.png"
  },
  "platforms": ["xiaohongshu", "douyin", "bilibili", "wechat-channels"],
  "declarations": {
    "original": { "value": true, "basis": "素材由本人拍摄并剪辑" },
    "ai_generated": { "value": false, "basis": "未使用生成式人工智能生成内容" }
  },
  "commercial": "none"
}
```
