"""环境探测、ffmpeg 抽帧、Swift 探针编译调用、识别结果解析。

所有运行时写入都在用户数据目录（默认 ~/.spacecut-skills，可由 --data-dir 或
环境变量 SPACECUT_SKILLS_HOME 覆盖），绝不写 Skill 目录。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from fc_sampling import time_from_filename

SKILL_DIR = Path(__file__).resolve().parent
SWIFT_SOURCE = SKILL_DIR / "swift" / "frame_probe.swift"

TOOL_SEARCH_DIRS = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
NO_SWIFT_ENV = "SPACECUT_FC_NO_SWIFT"
DATA_DIR_ENV = "SPACECUT_SKILLS_HOME"

MAX_WIDTH = 1080
FFMPEG_JPEG_QUALITY = "3"


class InputError(Exception):
    """参数或输入数据错误，退出码 2。"""


class EnvError(Exception):
    """环境不满足，退出码 3。"""


# MARK: - 通用工具


def atomic_write_text(path, text: str) -> None:
    """原子写文本：同目录临时文件加 os.replace。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def find_tool(name: str) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    for d in TOOL_SEARCH_DIRS:
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def swift_disabled(no_swift_flag: bool = False) -> bool:
    if no_swift_flag:
        return True
    val = os.environ.get(NO_SWIFT_ENV, "").strip().lower()
    return val in ("1", "true", "yes", "on")


def _run(cmd: List[str], timeout: float = 60.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )


# MARK: - ffprobe / ffmpeg


def parse_rate(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    s = str(text).strip()
    try:
        if "/" in s:
            num, den = s.split("/", 1)
            den_f = float(den)
            if den_f == 0:
                return None
            return round(float(num) / den_f, 3)
        return round(float(s), 3)
    except ValueError:
        return None


def probe_video(video: str, ffprobe_path: str) -> dict:
    """用 ffprobe 拿时长、宽高、帧率。"""
    cmd = [
        ffprobe_path, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate,codec_name,duration:format=duration",
        "-of", "json", video,
    ]
    try:
        cp = _run(cmd, timeout=30)
    except subprocess.TimeoutExpired:
        raise InputError("ffprobe 读取视频超时: {}".format(video))
    except OSError as exc:
        raise EnvError("无法运行 ffprobe: {}".format(exc))
    if cp.returncode != 0:
        msg = (cp.stderr or "").strip().splitlines()
        raise InputError("无法读取视频信息: {}".format(msg[-1] if msg else "ffprobe 返回非零"))
    try:
        data = json.loads(cp.stdout or "{}")
    except json.JSONDecodeError:
        raise InputError("ffprobe 输出无法解析")
    streams = data.get("streams") or []
    if not streams:
        raise InputError("文件里没有视频流: {}".format(video))
    st = streams[0]
    fmt = data.get("format") or {}
    duration = None
    for raw in (fmt.get("duration"), st.get("duration")):
        if raw is not None:
            try:
                duration = float(raw)
                break
            except (TypeError, ValueError):
                continue
    if duration is None or duration <= 0:
        raise InputError("无法获取视频时长: {}".format(video))
    fps = parse_rate(st.get("avg_frame_rate")) or parse_rate(st.get("r_frame_rate"))
    width = int(st.get("width") or 0)
    height = int(st.get("height") or 0)
    return {
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": fps,
        "codec": st.get("codec_name"),
    }


def extract_frames(
    video: str,
    plan: List[Tuple[float, str]],
    frames_dir: Path,
    ffmpeg_path: str,
    workers: int = 4,
) -> Dict[str, Path]:
    """按抽帧计划抽 JPEG 帧。必须先 format=yuvj420p，否则 mjpeg 编码器报错。"""
    frames_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, Path] = {}
    errors: List[str] = []

    def one(item: Tuple[float, str]) -> None:
        t, name = item
        out_path = frames_dir / name
        cmd = [
            ffmpeg_path, "-nostdin", "-loglevel", "error", "-y",
            "-ss", "{:.3f}".format(t),
            "-i", video,
            "-frames:v", "1",
            "-vf", "scale='min({},iw)':-2,format=yuvj420p".format(MAX_WIDTH),
            "-q:v", FFMPEG_JPEG_QUALITY,
            str(out_path),
        ]
        try:
            cp = _run(cmd, timeout=120)
        except (subprocess.TimeoutExpired, OSError) as exc:
            errors.append("{}: {}".format(name, exc))
            return
        if cp.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            detail = (cp.stderr or "").strip().splitlines()
            errors.append("{}: {}".format(name, detail[-1] if detail else "ffmpeg 返回 {}".format(cp.returncode)))
            return
        paths[name] = out_path

    n_workers = max(1, min(int(workers or 1), 8, len(plan) or 1))
    if n_workers == 1:
        for item in plan:
            one(item)
    else:
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            list(pool.map(one, plan))

    if errors:
        raise EnvError("抽帧失败（{} 帧）：{}".format(len(errors), errors[0]))
    if len(paths) != len(plan):
        raise EnvError("抽帧数量不足：计划 {} 帧，实际 {} 帧".format(len(plan), len(paths)))
    return paths


# MARK: - Swift 探针


def source_hash() -> str:
    data = SWIFT_SOURCE.read_bytes()
    return hashlib.sha256(data).hexdigest()


def ensure_probe(data_dir: Path) -> Tuple[Path, bool]:
    """按源码哈希缓存编译产物到数据目录 cache/，源码变了才重编。"""
    if not SWIFT_SOURCE.is_file():
        raise EnvError("缺少探针源码: {}".format(SWIFT_SOURCE))
    swiftc = find_tool("swiftc")
    if not swiftc:
        raise EnvError("未找到 swiftc")
    h = source_hash()
    cache_dir = Path(data_dir) / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    binary = cache_dir / ("frame-probe-{}".format(h[:12]))
    if binary.is_file() and os.access(str(binary), os.X_OK):
        return binary, False

    fd, tmp_name = tempfile.mkstemp(prefix=".frame-probe-", suffix=".tmp", dir=str(cache_dir))
    os.close(fd)
    tmp_bin = Path(tmp_name)
    try:
        cmd = [swiftc, "-O", str(SWIFT_SOURCE), "-o", str(tmp_bin)]
        try:
            cp = _run(cmd, timeout=180)
        except subprocess.TimeoutExpired:
            raise EnvError("swiftc 编译探针超时")
        except OSError as exc:
            raise EnvError("无法运行 swiftc: {}".format(exc))
        if cp.returncode != 0 or not tmp_bin.is_file():
            detail = (cp.stderr or "").strip().splitlines()
            raise EnvError("swiftc 编译探针失败: {}".format(detail[-1] if detail else "未知错误"))
        os.chmod(str(tmp_bin), 0o755)
        os.replace(str(tmp_bin), str(binary))
    except BaseException:
        try:
            tmp_bin.unlink()
        except OSError:
            pass
        raise

    # 清理同一缓存目录下旧版本的探针二进制
    for old in cache_dir.glob("frame-probe-*"):
        if old.name != binary.name:
            try:
                old.unlink()
            except OSError:
                pass
    return binary, True


def check_vision(probe_bin: Path) -> Tuple[bool, str]:
    try:
        cp = _run([str(probe_bin), "--selftest"], timeout=60)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)
    if cp.returncode != 0:
        return False, (cp.stderr or cp.stdout or "").strip()[:200]
    try:
        data = json.loads((cp.stdout or "").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return False, "自检输出无法解析"
    if data.get("ok") and data.get("vision"):
        return True, "自检通过"
    return False, str(data.get("error") or "自检失败")


def run_probe(probe_bin: Path, frame_paths: List[Path], timeout: float = 900.0) -> Dict[str, dict]:
    """调用探针识别所有帧，返回 {文件名: 原始结果}。"""
    if not frame_paths:
        return {}
    try:
        cp = _run([str(probe_bin)] + [str(p) for p in frame_paths], timeout=timeout)
    except subprocess.TimeoutExpired:
        raise EnvError("识别超时（{} 帧）".format(len(frame_paths)))
    except OSError as exc:
        raise EnvError("无法运行探针: {}".format(exc))
    if cp.returncode != 0:
        detail = (cp.stderr or "").strip().splitlines()
        raise EnvError("探针运行失败: {}".format(detail[-1] if detail else "返回 {}".format(cp.returncode)))
    results: Dict[str, dict] = {}
    for line in (cp.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        name = obj.get("frame")
        if isinstance(name, str) and name:
            results[os.path.basename(name)] = obj
    missing = [p.name for p in frame_paths if p.name not in results]
    if missing:
        raise EnvError("探针没有返回部分帧的结果：{}".format(", ".join(missing[:3])))
    return results


# MARK: - 识别结果解析


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def normalize_box(raw) -> List[float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return [0.0, 0.0, 1.0, 1.0]
    try:
        x, y, w, h = (float(v) for v in raw)
    except (TypeError, ValueError):
        return [0.0, 0.0, 1.0, 1.0]
    if x != x or y != y or w != w or h != h:
        return [0.0, 0.0, 1.0, 1.0]
    x = min(max(0.0, x), 1.0)
    y = min(max(0.0, y), 1.0)
    w = min(max(0.0, w), 1.0 - x)
    h = min(max(0.0, h), 1.0 - y)
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def normalize_symbology(raw) -> str:
    s = str(raw or "").strip().upper()
    if s.startswith("VNBARCODESYMBOLOGY"):
        s = s[len("VNBARCODESYMBOLOGY"):]
    return s


def _to_conf(raw, default: float = 0.0) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    if v != v:
        return default
    return _clamp(v)


def parse_text_line(raw) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    text = raw.get("text")
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    if not text.strip():
        return None
    return {
        "text": text,
        "conf": round(_to_conf(raw.get("conf", 0.0)), 3),
        "box": normalize_box(raw.get("box")),
    }


def parse_barcode(raw) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    sym = normalize_symbology(raw.get("sym") or raw.get("symbology") or raw.get("type"))
    if not sym:
        return None
    payload = raw.get("payload")
    payload = "" if payload is None else str(payload)
    return {
        "sym": sym,
        "payload": payload,
        "conf": round(_to_conf(raw.get("conf", 1.0), 1.0), 3),
        "box": normalize_box(raw.get("box")),
    }


def parse_visual(raw) -> Optional[dict]:
    """清洗画面形态字段；缺失或类型不对返回 None。"""
    if not isinstance(raw, dict):
        return None
    out = dict(raw)
    for key in ("mean_luma", "dominant_ratio", "black_ratio"):
        if key in raw:
            try:
                out[key] = round(_clamp(float(raw.get(key))), 4)
            except (TypeError, ValueError):
                out.pop(key, None)
    for key in ("is_black", "is_solid"):
        if key in raw:
            out[key] = bool(raw.get(key))
    desktop = raw.get("desktop")
    if isinstance(desktop, dict):
        d = dict(desktop)
        for key in ("menubar", "dock", "border", "wallpaper", "untrimmed_score"):
            if key in desktop:
                try:
                    d[key] = round(_clamp(float(desktop.get(key))), 4)
                except (TypeError, ValueError):
                    d.pop(key, None)
        if "is_untrimmed" in desktop:
            d["is_untrimmed"] = bool(desktop.get("is_untrimmed"))
        out["desktop"] = d
    else:
        out.pop("desktop", None)
    bands = raw.get("bands")
    clean_bands = []
    if isinstance(bands, list):
        for b in bands:
            if not isinstance(b, dict):
                continue
            edge = b.get("edge")
            if edge not in ("top", "bottom"):
                continue
            try:
                y0 = _clamp(float(b.get("y0", 0.0)))
                y1 = _clamp(float(b.get("y1", 0.0)))
            except (TypeError, ValueError):
                continue
            if y1 <= y0:
                continue
            color = b.get("color")
            if not isinstance(color, (list, tuple)) or len(color) != 3:
                color = [0, 0, 0]
            try:
                color = [int(min(255, max(0, float(c)))) for c in color]
            except (TypeError, ValueError):
                color = [0, 0, 0]
            try:
                uni = round(_clamp(float(b.get("uniformity", 0.0))), 3)
            except (TypeError, ValueError):
                uni = 0.0
            clean_bands.append({"edge": edge, "y0": round(y0, 4), "y1": round(y1, 4),
                                "color": color, "uniformity": uni})
    out["bands"] = clean_bands
    return out


def parse_recognition(obj, *, default_time: Optional[float] = None) -> dict:
    """把一行识别结果统一成内部帧结构。"""
    if not isinstance(obj, dict):
        raise InputError("识别结果不是 JSON 对象")
    frame = obj.get("frame")
    if not isinstance(frame, str) or not frame.strip():
        frame = obj.get("file")
    if not isinstance(frame, str) or not frame.strip():
        raise InputError("识别结果缺少 frame 字段")
    raw_time = obj.get("time")
    t: Optional[float]
    if raw_time is None:
        t = time_from_filename(frame)
        if t is None:
            t = default_time
    else:
        try:
            t = float(raw_time)
        except (TypeError, ValueError):
            raise InputError("帧 {} 的 time 字段不是数字".format(frame))
    if t is None:
        raise InputError("帧 {} 缺少 time 字段，且文件名无法推断时间".format(frame))

    lines_raw = obj.get("text_lines")
    if lines_raw is None:
        lines_raw = obj.get("lines") or []
    if not isinstance(lines_raw, list):
        raise InputError("帧 {} 的 text_lines 不是数组".format(frame))
    lines = [ln for ln in (parse_text_line(x) for x in lines_raw) if ln]
    lines.sort(key=lambda x: (round(x["box"][1], 3), round(x["box"][0], 3)))

    codes_raw = obj.get("barcodes")
    if codes_raw is None:
        codes_raw = []
    has_barcodes_key = isinstance(obj.get("barcodes"), list)
    if not isinstance(codes_raw, list):
        raise InputError("帧 {} 的 barcodes 不是数组".format(frame))
    codes = [c for c in (parse_barcode(x) for x in codes_raw) if c]

    visual_raw = obj.get("visual")
    has_visual_key = isinstance(visual_raw, dict)
    visual = parse_visual(visual_raw) if has_visual_key else None

    width = obj.get("width")
    height = obj.get("height")
    try:
        width = int(width) if width is not None else None
    except (TypeError, ValueError):
        width = None
    try:
        height = int(height) if height is not None else None
    except (TypeError, ValueError):
        height = None

    error = obj.get("error")
    return {
        "frame": frame,
        "time": round(float(t), 3),
        "width": width,
        "height": height,
        "text_lines": lines,
        "barcodes": codes,
        "visual": visual,
        "error": str(error) if error else None,
        "_has_barcodes_key": has_barcodes_key,
        "_has_visual_key": has_visual_key,
    }


def load_ocr_json(path: str) -> dict:
    """读取外部识别结果。

    支持两种格式：
    1. 每帧一行 JSON（JSONL），字段与自家探针输出兼容：frame, time, text_lines, barcodes, visual。
    2. 一个 JSON 对象：{"video": ..., "frames": [ ...每帧对象... ]}。
    返回 {"frames": [...], "meta": {...}, "has_barcodes": bool, "has_visual": bool}
    """
    p = Path(path)
    if not p.is_file():
        raise InputError("识别结果文件不存在: {}".format(path))
    try:
        raw_text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError("无法读取识别结果文件: {}".format(exc))
    stripped = raw_text.strip()
    if not stripped:
        raise InputError("识别结果文件为空: {}".format(path))

    raws: List[dict] = []
    meta: dict = {}
    whole = None
    if stripped.startswith("{"):
        try:
            whole = json.loads(stripped)
        except json.JSONDecodeError:
            whole = None  # 可能是多行 JSONL，回退到逐行解析
    if isinstance(whole, dict) and isinstance(whole.get("frames"), list):
        raws = whole["frames"]
        meta = {k: v for k, v in whole.items() if k != "frames"}
    elif isinstance(whole, dict) and ("frame" in whole or "file" in whole):
        raws = [whole]
    elif whole is not None:
        raise InputError("识别结果 JSON 缺少 frames 数组")
    else:
        for i, line in enumerate(raw_text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise InputError("识别结果第 {} 行不是合法 JSON: {}".format(i, exc))
            if not isinstance(obj, dict):
                raise InputError("识别结果第 {} 行不是 JSON 对象".format(i))
            raws.append(obj)

    if not raws:
        raise InputError("识别结果里没有任何帧")
    frames = []
    barcode_flags = []
    visual_flags = []
    for obj in raws:
        fr = parse_recognition(obj)
        barcode_flags.append(bool(fr.pop("_has_barcodes_key", False)))
        visual_flags.append(bool(fr.pop("_has_visual_key", False)))
        frames.append(fr)
    # 缺 time 且按顺序给了 time 的帧在 parse_recognition 里已推断或报错；这里按时间稳定排序
    frames.sort(key=lambda f: f["time"])
    return {
        "frames": frames,
        "meta": meta,
        # 只有每一帧都带 barcodes 字段，才认为条码检测覆盖完整；visual 允许部分帧缺失
        "has_barcodes": bool(frames) and all(barcode_flags),
        "has_visual": any(visual_flags),
        "frames_missing_visual": sum(1 for x in visual_flags if not x),
    }


def video_frames_from_probe(plan: List[Tuple[float, str]],
                            probe_results: Dict[str, dict]) -> Tuple[List[dict], bool, bool]:
    """把探针原始输出按抽帧计划组装成内部帧列表。返回 (frames, has_barcodes, has_visual)。"""
    frames = []
    for t, name in plan:
        raw = probe_results.get(name)
        if raw is None:
            raise EnvError("缺少帧 {} 的识别结果".format(name))
        obj = dict(raw)
        obj["time"] = t
        obj.setdefault("frame", name)
        fr = parse_recognition(obj)
        fr.pop("_has_barcodes_key", None)
        fr.pop("_has_visual_key", None)
        frames.append(fr)
    frames.sort(key=lambda f: f["time"])
    has_b = bool(plan) and all("barcodes" in (probe_results.get(name) or {}) for _, name in plan)
    has_v = any(isinstance((probe_results.get(name) or {}).get("visual"), dict) for _, name in plan)
    return frames, has_b, has_v


# MARK: - 环境自检


def doctor(data_dir: Path, no_swift: bool = False) -> Tuple[str, int]:
    """检查 ffmpeg / swiftc / Vision 可用性，返回 (中文文本, 退出码)。"""
    lines = ["SpaceCut 抽帧检测 环境自检", "数据目录: {}".format(data_dir)]
    problems: List[str] = []
    hints: List[str] = []

    py_ok = True
    lines.append("Python: {} ({}) 通过".format(
        ".".join(str(x) for x in __import__("sys").version_info[:3]),
        __import__("sys").executable))

    ffmpeg = find_tool("ffmpeg")
    ffprobe = find_tool("ffprobe")
    if ffmpeg:
        ver = ""
        try:
            cp = _run([ffmpeg, "-version"], timeout=15)
            ver = (cp.stdout or "").splitlines()[0] if cp.stdout else ""
        except Exception:
            pass
        lines.append("ffmpeg: {} 通过{}".format(ffmpeg, " ({})".format(ver) if ver else ""))
    else:
        lines.append("ffmpeg: 未找到")
        problems.append("缺少 ffmpeg")
        hints.append("安装 ffmpeg 后重试，或用 --ocr-json 导入外部识别结果后运行判定。")
    if ffprobe:
        lines.append("ffprobe: {} 通过".format(ffprobe))
    else:
        lines.append("ffprobe: 未找到")
        problems.append("缺少 ffprobe")
        hints.append("ffprobe 随 ffmpeg 一起安装，或用 --ocr-json 导入外部识别结果。")

    swiftc = find_tool("swiftc")
    if swift_disabled(no_swift):
        lines.append("swiftc: 已禁用（{} 或 --no-swift）".format(NO_SWIFT_ENV))
        problems.append("swiftc 被禁用")
        hints.append("去掉 --no-swift 和 {} 后重试；只想跑判定链路时用 --ocr-json 导入外部识别结果。".format(NO_SWIFT_ENV))
    elif not swiftc:
        lines.append("swiftc: 未找到")
        problems.append("缺少 swiftc")
        hints.append("安装 Xcode 命令行工具（xcode-select --install）后重试，或用 --ocr-json 导入外部识别结果。")
    else:
        ver = ""
        try:
            cp = _run([swiftc, "--version"], timeout=15)
            out = (cp.stdout or "").strip().splitlines()
            ver = out[0] if out else ""
        except Exception:
            pass
        lines.append("swiftc: {} 通过{}".format(swiftc, " ({})".format(ver) if ver else ""))

    if swiftc and not swift_disabled(no_swift):
        try:
            probe_bin, compiled = ensure_probe(data_dir)
            lines.append("探针编译: 通过{} ({})".format("（本次新编译）" if compiled else "（命中缓存）", probe_bin))
            ok, detail = check_vision(probe_bin)
            if ok:
                lines.append("Vision: 可用（{}）".format(detail))
            else:
                lines.append("Vision: 不可用（{}）".format(detail))
                problems.append("Vision 不可用")
                hints.append("确认系统版本与命令行工具权限后重试，或用 --ocr-json 导入外部识别结果。")
        except EnvError as exc:
            lines.append("探针编译: 失败（{}）".format(exc))
            problems.append("探针编译失败")
            hints.append("检查 Xcode 命令行工具与 swiftc 是否可用，或用 --ocr-json 导入外部识别结果。")
    else:
        lines.append("Vision: 未检查（需要可用的 swiftc）")

    if problems:
        lines.append("结论: 环境不满足：" + "，".join(problems) + "。")
        for h in dict.fromkeys(hints):
            lines.append("建议: " + h)
        return "\n".join(lines), 3
    lines.append("结论: 环境满足，可以完整运行抽帧检测。")
    return "\n".join(lines), 0
