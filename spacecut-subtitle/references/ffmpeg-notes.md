# ffmpeg 与字幕封装说明

## 本机实测情况

本机 `ffmpeg` 为 8.1（`/opt/homebrew/bin/ffmpeg`）：

- **没有 libass**：`ffmpeg -hide_banner -filters` 里没有 `subtitles` 和 `ass` 滤镜，所以不能用 ffmpeg 把 SRT / ASS 烧进画面。
- 有 `drawbox` 滤镜。
- 编码器列表里有 `mov_text`、`srt`、`ass`，可以把 SRT 作为 `mov_text` 软字幕流封装进 MP4 / MOV 容器。
- 已用合成视频验证：`-c copy -c:s mov_text` 封装后，`ffprobe` 能看到 `h264` 视频流和 `mov_text` 字幕流。

## 检测方法

`--doctor` 会检查并输出：

- `ffmpeg`、`ffprobe` 是否存在；
- `ffmpeg -hide_banner -filters` 里是否有 `subtitles` 或 `ass` 滤镜（libass）；
- `ffmpeg -hide_banner -encoders` 里是否有 `mov_text`；
- 是否有 `drawbox`。

等价的手工检查：

```bash
ffmpeg -hide_banner -filters | grep -E 'subtitles| ass |drawbox'
ffmpeg -hide_banner -encoders | grep mov_text
```

## 软字幕封装（默认路径）

`--mux-out <输出.mp4>` 默认走软字幕：

```bash
ffmpeg -y -hide_banner -loglevel error \
  -i <视频> -i <字幕.srt> \
  -map 0 -map 1:0 \
  -c copy -c:s mov_text -metadata:s:s:0 language=chi \
  <输出.mp4>
```

脚本实际执行时：

1. 先输出改动方案（目标文件、改动前状态、改动后说明、影响），用户确认后才执行。
2. 输出到同目录临时文件，`ffprobe` 校验流信息（必须有视频流；软字幕模式必须有 `mov_text` 字幕流）。
3. 覆盖已有成片时先备份为 `<文件名>.bak-时间戳`，校验通过后 `os.replace` 原子替换，并给出回滚命令。
4. 校验失败时清理临时文件，不破坏原文件。

手工校验封装结果：

```bash
ffprobe -v error -show_entries stream=index,codec_type,codec_name -of compact <输出.mp4>
```

## 烧录与降级

- `--burn` 配合 `--mux-out` 时，如果本机 ffmpeg 有 libass，用 `subtitles` 滤镜烧录；如果没有 libass（本机就是这种情况），方案里会明确写出无法烧录，并自动改用 `mov_text` 软字幕，不中断流程。
- 如果一定要烧录字幕，用 SpaceCut 自己的导出：
  `"/Applications/SpaceCut.app/Contents/MacOS/SpaceCut" --export <工程> <输出.mp4>`
  SpaceCut 会把工程里的 `subtitles.cues` 渲染进成片；具体参数可在确认后由用户选择输出路径再执行。
- SpaceCut CLI 还支持 `--export <工程> <输出.gif>`、`--fps N`、`--res N`、`--hevc`、`--gif`、`--make-import <草稿> <成片> [--title] [--srt]`、`--open`、`--mcp`、`--transcribe`。本 Skill 只使用工程文件、`--mcp` 和 `--transcribe` 相关能力；不依赖 `--make-import`。

## 本机 ASR 降级

- 本机 `whisper` CLI 已实测不可靠：`--model small --device mps` 会因 NaN logits 报错；`--model large-v3-turbo` 在 CPU 上转写 12 秒音频曾挂起 4 分 37 秒。因此不能把它放在主流程里无保护地等待。
- 脚本把 ASR 做成可插拔降级（`sub_sources.ASR_PROVIDERS`）：
  - 只在没有 `analysis.json`、没有字幕、没有 SRT / 文本输入时才尝试；
  - 使用 `--model tiny --device cpu --language zh --word_timestamps True`，带硬超时（`--asr-timeout`，默认 20 秒）；
  - 超时会杀掉整个进程组并返回失败，主流程继续给出明确的降级或不可用说明，不会卡住；
  - `--doctor` 会生成 1 秒合成音频做一次带超时的冒烟测试（`--doctor-timeout`，默认 15 秒），超时或失败按不可用报告。
- 在 Agent 对话或自动化流程里，更推荐先在 SpaceCut 里生成 `analysis.json`，或提供已有 SRT / 口播稿，而不是依赖本机 whisper。
