# 输出说明

## 文本报告

顺序固定：结论、平台、规则包版本、输入摘要、商单声明，然后是硬拦截、警告、观察、已按否定语境忽略、白名单命中、没有检查的规则、提示。

每条命中的字段：

```
1. [规则编号] 标题（暂定规则，样本不足）
   位置：脚本 第 12 行 00:28.5 跨行
   原文：这一行的原话
   命中：「加我微信」
   置信度：50%（上限 50%，平台规则，平台原文没有逐条核对）
   为什么：……
   怎么改：……
   反例：……
   细节：min_hits=1
```

同一行里的多处命中会合并成一条，命中用「、」连起来。超过 6 行时只列前 6 行，完整列表在 JSON 里。

## JSON 输出

`--json` 输出一个对象：

| 字段 | 说明 |
|---|---|
| `schema_version` | 结构版本，目前 `1.0` |
| `tool` | 固定 `spacecut-script-check` |
| `rules_version` | 规则包版本 |
| `platform` | 目标平台 |
| `verdict` | `pass`、`warn`、`block` |
| `exit_code` | 0、10、20 |
| `input` | 输入摘要：标题字数和加权长度、正文行数、话题数、脚本行数、脚本时长、时间来源、商单声明 |
| `findings` | 命中数组，按层排序，层内按置信度从高到低 |
| `suppressed` | 按否定语境忽略的命中 |
| `allow_hits` | 白名单命中，不进结论 |
| `notes` | 提示 |
| `skipped_rules` | 没有检查的规则和原因 |

`findings` 里每条：

| 字段 | 说明 |
|---|---|
| `rule_id` | 规则编号；冲突条目是「白名单编号 + 交易规则编号」 |
| `layer` | `block`、`warn`、`observe` |
| `kind` | `finding` 或 `conflict` |
| `title`、`detector`、`channel`、`hits` | 标题、检测器、命中的输入渠道、命中次数 |
| `confidence`、`confidence_cap`、`cap_reason` | 置信度、上限、上限怎么来的 |
| `provenance`、`provisional` | 依据来源、是否暂定 |
| `why`、`fix`、`counterexamples` | 为什么、怎么改、反例 |
| `evidence` | 证据数组，见下 |
| `detail` | 检测器相关的数值，例如同现的组、时间窗、密度、标题长度 |

`evidence` 里每条：

| 字段 | 说明 |
|---|---|
| `channel` | `title`、`desc`、`tags`、`script`、`input` |
| `line` | 第几行，从 1 开始 |
| `line_text` | 这一行的原文 |
| `matched` | 命中的字 |
| `offset` | 命中在这一行里的起止位置 |
| `time_start`、`time_end` | 这一行的时间，没有就是 `null` |
| `spans_lines` | 命中是否跨行 |
| `group` | 组合规则里属于哪一组 |

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 通过 |
| 10 | 有警告 |
| 20 | 有硬拦截 |
| 2 | 参数或输入错误 |
| 3 | 环境不满足 |

## 时间来源

报告的输入摘要里会写时间从哪来：

| 值 | 含义 |
|---|---|
| `none` | 没有脚本 |
| `estimate` | 纯文本按每秒 4.0 字估算，英文单词按 2 字 |
| `srt`、`vtt` | 字幕文件里的真实时间 |
| `analysis` | SpaceCut `autocut/analysis.json` 的词级时间 |
| `cues` | SpaceCut `project.json` 的字幕时间 |

时间只影响带时间窗的规则：组合规则的 `window_s`、开场规则的 30 秒窗口、密度规则的每分钟频率。
