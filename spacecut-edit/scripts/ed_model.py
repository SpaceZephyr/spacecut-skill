#!/usr/bin/env python3
"""SpaceCut 工程读写、剪切归一化、时间换算（TimeMap）与词级时间解析。

所有时间都是源时间（秒）。只读写工程文件，不调用 SpaceCut 源码，也不改 App 资源。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_WARN = 10
EXIT_PROBLEM = 20
EXIT_USAGE = 2
EXIT_ENV = 3

PUNCT_RE = re.compile(r"[\s\u3000，。！？；：、,.!?;:'\"“”‘’（）()《》【】\[\]{}<>…·\-_/\\|&%$#@~`^*+=]")


class EditError(Exception):
    """带退出码的错误。"""

    def __init__(self, message: str, code: int = EXIT_ENV, details: list[str] | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or []


def r3(x: float) -> float:
    return round(float(x) + 0.0, 3)


def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


# ---------------------------------------------------------------------------
# 剪切区间：与 SpaceCut Project.normalize / Project.subtract 语义一致
# ---------------------------------------------------------------------------


def normalize_cuts(cuts: list[dict[str, float]], duration: float) -> list[dict[str, float]]:
    """夹到 0 到 duration，丢掉长度不超过 0.001 的区间，按起点排序并合并重叠或间隔不超过 0.001 的区间。

    合并后如果剩下不足 0.2 秒，SpaceCut 会整段清空 cuts，这里同样返回空列表。
    """
    norm: list[tuple[float, float]] = []
    for c in cuts or []:
        try:
            s = float(c.get("start", 0.0))
            e = float(c.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        s = max(0.0, min(s, e))
        e = min(float(duration), max(s, e))
        if e - s > 0.001:
            norm.append((s, e))
    norm.sort(key=lambda x: (x[0], x[1]))
    out: list[list[float]] = []
    for s, e in norm:
        if out and s <= out[-1][1] + 0.001:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    removed = sum(e - s for s, e in out)
    if float(duration) - removed < 0.2:
        return []
    return [{"start": r3(s), "end": r3(e)} for s, e in out]


def subtract_range(cuts: list[dict[str, float]], start: float, end: float) -> list[dict[str, float]]:
    """从 cuts 里减去一段区间（恢复一段剪切）。语义同 SpaceCut Project.subtract。"""
    out: list[dict[str, float]] = []
    for c in cuts or []:
        cs, ce = float(c["start"]), float(c["end"])
        if ce <= start + 0.0005 or cs >= end - 0.0005:
            out.append({"start": cs, "end": ce})
            continue
        if cs < start - 0.0005:
            out.append({"start": cs, "end": start})
        if ce > end + 0.0005:
            out.append({"start": end, "end": ce})
    return out


def is_canonical_cuts(cuts: list[dict[str, Any]], duration: float) -> bool:
    """检查 cuts 已排序、无重叠、已合并、不越界，且再次 normalize 不变。"""
    prev_end = None
    for c in cuts:
        try:
            s, e = float(c["start"]), float(c["end"])
        except (KeyError, TypeError, ValueError):
            return False
        if s < -1e-6 or e > float(duration) + 1e-6 or e - s <= 0.001:
            return False
        if prev_end is not None and s <= prev_end + 0.001:
            return False
        prev_end = e
    norm = normalize_cuts(cuts, duration)
    if len(norm) != len(cuts):
        return False
    for a, b in zip(norm, cuts):
        if abs(float(a["start"]) - float(b["start"])) > 0.0005 or abs(float(a["end"]) - float(b["end"])) > 0.0005:
            return False
    return True


def complement_segments(cuts: list[dict[str, float]], duration: float) -> list[dict[str, float]]:
    """保留区间：cuts 在 0 到 duration 上的补集。语义同 SpaceCut TimeMap。"""
    segs: list[dict[str, float]] = []
    t = 0.0
    for c in sorted(cuts or [], key=lambda x: float(x["start"])):
        cs, ce = float(c["start"]), float(c["end"])
        if cs > t + 0.0005:
            segs.append({"start": t, "end": min(cs, duration)})
        t = max(t, ce)
    if duration > t + 0.0005:
        segs.append({"start": t, "end": duration})
    return segs


@dataclass
class TimeMap:
    segments: list[dict[str, float]]
    speed: float

    @property
    def edited_duration(self) -> float:
        return sum(s["end"] - s["start"] for s in self.segments)

    @property
    def output_duration(self) -> float:
        return self.edited_duration / self.speed if self.speed else 0.0

    def source_to_output(self, src: float) -> float:
        e = 0.0
        for s in self.segments:
            if src < s["start"]:
                return e / self.speed
            if src <= s["end"]:
                return (e + src - s["start"]) / self.speed
            e += s["end"] - s["start"]
        return e / self.speed

    def output_to_source(self, out: float) -> float:
        e = max(0.0, out * self.speed)
        for s in self.segments:
            length = s["end"] - s["start"]
            if e <= length:
                return s["start"] + e
            e -= length
        return self.segments[-1]["end"] if self.segments else 0.0


def build_time_map(cuts: list[dict[str, float]], duration: float, speed: float) -> TimeMap:
    return TimeMap(segments=complement_segments(cuts, duration), speed=float(speed or 1.0))


# ---------------------------------------------------------------------------
# 工程读取
# ---------------------------------------------------------------------------


@dataclass
class ProjectData:
    dir: Path
    json_path: Path
    raw: bytes
    sha256: str
    data: dict[str, Any]
    duration: float = 0.0
    speed: float = 1.0
    cuts: list[dict[str, float]] = field(default_factory=list)
    auto_cuts: list[dict[str, Any]] = field(default_factory=list)
    subtitles: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return str(self.data.get("name", self.dir.name))


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def resolve_project_dir(project_arg: str) -> Path:
    """接受工程目录，也接受工程里的 project.json 路径。"""
    p = Path(project_arg).expanduser()
    if p.name == "project.json":
        p = p.parent
    return p


def load_project(project_arg: str) -> ProjectData:
    pdir = resolve_project_dir(project_arg)
    if not pdir.exists() or not pdir.is_dir():
        raise EditError(f"找不到工程目录：{pdir}", EXIT_ENV)
    pj = pdir / "project.json"
    if not pj.exists():
        raise EditError(f"工程里没有 project.json：{pj}", EXIT_ENV)
    try:
        raw = pj.read_bytes()
    except OSError as exc:
        raise EditError(f"读取 project.json 失败：{exc}", EXIT_ENV) from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EditError(f"project.json 不是合法 JSON：{exc}", EXIT_PROBLEM) from exc
    if not isinstance(data, dict):
        raise EditError("project.json 顶层不是对象", EXIT_PROBLEM)
    duration = data.get("duration")
    if not isinstance(duration, (int, float)) or duration < 0:
        raise EditError("project.json 缺少有效的 duration", EXIT_PROBLEM)
    cuts = data.get("cuts") if isinstance(data.get("cuts"), list) else []
    auto_cuts = data.get("autoCuts") if isinstance(data.get("autoCuts"), list) else []
    subtitles = data.get("subtitles") if isinstance(data.get("subtitles"), dict) else {}
    speed = data.get("speed", 1.0)
    if not isinstance(speed, (int, float)) or speed <= 0:
        speed = 1.0
    return ProjectData(
        dir=pdir,
        json_path=pj,
        raw=raw,
        sha256=sha256_bytes(raw),
        data=data,
        duration=float(duration),
        speed=float(speed),
        cuts=[{"start": float(c.get("start", 0.0)), "end": float(c.get("end", 0.0))} for c in cuts if isinstance(c, dict)],
        auto_cuts=[c for c in auto_cuts if isinstance(c, dict)],
        subtitles=subtitles,
    )


def analysis_path(project_dir: Path) -> Path:
    return project_dir / "autocut" / "analysis.json"


def load_analysis(project_dir: Path) -> dict[str, Any] | None:
    f = analysis_path(project_dir)
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EditError(f"autocut/analysis.json 读取或解析失败：{exc}", EXIT_PROBLEM) from exc


def subtitle_info(project: ProjectData) -> dict[str, Any]:
    """字幕是否会自动重排。手动改过字幕（fromWords=false）后不会自动覆盖。"""
    cues = project.subtitles.get("cues") if isinstance(project.subtitles.get("cues"), list) else []
    from_words = bool(project.subtitles.get("fromWords", False))
    if from_words:
        notice = "字幕来自逐字稿（fromWords=true），剪切变化时由 SpaceCut 按新剪切重排。"
    else:
        notice = (
            "字幕当前为手动固定版本（fromWords=false），本次剪切变化后字幕不会自动重排，"
            "写入后需要重新对齐或重新生成字幕。"
        )
    return {
        "fromWords": from_words,
        "cue_count": len(cues),
        "auto_refresh": from_words,
        "notice": notice,
    }


def subtitle_notice_short(project: ProjectData) -> str:
    from_words = bool(project.subtitles.get("fromWords", False))
    if from_words:
        return "字幕随剪切自动重排"
    return "字幕不会自动重排，需要重新对齐"


def manual_cuts(project: ProjectData) -> list[dict[str, float]]:
    """不属于任何已生效自动剪记录的剪切（手动剪的）。"""
    rest: list[dict[str, float]] = [{"start": c["start"], "end": c["end"]} for c in project.cuts]
    for item in project.auto_cuts:
        if item.get("applied", False):
            for r in item.get("ranges", []) or []:
                try:
                    rest = subtract_range(rest, float(r["start"]), float(r["end"]))
                except (KeyError, TypeError, ValueError):
                    continue
    return [c for c in rest if c["end"] - c["start"] > 0.05]


def app_running() -> bool:
    """检测 SpaceCut 主 App 是否在运行（macOS）。

    同名命令行助手（例如 --frame、--export、--mcp、--transcribe）不算主 App 在运行，
    只有无参数或仅带 -psn_ 的主 App 进程才算。找不到 pgrep 时按未运行处理。
    """
    exe = shutil.which("pgrep")
    if not exe:
        return False
    try:
        proc = subprocess.run([exe, "-x", "SpaceCut"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False
    pids = [x.strip() for x in (proc.stdout or "").split() if x.strip().isdigit()]
    if not pids:
        return True
    ps = shutil.which("ps")
    if not ps:
        return True
    try:
        out = subprocess.run([ps, "-o", "command=", "-p", ",".join(pids)], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return True
    lines = [ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return True
    for cmd in lines:
        parts = cmd.split()
        if len(parts) <= 1 or all(p.startswith("-psn_") for p in parts[1:]):
            return True
    return False


# ---------------------------------------------------------------------------
# 词级时间（autocut/analysis.json）
# ---------------------------------------------------------------------------


def clean_text(s: str) -> str:
    return "".join(ch for ch in str(s) if not ch.isspace() and not PUNCT_RE.match(ch)).lower()


def estimate_word_duration(text: str, rules: dict[str, Any]) -> float:
    wd = rules.get("word_duration", {})
    w_cjk = float(wd.get("cjk", 0.18))
    w_ascii = float(wd.get("ascii", 0.09))
    lo = float(wd.get("min", 0.08))
    hi = float(wd.get("max", 0.4))
    total = 0.0
    for ch in str(text):
        if ch.isspace():
            continue
        total += w_ascii if ord(ch) < 128 else w_cjk
    if total <= 0:
        total = lo
    return max(lo, min(hi, total))


@dataclass
class Word:
    idx: int
    t: float              # 开始时间（源时间，秒），对应 analysis.json 的 words[].t
    end: float            # 估算的结束时间；短语最后一个词取 phrases[].end
    text: str             # 原始词文本
    norm: str             # 归一化后的字（小写、去空白和标点）
    p: str                # 紧跟在词后面的标点，对应 words[].p
    phrase: int
    phrase_start: float
    phrase_end: float
    local: int
    local_count: int

    @property
    def is_phrase_start(self) -> bool:
        return self.local == 0

    @property
    def is_phrase_end(self) -> bool:
        return self.local == self.local_count - 1

    @property
    def speech_start(self) -> float:
        return self.phrase_start if self.is_phrase_start else self.t

    @property
    def speech_end(self) -> float:
        return self.phrase_end if self.is_phrase_end else self.end


def parse_words(analysis: dict[str, Any], rules: dict[str, Any]) -> list[Word]:
    """把 analysis.json 的 phrases[].words 展开成按时间排序的词流。

    words[].t 是该词的开始时间（不是中心时间）；words[].p 是贴在该词后面的标点。
    非末词的结束时间按字数估算并夹在下一个词开始时间之前；短语末词取 phrases[].end。
    """
    words: list[Word] = []
    phrases = analysis.get("phrases") if isinstance(analysis.get("phrases"), list) else []
    idx = 0
    for pi, ph in enumerate(phrases):
        if not isinstance(ph, dict):
            continue
        raw_ws = ph.get("words") if isinstance(ph.get("words"), list) else []
        items = [w for w in raw_ws if isinstance(w, dict) and "t" in w]
        try:
            items.sort(key=lambda w: float(w.get("t", 0.0)))
        except (TypeError, ValueError):
            continue
        if not items:
            continue
        p_start = float(ph.get("start", float(items[0].get("t", 0.0))))
        p_end = float(ph.get("end", float(items[-1].get("t", 0.0))))
        if p_end < p_start:
            p_end = p_start
        n = len(items)
        for li, w in enumerate(items):
            t = float(w.get("t", 0.0))
            text = str(w.get("text", "") or "")
            p = str(w.get("p", "") or "")
            est = estimate_word_duration(text, rules)
            if li + 1 < n:
                next_t = float(items[li + 1].get("t", t))
                if next_t > t + 0.001:
                    end = min(next_t, t + est)
                else:
                    end = t + min(est, 0.04)
                end = max(t, min(end, p_end))
            else:
                end = max(t, p_end)
            words.append(
                Word(
                    idx=idx,
                    t=t,
                    end=end,
                    text=text,
                    norm=clean_text(text),
                    p=p,
                    phrase=pi,
                    phrase_start=p_start,
                    phrase_end=p_end,
                    local=li,
                    local_count=n,
                )
            )
            idx += 1
    return words


def load_words(project_dir: Path, rules: dict[str, Any]) -> tuple[list[Word], dict[str, Any]]:
    analysis = load_analysis(project_dir)
    if analysis is None:
        raise EditError(
            "工程缺少 autocut/analysis.json，没有词级时间。请先用 SpaceCut 完成逐字稿识别后再运行。",
            EXIT_ENV,
        )
    words = parse_words(analysis, rules)
    if not words:
        raise EditError("autocut/analysis.json 里没有可用的词级时间（phrases[].words 为空）。", EXIT_ENV)
    return words, analysis


def load_rules(path: str | None = None) -> dict[str, Any]:
    default = Path(__file__).resolve().parent / "rules" / "detect_rules.json"
    p = Path(path).expanduser() if path else default
    if not p.exists():
        raise EditError(f"找不到规则文件：{p}", EXIT_ENV)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EditError(f"规则文件解析失败：{exc}", EXIT_PROBLEM) from exc
    if not isinstance(data, dict):
        raise EditError("规则文件顶层不是对象", EXIT_PROBLEM)
    return data


def resolve_data_dir(arg: str | None) -> Path:
    raw = arg or os.environ.get("SPACECUT_SKILLS_HOME") or "~/.spacecut-skills"
    p = Path(raw).expanduser().resolve()
    skill_dir = Path(__file__).resolve().parent.parent
    try:
        p.relative_to(skill_dir)
        raise EditError("数据目录不能放在 Skill 目录里，请改用 --data-dir 或 SPACECUT_SKILLS_HOME 指定其他目录", EXIT_USAGE)
    except ValueError:
        pass
    return p
