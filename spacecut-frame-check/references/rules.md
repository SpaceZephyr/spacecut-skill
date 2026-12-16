# 规则说明

规则文件是 `scripts/rules/frame_rules.json`，版本 `2026.12.16`，schema `1.0`。命中只说明触发了哪些条件，不代表平台会怎么判。规则可以改：复制文件后用 `--rules` 指向副本。

## 判定分层

| 层 | 含义 | 对退出码的影响 |
| --- | --- | --- |
| `block` | 硬拦截，通常是站外导流、可扫的码 | 退出码 20 |
| `warn` | 警告，建议发布前逐项确认 | 退出码 10（没有 block 时） |
| `observe` | 观察，只影响观感或需要回看 | 不影响退出码 |
| `allow` | 白名单，单独命中不进 findings；同帧出现交易引导时转 warn | 冲突时退出码 10 |

排序：findings 先按层（block、warn、observe），再按最早命中时间，最后按规则 id。

## provenance 取值

| 值 | 含义 |
| --- | --- |
| `platform_policy` | 与平台规则口径相关的判断，依据来自 profile 声明的平台清单 |
| `observation` | 对画面形态的观察，只提示，不当作违规 |
| `heuristic` | 发前预检的经验规则，可能误报也可能漏报 |
| `convention` | 运营约定或白名单，不是平台规则 |
| `user_declared` | 用户自己在 profile 里声明的内容 |

## 规则字段

每条规则必须包含：

- `id`：规则 ID，全局唯一，建议用 `FC-层-名称` 的形式。
- `layer`：`block`、`warn`、`observe`、`allow` 之一。
- `title`：中文标题。
- `platforms`：`["*"]` 或平台 ID 数组（`xiaohongshu`、`douyin`、`bilibili`、`wechat-channels`）。
- `detector`：检测器名称，见下表。
- `thresholds`：阈值对象，含各检测器参数，以及可选的 `confidence_cap`、`negation_window`、`region`、`squash_spaces`、`mask_allow`。
- `provenance`：判断来源，取值见上表。
- `evidence`：命中时用什么作为证据。
- `why`：为什么这条值得提醒。
- `fix`：怎么改。
- `counterexamples`：反例数组，说明哪些情况不算命中或可以忽略。
- 可选：`patterns`、`group_a_patterns`、`group_b_keywords`、`keywords`、`negations`、`requires_profile`、`platforms_from_profile`。

常用阈值：

- `confidence_cap`：命中置信度上限，默认 0.95。竞品规则压到 0.6。
- `negation_window`：否定语境在命中词后面检查的字符数，默认 8。命中词前面会在同一分句内向前检查最多 30 个字。
- `min_confidence`：OCR 行置信度下限，默认取顶层 `defaults.min_text_conf`（0.3）。
- `region`：按文字框中心点限定区域，例如 `{"y_min": 0.0, "y_max": 0.26}`。

## 检测器

| detector | 作用 | 用到的字段 |
| --- | --- | --- |
| `text_regex` | 在 OCR 文本里跑正则，支持去空格变体与否定语境 | `patterns`、`negations`、`thresholds` |
| `cooccur` | 同帧同时命中链接或域名（A 组）与转化入口词（B 组） | `group_a_patterns`、`group_b_keywords` |
| `barcode` | 帧里的条码或二维码检测结果 | `thresholds.symbologies`、`min_confidence`、`min_count` |
| `band_persistent` | 跨帧找稳定条带，再检查条带内文字是否含入口词 | `keywords`、`thresholds` |
| `external_domain` | 在指定区域里找外部域名，排除自有域名与本地地址 | `patterns`、`thresholds.region`、profile |
| `desktop_untrimmed` | 未裁剪桌面录屏（观察） | `thresholds.min_score`、`min_frame_ratio`、`min_frames` |
| `visual_solid` | 大面积纯色或黑场（观察） | `thresholds.dominant_ratio`、`black_ratio`、`mean_luma` |

文本匹配先跑原文，再去掉空白跑一遍，用来处理 OCR 在中文之间插空格的情况。置信度低于阈值的行会被忽略。

## 否定语境

多数文本规则带 `negations`，由三类正则组成：

1. 提示性否定：「不要写」「避免使用」「禁止」「请勿」「不能」「不得」等，后面允许跟「在画面里」「把某某」和具体动词。
2. 祈使否定：「别写」「别放」等。
3. 示例标记：「例如」「比如」「举例」「示例」「示范」「测试文字」等。

命中词前面同一分句内最多 30 字、后面 `negation_window` 字内出现否定短语时，本次命中跳过。联系规则额外把「订单号」「单号」「编号」等前缀当作否定语境。

## 白名单与交易信号

- allow 层规则先于其他规则运行，命中的文字片段在原文里被等长空格遮蔽，其他文本规则看到的是遮蔽后的文本。因此本地地址、自有域名、平台名不会误触发站外链接拦截。
- 遮蔽只替换命中的片段，不改文字长度，所以命中区间可以映射回原文，报告里始终展示原文和原文片段。
- 竞品规则 `FC-WARN-AI-COMPETITOR` 设置了 `thresholds.mask_allow = false`，在原文上匹配，避免运营名单被白名单遮住；它只在小红书生效，名单是运营约定（豆包、千问、腾讯元宝、Qoder、WorkBuddy、CodeBuddy、AI Buddy 系列），与白名单里的模型名、厂商名和通用工具名不重叠。
- 交易信号来自规则包顶层的 `signals.transaction_keywords`，在未经遮蔽的原文上匹配。这份清单只给白名单冲突规则用，只保留带动作或入口含义的词；付费、咨询、试用、预约这类话题性名词不参与，避免「用户与付费」这种主题词和模型名同帧就报警。域名同帧拦截规则用各自的 `keywords`，不受这份清单影响。
- 同一帧里既命中白名单又命中交易引导词时，按规则包顶层的 `allow_conflict` 生成一条 warn：`rule_id` 取白名单规则 id，`rule_layer` 为 `allow`，`layer` 为 `warn`，`conflict` 为 `true`。

## 16 条规则一览

| id | 层 | 检测器 | 触发条件 | 反例要点 |
| --- | --- | --- | --- | --- |
| `FC-BLOCK-DOMAIN-CONVERT` | block | cooccur | 同一帧同时有域名或链接，以及购买、扫码、下载、注册、领取等入口词 | 只出现域名或只出现入口词不算；否定语境不算；白名单遮蔽后的本地地址和自有域名不算 |
| `FC-BLOCK-QRCODE` | block | barcode | 画面检出二维码或条码（QR、Aztec、PDF417、Code128、Code39、EAN13、EAN8、DataMatrix、ITF14、ITF） | 无可解析内容的装饰图样可复核忽略；包装实拍由作者判断 |
| `FC-WARN-PERSISTENT-NAV` | warn | band_persistent | 顶部或底部同一条带在至少 3 帧且 60% 以上帧稳定出现，条带内文字有入口词 | 没有入口词的进度条、字幕条不算；开头短暂横幅不算；白名单词不算 |
| `FC-WARN-SOURCE-LABEL` | warn | text_regex | 出现「来源：」「出处：」「转载自：」等标签 | 文件名含来源但没有冒号和出处不算；示例语境不报 |
| `FC-WARN-ADDRESS-BAR-EXTERNAL` | warn | external_domain | 画面上部 26% 区域出现域名，且平台在 profile 的禁止外链清单里，域名既非自有也非本地 | 本地地址不算；自有域名不算；画面下半部分的域名不算 |
| `FC-WARN-CONTACT` | warn | text_regex | 手机号、邮箱、微信号、QQ 号 | 空输入框提示不算；否定语境不算；订单号不算 |
| `FC-WARN-ABSOLUTE-TERMS` | warn | text_regex | 最值类、排名类、效果承诺类用语 | 第一步、第一次等顺序用法不算；否定语境不报 |
| `FC-WARN-PRICE-PROMO` | warn | text_regex | 货币符号加数字、数字加元、优惠促销词 | 免费开源不算；示例价格不报 |
| `FC-WARN-AI-COMPETITOR` | warn | text_regex | 运营名单内的 AI 产品名（豆包、千问、腾讯元宝、Qoder、WorkBuddy、CodeBuddy、AI Buddy 系列），只在小红书生效 | 测评对比可忽略；置信度上限 0.6；不是平台禁词；模型名和工具名走白名单，不触发这条 |
| `FC-WARN-OTHER-PLATFORM-WATERMARK` | warn | text_regex | 平台名带「号」「账号」「ID」「@」，或 @ 账号、其他平台链接、带「水印」字样 | 单独提到平台名不报；白名单不会盖掉带号或 @ 的水印 |
| `FC-OBSERVE-UNTRIMMED-DESKTOP` | observe | desktop_untrimmed | 至少 2 帧且 50% 以上帧未裁剪得分不低于 0.55 | 应用内部顶栏不算；只有一帧可能只是转场 |
| `FC-OBSERVE-SOLID-BLACK` | observe | visual_solid | 某帧近黑像素占比不低于 92% 或平均亮度低于 0.045，或主色占比不低于 0.97 | 片头片尾有意黑场可忽略 |
| `FC-ALLOW-MODEL-NAMES` | allow | text_regex | 模型名、厂商名与通用工具名（Claude、Anthropic、GPT 系列、OpenAI、ChatGPT、Codex、Gemini、DeepSeek、Qwen、Kimi、GLM、MiniMax、可灵、即梦、海螺、文心、混元、智谱等） | 单独出现不报；与交易引导同帧转警告 |
| `FC-ALLOW-DEV-ADDRESS` | allow | text_regex | localhost、127.0.0.1、0.0.0.0、::1、192.168.x.x、10.x.x.x、172.16 到 172.31.x.x、*.local | 单独出现不报；与交易引导同帧转警告 |
| `FC-ALLOW-PLATFORM-NAMES` | allow | text_regex | 小红书、抖音、哔哩哔哩、B站、bilibili、微信视频号、视频号（后面紧跟号、账号、ID、@、冒号的不遮蔽） | 单独出现不报；与交易引导同帧转警告 |
| `FC-ALLOW-BRAND-OWNED` | allow | text_regex | profile 里的 `{{brand}}` 与 `{{domains}}`，带词边界 | 必须有 profile；同帧出现交易引导转警告 |

## profile 字段与占位符

profile 放在 `<数据目录>/profile.json`，默认 `~/.spacecut-skills/profile.json`。

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `brand` | 字符串 | 自有品牌名，用于 `FC-ALLOW-BRAND-OWNED` 的 `{{brand}}` |
| `domains` | 字符串数组 | 自有域名，用于 `{{domains}}`，并在地址栏规则里排除自有域名 |
| `no_external_link_platforms` | 字符串数组 | 禁止外链的平台 ID 清单，地址栏规则只在这些平台上生效 |

规则里的引用方式：

- 占位符：`{{字段名}}`，字符串按正则转义后替换，数组展开成 `(?:a|b)`。
- `requires_profile`：字段名数组。profile 不存在或字段为空时整条规则跳过，原因写进报告的「未覆盖的检查项」。
- `platforms_from_profile`：字段名。用 profile 里的平台数组替换 `platforms`；字段缺失时跳过；当前平台不在清单内时也跳过并说明「规则不适用」。

没有 profile 时的效果：

- `FC-WARN-ADDRESS-BAR-EXTERNAL`、`FC-ALLOW-BRAND-OWNED` 被跳过并列入未覆盖项。
- 自有域名不再被遮蔽，画面里出现自有域名加转化入口会按 `FC-BLOCK-DOMAIN-CONVERT` 硬拦截。想避免这种误报，请配置 profile。

## 怎么改规则

1. 复制 `scripts/rules/frame_rules.json` 到任意位置，例如 `~/my-frame-rules.json`。
2. 改 `layer`、`thresholds`、`patterns`、`keywords` 或 `counterexamples` 等字段。
3. 运行 `python3 scripts/frame_check.py --video xxx.mp4 --platform douyin --rules ~/my-frame-rules.json`。
4. 改坏了会返回退出码 2 并指出哪条规则缺字段或正则无法编译。

常见改法：

- 竞品名单增减：改 `FC-WARN-AI-COMPETITOR` 的 `patterns`。
- 常驻条带更敏感：降低 `min_frame_ratio` 或 `min_keyword_frame_ratio`。
- 二维码只想提示不拦截：把 `FC-BLOCK-QRCODE` 的 `layer` 改成 `warn`。
- 价格信息只想观察：把 `FC-WARN-PRICE-PROMO` 的 `layer` 改成 `observe`。
- 新增规则：复制一条同类规则改 `id` 和内容，`id` 不能重复。
