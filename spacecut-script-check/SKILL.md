---
name: spacecut-script-check
description: 口播脚本、标题、正文和话题的发前文字检测。读 SpaceCut 工程或纯文本，用自建规则包给出硬拦截、警告、观察和具体改法，退出码表达结论。只读，不改任何工程文件。当用户说「检测脚本」「发前检查」「这条会不会被判导流」「合规预检」「查一下标题和正文」「script check」时触发。
---

# SpaceCut 脚本检测

发视频前把标题、正文、话题和口播脚本过一遍，告诉你触发了哪些条件、为什么、怎么改。

这个 Skill 只读：不改 SpaceCut 工程，不改脚本，不改任何文件。结论在对话里给。只有用户明确要求留档时，才用 `--out` 写一份报告文件。

## 它判断什么，不判断什么

判断：文字里有没有出现站外导流、未报备商单、绝对化用语、联系方式、运营词堆叠这类条件。

不判断：平台最终会怎么判。命中只说明触发了规则，规则本身也写了依据是平台规则、单账号观察、经验启发还是运营约定。置信度是这条命中有多可信的估计，不是平台判定概率。

## 快速开始

```bash
# 纯文本：标题、正文、话题加一段口播
python3 scripts/script_check.py --platform xiaohongshu \
  --title "用 Agent 剪一条口播" --tags "AI,剪辑" \
  --script-text "今天讲三步。先写脚本，再录屏，最后上字幕。" --coop none

# 脚本文件：.md .txt .srt .vtt .json 都行
python3 scripts/script_check.py --platform douyin --script ~/Movies/SpaceCut/脚本/当前脚本.md --coop none

# SpaceCut 工程：默认读工程里的 script.md，没有就用字幕
python3 scripts/script_check.py --platform bilibili --project <工程目录> --coop none

# 用工程里实际说出来的词级时间
python3 scripts/script_check.py --platform xiaohongshu --project <工程> --source analysis --coop none
```

`--coop` 每次都要填：是否商单只有你知道，工具不替你猜。不填时未报备商单这条规则不会检查，报告会提示。

- `none`：自费购买或自己做的内容，没有品牌方往来
- `reported`：有商业合作，已走平台报备
- `unreported`：有商业合作，没报备

## 输入从哪来

| 输入 | 参数 | 说明 |
|---|---|---|
| 标题 | `--title` | |
| 正文 | `--desc` 或 `--desc-file` | |
| 话题 | `--tags` | 逗号、顿号或 `#` 分隔 |
| 口播脚本 | `--script` | 纯文本按每秒 4.0 字估时间，英文单词按 2 字；字幕文件用真实时间 |
| 一段口播 | `--script-text` | 临时检查用 |
| SpaceCut 工程 | `--project` | 配合 `--source script｜analysis｜subtitles` |

纯文本会跳过不是台词的行：单独一行的「图片」、以 `--` 开头的分隔行、Markdown 标题和表格行、代码块。

## 怎么读报告

报告按四层给结论，层越靠前越严重。

1. 硬拦截：出现站外交易引导，或者声明了未报备商单。不改基本发不出去。
2. 警告：像未报备硬广、站外拉新、绝对化用语、联系方式、运营词堆叠。需要你自己判断。
3. 观察：只提示，一般不用改。
4. 白名单：模型名、开发地址、平台名这类正常露出，不进结论。

每条命中都给位置、原文、命中的字、置信度和上限、为什么、怎么改、反例。

另外三块要一起看：

- 已按否定语境忽略：「别加我微信」「不要扫码付款」这类不算命中，但会列出来让你知道工具看到了。
- 白名单命中：只是提到，不算风险；和交易引导出现在同一段时会额外提示人工复核。
- 没有检查的规则：通常是 profile 没填或者没声明商单，照着提示补就行。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 通过 |
| 10 | 有警告 |
| 20 | 有硬拦截 |
| 2 | 参数或输入错误 |
| 3 | 环境不满足 |

## 常用命令

```bash
python3 scripts/script_check.py --doctor                 # 环境体检
python3 scripts/script_check.py --list-rules             # 规则清单
python3 scripts/script_check.py --explain SC-WARN-AI-RIVAL  # 看一条规则的完整定义
python3 scripts/script_check.py ... --json               # 结构化输出
python3 scripts/script_check.py ... --out report.txt     # 写报告文件（唯一会写文件的动作）
python3 scripts/script_check.py ... --baseline ops=3.0   # 覆盖运营词密度基线
```

## 规则和 profile

规则包在 `scripts/rules/script_rules.json`，共 20 条，每条都写了依据、为什么、怎么改和反例。清单和字段说明见 [references/rules.md](references/rules.md)。

想改规则：复制一份 JSON，用 `--rules` 指过去。改完先跑 `python3 -m unittest discover -s tests`。

`~/.spacecut-skills/profile.json` 放你自己的信息：品牌、域名、付费档位、禁止外链的平台、哪些平台的原文你核对过。没填的规则会自动跳过并在报告里说明。字段见 [references/profile.md](references/profile.md)。

数据目录默认 `~/.spacecut-skills/`，可以用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖。

## 和其他 Skill 的配合

- `spacecut-script` 写脚本，写完用这个 Skill 过一遍。
- `spacecut-frame-check` 看画面里的文字和二维码。文字干净不代表画面干净，两个都要跑。
- `spacecut-subtitle` 写字幕。字幕文本也是口播内容，检测时把字幕一起喂进来。

## 限制

- 只看文字。画面里的二维码、域名、竞品 logo 交给 `spacecut-frame-check`。
- 改口播时要连原声一起剪掉或消音，只改字幕文字没有用。
- 平台规则会变。规则包里 `provenance` 是 `platform_policy` 的条目都写了「没有逐条核对原文」，以平台当期公示为准。
- 纯文本估时只是近似。要精确的时间窗，用字幕文件或工程的 `analysis.json`。
