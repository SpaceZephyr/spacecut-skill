"""抽帧计划：纯函数，不依赖 ffmpeg、Swift 或真实视频。

规则：
1. 全片按源 PTS 分桶，默认每 3 秒一桶，取桶首帧（桶起点）。
2. 开头和结尾各 edge_seconds 秒（默认 15 秒）加密到 edge_fps（默认 2 fps）。
3. 与加密区有交集的桶整桶加密；视频不足两端加密区之和时全程加密。
4. 输出 (时间秒, 文件名) 的有序列表，时间严格递增，文件名唯一且可排序。
"""

from __future__ import annotations

import re
from typing import List, Tuple

DEFAULT_BUCKET = 3.0
DEFAULT_EDGE_SECONDS = 15.0
DEFAULT_EDGE_FPS = 2.0

_EPS = 1e-9
_FILENAME_RE = re.compile(r"^f_(\d+)_(\d+(?:\.\d+)?)\.jpg$")


def frame_filename(index: int, t: float) -> str:
    """生成确定性的帧文件名，例如 f_000_0000.0.jpg。"""
    return "f_{:03d}_{:06.1f}.jpg".format(index, t)


def time_from_filename(name: str):
    """从自家帧文件名推断时间（秒），推断不出返回 None。"""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    m = _FILENAME_RE.match(base)
    if not m:
        return None
    try:
        return float(m.group(2))
    except ValueError:
        return None


def plan_frames(
    duration: float,
    bucket: float = DEFAULT_BUCKET,
    edge_seconds: float = DEFAULT_EDGE_SECONDS,
    edge_fps: float = DEFAULT_EDGE_FPS,
) -> List[Tuple[float, str]]:
    """根据视频时长生成抽帧计划，返回 [(时间秒, 文件名), ...]。"""
    try:
        duration = float(duration)
        bucket = float(bucket)
        edge_seconds = float(edge_seconds)
        edge_fps = float(edge_fps)
    except (TypeError, ValueError):
        raise ValueError("时长和抽帧参数必须是数字")
    if duration != duration or duration <= 0:
        raise ValueError("视频时长必须大于 0")
    if bucket != bucket or bucket <= 0:
        raise ValueError("分桶间隔必须大于 0")
    if edge_seconds != edge_seconds or edge_seconds < 0:
        raise ValueError("首尾加密时长不能小于 0")
    if edge_fps != edge_fps or edge_fps <= 0:
        raise ValueError("加密帧率必须大于 0")

    edge_len = max(0.0, edge_seconds)
    head_end = min(duration, edge_len)
    tail_start = max(0.0, duration - edge_len)
    step = 1.0 / edge_fps
    has_edge = edge_len > 0 and (head_end > _EPS or tail_start < duration - _EPS)

    times: List[float] = []

    def add_time(t: float) -> None:
        t = round(t, 3)
        if t < -_EPS or t >= duration - _EPS:
            return
        if t < 0:
            t = 0.0
        if not times or t > times[-1] + _EPS:
            times.append(t)

    k = 0
    while True:
        b = round(k * bucket, 3)
        if b >= duration - _EPS:
            break
        end = min(duration, round(b + bucket, 3))
        # 与首尾加密区有交集则整桶加密，否则只取桶首帧
        touches_edge = has_edge and (b < head_end - _EPS or end > tail_start + _EPS)
        if touches_edge:
            j = 0
            while True:
                t = round(b + j * step, 3)
                if t >= end - _EPS or t >= duration - _EPS:
                    break
                add_time(t)
                j += 1
        else:
            add_time(b)
        k += 1

    return [(t, frame_filename(i, t)) for i, t in enumerate(times)]


def plan_summary(
    duration: float,
    bucket: float = DEFAULT_BUCKET,
    edge_seconds: float = DEFAULT_EDGE_SECONDS,
    edge_fps: float = DEFAULT_EDGE_FPS,
) -> dict:
    """给报告用的抽帧参数摘要。"""
    return {
        "bucket": float(bucket),
        "edge_seconds": float(edge_seconds),
        "edge_fps": float(edge_fps),
        "duration": round(float(duration), 3) if duration else duration,
    }
