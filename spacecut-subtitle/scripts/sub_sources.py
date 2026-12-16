#!/usr/bin/env python3
"""时间源解析：SpaceCut analysis.json、SRT/VTT、纯文本估算、本机 ASR 降级。"""

from __future__ import annotations

import html
import json
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import unicodedata
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from sub_segment import Cue, Word, normalize_text, weighted_len

PROTECTED_TEXT_RE = re.compile(
    r"《[^》]*》"
    r"|百分之[零一二三四五六七八九十百两点]+"
    r"|\d+(?:[.,]\d+)?%?"
    r"|[A-Za-z]+(?:['\u2019-][A-Za-z]+)*"
)

PUNCT_CHARS = set("，。！？；：、…“”‘’（）《》【】「」『』,.;:!?\"'()[]{}<>-")


class SourceError(Exception):
    """时间源解析失败或输入不合法。"""


@dataclass
class SubtitleSource:
    kind: str  # "words" / "cues"
    name: str
    label: str
    words: list[Word] = field(default_factory=list)
    cues: list[Cue] = field(default_factory=list)
    duration: float | None = None
    notes: list[str] = field(default_factory=list)
    degraded: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 通用子进程与超时
# ---------------------------------------------------------------------------


@dataclass
class RunResult:
    ok: bool
    code: int | None
    timed_out: bool
    stdout: str
    stderr: str


def run_with_timeout(cmd: Sequence[str], timeout: float) -> RunResult:
    """运行外部命令，带硬超时；超时会杀掉整个进程组。"""

    try:
        proc = subprocess.Popen(
            list(cmd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        return RunResult(False, None, False, "", str(exc))
    try:
        out, err = proc.communicate(timeout=max(0.1, float(timeout)))
        return RunResult(proc.returncode == 0, proc.returncode, False, out or "", err or "")
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = "", ""
        return RunResult(False, None, True, out or "", err or "")


# ---------------------------------------------------------------------------
# SpaceCut analysis.json
# ---------------------------------------------------------------------------


def _estimate_word_duration(text: str, rules: dict) -> float:
    w_cjk = float(rules.get("word_duration_cjk", 0.18))
    w_ascii = float(rules.get("word_duration_ascii", 0.09))
    lo = float(rules.get("word_duration_min", 0.08))
    hi = float(rules.get("word_duration_max", 0.4))
    total = 0.0
    for ch in normalize_text(text):
        if ch.isspace():
            continue
        if ord(ch) < 128:
            total += w_ascii
        else:
            total += w_cjk
    if total <= 0:
        total = lo
    return max(lo, min(hi, total))


def parse_analysis(data: dict, rules: dict | None = None) -> tuple[list[Word], float | None]:
    """解析 autocut/analysis.json。

    已核实字段语义：words[].t 是词开始时间（源时间，秒），
    words[].p 是可选的后置标点（例如 ","、"。"），phrases[].start/end 是短语起止。
    词结束时间按字数估算并夹在下一个词开始时间之前，用来判断词间停顿。
    """

    r = dict(rules or {})
    phrases = data.get("phrases")
    if not isinstance(phrases, list):
        raise SourceError("analysis.json 缺少 phrases 数组")
    words: list[Word] = []
    for phrase in phrases:
        if not isinstance(phrase, dict):
            continue
        pws = phrase.get("words")
        if not isinstance(pws, list) or not pws:
            continue
        try:
            phrase_end = float(phrase.get("end", 0.0))
        except (TypeError, ValueError):
            phrase_end = 0.0
        parsed: list[tuple[str, float, str]] = []
        for item in pws:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text", ""))
            raw_t = item.get("t", item.get("start", 0.0))
            try:
                t = float(raw_t)
            except (TypeError, ValueError):
                continue
            punct = str(item.get("p", "") or "")
            parsed.append((text, t, punct))
        for idx, (text, t, punct) in enumerate(parsed):
            est = _estimate_word_duration(text, r)
            if idx + 1 < len(parsed):
                next_t = parsed[idx + 1][1]
                if next_t > t:
                    end = min(next_t, t + est)
                else:
                    end = t
            else:
                if phrase_end > t:
                    end = phrase_end
                else:
                    end = t + est
            words.append(Word(text=text, start=t, end=max(t, end), punct=punct))
    try:
        duration = float(data.get("duration")) if data.get("duration") is not None else None
    except (TypeError, ValueError):
        duration = None
    return words, duration


# ---------------------------------------------------------------------------
# SRT / VTT
# ---------------------------------------------------------------------------

TIME_LINE_RE = re.compile(
    r"^\s*(?P<s>\d{1,2}(?::\d{2}){1,2}[,.]\d{1,3})\s*-->\s*"
    r"(?P<e>\d{1,2}(?::\d{2}){1,2}[,.]\d{1,3})(?P<rest>.*)$"
)


def parse_time_token(token: str) -> float:
    token = token.strip().replace(",", ".")
    parts = token.split(":")
    if len(parts) == 2:
        h = 0
        m, s = parts
    elif len(parts) == 3:
        h, m, s = parts
    else:
        raise SourceError(f"无法解析时间码：{token}")
    try:
        return int(h) * 3600 + int(m) * 60 + float(s)
    except ValueError as exc:
        raise SourceError(f"无法解析时间码：{token}") from exc


def _clean_cue_text(lines: Sequence[str]) -> str:
    text = " ".join(line.strip() for line in lines if line.strip())
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\{\\[^}]*\}", "", text)
    text = html.unescape(text)
    text = normalize_text(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_srt(text: str) -> list[Cue]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n\s*\n", text)
    cues: list[Cue] = []
    for block in blocks:
        lines = [ln for ln in block.split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue
        idx = 0
        if re.fullmatch(r"\d+", lines[0].strip()):
            idx = 1
        if idx >= len(lines):
            continue
        m = TIME_LINE_RE.match(lines[idx])
        if not m:
            continue
        start = parse_time_token(m.group("s"))
        end = parse_time_token(m.group("e"))
        cue_text = _clean_cue_text(lines[idx + 1 :])
        if cue_text:
            cues.append(Cue(start=round(start, 3), end=round(end, 3), text=cue_text))
    if not cues:
        raise SourceError("没有解析出任何 SRT 字幕条目")
    return cues


def parse_vtt(text: str) -> list[Cue]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n\s*\n", text)
    cues: list[Cue] = []
    for block in blocks:
        lines = block.split("\n")
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue
        first = lines[0].strip()
        if first.upper().startswith("WEBVTT") or first.upper().startswith("NOTE"):
            continue
        idx = 0
        if TIME_LINE_RE.match(lines[0]):
            idx = 0
        elif len(lines) > 1 and TIME_LINE_RE.match(lines[1]):
            idx = 1
        else:
            continue
        m = TIME_LINE_RE.match(lines[idx])
        if not m:
            continue
        start = parse_time_token(m.group("s"))
        end = parse_time_token(m.group("e"))
        cue_text = _clean_cue_text(lines[idx + 1 :])
        if cue_text:
            cues.append(Cue(start=round(start, 3), end=round(end, 3), text=cue_text))
    if not cues:
        raise SourceError("没有解析出任何 VTT 字幕条目")
    return cues


def parse_cues_file(path: str | Path) -> tuple[list[Cue], str]:
    p = Path(path).expanduser()
    if not p.exists() or p.is_dir():
        raise SourceError(f"找不到字幕文件：{p}")
    try:
        raw = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceError(f"字幕文件不是 UTF-8 文本：{p}") from exc
    except OSError as exc:
        raise SourceError(f"无法读取字幕文件：{p}（{exc}）") from exc
    is_vtt = p.suffix.lower() == ".vtt" or raw.lstrip().upper().startswith("WEBVTT")
    if is_vtt:
        return parse_vtt(raw), "vtt"
    return parse_srt(raw), "srt"


# ---------------------------------------------------------------------------
# 纯文本按每秒 4.0 字估算时间
# ---------------------------------------------------------------------------


def _is_punct_char(ch: str) -> bool:
    if ch in PUNCT_CHARS:
        return True
    return unicodedata.category(ch).startswith("P")


def words_from_text(text: str, rules: dict | None = None) -> list[Word]:
    """把纯文本变成词级时间：加权字数除以每秒 4.0 字。"""

    r = dict(rules or {})
    rate = float(r.get("text_chars_per_second", 4.0))
    if rate <= 0:
        raise SourceError("text_chars_per_second 必须大于 0")
    s = normalize_text(text).replace("\r\n", "\n").replace("\r", "\n")
    words: list[Word] = []
    cursor = 0.0
    pending_space = False
    pending_prefix = ""
    i = 0
    n = len(s)

    def add_word(chunk: str) -> None:
        nonlocal cursor, pending_space, pending_prefix
        clean = chunk
        weight = weighted_len(clean, r)
        dur = max(0.02, weight / rate) if weight > 0 else 0.02
        start = cursor
        end = cursor + dur
        cursor = end
        prefix = pending_prefix
        lead = " " if pending_space and words and not prefix else ""
        words.append(Word(text=lead + prefix + clean, start=round(start, 3), end=round(end, 3)))
        pending_space = False
        pending_prefix = ""

    while i < n:
        ch = s[i]
        if ch.isspace():
            if ch == "\n":
                if words:
                    words[-1].break_after = True
                pending_space = False
            else:
                pending_space = True
            i += 1
            continue
        m = PROTECTED_TEXT_RE.match(s, i)
        if m:
            add_word(m.group(0))
            i = m.end()
            continue
        if _is_punct_char(ch):
            if words:
                words[-1].punct += ch
            else:
                pending_prefix += ch
            i += 1
            continue
        add_word(ch)
        i += 1

    return words


# ---------------------------------------------------------------------------
# 视频时长
# ---------------------------------------------------------------------------


def probe_video_size(video: str | Path, timeout: float = 8.0) -> tuple[int, int] | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    res = run_with_timeout(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0:s=x",
            str(video),
        ],
        timeout,
    )
    if not res.ok:
        return None
    line = res.stdout.strip().splitlines()[:1]
    if not line:
        return None
    try:
        w_s, h_s = line[0].split("x")[:2]
        w, h = int(w_s), int(h_s)
    except (ValueError, IndexError):
        return None
    if w > 0 and h > 0:
        return w, h
    return None


def probe_video_duration(video: str | Path, timeout: float = 8.0) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    res = run_with_timeout(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video),
        ],
        timeout,
    )
    if not res.ok:
        return None
    try:
        return float(res.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return None


# ---------------------------------------------------------------------------
# SpaceCut CLI 转写
# ---------------------------------------------------------------------------


def run_spacecut_transcribe_cli(
    project_dir: str | Path, spacecut_bin: str | Path, timeout: float = 60.0
) -> RunResult:
    """调用 SpaceCut 的 --transcribe <工程>，带硬超时。"""

    return run_with_timeout([str(spacecut_bin), "--transcribe", str(project_dir)], timeout)


# ---------------------------------------------------------------------------
# 本机 ASR 可插拔降级
# ---------------------------------------------------------------------------

WHISPER_JSON_RE = re.compile(r"([A-Za-z0-9_\-]+)\.json$")


def find_whisper() -> str | None:
    found = shutil.which("whisper")
    if found:
        return found
    for candidate in (Path.home() / ".local" / "bin" / "whisper", Path("/opt/homebrew/bin/whisper")):
        if candidate.exists():
            return str(candidate)
    return None


@dataclass
class AsrResult:
    ok: bool
    provider: str
    words: list[Word] = field(default_factory=list)
    cues: list[Cue] = field(default_factory=list)
    timed_out: bool = False
    message: str = ""


def _asr_whisper(audio_path: Path, timeout: float, data_dir: Path | None) -> AsrResult:
    whisper = find_whisper()
    if not whisper:
        return AsrResult(False, "whisper", message="未找到 whisper 命令行工具")
    tmp_parent = None
    if data_dir is not None:
        tmp_parent = data_dir / "tmp"
        tmp_parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="whisper-", dir=str(tmp_parent) if tmp_parent else None))
    try:
        cmd = [
            whisper,
            str(audio_path),
            "--model",
            "tiny",
            "--device",
            "cpu",
            "--language",
            "zh",
            "--output_format",
            "json",
            "--output_dir",
            str(tmp_dir),
            "--word_timestamps",
            "True",
        ]
        res = run_with_timeout(cmd, timeout)
        if res.timed_out:
            return AsrResult(False, "whisper", timed_out=True, message=f"本机 whisper 超时（{timeout} 秒）")
        if not res.ok:
            tail = (res.stderr or res.stdout).strip().splitlines()[-1:] or [""]
            return AsrResult(False, "whisper", message=f"本机 whisper 失败：{tail[0][:200]}")
        payload = None
        for jf in tmp_dir.glob("*.json"):
            try:
                payload = json.loads(jf.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = None
            break
        if not isinstance(payload, dict):
            return AsrResult(False, "whisper", message="whisper 没有产出可解析的 JSON")
        words: list[Word] = []
        cues: list[Cue] = []
        segments = payload.get("segments") or []
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            seg_words = seg.get("words") or []
            if seg_words:
                for item in seg_words:
                    if not isinstance(item, dict):
                        continue
                    wt = str(item.get("word", item.get("text", ""))).strip()
                    if not wt:
                        continue
                    try:
                        st = float(item.get("start"))
                        en = float(item.get("end"))
                    except (TypeError, ValueError):
                        continue
                    if wt and wt[-1] in PUNCT_CHARS and not wt[-1].isalnum():
                        # 标点附着在词后
                        base = wt[:-1]
                        punct = wt[-1]
                        if base:
                            words.append(Word(text=base, start=st, end=en, punct=punct))
                        elif words:
                            words[-1].punct += punct
                        continue
                    words.append(Word(text=normalize_text(wt), start=st, end=en))
            else:
                txt = str(seg.get("text", "")).strip()
                try:
                    st = float(seg.get("start"))
                    en = float(seg.get("end"))
                except (TypeError, ValueError):
                    continue
                if txt:
                    cues.append(Cue(start=round(st, 3), end=round(en, 3), text=normalize_text(txt)))
        if not words and not cues:
            return AsrResult(False, "whisper", message="whisper 返回了空结果")
        return AsrResult(True, "whisper", words=words, cues=cues, message="本机 whisper 转写完成")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


ASR_PROVIDERS = {
    "whisper": _asr_whisper,
}


def transcribe_with_asr(
    media_path: str | Path, timeout: float, data_dir: Path | None = None, provider: str = "auto"
) -> AsrResult:
    """可插拔 ASR 降级入口。新增提供方时在 ASR_PROVIDERS 里注册函数即可。"""

    p = Path(media_path).expanduser()
    if not p.exists() or p.is_dir():
        return AsrResult(False, provider, message=f"找不到音频或视频文件：{p}")
    names = list(ASR_PROVIDERS.keys()) if provider == "auto" else [provider]
    last = AsrResult(False, provider, message="没有可用的本机 ASR 提供方")
    for name in names:
        fn = ASR_PROVIDERS.get(name)
        if not fn:
            last = AsrResult(False, name, message=f"未知的 ASR 提供方：{name}")
            continue
        result = fn(p, timeout, data_dir)
        if result.ok:
            return result
        last = result
    return last


def whisper_smoke_test(timeout: float = 15.0, data_dir: Path | None = None) -> dict:
    """doctor 用的 ASR 冒烟测试：生成 1 秒音频并带硬超时试跑 whisper。"""

    whisper = find_whisper()
    if not whisper:
        return {"ok": False, "status": "未安装", "message": "未找到 whisper 命令行工具"}
    tmp_parent = None
    if data_dir is not None:
        tmp_parent = data_dir / "tmp"
        tmp_parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="asr-smoke-", dir=str(tmp_parent) if tmp_parent else None))
    try:
        wav_path = tmp_dir / "smoke.wav"
        frames = 16000
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            import struct

            data = bytearray()
            for i in range(frames):
                val = int(8000 * math.sin(2 * math.pi * 440 * i / 16000))
                data += struct.pack("<h", val)
            wf.writeframes(bytes(data))
        cmd = [
            whisper,
            str(wav_path),
            "--model",
            "tiny",
            "--device",
            "cpu",
            "--language",
            "zh",
            "--output_format",
            "txt",
            "--output_dir",
            str(tmp_dir),
        ]
        res = run_with_timeout(cmd, timeout)
        if res.timed_out:
            return {"ok": False, "status": "超时", "message": f"whisper 冒烟测试超过 {timeout} 秒，按不可用处理"}
        if not res.ok:
            tail = (res.stderr or res.stdout).strip().splitlines()[-1:] or [""]
            return {"ok": False, "status": "失败", "message": f"whisper 冒烟测试失败：{tail[0][:160]}"}
        return {"ok": True, "status": "通过", "message": "whisper 冒烟测试通过"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
