---
name: spacecut-audio
description: SpaceCut 配乐配音：给 SpaceCut 工程配乐、调音轨、生成旁白，对导出成片混音和测响度。读取并修改 project.json 的 music、audio、tracks，导入音乐到工程 media 并加 music- 前缀，写入前必须出方案并等用户确认。当用户提到 SpaceCut 配乐、背景音乐、BGM、音轨、音量、旁白、配音、TTS、混音、响度或导入音乐时使用。
---

# SpaceCut 配乐配音

给 SpaceCut 工程配乐、调音轨、生成旁白，也能对导出成片做混音和响度测量。本 Skill 只通过工程文件（`project.json` 与 `<工程>/media/`）和 SpaceCut 已有的命令读写，不改 SpaceCut 的源码和 App 资源，可单独安装到 Agent 使用。

## 授权红线

只用有权使用的曲目。需署名的记入视频简介。不搬运受版权保护的流行音乐。不确定授权就不用。选曲和授权是用户的决定，拿不准先问用户。

每次给用户选曲建议、出配乐方案、导入音乐或在对话里推荐曲目时，都要把上面这段话带上。`tracks`、`plan`、`import` 的输出里已经带了授权提示，对话里转述方案时不要省略。

## 写入前必须确认

所有会改文件的动作都要走下面五步，缺一不可：

1. **先定位**：列出候选工程和成片，让用户明确指定改哪一个，不猜，不默认选第一个。用 `python3 scripts/audio_tool.py projects` 查看。
2. **先读后改**：读出当前配乐、音轨和轨道开关，生成改动方案，逐条列出「文件、字段、改动前、改动后、影响」。用 `status` 和 `plan`。
3. **等确认**：把方案给用户看，用户明确回复「确认执行」之后才写。没有确认就停在方案这一步。
4. **写入**：用户确认后，在命令里加 `--confirm`。脚本先备份（`project.json.bak-时间戳`），原子写，写完读回校验（JSON 合法、音量与增益在范围内、导入的文件确实在工程里、未涉及的 parts 与 splits 没被改动），并告诉用户备份路径和回滚方法。
5. **只读检查不写入**：`tracks`、`projects`、`status`、`loudness`、`doctor` 以及不带 `--confirm` 的预览都只在对话里给结论，不改任何文件。

命令行层面：`apply`、`import`、`rollback` 都必须显式带 `--confirm`。不带 `--confirm` 时只输出方案或预览，并以非零退出码结束，不写入任何文件。

## 快速开始

先定位工程和成片：

```bash
python3 scripts/audio_tool.py projects
python3 scripts/audio_tool.py tracks
```

只读查看当前配乐、音轨和轨道开关：

```bash
python3 scripts/audio_tool.py status --project <工程目录>
```

出配乐方案，只写方案文件，不碰工程：

```bash
python3 scripts/audio_tool.py plan --project <工程目录> --mood 干货
```

把方案给用户看，确认后执行：

```bash
python3 scripts/audio_tool.py apply --project <工程目录> --plan <方案.json> --confirm
```

导入自己的音乐并写 `music.track`：

```bash
python3 scripts/audio_tool.py import --project <工程目录> --file <音乐文件>
python3 scripts/audio_tool.py import --project <工程目录> --file <音乐文件> --confirm
```

回滚到备份：

```bash
python3 scripts/audio_tool.py rollback --project <工程目录> --backup <project.json.bak-...> --confirm
```

对导出成片混音、生成旁白、测响度：

```bash
python3 scripts/audio_tool.py mix --video <成片.mp4> --bgm <bgm.mp3> [--voice <旁白.mp3>] --out <输出.mp4>
python3 scripts/audio_tool.py tts --text <文本或文件> --out <旁白.mp3>
python3 scripts/audio_tool.py loudness <文件>
python3 scripts/audio_tool.py doctor
```

所有子命令都支持 `--json`（写在子命令前后都可以）和 `--data-dir`。运行时数据默认放在 `~/.spacecut-skills/`，可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖，绝不往 Skill 目录写运行时数据。

## SpaceCut 音频字段

完整字段说明见 `references/spacecut-audio-fields.md`。

- `music`：`{track, volume, fade}`。`track` 是自带曲目 id，或 `file:相对工程的路径`（用户导入的），`null` 表示不放。`volume` 范围 0 到 1，默认 0.2。`fade` 默认 true，开头 1 秒淡入、结尾 2 秒淡出。
- 自带曲目共 5 首：`lofi` 轻松 Lo-fi、`warm` 温暖拨弦、`calm` 舒缓铺底、`tech` 科技律动、`upbeat` 明快流行。跑 `tracks` 看适用场景。
- `audio`：`{mic, system}`，每条是 `AudioEdit`：`{gain, splits, parts}`。`gain` 是整条轨道音量，单位 dB，范围 -60 到 20。`parts` 是单独改过的片段：`{start, end, gain, muted, removed}`。时间都是源时间；画面剪掉的地方声音一定跟着剪掉。
- `tracks`：`{screen, zoom, camera, mic, system}`，时间轴左边单独关掉的轨道，关掉的不进画面不出声。方案默认不动轨道开关；用户明确要整理轨道时加 `--tidy-tracks`，才会建议关掉没有素材来源的空轨道和整轨已落到静音下限的轨道。
- 导出时 SpaceCut 自己混音，按 `music.track` 取曲目，按 `music.volume` 的平方乘 1.2 乘人声系数播放。人声系数默认约 1.0。

## 选曲与音量

先定情绪，再找曲：

| 情绪 | 首选自带曲目 | 方向 |
|---|---|---|
| 干货 | `lofi` | 轻快 lo-fi 或简约电子，低存在感，不抢话 |
| 产品 | `tech` | 干净的合成器与轻节奏 |
| 生活 | `warm` | 温暖拨弦或明亮轻流行 |
| 观点 | `calm` | 极简钢琴或氛围铺底 |
| 盘点 | `upbeat` | 有鼓点的 upbeat，方便卡点 |

音量换算：

- 有旁白时 BGM 垫底约 -20 到 -26 dB，方案取中值 -23 dB，换算 `music.volume=0.243`。
- 无旁白时 BGM 约 -12 到 -16 dB，方案取中值 -14 dB，换算 `music.volume=0.408`。
- 换算公式与 SpaceCut 一致：`dB = 40 * log10(volume) + 20 * log10(1.2)`，反推 `volume = sqrt(10^(dB/20) / 1.2)`。方案里会给出换算后的建议值和理由。

`plan` 会自动判断工程有没有人声源，也可以用 `--voice`、`--no-voice`、`--mood`、`--track`、`--volume` 覆盖。选曲和授权是用户的决定，拿不准先问用户要「情绪加一个可用来源或链接」。免版权来源、授权记录格式和下载方式见 `references/music-and-licensing.md`。

## 导入音乐

SpaceCut 导入音乐的做法是复制进 `<工程>/media/`，文件名加 `music-` 前缀，`track` 写 `file:media/music-<原文件名>`。本 Skill 的 `import` 与它完全一致，否则 SpaceCut 读不到。

- 目标文件名：`music-` 加原文件名（原文件名已带 `music-` 前缀时也会再加一次前缀，与 SpaceCut 相同）。
- 目标路径已存在且内容不同时，先把旧文件备份到数据目录 `backups/`，再原子覆盖。
- 只复制文件、不加 `--confirm` 时只输出方案并返回非零。
- 工程里 `media/music-...` 的路径不安全（绝对路径或包含 `..`）时会被拒绝。

## 混音

流程和 ffmpeg 配方见 `references/mixing-recipes.md`。`mix` 做这些事：

1. 对齐长度：BGM 太短用 `-stream_loop -1` 循环，太长裁切到视频时长。
2. 响度归一：最终用 `loudnorm` 拉到约 -14 LUFS，真峰 -1 dB。
3. 压音：有前景音（`--voice` 或视频自带音轨）且有 BGM 时，默认用 `sidechaincompress`，人声一响 BGM 下沉；可用 `--no-duck` 关闭。
4. 首尾淡入淡出：默认 BGM 淡入 1 秒、淡出 1 秒，可用 `--fade-in`、`--fade-out` 调整。
5. 只动音轨：全程 `-c:v copy` 不重编码画面，音频编码为 AAC 192k。
6. 输出是目标文件旁边先生成临时文件，成功后再原子替换，不会留下半成品。

先跑 `doctor` 或 `ffmpeg -filters` 确认本机有 `loudnorm`、`sidechaincompress`、`afade`、`amix`。缺少某个滤镜时自动降级并在结果里给警告：缺 `loudnorm` 跳过响度归一；缺 `sidechaincompress` 跳过压音并把 BGM 再压低 4 dB；缺 `afade` 跳过淡入淡出；缺 `amix` 无法混音，按环境不满足报错。

## 配音

完整说明见 `references/tts-and-voice.md`。按质量分档，可用后端自动按档选择：

| 档 | 后端 | 说明 |
|---|---|---|
| 高 | 本地克隆音色 | 已有本地模型或脚本时用。通过 `--clone-cmd` 或环境变量 `SPACECUT_AUDIO_TTS_CLONE_CMD` 提供命令模板，模板需含 `{out}` 与 `{text_file}`（或 `{text}`）占位符 |
| 中（默认） | `uvx edge-tts` | 中文音色好、免费、需要网络。默认 `zh-CN-YunxiNeural`，语速 `+8%` |
| 兜底 | macOS `say` | 无 uvx 或 edge 失败时自动降级。默认音色 `Tingting` |

- 长稿按段落和标点切成不超过 120 字的片段逐段生成，避免一句错整条重来，最后用 ffmpeg 拼接或转换。片段长度可用 `--chunk-chars` 调整。
- 每次外部调用都有硬超时（每段默认 120 秒），超时连同子进程一起结束，不会卡住主流程。`auto` 模式下 edge 失败会自动尝试下一档，并在结果里给出警告。
- edge-tts 免费且不需要 API Key；克隆音色后端和它依赖的模型由用户自己准备，本 Skill 不采集、不打印任何密码、cookie、令牌或 API Key。
- **旁白音频不能当字幕时间轴**：TTS 分段时长只是规划信息，字幕要基于旁白重新转写对齐，交给字幕 Skill 处理。

## 响度测量与环境检查

- `loudness <文件>` 只读，输出整体响度 LUFS、真峰 dBTP、LRA，以及与目标 -14 LUFS 的偏差和容差判断；偏离超过 1.5 LU 返回 10。
- `doctor` 检查 ffmpeg、ffprobe、关键滤镜、`uvx`、`say`、`yt-dlp`、克隆音色配置和数据目录可写性，只读，绝不联网探测，也不打印任何凭据。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功，无警告 |
| 10 | 成功但有警告，例如方案有提示、混音走了降级、响度偏离容差、配音降级到下一档 |
| 20 | 有必须修的问题或写入后校验失败（校验失败会自动从备份恢复） |
| 2 | 参数或输入错误，包括写操作缺少 `--confirm`、方案文件无效、曲目或文件不存在 |
| 3 | 环境不满足或外部命令失败、超时，例如缺少 ffmpeg、SpaceCut 正在运行且未加 `--force`、TTS 后端失败或超时 |

## 环境与限制

- Python 3.10 以上，只用标准库。
- 混音、响度测量、分段拼接需要 `ffmpeg` 与 `ffprobe`；本机没有时 `mix`、`loudness` 返回 3，纯工程相关的命令仍可工作。
- 配乐修改写的是工程文件，最后仍由 SpaceCut 导出时混音；对已经导出的成片做混音用 `mix`，两者不冲突。
- 自动修改 `project.json` 前会检测 SpaceCut 是否正在运行。正在运行时会阻止写入并返回 3，提示先退出 App，或在确认风险后加 `--force`。
- 回滚只恢复 `project.json`，不会删除工程 `media/` 里已经导入的音乐文件。
- 不搬运受版权保护的流行音乐。`yt-dlp` 只用于下载用户确认有权使用的曲目，下载由用户决定和操作；本 Skill 不代登录，也不提供绕过授权的下载。

## 目录结构

```
spacecut-audio/
├── SKILL.md
├── scripts/
│   ├── audio_tool.py
│   ├── au_model.py
│   ├── au_plan.py
│   ├── au_apply.py
│   ├── au_mix.py
│   ├── au_tts.py
│   └── rules/audio_rules.json
├── references/
│   ├── music-and-licensing.md
│   ├── mixing-recipes.md
│   ├── spacecut-audio-fields.md
│   └── tts-and-voice.md
└── tests/
```

数据目录内容：`plans/` 方案文件、`backups/` 旧媒体文件备份、`tmp/` 临时文件（用完清理）。运行测试：`python3 -m unittest discover -s tests`。
