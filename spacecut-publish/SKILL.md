---
name: spacecut-publish
description: 将 SpaceCut 导出的成片内容发布到小红书、抖音、B站和微信视频号。用于准备并校验发布内容包、取得用户明确批准、创建平台草稿、检查与恢复发布进度，以及在用户明确要求时执行最终发布。默认使用 mock 驱动，真实浏览器必须显式指定 ego 驱动。
---

# SpaceCut 发布

本 Skill 负责把一条已导出的 SpaceCut 成片，按同一份经过批准的内容包，发布到小红书、抖音、B站和微信视频号。它把流程拆成内容包校验、用户批准、草稿准备、人工处理与最终发布几个相互隔离的阶段，避免在用户不知情时发布内容。

## 安全边界

- 必须由用户明确要求发布，才可进入发布流程。
- 必须先运行 `prepare`，把完整预览展示给用户，取得用户明确同意后再写入 `approval` 并运行 `run`。已登录、权限已处理都不等于批准。
- 默认驱动是 `mock`。只有用户明确要求操作真实浏览器时，才可显式传 `--driver ego`。
- 最终发布只通过 `confirm-publish` 执行，并且必须提供精确确认短语 `发布 <job-id> <平台列表>`。缺少短语或短语不匹配直接拒绝，不点击任何控件。
- `confirm-publish` 会先对全部目标平台重新 `inspect`，任一平台不满足 `ready`、草稿身份一致、最终控件可见等守卫条件时，全体拒绝，不点击任何平台。
- 不保存密码、cookie、令牌、二维码。登录、扫码、实名、风控验证必须交给用户本人处理。
- 不自动改写用户标题。标题超限时只给出截断建议或阻塞，由用户决定是否修改内容包。
- 证据落盘前会脱敏邮箱、手机号和敏感字段，禁止把账号隐私写入证据文件。

## 运行环境

- Node.js 18 或更高版本，零 npm 依赖，脚本均为 ESM。
- `ffprobe` 可选。存在时读取视频时长、分辨率和编码；不可用时降级为只校验文件大小和扩展名，并在结果中给出降级提示。
- 真实浏览器驱动需要本机可执行的 `ego-browser`。默认按 `EGO_BROWSER_BIN`、固定本机路径、`PATH` 顺序查找。
- 状态目录默认 `~/.spacecut-skills/publish`。可用 `--state-dir` 直接覆盖，或用 `SPACECUT_SKILLS_HOME` 指定后自动追加 `/publish`。运行时数据不写入 Skill 目录。

## 标准流程

1. 准备草稿 JSON，至少包含成片绝对路径、标题、4 到 6 个话题、封面、平台列表、声明和商业内容标记。
2. 运行 `prepare` 校验内容包并生成预览。预览里包含成片信息、各平台标题变体、描述字数、封面状态、声明、平台阻塞、哈希和批准信息示例。
3. 把完整预览展示给用户，等待用户明确同意。
4. 在 `prepare` 生成的内容包中写入 `approval` 字段。`approval.package_sha256` 必须等于预览给出的哈希。`approval` 不参与哈希计算。
5. 运行 `run` 准备各平台草稿。默认 `--driver mock`；用户明确要求真实浏览器时使用 `--driver ego`。
6. 查看 `status`。遇到登录、验证码、封面缺失、上传失败、用户接管或渠道损坏时，按提示处理；需要人工处理后可继续 `resume`，或用 `status --set` 写回人工结果。
7. 需要复核页面状态时运行 `inspect`。`inspect` 只读，不创建草稿，不点击发布。
8. 用户明确要求最终发布时，先确认全部目标平台在任务中为 `ready`，再运行 `confirm-publish` 并提供精确确认短语。
9. 全部平台已发布后，可运行 `cleanup` 退役旧任务并清理过期任务空间。`cleanup` 只标记 `retiredAt`，不删除任务与证据。

## 命令

所有命令入口为 `node scripts/publisher.mjs <命令> [选项]`。

| 命令 | 作用 |
| --- | --- |
| `prepare` | 校验草稿内容包、计算批准哈希、写出不含 approval 的规范内容包并打印预览 |
| `run` | 准备平台草稿、填写信息、提交封面并独立验收；默认 mock 驱动 |
| `status` | 查看任务状态；配合 `--set` 和 `--evidence` 写回人工处理结果 |
| `inspect` | 只读复核任务平台页面状态 |
| `confirm-publish` | 在精确确认短语与全部守卫通过后执行最终发布 |
| `cleanup` | 退役全部已发布且未锁定的旧任务，ego 模式下清理过期任务空间 |

### 常用示例

```bash
# 1. 校验并生成内容包预览
node scripts/publisher.mjs prepare --package draft.json --state-dir ./state --json

# 2. 用户确认预览后，在 prepared 文件中写入 approval 再运行
# approval.package_sha256 必须等于 prepare 返回的 hash
node scripts/publisher.mjs run --package prepared-xxxx.json --state-dir ./state --json

# 3. 查看任务
node scripts/publisher.mjs status --job-id job-20260101-120000-abcd --state-dir ./state

# 4. 只读复核
node scripts/publisher.mjs inspect --job-id job-20260101-120000-abcd --state-dir ./state --json

# 5. 用户明确要求最终发布
node scripts/publisher.mjs confirm-publish --job-id job-20260101-120000-abcd \
  --platforms xiaohongshu,douyin \
  --confirm "发布 job-20260101-120000-abcd xiaohongshu,douyin" \
  --state-dir ./state --json

# 6. 清理旧任务
node scripts/publisher.mjs cleanup --state-dir ./state --json
```

## 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 所选平台全部就绪或已发布；列表与清理命令正常完成 |
| `10` | 部分就绪或需要人工处理 |
| `20` | 全部未就绪、全部未确认或发生全局中止；最终发布被守卫拒绝也使用此码 |
| `2` | 参数、内容包校验或批准错误 |
| `3` | 运行失败、IO 错误或 ego 启动失败 |

`run` 与 `confirm-publish` 按所选平台的状态计算退出码。`status --job-id` 与 `inspect` 同理。任务存在全局中止时返回 `20`。`prepare` 按所选平台在内容包层面是否就绪返回 `0`、`10` 或 `20`。

## 平台

支持四个平台，平台 ID 与中文名如下：

| 平台 ID | 中文名 |
| --- | --- |
| `xiaohongshu` | 小红书 |
| `douyin` | 抖音 |
| `bilibili` | B站 |
| `wechat-channels` | 微信视频号 |

每个平台有独立的标题上限、封面画幅、声明要求和最终控件文案。详细规则见各平台手册。

## 平台隔离与恢复

- 各平台状态相互独立。平台阻塞只冻结该平台，其他平台继续。
- 只有两种全局中止会停止整个任务：用户在浏览器接管页面（`user_handoff`），以及共享输入通道损坏（`input_channel_broken`）。
- 同任务恢复会先 `check` 页面：已完成上传且页面可确认时复用上传，未完成时重传；填写、封面、验收按已完成步骤逐级复用。
- 已 `ready` 的平台在同任务恢复时只做 `inspect` 复核，不重新创建草稿。
- 新任务遇到同一内容包的已就绪草稿时必须显式使用 `--operation repost`。已发布平台永不重跑。
- 发布结果未确认时标记 `unconfirmed`，不再次点击最终控件。

## 任务锁与状态目录

- 锁目录：`<state-dir>/locks`。任务级锁阻止同一任务并发；平台级锁阻止不同任务同时操作同一平台。
- 锁文件记录 `pid`、令牌和时间戳。进程不存在、锁文件无效或超过 TTL 时视为陈旧锁，通过隔离重命名后接管。TTL 默认 6 小时，可用 `SPACECUT_PUBLISH_LOCK_TTL_MS` 覆盖。
- 任务目录：`<state-dir>/jobs/<job-id>/job.json`，证据目录：`<state-dir>/jobs/<job-id>/evidence/`。
- `prepare` 默认写到 `<state-dir>/prepared/<文件名>-<哈希前 8 位>.json`，也可用 `--out` 指定。
- 所有状态与证据写入均为原子写入。

## 文档索引

- `references/content-package.md`：内容包字段、校验规则、哈希与批准闸门、预览与 `--project` 用法
- `references/recovery.md`：平台状态机、阶段调度、锁、人工写回、恢复与清理规则
- `references/ego-driver.md`：真实浏览器驱动的脚本协议、任务空间复用、超时与失败处理
- `references/platform-xiaohongshu.md`：小红书契约手册
- `references/platform-douyin.md`：抖音契约手册
- `references/platform-bilibili.md`：B站契约手册
- `references/platform-wechat-channels.md`：微信视频号契约手册

## 已知限制

- 平台页面随时可能改版。平台契约中的入口地址、选择器和按钮文案只是定位提示，尚未在真实平台页面上逐一验证，实际运行时以当前页面 DOM 和截图为准。
- 真实浏览器驱动不会绕过登录、扫码、实名或风控验证，遇到这些情况必须停止并交给用户处理。
- 平台是否接受某个封面画幅、标题长度或声明，最终以平台页面提示为准。
