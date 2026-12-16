# 输出字段与格式

## 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 通过：没有硬拦截和警告（可能有观察项） |
| `10` | 有警告：没有硬拦截，有 warn 层命中，或白名单与交易引导同帧冲突 |
| `20` | 有硬拦截：block 层命中 |
| `2` | 参数或输入错误 |
| `3` | 环境不满足，或抽帧、探针运行失败 |

## 时间码与方位

- 时间码格式为 `mm:ss.s`，例如 `00:03.5`、`01:05.3`、`60:00.0`。
- 位置由中文方位加归一化坐标组成，例如 `顶部居中 (x=0.401, y=0.052, w=0.201, h=0.180)`。
- 坐标原点在画面左上角，`x`、`y`、`w`、`h` 都是相对画面宽高的 0 到 1 数值。
- 方位按文字框中心点划分：水平方向左中右各占三分之一，垂直方向顶部、中部、底部各占三分之一。九种结果是：左上、顶部居中、右上、左侧中部、画面中央、右侧中部、左下、底部居中、右下。

## JSON 顶层结构

`--json` 或 `--out xxx.json` 输出的结构：

```json
{
  "schema_version": "1.0",
  "tool": "spacecut-frame-check",
  "generated_at": "2026-12-16T01:15:27+08:00",
  "verdict": {
    "code": "block",
    "exit_code": 20,
    "label": "硬拦截",
    "summary": "发现 1 项硬拦截、5 项警告、0 项观察，建议修改后再发布。",
    "counts": {"block": 1, "warn": 5, "observe": 0}
  },
  "input": {},
  "profile": {},
  "frames": [],
  "findings": [],
  "skipped_rules": [],
  "uncovered": [],
  "stats": {}
}
```

各字段：

- `verdict.code`：`block`、`warn`、`pass` 之一。
- `verdict.exit_code`：与进程退出码一致，20、10、0。
- `verdict.label`：硬拦截、有警告、通过。
- `verdict.counts`：各层命中的 finding 条数，不含 allow 单独命中。
- `input`：输入摘要，字段见下。
- `profile`：`present`、`path`、`keys`。
- `frames`：帧清单与每帧识别结果，按时间升序。
- `findings`：命中列表，按层与最早命中时间排序。
- `skipped_rules`：被跳过的规则数组，每项含 `id`、`title`、`reason`。
- `uncovered`：未覆盖的检查项，包含固定说明、本次数据缺口与已跳过规则的原因。
- `stats`：统计数字，含 `frames`、`text_lines`、`barcodes`、`frames_with_visual`、`allow_matches`、`findings`。

## input 字段

| 字段 | 说明 |
| --- | --- |
| `mode` | `video`（视频抽帧检测）或 `ocr_json`（外部识别结果导入） |
| `video`、`video_name` | 视频绝对路径与文件名，没有则为 `null` |
| `platform`、`platform_label` | 平台 ID 与中文名 |
| `duration`、`duration_timecode` | 时长秒数与时间码。`ocr_json` 模式且没有提供视频时取识别结果里的时长或最大帧时间 |
| `width`、`height`、`fps` | 分辨率与帧率，来自 ffprobe 或识别结果元数据 |
| `sampling` | 视频模式的抽帧参数：`bucket`、`edge_seconds`、`edge_fps`、`duration`；外部导入为 `null` |
| `ocr_json` | 外部识别结果路径，没有则为 `null` |
| `rules_path`、`rules_version`、`rules_schema_version` | 规则文件路径与版本 |
| `profile_path`、`profile_present` | profile 路径与是否存在 |
| `frames_dir`、`frames_kept` | 保留的帧目录；没加 `--keep-frames` 时为 `null` 与 `false` |
| `elapsed_seconds` | 本次检测耗时 |

## frames 每帧字段

```json
{
  "index": 0,
  "time": 0.0,
  "timecode": "00:00.0",
  "file": "f_000_0000.0.jpg",
  "width": 1280,
  "height": 720,
  "text_lines": [
    {"text": "立即下载", "conf": 0.5, "box": [0.05, 0.04, 0.46, 0.05]}
  ],
  "barcodes": [
    {"sym": "QR", "payload": "https://shop.example.com/pay", "conf": 1.0, "box": [0.71, 0.26, 0.18, 0.31]}
  ],
  "visual": {},
  "error": "仅识别失败时出现"
}
```

- `text_lines`：Vision 文本识别结果，`box` 为归一化 `[x, y, w, h]`，`conf` 为 0 到 1 置信度。
- `barcodes`：条码检测结果，`sym` 已去掉 `VNBarcodeSymbology` 前缀（例如 `QR`、`CODE128`、`EAN13`），`payload` 不可解析时为空字符串。
- `visual`：自写画面形态分析结果，字段见下。

## visual 字段

```json
{
  "width": 1280,
  "height": 720,
  "mean_luma": 0.5,
  "dominant_ratio": 0.2,
  "black_ratio": 0.0,
  "is_black": false,
  "is_solid": false,
  "desktop": {
    "menubar": 0.0,
    "dock": 0.0,
    "border": 0.0,
    "wallpaper": 0.25,
    "untrimmed_score": 0.0,
    "is_untrimmed": false
  },
  "bands": [
    {"edge": "top", "y0": 0.0, "y1": 0.12, "color": [28, 73, 141], "uniformity": 0.86}
  ]
}
```

- 分析方式：把帧缩到最长边约 180 到 320 像素的小位图，按像素统计，只用 CoreGraphics 和纯 Swift 计算。
- `mean_luma`：平均亮度，0 到 1。
- `dominant_ratio`：面积最大的 16 级量化颜色占比。达到 0.97 时 `is_solid` 为真。
- `black_ratio`：近黑像素（亮度低于 12）占比。达到 0.92 或平均亮度低于 0.045 时 `is_black` 为真。
- `desktop.menubar`：顶部 4% 条带的均匀度、横向边缘密度，以及高度在画面 1.2% 到 5.5% 之间是否有贯穿整行的颜色分界。
- `desktop.dock`：底部 8.5% 条带中间 70% 宽度的边缘密度、颜色块数量和均匀度。
- `desktop.border`：贯穿高度 45% 以上的竖线数量（没有竖线记 0）加贯穿宽度 45% 以上的横线数量，除以 3 后截到 0 到 1。
- `desktop.wallpaper`：外圈 4% 边框的主色占比，只作为其他信号的辅助加分。
- `untrimmed_score`：核心分取菜单栏乘 0.95、Dock 乘 0.85、边框乘 0.55 的最大值，再加最多 0.10 的壁纸加分。达到 0.55 时 `is_untrimmed` 为真。
- `bands`：从顶部和底部向内扫描出的常驻条带候选。行主色占比不低于 0.5 且颜色相近时继续延伸，条带高度在画面 2% 到 28% 之间且整体主色占比不低于 0.6 时记录。`edge` 为 `top` 或 `bottom`，`y0`、`y1` 为归一化纵坐标，`color` 为平均 RGB，`uniformity` 为条带内主色占比。

## findings 字段

```json
{
  "rule_id": "FC-BLOCK-QRCODE",
  "layer": "block",
  "rule_layer": "block",
  "title": "画面里出现二维码或条码",
  "provenance": "heuristic",
  "confidence": 0.95,
  "count": 10,
  "evidence": "命中 10 处条码或二维码。",
  "why": "为什么命中这条",
  "fix": "怎么改",
  "hits": [
    {
      "time": 0.0,
      "timecode": "00:00.0",
      "frame": "f_000_0000.0.jpg",
      "box": [0.71, 0.26, 0.18, 0.31],
      "region": "右侧中部 (x=0.710, y=0.261, w=0.176, h=0.313)",
      "text": "QR https://shop.example.com/pay",
      "detail": "检测到条码类型 QR，内容：https://shop.example.com/pay"
    }
  ]
}
```

- `layer`：这条 finding 的实际处理层。
- `rule_layer`：规则原本的层。白名单冲突时 `rule_layer` 为 `allow`，`layer` 为 `warn`，并带 `"conflict": true`。
- `count`：命中总数。`hits` 最多保存 30 条，超过时带 `"truncated": true`；文本报告最多展示 8 条。
- 可选 `note`：补充说明，例如观察项「只影响观感，不是违规」。

## 中文文本报告

文本报告分四段：

1. 标题、结论与摘要。
2. 输入：模式、视频、平台、时长、分辨率、帧率、抽帧参数、规则版本、profile 状态、帧文件是否保留、耗时。
3. 命中列表（硬拦截与警告），以及观察项（只提示，不影响退出码）。每条 finding 列出规则、层、依据、置信度、每处命中的时间码、帧文件、方位坐标、命中文字、说明、证据、为什么、怎么改。
4. 白名单命中数与未覆盖的检查项，包括固定说明、数据缺口和跳过规则的原因。

## --ocr-json 格式

每帧一行 JSON（JSONL），字段与探针输出兼容：

```json
{"frame": "f_000_0000.0.jpg", "time": 0.0, "width": 1280, "height": 720, "text_lines": [{"text": "立即下载", "conf": 0.9, "box": [0.1, 0.1, 0.3, 0.05]}], "barcodes": [{"sym": "QR", "payload": "https://example.com", "conf": 1.0, "box": [0.4, 0.4, 0.2, 0.2]}], "visual": {"mean_luma": 0.5, "dominant_ratio": 0.2, "black_ratio": 0.0, "is_black": false, "is_solid": false, "desktop": {"menubar": 0.0, "dock": 0.0, "border": 0.0, "wallpaper": 0.0, "untrimmed_score": 0.0, "is_untrimmed": false}, "bands": []}}
```

也可以是一个 JSON 对象，把各帧放进 `frames` 数组，顶层可带 `video`、`duration`、`width`、`height`、`fps`。

解析规则：

- `frame` 必填；`time` 缺失时从文件名 `f_数字_秒数.jpg` 推断，推断不出会返回退出码 2。
- `text_lines` 里 `conf` 缺失按 0 处理，空文字行会丢弃；`box` 缺失或格式不对时按整幅画面 `[0, 0, 1, 1]` 处理。
- `barcodes` 里的 `sym` 兼容 `VNBarcodeSymbologyQR` 写法，会自动规范化成 `QR`。
- 只有每帧都带 `barcodes` 字段时才认为条码检测覆盖完整；否则条码规则跳过并写入未覆盖项。
- 只要有任意一帧带 `visual` 字段就启用画面形态规则；缺少 `visual` 的帧会在未覆盖项里注明数量。

## 一个可复现的端到端样例

测试素材是一张 1280x720 面板：顶部深蓝条带写「SpaceCut 官网 spacecut.cn 立即下载」，主体写「限时优惠 仅需 99 元」「扫码领取完整教程」「联系微信：spacecut_888」「本工具是全网第一的视频助手」，右下角是内容为 `https://shop.example.com/pay` 的二维码；后接 1 秒带菜单栏和 Dock 的桌面画面。用 ffmpeg 编成 6 秒视频，配 profile `{"brand": "SpaceCut", "domains": ["spacecut.cn"], "no_external_link_platforms": ["xiaohongshu", "douyin"]}`，平台 `xiaohongshu`，结果是退出码 20，5 条警告加 1 条硬拦截：

- 硬拦截：`FC-BLOCK-QRCODE`，二维码内容解析正确。
- 警告：`FC-ALLOW-BRAND-OWNED` 冲突、`FC-WARN-ABSOLUTE-TERMS`、`FC-WARN-CONTACT`、`FC-WARN-PERSISTENT-NAV`（顶部条带覆盖 10/12 帧）、`FC-WARN-PRICE-PROMO`。
