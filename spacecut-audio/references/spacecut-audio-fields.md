# SpaceCut 音轨字段说明

本 Skill 只读写工程目录下的 `project.json` 和 `<工程>/media/`，不改 SpaceCut 源码和 App 资源。以下字段和行为来自 SpaceCut 的工程模型与导出逻辑，落到本 Skill 的读写、校验和方案里。

## music

```json
"music": {
  "track": "calm",
  "volume": 0.2,
  "fade": true
}
```

| 字段 | 类型 | 默认值 | 允许值 | 说明 |
|---|---|---|---|---|
| `track` | string 或 null | null | 自带曲目 id、`file:相对工程的路径`、null | null 或空串表示不放。自带 id 为 `lofi`、`warm`、`calm`、`tech`、`upbeat` |
| `volume` | number | 0.2 | 0 到 1 | 相对音乐文件本身的比例，不是 dB |
| `fade` | boolean | true | true 或 false | true 时开头 1 秒淡入、结尾 2 秒淡出；时长不超过 4 秒时不做淡入淡出 |

### 导出时实际音量

SpaceCut 导出时按下面的方式算音乐实际播放音量：

```
实际幅度 = volume * volume * 1.2 * 人声系数
人声系数 = clamp(人声峰值 / 0.5, 0.3, 1.5)，人声峰值未知时按 0.5 算，即系数 1.0
```

换算成 dB：

```
dB = 40 * log10(volume) + 20 * log10(1.2)
```

所以 `volume=0.2` 约 -26.4 dB，`volume=0.243` 约 -23.0 dB，`volume=0.408` 约 -14.0 dB。方案里的换算值和理由都按这条公式给出。

### 自带曲目与导入曲目

SpaceCut 取曲目的逻辑：

- 以 `file:` 开头的 `track`：把 `file:` 后面的相对路径拼到工程目录上，文件存在才算可用。
- 其他字符串：当成自带曲目 id，从 App 的 `Resources/music/<id>.m4a` 取。
- null 或空串：不放配乐。

本 Skill 的 `resolve_track` 与它一致：

- 自带 id 检查是否在规则的自带曲目表里。
- `file:` 曲目只接受工程内相对路径，绝对路径或包含 `..` 的视为不安全；解析后检查文件确实存在。
- 未知字符串或文件缺失都算错误，`status` 返回 20，`apply` 不会把工程写成 SpaceCut 读不到的状态。

## 导入音乐

SpaceCut 导入音乐的行为：

1. 文件名加 `music-` 前缀。
2. 复制到 `<工程>/media/`。
3. `track` 写 `file:media/music-<原文件名>`。

本 Skill 的 `import` 与它保持一致，额外做这些保护：

- 先出方案，字段列出媒体文件复制和 `music.track` 改动，用户确认后才写。
- 目标文件已存在且内容不同时，先把旧文件备份到数据目录 `backups/<工程名>-<时间戳>-<文件名>`，再原子覆盖。
- 复制用临时文件加 `os.replace`，复制完校验大小和 SHA-1 与源文件一致。
- `project.json` 先备份为 `project.json.bak-时间戳`，原子写，写完回读校验 `music.track` 和文件解析结果。
- 校验失败会恢复 `project.json` 和工程 `media/` 里的旧文件。
- 重复导入同一个文件是幂等的：不重复复制、不新建备份。

支持的扩展名：mp3、m4a、wav、aac、flac、ogg、aiff、aif、opus。其他扩展名会被拒绝，请先转换格式再导入。

## audio

```json
"audio": {
  "mic": {
    "gain": 0.0,
    "splits": [1.0, 2.5],
    "parts": [
      {"start": 1.0, "end": 2.5, "gain": -3.0, "muted": false, "removed": false}
    ]
  },
  "system": {
    "gain": 0.0,
    "splits": [],
    "parts": []
  }
}
```

| 字段 | 类型 | 默认值 | 范围 | 说明 |
|---|---|---|---|---|
| `gain` | number | 0 | -60 到 20 dB | 整条轨道的音量。-60 当成没有声音（负无穷） |
| `splits` | number 数组 | [] | 非负秒数 | 只分割这条声音的点，画面不断开 |
| `parts` | 对象数组 | [] | 见下 | 单独改过的片段，没改过的地方不记 |

`parts` 的每一项：

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `start` | number | 必填 | 源时间，秒，非负 |
| `end` | number | 必填 | 源时间，秒，必须大于 `start` |
| `gain` | number | 0 | 这一段额外加减的音量，dB，-60 到 20 |
| `muted` | boolean | false | 这一段静音 |
| `removed` | boolean | false | 这一段删除，时间轴空着，可以恢复 |

要点：

- 时间都是源时间。画面那边剪掉的地方，声音一定跟着剪掉，音画不会错位。
- 整条轨道实际音量 = `gain + part.gain`，再限制在 -60 到 20 dB；`muted`、`removed` 或任一值小于等于 -60 时输出 0。
- 本 Skill 的 `apply` 只写方案里出现的字段。配乐方案通常只设置 `audio.mic.gain` 与 `audio.system.gain`，不会动已有的 `splits` 和 `parts`，写后校验也会确认它们保持原样。
- 超过 3 位小数的 gain 会保留当前值不强行改；只有超出范围或不是数字时，方案才会规整到边界并给出警告。

## tracks

```json
"tracks": {
  "screen": true,
  "zoom": true,
  "camera": true,
  "mic": true,
  "system": true
}
```

- 时间轴左边单独关掉的轨道。关掉的不进画面、不出声，但内容都还在。
- 缺省视为全部 true。
- `screen` 关掉时鼠标点击特效也不响；`mic`、`system` 关掉时对应音轨静音；`camera` 关掉时整个人像不出现。
- 方案只在这些条件成立时建议关掉对应音轨：工程 `media` 里没有该音轨的素材来源，或该音轨整轨音量已经落在 -60 dB 静音下限。其他情况保持原开关。

## 一个已设置配乐的真实工程例子

`2026-11-23-201852.srproj` 的 `project.json` 片段：

```json
"duration" : 11.871240541,
"media" : {
  "screen" : "media/screen.mov",
  "screenHeight" : 2214,
  "screenWidth" : 3420
},
"music" : {
  "fade" : true,
  "track" : "calm",
  "volume" : 0.2
}
```

这个工程没有 `audio` 和 `tracks` 字段，SpaceCut 按默认值处理：两条音轨 gain 为 0，五个轨道开关都是 true。人声源判断为没有旁白，所以 `plan` 会按无旁白范围给 `music.volume` 建议值。轨道开关默认不动；只有加 `--tidy-tracks` 时才会建议关掉没有素材来源的 mic、system 空轨道。

## 写入与备份约定

- 备份文件名：`project.json.bak-YYYYMMDD-HHMMSS`，同一秒重复时追加序号。
- 原子写：同目录临时文件写完后 `os.replace`。
- 校验失败自动从备份恢复，并返回退出码 20。
- `rollback --backup <路径>` 恢复整个 `project.json`，回滚前会先把当前 `project.json` 另存为新的 `.bak-时间戳`，方便撤销回滚。
- 回滚不删除 `media/` 里的文件；旧媒体文件如果需要恢复，请用 `import` 输出里给出的 `media_backup` 路径手工复制回去。
- SpaceCut 正在运行时默认阻止写入，返回 3；确认风险后可加 `--force`。
