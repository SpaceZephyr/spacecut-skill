# 状态机、锁与恢复

本 Skill 把每个平台当作独立的状态机运行。一个平台失败或需要人工处理时，其他平台继续；只有用户接管浏览器和输入通道损坏会停止整个任务。

## 平台状态

平台状态保存在 `job.json` 的 `platforms.<platform>.state`。

| 状态 | 含义 |
| --- | --- |
| `pending` | 尚未开始 |
| `checking` | 正在检查登录、上传入口和已有草稿 |
| `uploading` | 正在上传原视频 |
| `prefilling` | 正在串行填写标题、描述和话题 |
| `cover` | 正在提交封面并等待保存 |
| `verifying` | 正在独立验收草稿 |
| `ready` | 草稿已就绪，等待用户要求最终发布 |
| `published` | 已发布且有可验证证据 |
| `blocked` | 平台阻塞，需要 Agent 或用户处理 |
| `needs_user` | 需要用户操作，例如登录或验证码 |
| `failed` | 步骤失败，可恢复重试 |
| `unconfirmed` | 已点击最终控件但发布结果未确认 |

成功状态只有 `ready` 和 `published`。异常状态为 `blocked`、`needs_user`、`failed`、`unconfirmed`。

## 任务状态

`job.status` 由平台状态计算：

- 存在 `job.abort`：`aborted`
- 所选平台全部为 `published`：`published`
- 所选平台全部为 `ready` 或 `published`：`complete`
- 至少一个平台为 `ready` 或 `published`：`partial`
- 其他：`blocked`

## run 的阶段调度

`run` 的步骤顺序为 `check`、`upload`、`prefill`、`cover`、`verify`。

1. 先处理包级阻塞与平台锁。内容包阻塞或平台锁被占用的平台直接标记 `blocked`，其余平台继续。
2. 已 `ready` 的平台只执行只读 `inspect` 复核，不创建草稿。复核通过增加 `attempts.inspect`；复核失败则标记 `blocked`，错误码 `existing_draft_unverified` 或驱动返回的具体阻塞，不会重新创建草稿。
3. 对其余平台先并行执行 `check`，并行上限 5。
4. `check` 成功后根据页面证据修复已完成步骤，决定哪些步骤可以复用。
5. 并行 `upload`，最多 5 个平台同时上传。
6. 串行 `prefill`。填写阶段涉及共享输入通道，一次只处理一个平台。全局中止 `input_channel_broken` 在此阶段发现时立即停止整个任务。
7. 串行 `cover`，逐平台提交封面并等待保存回执。
8. 并行 `verify`，最多 5 个平台同时验收。
9. 汇总任务状态与退出码。

每个步骤在状态切换前写入 `attempts.<step>`，驱动结果落盘为证据后再更新平台状态。

## 平台隔离与全局中止

非全局阻塞只冻结对应平台，其他平台继续执行。例如：

- 某平台未登录：该平台 `needs_user`，其他平台继续。
- 某平台上传失败：该平台 `failed`，其他平台继续。
- 某平台缺少封面：该平台 `blocked`，其他平台继续。
- 某平台被其他任务锁定：该平台 `blocked`，其他平台继续。

只有以下两种 blocker 会触发全局中止并写入 `job.abort`：

- `user_handoff`：用户在浏览器中接管页面，任务暂停。
- `input_channel_broken`：共享输入通道损坏，无法安全继续填写。

全局中止后，已经 `ready` 的平台不回退。恢复时先清除 `job.abort`，再继续检查和处理未完成平台。

## 恢复规则

### 操作类型

`run` 的 `--operation` 支持 `new`、`resume`、`repost`。省略时，任务已存在按 `resume` 处理，否则按 `new` 处理。

- `new`：创建新任务。同一内容包哈希下，如果某平台在其他任务中已是 `ready`，必须显式使用 `repost` 才会创建新任务；如果某平台已 `published`，直接拒绝，错误码 `published_platform_never_rerun`。
- `repost`：允许对已就绪草稿重发，但仍禁止已发布平台重跑。只接受新任务 ID，已有任务 ID 会报 `job_exists`。
- `resume`：恢复已有任务。要求内容包哈希一致，否则报 `package_changed`；要求驱动一致，否则报 `driver_mismatch`。

以下平台在恢复时不再操作：

- `published`：已发布，永不重跑。
- `unconfirmed`：上次点击最终控件后结果未确认，不再次点击，也不参与平台锁检查。
- `ready`：只做只读 `inspect`，不重建草稿。

### 基于页面证据的步骤复用

恢复时先执行 `check`，根据驱动返回的页面证据调整 `completedSteps`：

- 上传可复用条件：任务已有草稿身份，且任务记录显示上传完成，页面检查也没有明确表示未上传。
- 页面明确表示未上传完成时，丢弃上传、填写、封面、验收记录，从 `upload` 重新开始。
- 上传可复用后，检查是否有填写完成证据。填写不可复用则清空填写、封面、验收，从 `prefill` 继续。
- 填写可复用后，检查封面保存回执。封面不可复用则清空封面、验收，从 `cover` 继续。
- 封面可复用后，检查验收记录。验收不可复用则清空验收，从 `verify` 继续。
- 如果验收可复用且 `verify.ready` 为真，平台状态恢复为 `ready`，否则回到 `checking` 继续后续步骤。

`check` 判定规则以驱动返回为准。mock 驱动按任务记录模拟；ego 驱动按页面 DOM 与快照判断。

### 发布未确认

`confirm-publish` 在点击最终控件前会把平台 `publish.state` 写为 `in_progress`。点击后满足以下任一条件才算发布成功：

- 驱动返回 `ok`、`state` 为 `published`，且证据含作品链接 `url`、`workId` 或成功标记 `successMarker`。

不满足时平台标记 `unconfirmed`，错误码 `publish_unconfirmed`，`publish.clicked` 记录为 true。后续：

- 同任务 `resume` 跳过 `unconfirmed`。
- 对 `unconfirmed` 平台再次 `confirm-publish` 会被守卫以 `not_ready` 拒绝。
- 不会再点击最终控件。需要人工核对页面实际结果后，用 `status --set` 写回其他允许状态。

## 任务锁与平台锁

锁文件位于 `<state-dir>/locks`：

- 任务锁：`job-<job-id>.lock`
- 平台锁：`platform-<platform>.lock`

锁内容包含令牌、类型、ID、`pid`、创建与更新时间。获取锁使用原子创建，已存在时检查是否陈旧：

- 进程不存在：陈旧。
- 锁文件格式无效或 PID 无效：陈旧。
- 时间戳无法读取：陈旧。
- 超过 TTL：陈旧。
- 其他情况：活跃锁。

陈旧锁通过重命名为隔离文件后接管，不直接删除活跃锁。释放锁时校验令牌，只释放自己持有的锁。

TTL 默认 6 小时，可用环境变量 `SPACECUT_PUBLISH_LOCK_TTL_MS` 覆盖。

锁失败的后果：

- 任务锁被占用：`run`、`inspect`、`confirm-publish`、`status --set` 直接报 `job_locked`，退出码 20。同一任务不能并发运行。
- 平台锁被占用：`run` 只冻结该平台并继续其他平台；`inspect` 对该平台返回 `platform_locked`；`confirm-publish` 在守卫阶段全体拒绝并退出码 20。

## 证据

每个步骤的结果写入 `<state-dir>/jobs/<job-id>/evidence/<platform>-<step>-NN.json`。编号从 01 递增，不覆盖已有文件。

证据文件顶层包含：

- `jobId`、`platform`、`step`、`recordedAt`
- `ok`、`state`、`blocker`、`needsAgent`
- `evidence`：驱动返回的详细证据，包括页面快照、草稿身份、封面回执等

写入前统一脱敏：

- 邮箱替换为 `[已脱敏:邮箱]`
- 手机号替换为 `[已脱敏:手机号]`
- 键名包含 cookie、token、password、passwd、authorization、secret、qrcode、qr_code 的字段替换为 `[已脱敏:敏感字段]`
- 超长字符串截断并追加 `[已截断]`
- 数组最多保留 2000 项，对象嵌套超过 12 层截断

任务文件中每个平台的 `evidence` 数组只保存证据引用，包括步骤名、相对文件路径、文件 SHA-256 与记录时间。

通过 `status --evidence <文件>` 写回外部证据时，只记录外部文件绝对路径、大小、SHA-256 与记录时间，不复制或覆盖文件内容。

## 人工处理与状态写回

遇到 `needs_user`、`blocked` 或 `failed` 时，Agent 或用户可以直接处理，也可以用 `status` 写回结果。

`status --job-id <id> --set <platform>:<state>` 允许写回的状态：

`pending`、`checking`、`uploading`、`prefilling`、`cover`、`verifying`、`ready`、`blocked`、`needs_user`、`failed`。

不允许通过 `--set` 写回 `published` 或 `unconfirmed`，避免绕过最终发布确认与证据要求。`--evidence` 必须与 `--set` 一起使用，并记录证据文件路径、大小和 SHA-256。

写回 `ready` 或非异常状态时会清除 blocker、`needsAgent`、失败步骤与错误信息。写回异常状态且没有现有 blocker 时，会写入人工阻塞信息。写回后重新计算任务状态。

## cleanup

`cleanup` 只做状态标记与任务空间清理，不删除任务文件与证据。

标记退役条件：

- 不是当前 `--job-id`
- 尚未设置 `retiredAt`
- 任务锁不是活跃状态
- 所选平台全部为 `published`

不满足条件的任务进入 `skipped` 并说明原因。满足条件的任务写入 `retiredAt`。

使用 `--driver ego` 时，还会调用清理脚本结束名称前缀为 `spacecut-publish:`、且不对应任何未退役任务的浏览器任务空间。所有权属于用户、已委派给用户或已失活的任务空间会跳过。`cleanup` 成功返回退出码 0。

## 发布前守卫

`confirm-publish` 的守卫按平台逐个检查：

- 平台在任务中状态必须为 `ready`，否则 `not_ready`。
- 不存在 `publish.state` 为 `in_progress` 的记录，否则 `publish_in_progress`。
- 重新 `inspect` 必须通过，返回 `inspect` 错误码或阻塞原因。
- 页面证据必须满足：`ready` 为 true、`draftMatches` 为 true、`finalControlVisible` 为 true。
- 任务记录必须有草稿身份，且页面草稿 ID 一致，否则 `stored_draft_missing` 或 `draft_identity_mismatch`。
- 页面草稿标题与任务记录标题一致，否则 `draft_title_mismatch`。

任一平台守卫失败时，命令返回 `refused: true`、退出码 20，不点击任何平台的最终控件。
