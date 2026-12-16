# 成片混音配方

`mix` 子命令面向已经导出的成片，只重编码音轨，不重编码画面。工程里的配乐由 SpaceCut 导出时自己混音，不要拿这里的步骤替代工程里的 `music` 设置。

## 目标数值

- 成片整体响度：-14 LUFS，真峰 -1 dBTP，响度范围 LRA 11。
- 前景音（旁白或视频自带音轨）：先归一化到 -16 LUFS，真峰 -1.5 dBTP，再进混音。
- BGM 增益：有前景音取 -23 dB（范围 -26 到 -20 dB）；无前景音取 -14 dB（范围 -16 到 -12 dB）。
- 淡入淡出：BGM 默认淡入 1 秒、淡出 1 秒，可调。时长小于等于 0.5 秒时不做淡入淡出；淡入淡出各自不超过视频时长的三分之一。

## 管线

1. **对齐长度**：BGM 用 `-stream_loop -1` 无限循环，滤镜链尾部用 `apad` 补静音、`atrim=start=0:end=视频时长` 截断；ffmpeg 输出再加 `-t 视频时长`。视频里的前景音也先 `apad` 再 `atrim`，保证和人声 key 同时结束。
2. **BGM 处理**：`aresample=48000`、`aformat=channel_layouts=stereo`、`volume=<BGM dB>dB`、`afade=t=in`、`afade=t=out`、`apad`、`atrim`。
3. **前景音处理**：`aresample=48000`、`aformat=channel_layouts=stereo`、`apad`、`atrim`、`loudnorm=I=-16:TP=-1.5:LRA=11`。`--voice` 存在时用旁白文件，否则用视频自带音轨；两者同时存在时不混视频原声。
4. **压音 ducking**：有前景音且有 BGM 时默认开启，key 是前景音，被压的是 BGM：

   ```
   [fg]asplit=2[fgmix][fgkey]
   [bg][fgkey]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[bgd]
   [fgmix][bgd]amix=inputs=2:normalize=0
   ```

   `threshold` 越低越容易触发下沉，`ratio` 越大压得越狠，`release` 300 毫秒避免人声停顿时抽气。`sidechain` 的 key 不能接反。
5. **最终响度与截断**：合并后 `atrim=start=0:end=视频时长`，再做 `loudnorm=I=-14:TP=-1.0:LRA=11`。
6. **封装**：`-map 0:v:0 -map [aout] -t 视频时长 -c:v copy -c:a aac -b:a 192k`，mp4、mov、m4v 加 `-movflags +faststart`。

`amix` 必须带 `normalize=0`，否则两路会被同时压半，音量忽大忽小。

## 纯 BGM（无前景音）配方

BGM 单独铺底时不需要 sidechain 和 amix：

```
[1:a]aresample=48000,aformat=channel_layouts=stereo,volume=-14.00dB,
     afade=t=in:st=0:d=1.000,afade=t=out:st=9.000:d=1.000,
     apad,atrim=start=0:end=10.000,
     loudnorm=I=-14:TP=-1.0:LRA=11[aout]
```

配合 `-stream_loop -1 -i bgm -map 0:v:0 -map [aout] -t 10 -c:v copy -c:a aac -b:a 192k`。

## 滤镜缺失时的降级

用 `doctor` 或 `ffmpeg -hide_banner -filters` 查看本机滤镜。`mix` 每次运行前都会探测一次：

| 缺失滤镜 | 行为 | 结果 |
|---|---|---|
| `loudnorm` | 跳过前景音与成片响度归一，只保留增益和混合 | 给警告，返回码 10 |
| `sidechaincompress` | 跳过压音，并把 BGM 增益再降低 4 dB（例如 -23 变成 -27） | 给警告，返回码 10 |
| `afade` | 跳过首尾淡入淡出 | 给警告，返回码 10 |
| `amix` | 无法合并多路音频 | 报环境错误，返回码 3 |

`doctor` 会把缺失项列出来：缺少 `amix` 算错误，缺少其余三个算警告并提示会走降级。

## 常见坑

- `amix` 不加 `normalize=0`：两轨同时变小，音量起伏明显。
- BGM 比视频短又不循环：后半段直接静音。
- 不做 `loudnorm`：换平台或改音量后忽大忽小。
- ducking 的 sidechain 接反：人声被压没，BGM 反而一直大。
- 输出路径和输入相同：会拒绝，必须给新的 `--out`，已存在时还要加 `--overwrite`。
- 带 `--voice` 时视频原声会被替换掉，这是有意行为；想保留视频原声就把旁白先混进视频再走混音，或不要传 `--voice`。

## 实测命令

混完后用 ffprobe 和 `loudness` 复核，不要只相信 ffmpeg 返回码：

```bash
# 确认时长、音轨存在、视频编码未变
ffprobe -v error -show_entries format=duration:stream=codec_type,codec_name -of json <输出.mp4>

# 确认画面流未被重编码：比较画面包的流哈希
ffmpeg -v error -i <输入.mp4> -map 0:v:0 -c copy -f streamhash -hash md5 -
ffmpeg -v error -i <输出.mp4> -map 0:v:0 -c copy -f streamhash -hash md5 -

# 测整体响度与真峰
python3 scripts/audio_tool.py loudness <输出.mp4>
```

`mix` 成功后会自己再测一次输出响度并写进结果；偏离 -14 LUFS 超过容差（默认 1.5 LU）或真峰过高时给警告并返回 10。
