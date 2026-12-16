---
name: spacecut-frame-check
description: SpaceCut 抽帧检测（spacecut-frame-check）：给即将发布的视频做画面文字与画面形态的发前检测。按时间用 ffmpeg 抽帧，调用 macOS Vision 做中文 OCR 与二维码/条码检测，并用自写画面形态分析判断未裁剪桌面录屏、常驻条带、大面积纯色或黑场；再按可修改的规则包判定同帧域名加转化入口、二维码、常驻商业导航、联系方式、绝对化用语、价格优惠、AI 竞品名露出、其他平台水印等风险，输出中文报告和 JSON，用退出码表达结论。当用户说“抽帧检测”“视频画面检测”“发前检查画面有没有二维码、联系方式、站外引流”“帮我看看这条视频画面会不会被限流”时使用。这是发前预检，不是平台规则的权威解释。
---

# SpaceCut 抽帧检测

给一条即将发布的视频做「画面文字 + 画面形态」的发前检测：按时间抽帧，逐帧做中文 OCR、条码/二维码检测和自写画面形态分析，再按规则包判定，输出中文报告和 JSON，用退出码表达结论。

报告会告诉作者：哪一帧、什么时间码、画面哪个位置、命中了什么文字、触发了哪条规则、为什么、怎么改。

## 能做什么

- 同帧出现域名或链接，同时出现购买、扫码、下载、注册、领取等转化入口：硬拦截。
- 画面里出现二维码或条码：硬拦截。
- 常驻商业导航：顶部或底部同一条带在多数帧稳定出现，且条带文字含购买、官网、下载、领取等入口：警告。
- 录屏里出现素材来源标签、顶部地址栏露出外部域名：警告（地址栏规则依赖 profile 声明的禁止外链平台清单）。
- 手机号、邮箱、微信号等联系方式：警告。
- 绝对化用语、价格或优惠信息、运营名单内的 AI 竞品名、其他平台水印或账号标识：警告。
- 未裁剪的桌面录屏（菜单栏、Dock、窗口边框、大面积壁纸）：观察，不影响退出码。
- 某帧大面积纯色或接近黑场（可能是贴纸遮盖或导出故障）：观察，不影响退出码。
- 白名单：模型名、厂商名与通用工具名、本地开发地址、平台名本身、profile 声明的自有品牌与域名。单独出现不进 findings，和交易引导同帧冲突时转成警告。

## 不做什么

- 不检测音频与口播内容，只看画面。
- 不做图像 logo 识别，水印只通过画面文字与画面形态判断。
- 不判断版权素材，不判断平台真实审核结果。
- 只检测抽帧画面，两帧之间转瞬即逝的闪现可能漏检。

## 环境要求

- macOS，带 Vision 框架（本机在 macOS 26.2 arm64 验证）。
- Python 3.10 及以上，只用标准库，不需要安装任何第三方包。
- `ffmpeg` 与 `ffprobe`（本机在 `/opt/homebrew/bin`），抽 JPEG 帧时已显式加 `format=yuvj420p`，不需要 libass 或 drawtext。
- `swiftc`（本机在 `/usr/bin/swiftc`），用于编译 `scripts/swift/frame_probe.swift`，首次约 5 到 18 秒，之后按源码哈希复用数据目录里的缓存二进制。
- 没有 `swiftc` 或 `ffmpeg` 时不会假装成功：视频模式返回退出码 3 并说明原因；可以用 `--ocr-json` 导入外部识别结果跑完整判定链路。

先跑自检：

```bash
python3 scripts/frame_check.py --doctor
```

自检会检查 Python、ffmpeg、ffprobe、swiftc、探针编译与 Vision 可用性，并给出中文结论。

## 快速开始

```bash
# 完整检测，输出中文报告
python3 scripts/frame_check.py --video /path/to/video.mp4 --platform xiaohongshu

# 输出 JSON 并写入文件
python3 scripts/frame_check.py --video /path/to/video.mp4 --platform douyin --json --out report.json

# 只保留报告，保留抽出的帧到数据目录
python3 scripts/frame_check.py --video /path/to/video.mp4 --platform bilibili --keep-frames --out report.md

# 没有 swiftc 或 ffmpeg 时，用外部识别结果跑判定
python3 scripts/frame_check.py --ocr-json frames.jsonl --platform wechat-channels --json

# 环境自检
python3 scripts/frame_check.py --doctor
```

平台 ID 统一用：`xiaohongshu`、`douyin`、`bilibili`、`wechat-channels`。

## 命令行参数

| 参数 | 说明 |
| --- | --- |
| `--video <文件>` | 待检测的视频文件，视频模式必填 |
| `--platform <ID>` | 发布平台，`xiaohongshu`、`douyin`、`bilibili`、`wechat-channels` 之一 |
| `--data-dir <目录>` | 数据目录，默认 `~/.spacecut-skills`，环境变量 `SPACECUT_SKILLS_HOME` 也可覆盖 |
| `--rules <文件>` | 规则文件，默认 `scripts/rules/frame_rules.json`。复制一份后指向副本即可改规则 |
| `--ocr-json <文件>` | 导入外部识别结果（每帧一行 JSON，字段与自家输出兼容），跳过抽帧与 Swift 识别 |
| `--json` | 在标准输出打印 JSON，而不是中文文本报告 |
| `--out <文件>` | 把报告写入文件：`.json` 后缀写 JSON，其他后缀写中文文本报告。写入是原子的 |
| `--keep-frames` | 保留抽出的帧到数据目录 `runs/<批次>/frames` |
| `--bucket <秒>` | 分桶间隔，默认 3.0，每桶取桶首帧 |
| `--edge-seconds <秒>` | 开头和结尾的加密区秒数，默认 15.0 |
| `--edge-fps <帧率>` | 首尾加密区帧率，默认 2.0 |
| `--no-swift` | 禁用 Swift 探针，等价于环境变量 `SPACECUT_FC_NO_SWIFT=1`，用于降级与排查 |
| `--doctor` | 检查 ffmpeg、swiftc 与 Vision 可用性 |
| `--help` | 打印帮助 |

## 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 通过：没有硬拦截和警告（可能有观察项） |
| `10` | 有警告：没有硬拦截，有 warn 层命中，或白名单与交易引导同帧冲突 |
| `20` | 有硬拦截：block 层命中 |
| `2` | 参数或输入错误：平台不合法、文件不存在、规则或识别结果格式错误等 |
| `3` | 环境不满足：没有 swiftc、ffmpeg、ffprobe，或 Vision 不可用，或抽帧、探针运行失败 |

## 抽帧规则

- 按源 PTS 分桶，默认每 3 秒一桶取桶首帧。
- 开头和结尾各 15 秒加密到 2 fps；与加密区有交集的桶整桶加密；视频不足两端加密区之和时全程 2 fps。
- 宽度上限 1080：`scale='min(1080,iw)':-2`，JPEG 强制 `format=yuvj420p`，`-q:v 3`。
- 抽帧计划是纯函数 `fc_sampling.plan_frames`，单元测试直接测它，不依赖真实视频。

## 规则包与 profile

- 规则文件：`scripts/rules/frame_rules.json`。每条规则带 `id`、`layer`（block / warn / observe / allow）、`title`、`platforms`、`detector`、`thresholds`、`provenance`（platform_policy / observation / heuristic / convention / user_declared）、`evidence`、`why`、`fix`、`counterexamples`。
- 改规则：复制规则文件，用 `--rules` 指向副本。判断口径与字段含义见 `references/rules.md`。
- profile 文件：`<数据目录>/profile.json`，默认 `~/.spacecut-skills/profile.json`。示例：

```json
{
  "brand": "SpaceCut",
  "domains": ["spacecut.cn"],
  "no_external_link_platforms": ["xiaohongshu", "douyin"]
}
```

- 规则里用 `{{brand}}`、`{{domains}}` 占位符，或用 `requires_profile`、`platforms_from_profile` 引用字段。没有 profile 或字段缺失时，相关规则自动跳过并在报告「未覆盖的检查项」里写明原因。
- 白名单规则单独命中不进入 findings，其文字在其他文本规则评估前会被遮蔽；同一帧出现 `signals.transaction_keywords` 里的交易引导词时，白名单冲突转成 warn。

## 降级：导入外部识别结果

`--ocr-json` 支持两种格式：

1. 每帧一行 JSON（JSONL），字段与探针输出兼容：`frame`、`time`、`text_lines`、`barcodes`、`visual`。
2. 一个 JSON 对象：`{"video": "...", "duration": 6.0, "width": 1280, "height": 720, "frames": [ ... ]}`。

最小示例：

```json
{"frame": "f_000_0000.0.jpg", "time": 0.0, "text_lines": [{"text": "立即下载", "conf": 0.9, "box": [0.1, 0.1, 0.3, 0.05]}], "barcodes": [], "visual": {"mean_luma": 0.5, "dominant_ratio": 0.2, "black_ratio": 0.0, "is_black": false, "is_solid": false, "desktop": {"untrimmed_score": 0.0, "is_untrimmed": false}, "bands": []}}
```

- 缺少 `time` 时从自家帧文件名 `f_003_0001.5.jpg` 推断。
- 缺少 `barcodes` 字段时条码规则跳过；缺少 `visual` 字段时画面形态规则跳过，原因写入「未覆盖的检查项」。
- 有 `--ocr-json` 时不需要 swiftc 和 ffmpeg 也能跑完整判定并返回正确退出码。

## 数据目录

- 默认 `~/.spacecut-skills/`，可用 `--data-dir` 或环境变量 `SPACECUT_SKILLS_HOME` 覆盖。不允许指向 Skill 目录内部。
- `cache/`：按源码 sha256 缓存的探针二进制，源码变了才重编。
- `runs/<批次>/frames/`：抽出的帧，默认检测结束即删除，加 `--keep-frames` 才保留。
- `profile.json`：可选的自有品牌与域名配置。
- 报告用 `--out` 写到你指定的位置，写入方式为同目录临时文件加 `os.replace` 的原子写。
- Skill 目录本身不写任何运行时数据，也不写密码、cookie、令牌。

## 目录结构

```
spacecut-frame-check/
├── SKILL.md
├── scripts/
│   ├── frame_check.py          # 命令行入口
│   ├── fc_engine.py            # 判定引擎（纯 Python，可单测）
│   ├── fc_sampling.py          # 抽帧计划（纯函数）
│   ├── fc_ocr.py               # 环境探测、ffmpeg 抽帧、Swift 编译调用、结果解析
│   ├── fc_report.py            # 中文报告与 JSON
│   ├── swift/frame_probe.swift # Vision OCR + 条码检测 + 自写画面形态分析
│   └── rules/frame_rules.json  # 规则包
├── references/
│   ├── rules.md                # 规则说明与 profile 写法
│   ├── output.md               # JSON 字段、报告格式、--ocr-json 格式
│   └── troubleshooting.md      # 常见处理
└── tests/                      # unittest，不依赖 ffmpeg / swiftc / 真实视频
```

## 测试

```bash
cd spacecut-frame-check
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
```

单元测试覆盖抽帧计划、识别结果解析、规则判定、否定语境、白名单遮蔽与冲突、报告渲染，不需要 ffmpeg、swiftc 或真实视频。

## 更多说明

- 每条规则的触发条件、为什么、怎么改与反例：`references/rules.md`
- JSON 字段、视觉形态字段含义、时间码与方位格式、外部识别结果格式：`references/output.md`
- 环境不满足、抽帧失败、OCR 不准、误报漏报怎么调：`references/troubleshooting.md`
