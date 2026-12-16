# 常见处理

## 先跑自检

```bash
python3 scripts/frame_check.py --doctor
```

自检逐项检查 Python、ffmpeg、ffprobe、swiftc、探针编译与 Vision 自检，任何一项不满足都会给出中文原因与建议，并返回退出码 3。

## 没有 swiftc

现象：视频模式返回退出码 3，提示「未找到 swiftc，无法编译 Vision 探针」。

处理：

1. 安装 Xcode 命令行工具：`xcode-select --install`，装完再跑 `--doctor`。
2. 暂时没有 swiftc 的机器，用 `--ocr-json` 导入其他机器产出的识别结果跑完整判定链路，退出码与报告不受影响。

排查时还可以用 `--no-swift` 或环境变量 `SPACECUT_FC_NO_SWIFT=1` 主动禁用 Swift 探针，确认降级提示是否符合预期。

## 没有 ffmpeg 或 ffprobe

现象：视频模式返回退出码 3，提示缺少 ffmpeg 或 ffprobe。

处理：安装 ffmpeg（`brew install ffmpeg`），或改用 `--ocr-json`。只有 `--ocr-json` 模式完全不需要 ffmpeg 和 swiftc。

抽帧必须显式加 `format=yuvj420p`，否则 mjpeg 编码器会报 `Non full-range YUV is non-standard` 并失败。本工具已经内置，不需要手工处理。环境里没有 libass 和 drawtext 也不影响本工具，本工具不烧字幕、不画文字。

## 探针编译失败或 Vision 不可用

现象：`--doctor` 显示「探针编译: 失败」或「Vision: 不可用」。

处理：

1. 看 `--doctor` 输出里的具体原因，常见是命令行工具许可未接受或系统版本不匹配。
2. 删掉缓存重新编译：删除 `<数据目录>/cache/frame-probe-*` 后再跑一次。
3. 仍然失败时用 `--ocr-json` 先完成判定。

探针二进制按源码 sha256 命名并缓存到 `<数据目录>/cache/`，源码没变就直接复用，源码一变会重新编译并清理旧文件。

## 抽帧失败

现象：返回退出码 3，提示「抽帧失败（N 帧）」或「抽帧数量不足」。

处理：

1. 先用 `ffprobe -v error -select_streams v:0 -show_entries stream=width,height:format=duration -of json 视频文件` 确认文件可读、有视频流、时长有效。
2. 确认视频路径没有特殊字符问题，或把视频复制到简单路径再试。
3. 检查数据目录所在磁盘是否可写、空间是否充足。
4. 视频时长极短或帧率异常时，可以调大 `--edge-seconds` 或把 `--bucket` 调小，确认抽帧计划合理。

## 数据目录问题

- 默认数据目录是 `~/.spacecut-skills`，可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖。
- 数据目录不允许指向 Skill 目录内部，否则返回退出码 2。
- 抽出的帧默认在检测完成或失败后删除；加 `--keep-frames` 会保留在 `<数据目录>/runs/<批次>/frames`，报告里会写出目录。批次多了可以手动删除旧的 `runs/` 子目录。
- 根目录下的 `profile.json` 是可选配置，删掉后依赖 profile 的规则自动跳过并在未覆盖项里说明。

## OCR 认错或漏字

现象：画面明明有文字，但报告里没命中；或者命中的文字与画面略有出入。

处理：

1. 先看 JSON 输出里对应帧的 `text_lines`，确认文字是否被识别、置信度多少。Vision 对本机中文识别通常准确，但极小字号、低对比度、花字或艺术字可能识别失败。
2. 抽帧宽度上限 1080，小字会被缩小。需要更高精度时可以修改规则里的 `min_confidence`，或把画面文字放大后重新导出视频。
3. 部分中文行的置信度就是 0.3 左右，默认阈值已设为 0.3。如果误报较多，把 `defaults.min_text_conf` 和对应规则的 `thresholds.min_confidence` 调高到 0.5。
4. 外部识别结果里字段缺失或格式不对会返回退出码 2，错误信息会指出第几行。

## 误报怎么调

1. 先确认不是否定语境：报告里的「识别原文」会显示整行原文，如果句子里有「不要写」「避免使用」「例如」等提示，正常应该被跳过。没跳过时可以扩充该规则的 `negations`。
2. 单个词误报：把词从规则 `patterns` 里删掉，或把这条规则的 `layer` 从 `block` 降到 `warn`、或从 `warn` 降到 `observe`。
3. 竞品名误报：名单在 `FC-WARN-AI-COMPETITOR` 的 `patterns` 里，按运营需要增减；测评对比类内容可以忽略这条警告。
4. 常驻条带误报：条带需要同时满足稳定出现和含入口词。可调高 `min_frame_ratio`、`min_band_height`，或从 `keywords` 删词。
5. 未裁剪桌面录屏误判：它只是观察项，不影响退出码。若应用内部顶栏被误判，可调高 `min_score`（默认 0.55），或复制规则文件后把这条规则删掉。
6. 白名单不够：把自有品牌、自有域名、自有账号相关字段写进 `profile.json`，或在 `FC-ALLOW-*` 规则的 `patterns` 里补充。

## 漏报怎么调

1. 确认对应规则没有被跳过：看报告「未覆盖的检查项」里的跳过规则原因，常见是没配 profile，或平台不在 `no_external_link_platforms` 清单里，或识别数据缺 `barcodes`、`visual` 字段。
2. 确认文字置信度没被阈值过滤：看 JSON 里 `text_lines` 的 `conf`。
3. 抽帧间隔 3 秒可能漏掉短暂闪现。想更密可以调小 `--bucket`，例如 `--bucket 1`；首尾加密区可以调大 `--edge-seconds` 或 `--edge-fps`。
4. 二维码很小或严重倾斜可能检不出。这是 Vision 条码检测的边界，发前建议人工再看一眼画面。

## 隐私与安全

- 工具不保存、不打印任何密码、cookie、令牌，也不联网。
- 抽出的帧、探针缓存、报告都放在数据目录或 `--out` 指定位置，不写 Skill 目录。
- 使用 `--out` 写入报告时先写同目录临时文件再 `os.replace`，中途失败不会留下半截报告。
- 若把报告或识别结果发给别人，注意画面文字里可能带有 OCR 出的手机号、微信号等联系方式。
