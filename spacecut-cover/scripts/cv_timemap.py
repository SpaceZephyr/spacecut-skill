"""源时间、剪后时间、成片时间的换算。

与 SpaceCut 的 TimeMap 保持一致：
保留区间是 cuts 的补集，剪后时间等于保留段累计时间，成片时间等于剪后时间除以 speed。
cover.time 记录的是源时间；SpaceCut --frame 的参数是成片秒数。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def _num(v: Any, default: float = 0.0) -> float:
    if isinstance(v, bool):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return f


def normalize_cuts(cuts: Any, duration: float) -> List[Tuple[float, float]]:
    """合并重叠区间，裁到总时长内，并保证至少留下 0.2 秒。对应 Project.normalize。"""
    if not isinstance(cuts, (list, tuple)):
        return []
    dur = max(0.0, _num(duration))
    cleaned: List[Tuple[float, float]] = []
    for c in cuts:
        if isinstance(c, dict):
            s = min(max(0.0, _num(c.get("start"))), max(0.0, _num(c.get("end"))))
            e = min(dur, max(_num(c.get("start")), _num(c.get("end"))))
        elif isinstance(c, (list, tuple)) and len(c) >= 2:
            s = min(max(0.0, _num(c[0])), max(0.0, _num(c[1])))
            e = min(dur, max(_num(c[0]), _num(c[1])))
        else:
            continue
        if e - s > 0.001:
            cleaned.append((s, e))
    cleaned.sort()
    out: List[Tuple[float, float]] = []
    for s, e in cleaned:
        if out and s <= out[-1][1] + 0.001:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    removed = sum(e - s for s, e in out)
    if dur - removed < 0.2:
        return []
    return out


class TimeMap:
    def __init__(self, project: Dict[str, Any]):
        self.duration = max(0.0, _num(project.get("duration")))
        self.cuts = normalize_cuts(project.get("cuts"), self.duration)
        speed = _num(project.get("speed"), 1.0)
        self.speed = min(4.0, max(0.25, speed if speed > 0 else 1.0))
        segs: List[Tuple[float, float]] = []
        t = 0.0
        for s, e in self.cuts:
            if s > t + 0.0005:
                segs.append((t, s))
            t = max(t, e)
        if self.duration > t + 0.0005:
            segs.append((t, self.duration))
        self.segments: List[Tuple[float, float]] = segs
        self.edited_duration = sum(e - s for s, e in segs)
        self.output_duration = self.edited_duration / self.speed

    def source_to_output(self, src: float) -> float:
        """源时间到成片时间；落在剪掉区间里的源时间吸附到剪切点。"""
        src = _num(src)
        e = 0.0
        for s, t in self.segments:
            if src < s:
                return e / self.speed
            if src <= t:
                return (e + src - s) / self.speed
            e += t - s
        return e / self.speed

    def output_to_source(self, out: float) -> float:
        """成片时间到源时间；超过成片长度时停在最后一帧。"""
        out = max(0.0, _num(out))
        e = out * self.speed
        for s, t in self.segments:
            length = t - s
            if e <= length:
                return s + e
            e -= length
        return self.segments[-1][1] if self.segments else 0.0

    def source_ranges(self, output_start: float, output_end: float) -> List[Tuple[float, float]]:
        """一段成片时间对应的源时间区间，可能跨多个保留段。"""
        ea = max(0.0, _num(output_start)) * self.speed
        eb = max(0.0, _num(output_end)) * self.speed
        out: List[Tuple[float, float]] = []
        e = 0.0
        for s, t in self.segments:
            lo = max(ea, e)
            hi = min(eb, e + (t - s))
            if hi > lo:
                out.append((s + lo - e, s + hi - e))
            e += t - s
        return out

    def in_cut(self, src: Optional[float] = None) -> bool:
        if src is None:
            return False
        v = _num(src)
        return any(s - 1e-9 <= v <= e + 1e-9 for s, e in self.cuts)

    def describe(self) -> Dict[str, Any]:
        return {
            "duration": round(self.duration, 3),
            "cuts": [{"start": round(s, 3), "end": round(e, 3)} for s, e in self.cuts],
            "speed": self.speed,
            "segments": [{"start": round(s, 3), "end": round(e, 3)} for s, e in self.segments],
            "edited_duration": round(self.edited_duration, 3),
            "output_duration": round(self.output_duration, 3),
        }


def frame_command(project_dir: str, output_time: float, out_png: str, app_path: str) -> List[str]:
    """SpaceCut 抓帧命令，注意第二个参数是成片秒数。"""
    return [app_path, "--frame", str(project_dir), "{:.3f}".format(max(0.0, float(output_time))), str(out_png)]
