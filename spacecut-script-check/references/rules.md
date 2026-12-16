# 规则包说明

规则包路径：`scripts/rules/script_rules.json`。用 `--rules` 可以换一份自己的副本。

## 结构

顶层四个键：

- `schema_version`、`version`：结构版本和规则包版本，报告里会带上。
- `lexicons`：词表。`ops` 是运营词，`tech` 是技术实操词。
- `defaults.baselines`：密度基线，`ops` 默认每分钟 2.5 次。
- `rules`：规则数组。

每条规则的字段：

| 字段 | 说明 |
|---|---|
| `id` | 唯一编号 |
| `layer` | `block` 硬拦截、`warn` 警告、`observe` 观察、`allow` 白名单 |
| `title` | 一句话说清这条管什么 |
| `platforms` | 适用平台，或 `all`，或占位符 `{BLOCKED_PLATFORMS}` |
| `channels` | 检查哪些输入：`title`、`desc`、`tags`、`script`、`input` |
| `detector` | 检测器，见下 |
| `thresholds` | 阈值 |
| `provenance` | 依据来源，见下 |
| `evidence` | 依据的具体说明 |
| `why` | 为什么这条值得管 |
| `fix` | 怎么改 |
| `counterexamples` | 什么情况不算 |
| `verified_platforms` | 哪些平台的原文核对过，空数组表示都没核对 |
| `confidence_cap_pct` | 规则自带的置信度上限，只能压低 |
| `skip_coop` | 声明了这些合作状态时跳过 |
| `requires_profile` | profile 里必须有哪些字段 |
| `trade_signal` | 属于交易或导流信号，会让白名单失效 |
| `yield_to_trade` | 白名单在出现交易信号时让位 |
| `provisional` | 暂定规则，样本不足 |

## 依据来源和置信度上限

| provenance | 含义 | 置信度上限 |
|---|---|---|
| `platform_policy` | 平台规则 | 平台在 `verified_platforms` 或 profile 的 `platform_text_verified` 里才 85，否则 50 |
| `platform_text` | 平台原文 | 同上 |
| `observation` | 单账号观察 | profile 的 `own_data_verified` 为真时 70，否则 50 |
| `heuristic` | 经验启发 | 同上 |
| `convention` | 运营约定 | 50 |
| `user_declared` | 你在 profile 里声明的约定 | 70 |

规则自带的 `confidence_cap_pct` 只会把上限压得更低。暂定规则的基础分最高 60。

## 检测器

- `pattern`：正则列表。`thresholds.min_hits` 是最少命中数，`min_per_min` 是每分钟最少命中数（两个都填就都要满足），`join_lines` 为真时短行会拼接。
- `combo`：分组正则，要求 `min_groups` 个不同的组在 `window_s` 秒内同现。没有时间的输入（标题、正文、话题）视为始终在窗内。
- `density`：词表在脚本里的出现频率超过基线。默认脚本短于 20 秒不评估。
- `opening`：开头 `window_s` 秒内，词表命中不少于 `min_lexicon`，同时反例词表命中不超过 `max_counter`。
- `limit`：标题长度。`weighted` 是加权长度（ASCII 算 0.5，其他算 1），`chars` 是字符数。
- `input`：只看声明。`thresholds.coop` 列出触发条件。

## 匹配细节

- 一律在 NFKC 加小写后的文本上匹配，证据展示用原始行。
- 短行拼接：相邻两行的加权长度都不超过 48、时间间隔不超过 2 秒，就拼成一段再匹配。这样把一句话切成两行也漏不掉，命中会标「跨行」。
- 否定语境：命中前最后一个分句以否定词收尾，或者命中本身含否定词，就不算命中，列进「已按否定语境忽略」。句尾的转折词（但、但是、不过）先去掉再判断，所以「别加我微信，但加我微信」第二处照常算。
- 白名单不进结论。同一段里同时出现交易信号时，额外给一条「需要人工复核」的警告。

## 现有规则

### 硬拦截

| 编号 | 管什么 | 检测器 |
|---|---|---|
| SC-BLOCK-OFFSITE-DEAL | 直接引导观众去站外交易、私域或付费 | pattern |
| SC-BLOCK-UNDECLARED-SPONSOR | 声明了未报备的商业合作 | input |

### 警告

| 编号 | 管什么 | 检测器 | 平台 |
|---|---|---|---|
| SC-WARN-PROMO-CTA-COMBO | 优惠福利和强行动号召同窗 | combo，90 秒两组 | 四平台 |
| SC-WARN-OFFSITE-ACQUISITION | 免费拉新钩子配催促注册下载 | combo，90 秒两组 | 四平台 |
| SC-WARN-PAYMENT-ACTION | 出现支付或解锁动作 | pattern | 四平台 |
| SC-WARN-AUTOMATION-PIPELINE | 自动生产、批量分发、爆款调研等线索同窗 | combo，90 秒三组，暂定 | 小红书、抖音、视频号 |
| SC-WARN-COMMERCE-TALK | 商单、报价、收入话术聚集 | pattern，5 次起且每分钟 0.3 次 | 四平台 |
| SC-WARN-OPS-DENSITY | 运营词密度高于基线 | density，每分钟 2.5 次 | 小红书、抖音、视频号 |
| SC-WARN-OPENING-OPS | 开场 30 秒只讲运营 | opening，4 个运营词起、技术词不超过 1 个 | 小红书、抖音、视频号 |
| SC-WARN-AI-RIVAL | 未报备时露出指定 AI 竞品 | pattern，上限 50 | 小红书 |
| SC-WARN-BRAND-BLOCKED | 在你声明禁止外链的平台提到自家品牌 | pattern，需要 profile | profile 声明的平台 |
| SC-WARN-TITLE-LENGTH | 标题超过长度限制 | limit | 小红书 20 加权、B站 80 字、视频号 16 字 |
| SC-WARN-ABSOLUTE-CLAIMS | 绝对化用语 | pattern | 四平台 |
| SC-WARN-CONTACT-INFO | 写出手机号或邮箱 | pattern | 四平台 |

### 观察

| 编号 | 管什么 |
|---|---|
| SC-OBS-MILESTONE-TITLE | 标题以粉丝或播放成绩为主 |

### 白名单

| 编号 | 覆盖 |
|---|---|
| SC-ALLOW-MODEL-NAMES | 国内外模型、厂商和工具名 |
| SC-ALLOW-DEV-URLS | 本地地址、代码托管和安装命令 |
| SC-ALLOW-SELF-MEDIA-TOPIC | 讲自媒体经历本身 |
| SC-ALLOW-OWN-SITE | 普通提到自家品牌或域名 |
| SC-ALLOW-PLATFORM-NAMES | 提到平台名 |

## 怎么加一条规则

1. 复制 `script_rules.json`，改完用 `--rules` 指过去。
2. 在 `rules` 里加一条，填齐 `id`、`layer`、`title`、`platforms`、`channels`、`detector`、`provenance`、`evidence`、`why`、`fix`、`counterexamples`。
3. 正则写小写，引擎会带 `re.IGNORECASE` 编译。中文不需要转义。
4. 跑 `python3 -m unittest discover -s tests`，再拿几条真实脚本试跑。
5. 规则写错代价最大的地方是误报。新规则先放 `observe` 层跑一段时间，确认没有误报再提到 `warn`。
