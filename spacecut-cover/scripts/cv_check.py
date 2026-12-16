"""封面可读性检查：编译并调用 Swift 探针，对整图和 200 像素宽缩略图两次识别，输出中文结论。

只读：不改图片，不写报告文件；只在数据目录 cache/ 下按源码哈希缓存探针二进制。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv_model

SKILL_SCRIPTS_DIR = Path(__file__).resolve().parent
SWIFT_SOURCE = SKILL_SCRIPTS_DIR / "swift" / "cover_probe.swift"
TOOL_SEARCH_DIRS = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
NO_SWIFT_ENV = "SPACECUT_CV_NO_SWIFT"


def _find_swiftc() -> Optional[str]:
    found = shutil.which("swiftc")
    if found:
        return found
    for d in TOOL_SEARCH_DIRS:
        cand = os.path.join(d, "swiftc")
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _run(cmd: List[str], timeout: float = 120.0) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=timeout, stdin=subprocess.DEVNULL)


def source_hash() -> str:
    return hashlib.sha256(SWIFT_SOURCE.read_bytes()).hexdigest()


def ensure_probe(data_dir: Path, no_swift: bool = False) -> Path:
    """按源码哈希缓存编译产物到数据目录 cache/，源码变了才重新编译。"""
    if no_swift:
        raise cv_model.EnvError("已禁用 Swift 探针（--no-swift 或 {}）".format(NO_SWIFT_ENV))
    val = os.environ.get(NO_SWIFT_ENV, "").strip().lower()
    if val in ("1", "true", "yes", "on"):
        raise cv_model.EnvError("环境变量 {} 禁用了 Swift 探针".format(NO_SWIFT_ENV))
    if not SWIFT_SOURCE.is_file():
        raise cv_model.EnvError("缺少探针源码: {}".format(SWIFT_SOURCE))
    swiftc = _find_swiftc()
    if not swiftc:
        raise cv_model.EnvError("未找到 swiftc，无法编译封面探针")
    h = source_hash()
    cache_dir = Path(data_dir) / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    binary = cache_dir / ("cover-probe-{}".format(h[:12]))
    if binary.is_file() and os.access(str(binary), os.X_OK):
        return binary
    fd, tmp_name = tempfile.mkstemp(prefix=".cover-probe-", suffix=".tmp", dir=str(cache_dir))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        try:
            cp = _run([swiftc, "-O", str(SWIFT_SOURCE), "-o", str(tmp)], timeout=240)
        except subprocess.TimeoutExpired:
            raise cv_model.EnvError("swiftc 编译封面探针超时")
        except OSError as exc:
            raise cv_model.EnvError("无法运行 swiftc: {}".format(exc))
        if cp.returncode != 0 or not tmp.is_file():
            detail = (cp.stderr or "").strip().splitlines()
            raise cv_model.EnvError("swiftc 编译封面探针失败: {}".format(detail[-1] if detail else "未知错误"))
        os.chmod(str(tmp), 0o755)
        os.replace(str(tmp), str(binary))
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    for old in cache_dir.glob("cover-probe-*"):
        if old.name != binary.name:
            try:
                old.unlink()
            except OSError:
                pass
    return binary


def run_probe(binary: Path, image_path: Path) -> Dict[str, Any]:
    try:
        cp = _run([str(binary), str(image_path)], timeout=180)
    except subprocess.TimeoutExpired:
        raise cv_model.EnvError("封面探针识别超时")
    except OSError as exc:
        raise cv_model.EnvError("无法运行封面探针: {}".format(exc))
    if cp.returncode != 0:
        detail = (cp.stderr or "").strip().splitlines()
        raise cv_model.EnvError("封面探针运行失败: {}".format(detail[-1] if detail else "返回 {}".format(cp.returncode)))
    obj = None
    for line in (cp.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            obj = parsed
            break
    if obj is None:
        raise cv_model.EnvError("封面探针没有返回可解析的 JSON")
    err = obj.get("error")
    if err:
        if "无法读取图片" in str(err):
            raise cv_model.InputError("无法读取图片: {}".format(image_path))
        raise cv_model.EnvError("封面探针识别失败: {}".format(err))
    return obj


# MARK: - 结果分析


def _norm_text(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum()).lower()


def _sorted_lines(lines: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(lines, list):
        return out
    for ln in lines:
        if not isinstance(ln, dict):
            continue
        text = ln.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        try:
            conf = float(ln.get("conf", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        box = ln.get("box")
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                box = [float(x) for x in box]
            except (TypeError, ValueError):
                box = [0.0, 0.0, 1.0, 1.0]
        else:
            box = [0.0, 0.0, 1.0, 1.0]
        out.append({"text": text, "conf": max(0.0, min(1.0, conf)), "box": box})
    out.sort(key=lambda x: (round(x["box"][1], 2), round(x["box"][0], 2)))
    return out


def _join_text(lines: List[Dict[str, Any]]) -> str:
    return " ".join(ln["text"] for ln in lines)


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _coverage(expected: str, found: str) -> float:
    """expected 的字符有多大比例按顺序出现在 found 里。"""
    if not expected:
        return 0.0
    if expected in found:
        return 1.0
    sm = difflib.SequenceMatcher(None, expected, found)
    matched = sum(block.size for block in sm.get_matching_blocks())
    return matched / len(expected)


def _near_miss(expected: str, found: str) -> Dict[str, Any]:
    """expected 与 found 里最接近的一段之间差了几个字。

    只统计 expected 首尾匹配块之间的差异；标题前后的其他文字（副标题等）不算差异。
    """
    if not expected:
        return {"diff": 0, "expected_missing": "", "recognized_extra": ""}
    if not found:
        return {"diff": len(expected), "expected_missing": expected, "recognized_extra": ""}
    sm = difflib.SequenceMatcher(None, expected, found, autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    if not blocks:
        return {"diff": len(expected), "expected_missing": expected, "recognized_extra": ""}
    a0 = blocks[0].a
    a1 = blocks[-1].a + blocks[-1].size
    missing: List[str] = []
    extra: List[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert" and (i2 <= a0 or i1 >= a1):
            continue
        missing.append(expected[i1:i2])
        extra.append(found[j1:j2])
    miss = "".join(missing)
    ext = "".join(extra)
    return {"diff": max(len(miss), len(ext)), "expected_missing": miss, "recognized_extra": ext}


def _best_near_miss(expected: str, candidates: List[str]) -> Dict[str, Any]:
    best: Optional[Dict[str, Any]] = None
    for cand in candidates:
        r = _near_miss(expected, cand)
        if best is None or r["diff"] < best["diff"]:
            best = r
    if best is None:
        return {"diff": len(expected), "expected_missing": expected, "recognized_extra": ""}
    return best


def analyze_probe(
    probe: Dict[str, Any],
    expected_title: Optional[str],
    rules: Dict[str, Any],
    image_path: str = "",
) -> Dict[str, Any]:
    """把探针 JSON 转成中文结论结构，不依赖 Swift，可在单元测试里直接喂数据。"""
    rd = rules.get("readability", {})
    margin = float(rd.get("margin", 0.10))
    tol = float(rd.get("margin_tolerance", 0.01))
    max_chars = int(rd.get("max_text_chars", 30))
    max_chars_err = int(rd.get("max_text_chars_error", 44))
    max_lines = int(rd.get("max_text_lines", 5))
    max_lines_err = int(rd.get("max_text_lines_error", 8))
    min_title_conf = float(rd.get("min_title_conf", 0.45))
    min_thumb_conf = float(rd.get("min_thumb_conf", 0.30))
    partial = float(rd.get("thumb_partial_ratio", 0.6))
    near_max = int(rd.get("title_near_miss_max_diff", 1))
    near_long_chars = int(rd.get("title_near_miss_long_chars", 12))
    near_long_max = int(rd.get("title_near_miss_long_max_diff", 2))

    full_lines = _sorted_lines(probe.get("lines"))
    thumb_obj = probe.get("thumbnail") if isinstance(probe.get("thumbnail"), dict) else {}
    thumb_lines = _sorted_lines(thumb_obj.get("lines"))
    width = int(probe.get("width") or 0)
    height = int(probe.get("height") or 0)
    thumb_w = int(thumb_obj.get("width") or 0)
    thumb_h = int(thumb_obj.get("height") or 0)
    full_text = _join_text(full_lines)
    thumb_text = _join_text(thumb_lines)
    full_norm = _norm_text(full_text)
    thumb_norm = _norm_text(thumb_text)
    exp = _norm_text(expected_title) if expected_title else ""
    near_tolerate = near_long_max if len(exp) >= near_long_chars else near_max
    conclusions: List[Dict[str, str]] = []

    def add(key: str, level: str, label: str, detail: str) -> None:
        conclusions.append({"key": key, "level": level, "label": label, "detail": detail})

    # 1. 主标题逐字正确
    title_metrics: Dict[str, Any] = {"expected": expected_title or None, "matched": None, "similarity": 0.0}
    if exp:
        containing = [ln for ln in full_lines if exp in _norm_text(ln["text"])]
        if not containing and exp in full_norm:
            # 标题跨了多行，拼接后仍然逐字一致
            containing = full_lines
        if containing:
            conf = max(ln["conf"] for ln in containing)
            title_metrics.update({"matched": True, "similarity": 1.0, "confidence": conf})
            if conf < min_title_conf:
                add("title_exact", "warning", "主标题逐字正确",
                    "识别结果逐字包含预期标题「{}」，但置信度 {:.2f} 低于 {:.2f}，字形或对比度可能偏弱".format(
                        expected_title, conf, min_title_conf))
            else:
                add("title_exact", "pass", "主标题逐字正确",
                    "识别结果逐字包含预期标题「{}」，置信度 {:.2f}".format(expected_title, conf))
        else:
            best_line = ""
            best_sim = 0.0
            for ln in full_lines:
                r = _similarity(exp, _norm_text(ln["text"]))
                if r > best_sim:
                    best_sim, best_line = r, ln["text"]
            overall_sim = _similarity(exp, full_norm)
            conf_combined = max(best_sim, overall_sim)
            near = _best_near_miss(exp, [full_norm] + [_norm_text(ln["text"]) for ln in full_lines])
            title_metrics.update({"matched": False, "similarity": round(conf_combined, 3),
                                  "closest_line": best_line, "diff": near["diff"],
                                  "expected_missing": near["expected_missing"],
                                  "recognized_extra": near["recognized_extra"]})
            if full_lines and near["diff"] <= near_tolerate:
                add("title_exact", "warning", "主标题逐字正确",
                    "识别结果与预期主标题「{}」有 {} 处不同（预期「{}」识别为「{}」），可能是识别误差，也可能是渲染问题；请对着图人工确认这几处".format(
                        expected_title, near["diff"], near["expected_missing"] or "无",
                        near["recognized_extra"] or "无"))
            else:
                add("title_exact", "error", "主标题逐字正确",
                    "没有逐字识别出预期主标题「{}」；整图识别为「{}」，最接近的一行「{}」相似度 {:.0%}，差异 {} 处，需检查错字、缺字或遮挡".format(
                        expected_title, full_text or "空", best_line or "无", conf_combined, near["diff"]))
    else:
        if full_lines:
            candidate = max(full_lines, key=lambda ln: ln["box"][2] * ln["box"][3])
            title_metrics.update({"matched": None, "candidate": candidate["text"]})
            add("title_exact", "warning", "主标题逐字正确",
                "未提供 --title，无法逐字校对；整图最大字块识别为「{}」，请加 --title 再核对".format(candidate["text"]))
        else:
            title_metrics.update({"matched": False})
            add("title_exact", "error", "主标题逐字正确", "整图没有识别到任何文字，无法确认主标题")

    # 2. 缩略图下是否仍可读
    thumb_metrics: Dict[str, Any] = {"matched": None, "coverage": 0.0, "similarity": 0.0,
                                     "thumbnail_width": thumb_w, "thumbnail_height": thumb_h}
    if not thumb_obj:
        add("thumbnail_readable", "error", "缩略图下仍可读", "探针没有返回缩略图识别结果")
    elif exp:
        containing = [ln for ln in thumb_lines if exp in _norm_text(ln["text"])]
        joined_match = bool(exp in thumb_norm)
        if containing or joined_match:
            conf = max([ln["conf"] for ln in containing], default=max([ln["conf"] for ln in thumb_lines], default=0.0))
            thumb_metrics.update({"matched": True, "coverage": 1.0, "similarity": 1.0, "confidence": conf})
            if containing and conf < min_thumb_conf:
                add("thumbnail_readable", "warning", "缩略图下仍可读",
                    "{} 像素宽缩略图能认出主标题「{}」，但置信度 {:.2f} 偏低，建议再加大字号".format(thumb_w or 200, expected_title, conf))
            else:
                add("thumbnail_readable", "pass", "缩略图下仍可读",
                    "{} 像素宽缩略图仍能认出主标题「{}」（置信度 {:.2f}）".format(thumb_w or 200, expected_title, conf))
        else:
            cov = _coverage(exp, thumb_norm)
            sim = _similarity(exp, thumb_norm)
            thumb_metrics.update({"matched": False, "coverage": round(cov, 3), "similarity": round(sim, 3)})
            if not thumb_lines:
                add("thumbnail_readable", "error", "缩略图下仍可读",
                    "{} 像素宽缩略图没有识别到文字，认不出主标题「{}」（字符覆盖 0%），必须加大字号、加粗或减少字数".format(
                        thumb_w or 200, expected_title))
            elif max(cov, sim) >= partial:
                add("thumbnail_readable", "warning", "缩略图下仍可读",
                    "{} 像素宽缩略图只能认出部分主标题（字符覆盖 {:.0%}，相似度 {:.0%}，识别为「{}」），建议加大字号或缩短标题".format(
                        thumb_w or 200, cov, sim, thumb_text or "空"))
            else:
                add("thumbnail_readable", "error", "缩略图下仍可读",
                    "{} 像素宽缩略图认不出主标题「{}」（字符覆盖 {:.0%}，相似度 {:.0%}，识别为「{}」），必须加大字号、加粗或减少字数".format(
                        thumb_w or 200, expected_title, cov, sim, thumb_text or "空"))
    else:
        if thumb_lines:
            best = max(thumb_lines, key=lambda ln: ln["conf"])
            thumb_metrics.update({"matched": True, "confidence": best["conf"]})
            if best["conf"] < min_thumb_conf:
                add("thumbnail_readable", "warning", "缩略图下仍可读",
                    "{} 像素宽缩略图识别到 {} 行，最高置信度 {:.2f} 偏低；建议加 --title 精确核对".format(
                        thumb_w or 200, len(thumb_lines), best["conf"]))
            else:
                add("thumbnail_readable", "pass", "缩略图下仍可读",
                    "{} 像素宽缩略图识别到 {} 行，最高置信度 {:.2f}；未提供 --title，建议补上做逐字核对".format(
                        thumb_w or 200, len(thumb_lines), best["conf"]))
        else:
            thumb_metrics.update({"matched": False})
            add("thumbnail_readable", "error", "缩略图下仍可读",
                "{} 像素宽缩略图没有识别到文字，主标题在手机列表里很可能看不清".format(thumb_w or 200))

    # 3. 安全边距
    violations: List[Dict[str, Any]] = []
    slight: List[Dict[str, Any]] = []
    for ln in full_lines:
        x, y, w, h = ln["box"]
        overflow = {
            "left": margin - x,
            "top": margin - y,
            "right": (x + w) - (1.0 - margin),
            "bottom": (y + h) - (1.0 - margin),
        }
        worst_side = max(overflow, key=lambda k: overflow[k])
        worst = overflow[worst_side]
        if worst > tol:
            violations.append({"text": ln["text"], "box": [round(v, 4) for v in ln["box"]],
                               "side": worst_side, "overflow": round(worst, 4)})
        elif worst > 0.0005:
            slight.append({"text": ln["text"], "side": worst_side, "overflow": round(worst, 4)})
    if violations:
        detail = "；".join("「{}」超出{} {}%".format(v["text"], {"left": "左边", "top": "上边", "right": "右边", "bottom": "下边"}[v["side"]],
                                               round(v["overflow"] * 100, 1)) for v in violations[:4])
        add("safe_margin", "error", "文字不压四边安全边距",
            "有 {} 行文字压到四边 {:.0f}% 安全边距之外：{}".format(len(violations), margin * 100, detail))
    elif slight:
        detail = "；".join("「{}」紧贴{}（超出 {}%）".format(v["text"], {"left": "左边", "top": "上边", "right": "右边", "bottom": "下边"}[v["side"]],
                                                round(v["overflow"] * 100, 1)) for v in slight[:4])
        add("safe_margin", "warning", "文字不压四边安全边距",
            "文字离边距很近，略超出容差：{}；建议缩一点字号或把锚点往里收".format(detail))
    else:
        add("safe_margin", "pass", "文字不压四边安全边距",
            "所有识别到的文字都在四边 {:.0f}% 安全边距以内".format(margin * 100))

    # 4. 字数是否太多
    total_chars = sum(cv_model.count_copy_chars(ln["text"]) for ln in full_lines)
    line_count = len(full_lines)
    if total_chars > max_chars_err or line_count > max_lines_err:
        add("text_amount", "error", "字数没有塞太多",
            "识别到 {} 行共 {} 字，超过上限（{} 行 {} 字），一个封面只留一个核心点；请删掉次要信息".format(
                line_count, total_chars, max_lines_err, max_chars_err))
    elif total_chars > max_chars or line_count > max_lines:
        add("text_amount", "warning", "字数没有塞太多",
            "识别到 {} 行共 {} 字，偏多（建议不超过 {} 行 {} 字），缩略图会显得拥挤".format(
                line_count, total_chars, max_lines, max_chars))
    else:
        add("text_amount", "pass", "字数没有塞太多",
            "识别到 {} 行共 {} 字，在一个核心点的范围内".format(line_count, total_chars))

    level_code = 0
    for c in conclusions:
        if c["level"] == "error":
            level_code = 20
            break
        if c["level"] == "warning":
            level_code = 10
    return {
        "image": {"path": image_path, "width": width, "height": height,
                  "thumbnail_width": thumb_w, "thumbnail_height": thumb_h},
        "title": expected_title,
        "full": {"lines": full_lines, "text": full_text, "max_conf": max([ln["conf"] for ln in full_lines], default=0.0)},
        "thumbnail": {"lines": thumb_lines, "text": thumb_text,
                      "max_conf": max([ln["conf"] for ln in thumb_lines], default=0.0)},
        "metrics": {
            "total_chars": total_chars,
            "line_count": line_count,
            "margin_violations": violations,
            "margin_slight": slight,
            "title": title_metrics,
            "thumbnail": thumb_metrics,
        },
        "conclusions": conclusions,
        "exit_code": level_code,
    }


def check_image(image_path: str, title: Optional[str], rules: Dict[str, Any], data_dir: Path,
                no_swift: bool = False) -> Dict[str, Any]:
    p = Path(image_path).expanduser()
    if not p.is_file():
        raise cv_model.InputError("图片不存在: {}".format(p))
    binary = ensure_probe(data_dir, no_swift=no_swift)
    probe = run_probe(binary, p.resolve())
    return analyze_probe(probe, title, rules, image_path=str(p.resolve()))


def format_check(res: Dict[str, Any]) -> str:
    img = res["image"]
    lines: List[str] = []
    lines.append("封面可读性检查（只读，不改任何文件）")
    lines.append("=" * 32)
    lines.append("图片: {}".format(img["path"]))
    lines.append("尺寸: {}×{}；缩略图: {}×{}".format(
        img["width"], img["height"], img["thumbnail_width"], img["thumbnail_height"]))
    lines.append("")
    full = res["full"]
    lines.append("整体识别（{} 行，最高置信度 {:.2f}）:".format(len(full["lines"]), full["max_conf"]))
    if full["lines"]:
        for ln in full["lines"]:
            x, y, w, h = ln["box"]
            lines.append("  [{:.2f}] {} | 框 x={:.3f} y={:.3f} w={:.3f} h={:.3f}".format(
                ln["conf"], ln["text"], x, y, w, h))
    else:
        lines.append("  （没有识别到文字）")
    lines.append("")
    th = res["thumbnail"]
    lines.append("缩略图识别（{} 行，最高置信度 {:.2f}）:".format(len(th["lines"]), th["max_conf"]))
    if th["lines"]:
        for ln in th["lines"]:
            lines.append("  [{:.2f}] {}".format(ln["conf"], ln["text"]))
    else:
        lines.append("  （没有识别到文字）")
    lines.append("")
    lines.append("预期主标题: {}".format(res["title"] or "未提供"))
    lines.append("")
    lines.append("结论:")
    label_map = {"pass": "通过", "warning": "提醒", "error": "必须修"}
    for c in res["conclusions"]:
        lines.append("  [{}] {}: {}".format(label_map.get(c["level"], c["level"]), c["label"], c["detail"]))
    code = res["exit_code"]
    meaning = {0: "通过", 10: "有提醒，建议优化", 20: "有必须修的问题"}.get(code, str(code))
    lines.append("")
    lines.append("退出码: {}（{}）".format(code, meaning))
    return "\n".join(lines)
