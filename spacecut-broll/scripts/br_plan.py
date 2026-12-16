#!/usr/bin/env python3
"""SpaceCut B-roll 方案：运动论点、beat 图与 beats 代码生成（全屏层与点缀层）。"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from br_model import (
    GateError,
    InputError,
    LAYER_BEATS_FILE,
    LAYERS,
    atomic_write_json,
    canonical_hash,
    clip_text,
    get_guide,
    layer_defaults,
    layout as project_layout,
    load_project,
    load_rules,
    resolve_data_dir,
    resolve_project,
    sanitize_text,
)

JOBS = ("钩子", "揭示", "对比", "机制", "结果", "证明", "收尾")
STATE_CHANGE_KINDS = ("grow", "merge", "collapse", "path", "swap", "morph", "light")

# ---------------------------------------------------------------------------
# 运动论点：视觉隐喻库
# ---------------------------------------------------------------------------

METAPHORS = [
    {
        "id": "pipeline",
        "name": "管道",
        "from": "散落的零件",
        "to": "一条贯通的管线",
        "claim": "把零散的东西接成可复用的流程",
        "keywords": ["流程", "推送", "路由", "连接", "步骤", "管线", "自动化", "搭建", "统一", "仓库", "发布", "接入", "接进", "串起来"],
    },
    {
        "id": "balance",
        "name": "天平",
        "from": "一边倒的旧做法",
        "to": "两边摆平的新选择",
        "claim": "对比之后选更稳的那一边",
        "keywords": ["但是", "对比", "以前", "现在", "反而", "不如", "区别", "相比", "换成", "改成", "替代"],
    },
    {
        "id": "stack",
        "name": "堆叠台阶",
        "from": "平铺的一堆",
        "to": "层层垒高的台阶",
        "claim": "分层之后才知道先做哪一步",
        "keywords": ["第一", "第二", "第三", "层", "步骤", "首先", "其次", "最后", "套", "堆", "分解", "拆"],
    },
    {
        "id": "path",
        "name": "路径地图",
        "from": "起点",
        "to": "终点",
        "claim": "按路线一步步走到结果",
        "keywords": ["路径", "路线", "地图", "方向", "目标", "计划", "规划", "阶段", "下一步", "落地"],
    },
    {
        "id": "growth",
        "name": "生长曲线",
        "from": "零",
        "to": "成倍增长",
        "claim": "做对关键动作后结果持续变大",
        "keywords": ["增长", "数据", "倍", "涨", "提升", "效率", "省", "多", "快", "高", "翻倍", "用量"],
    },
    {
        "id": "lens",
        "name": "聚焦透镜",
        "from": "模糊的一团",
        "to": "清晰的一个点",
        "claim": "把注意力收在一个关键问题上",
        "keywords": ["为什么", "关键", "本质", "重点", "核心", "其实", "问题", "原因", "解决", "重点"],
    },
    {
        "id": "machine",
        "name": "流水线机器",
        "from": "手动苦干",
        "to": "机器自动运转",
        "claim": "把重复动作交给工具之后变轻松",
        "keywords": ["自动", "工具", "AI", "agent", "Agent", "脚本", "skill", "Skill", "生成", "一键", "批量", "模板"],
    },
    {
        "id": "orbit",
        "name": "轨道环绕",
        "from": "各自乱跑",
        "to": "围着同一个中心转",
        "claim": "统一入口之后所有资源围着目标转",
        "keywords": ["统一", "管理", "集中", "所有", "全部", "入口", "平台", "一起", "汇总", "整合"],
    },
]

ICON_RULES = [
    (("github", "仓库", "推送", "代码", "开源", "git", "repo", "分支"), ["branch", "cloud", "code"]),
    (("设计", "模板", "文档", "形式", "界面", "样式", "notion", "Notion", "稿"), ["doc", "book", "laptop"]),
    (("优化", "调整", "改", "修复", "配置", "设置", "调试"), ["gear", "bolt", "terminal"]),
    (("数据", "增长", "涨", "效率", "提升", "倍", "速度"), ["chart", "bolt", "target"]),
    (("流程", "步骤", "路由", "管线", "分叉", "链路"), ["branch", "link", "target"]),
    (("工具", "软件", "程序", "脚本", "skill", "Skill", "插件"), ["gear", "terminal", "code"]),
    (("模型", "AI", "智能", "机器人", "自动", "agent", "Agent"), ["bot", "gear", "bulb"]),
    (("安全", "风险", "锁", "限制", "隐私", "警告"), ["lock", "flag", "bolt"]),
    (("时间", "周期", "定时", "分钟", "小时", "天"), ["clock", "calendar"]),
    (("视频", "录制", "画面", "镜头", "剪辑"), ["video", "laptop"]),
    (("想法", "思路", "为什么", "原理", "本质", "认知", "方法"), ["bulb", "book"]),
    (("搜索", "找", "查", "研究", "调研"), ["search", "globe"]),
    (("文件", "文件夹", "目录", "资料"), ["folder", "doc"]),
    (("人", "用户", "团队", "客户", "大家"), ["user", "users"]),
    (("手机", "移动端"), ["phone"]),
    (("电脑", "设备", "桌面"), ["laptop"]),
    (("云", "服务器", "在线", "部署"), ["cloud"]),
    (("目标", "计划", "重点", "核心", "结果"), ["target", "flag", "star"]),
    (("消息", "聊天", "评论", "沟通", "反馈"), ["chat", "mail"]),
    (("链接", "网址", "网站", "主页"), ["globe", "link"]),
    (("学习", "课程", "知识", "读书"), ["book"]),
    (("终端", "命令行", "命令"), ["terminal", "code"]),
    (("数据库", "存储", "保存"), ["db", "box"]),
    (("喜欢", "点赞", "收藏", "关注"), ["heart", "star"]),
]

OVERLAY_ICON_RULES = [
    (("声音", "音效", "音乐", "配乐", "记录"), ["sound", "music", "mic"]),
    (("视频", "录制", "剪辑", "镜头", "播放"), ["video", "scissors", "play"]),
    (("工具", "自动", "效率", "一键"), ["gear", "bolt", "sparkle"]),
    (("数据", "增长", "钱", "价格", "成本", "套餐"), ["chart", "trend", "money"]),
    (("想法", "方法", "知识", "学习"), ["bulb", "book", "target"]),
    (("搜索", "找", "查"), ["search", "eye", "zoom"]),
    (("沟通", "消息", "聊天", "评论"), ["chat", "users", "heart"]),
    (("发布", "上线", "火箭", "启动"), ["rocket", "flag", "play"]),
    (("推送", "仓库", "github", "分支", "提交"), ["rocket", "flag", "folder"]),
    (("改成", "优化", "设计", "形式", "调整"), ["edit", "layers", "sparkle"]),
    (("文件", "文档", "目录"), ["doc", "folder", "layers"]),
    (("代码", "程序", "终端"), ["code", "terminal", "bot"]),
    (("设计", "编辑", "排版", "字幕"), ["edit", "translate", "layers"]),
    (("安全", "锁", "隐私"), ["lock", "check"]),
    (("时间", "计划", "日历"), ["clock", "calendar", "flag"]),
    (("电脑", "手机", "设备"), ["laptop", "phone", "globe"]),
    (("点赞", "喜欢", "火"), ["thumb", "heart", "fire"]),
]

DEFAULT_ICONS_BY_JOB = {
    "钩子": ["bot", "target", "bolt"],
    "揭示": ["bulb", "target", "search"],
    "对比": ["box", "target", "chart"],
    "机制": ["gear", "branch", "target"],
    "结果": ["chart", "target", "flag"],
    "证明": ["book", "target", "flag"],
    "收尾": ["flag", "target", "star"],
}

JOB_MOTION = {
    "钩子": ("grow", ["grow", "path", "light"], "从左侧主对象指向右侧目标，箭头画出，目标被圈住"),
    "揭示": ("grow", ["grow", "light"], "中心椭圆生长出排线填充，外围扩散一圈，两张说明卡依次落下"),
    "对比": ("swap", ["swap", "light"], "左右两框先后画出，箭头从左指向右，右侧关键词被圈住"),
    "机制": ("path", ["path", "light"], "三栏图标依次画出，两段箭头贯通三栏，最后点亮第三栏并加下划线"),
    "结果": ("grow", ["grow", "light"], "数字滚动或进度条刷满，结论文字随后出现并加下划线"),
    "证明": ("path", ["path", "light"], "清单逐行写出，每行打勾，关键行被荧光笔划过"),
    "收尾": ("light", ["light", "path"], "三枚图标从起点连到终点，箭头贯通，结论句被下划线强调"),
}


# ---------------------------------------------------------------------------
# JS 字面量序列化（beats 代码必须是 SpaceCut 契约要求的 JavaScript）
# ---------------------------------------------------------------------------


class Raw:
    """原样输出的 JS 表达式，例如 d.GRAY、d.ACC。"""

    def __init__(self, src: str):
        self.src = src


def _fmt_num(v: float | int) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def js_value(v: Any) -> str:
    if isinstance(v, Raw):
        return v.src
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _fmt_num(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(js_value(x) for x in v) + "]"
    if isinstance(v, dict):
        parts = []
        for k, val in v.items():
            key = k if re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*$", k) else json.dumps(k, ensure_ascii=False)
            parts.append(f"{key}: {js_value(val)}")
        return "{ " + ", ".join(parts) + " }"
    raise TypeError(f"无法序列化为 JS 字面量：{type(v)!r}")


def _call(el: dict) -> str:
    args = el["args"]
    return "d." + el["fn"] + "(" + ", ".join(js_value(a) for a in args) + ")"


def wrap_beats_user(code: str) -> str:
    """与 SpaceCut Broll.writeBeats 完全一致：没有 export default 时包成 export default { beats: ... }。"""

    t = code.strip()
    if "export default" in t:
        return t if t.endswith("\n") else t + "\n"
    return f"export default {{ beats: {t} }};\n"


# ---------------------------------------------------------------------------
# 文本辅助
# ---------------------------------------------------------------------------


CONJUNCTIONS = ("并且", "然后", "接着", "但是", "所以", "因为", "以及", "同时", "还有")


def _split_clauses(text: str) -> list[str]:
    s = sanitize_text(text)
    parts = [p.strip() for p in re.split(r"[，,。.！!？?；;：:、\s]+", s) if p.strip()]
    return parts


def _split_by_conjunctions(text: str) -> list[str]:
    s = sanitize_text(text)
    parts: list[str] = []
    for chunk in _split_clauses(s):
        pieces = [chunk]
        for kw in CONJUNCTIONS:
            nxt: list[str] = []
            for piece in pieces:
                if kw in piece:
                    nxt.extend([x.strip() for x in piece.split(kw) if x.strip()])
                else:
                    nxt.append(piece)
            pieces = nxt
        parts.extend(pieces)
    out: list[str] = []
    for p in parts:
        p = p.strip("，,。.！!？?；;：:、 ")
        if p and p not in out:
            out.append(p)
    return out


def _is_ascii_alnum(ch: str) -> bool:
    return bool(re.match(r"[0-9A-Za-z]", ch))


def _smart_split_once(s: str, max_len: int) -> tuple[str, str]:
    n = len(s)
    cands: list[tuple[int, int]] = []  # (score, pos)

    def add(pos: int, score: int) -> None:
        if 1 <= pos < n:
            cands.append((score, pos))

    for kw in ("现在的", "现在", "可以", "就是", "这个", "那个", "一个", "我们", "你们") + CONJUNCTIONS:
        start = 0
        while True:
            i = s.find(kw, start)
            if i < 0:
                break
            add(i, 0)
            start = i + 1
    for i in range(1, n):
        if _is_ascii_alnum(s[i - 1]) != _is_ascii_alnum(s[i]):
            add(i, 1)
    for i, ch in enumerate(s):
        if ch in "的了和与并把让在到":
            add(i + 1, 2)
    if not cands:
        add(n // 2, 3)
    best = None
    best_key = None
    for score, pos in cands:
        left, right = s[:pos], s[pos:]
        both_ok = len(left) <= max_len and len(right) <= max_len
        key = (0 if both_ok else 1, score, max(len(left), len(right)), abs(len(left) - len(right)))
        if best_key is None or key < best_key:
            best_key = key
            best = pos
    pos = best if best is not None else n // 2
    return s[:pos], s[pos:]


def _smart_chunks(text: str, max_len: int, depth: int = 0) -> list[str]:
    s = text.strip("，,。.！!？?；;：:、 ")
    if not s:
        return []
    if len(s) <= max_len or depth > 6:
        s = s[:max_len]
        if len(s) > 1 and s.startswith("的"):
            s = s[1:]
        return [s]
    left, right = _smart_split_once(s, max_len)
    chunks = _smart_chunks(left, max_len, depth + 1) + _smart_chunks(right, max_len, depth + 1)
    if chunks and len(chunks[0]) > 1 and chunks[0].startswith("的"):
        chunks[0] = chunks[0][1:]
    return chunks


def key_phrases(text: str, max_len: int, limit: int = 4) -> list[str]:
    s = sanitize_text(text)
    out: list[str] = []
    for part in _split_by_conjunctions(s):
        for chunk in _smart_chunks(part, max_len):
            chunk = chunk.strip("，,。.！!？?；;：:、 ")
            if chunk and chunk not in out:
                out.append(chunk)
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    if not out:
        out = [clip_text(s, max_len) or "要点"]
    return out


def make_title(text: str, limit: int) -> str:
    s = sanitize_text(text)
    parts = _split_by_conjunctions(s)
    fitting = [c for c in parts if len(c) <= limit]
    if fitting:
        return max(fitting, key=len)[:limit]
    chunks: list[str] = []
    for c in parts:
        chunks.extend(_smart_chunks(c, limit))
    fit2 = [c for c in chunks if len(c) <= limit]
    if fit2:
        return max(fit2, key=len)[:limit]
    cleaned = re.sub(r"[\s，,。.！!？?；;：:、]+", "", s)
    return (cleaned[:limit] if cleaned else "本段要点")


def _match_icons(text: str, rules_map: list[tuple[tuple[str, ...], list[str]]], allowed: list[str], fallback: list[str], count: int = 3) -> list[str]:
    found: list[str] = []
    low = text.lower()

    def add(name: str) -> None:
        if name in allowed and name not in found:
            found.append(name)

    for keys, icons in rules_map:
        if any((k.lower() in low) for k in keys):
            for ic in icons:
                add(ic)
        if len(found) >= count:
            break
    if not found:
        # 取最长的一个片段作为关键词再匹配一次
        for keys, icons in rules_map:
            if any(k.lower() in low for k in keys):
                for ic in icons:
                    add(ic)
                break
    for fb in fallback:
        add(fb)
    for ic in allowed:
        if len(found) >= count:
            break
        add(ic)
    return found[:count]


def extract_number(text: str) -> dict | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(%|％|倍|万|亿|元|块|美元|美金|个|次|天|小时|分钟|秒|家|套|张|条|页|步|层|GB|MB|KB|ms|s)", text)
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    if val <= 0 or val > 1_000_000:
        return None
    unit = m.group(2) if m.lastindex and m.lastindex >= 2 else ""
    if m.lastindex == 1:
        unit = ""
    to = int(val) if abs(val - round(val)) < 1e-9 else round(val, 1)
    return {"to": to, "suffix": unit or ""}


# ---------------------------------------------------------------------------
# 脚本输入与时间轴
# ---------------------------------------------------------------------------


def _script_has_times(path: str | Path) -> bool:
    p = Path(path).expanduser()
    if not p.exists():
        raise InputError(f"脚本文件不存在：{p}")
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        if re.match(r"^\[?(\d+(?::\d{2})?(?:\.\d+)?)\s*[\-\u2013~\u007e到]\s*(\d+(?::\d{2})?(?:\.\d+)?)\]?\s+.+$", raw):
            return True
    return False


def parse_script(path: str | Path) -> list[dict]:
    p = Path(path).expanduser()
    if not p.exists():
        raise InputError(f"脚本文件不存在：{p}")
    text = p.read_text(encoding="utf-8-sig")
    cues: list[dict] = []
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        m = re.match(r"^\[?(\d+(?::\d{2})?(?:\.\d+)?)\s*[\-\u2013~\u007e到]\s*(\d+(?::\d{2})?(?:\.\d+)?)\]?\s+(.+)$", raw)
        if m:
            def sec(v: str) -> float:
                if ":" in v:
                    mm, ss = v.split(":", 1)
                    return int(mm) * 60 + float(ss)
                return float(v)
            s, e = sec(m.group(1)), sec(m.group(2))
            if e > s:
                cues.append({"start": round(s, 3), "end": round(e, 3), "text": sanitize_text(m.group(3))})
    if cues:
        cues.sort(key=lambda c: c["start"])
        return cues
    # 没有时间标注：按每秒 4 字估算，与工程口播估算一致
    cursor = 0.0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        raw = sanitize_text(stripped.lstrip("-*# "))
        if not raw:
            continue
        dur = max(1.2, len(re.sub(r"\s+", "", raw)) / 4.0)
        cues.append({"start": round(cursor, 3), "end": round(cursor + dur, 3), "text": raw})
        cursor = round(cursor + dur + 0.2, 3)
    if not cues:
        raise GateError(f"脚本文件没有可用内容：{p}")
    return cues


def build_units(cues: list[dict]) -> list[list[dict]]:
    units: list[list[dict]] = []
    cur: list[dict] = []
    for c in cues:
        if not cur:
            cur = [c]
            continue
        gap = c["start"] - cur[-1]["end"]
        prev_text = cur[-1]["text"]
        if gap > 0.9 or re.search(r"[。！？!?；;]$", prev_text):
            units.append(cur)
            cur = [c]
        else:
            cur.append(c)
    if cur:
        units.append(cur)
    # 过短单元向后合并
    i = 0
    while i < len(units):
        d = units[i][-1]["end"] - units[i][0]["start"]
        if d < 1.2 and len(units) > 1 and i + 1 < len(units) and units[i + 1][0]["start"] - units[i][-1]["end"] <= 1.5:
            units[i].extend(units[i + 1])
            units.pop(i + 1)
            continue
        i += 1
    return units


def partition_units(units: list[list[dict]], k: int) -> list[list[list[dict]]]:
    n = len(units)
    if k <= 1:
        return [units]
    if k >= n:
        return [[u] for u in units]
    weights = [max(0.3, u[-1]["end"] - u[0]["start"]) for u in units]
    total = sum(weights)
    groups: list[list[list[dict]]] = []
    start = 0
    acc = 0.0
    target_idx = 1
    for i, w in enumerate(weights):
        acc += w
        remaining_items = n - i - 1
        remaining_groups = k - len(groups) - 1
        if remaining_groups > 0 and remaining_items <= remaining_groups:
            groups.append(units[start:i + 1])
            start = i + 1
        elif remaining_groups > 0 and acc >= total * target_idx / k:
            groups.append(units[start:i + 1])
            start = i + 1
            target_idx += 1
    if start < n:
        groups.append(units[start:])
    while len(groups) > k:
        groups[-2].extend(groups[-1])
        groups.pop()
    return groups


def build_chunks_from_groups(groups_cues: list[list[dict]], duration: float, gap_min: float, hold_min: float) -> list[dict]:
    chunks: list[dict] = []
    for flat in groups_cues:
        if not flat:
            continue
        chunks.append({"at": flat[0]["start"], "speech_end": flat[-1]["end"], "cues": flat})
    i = 0
    while i < len(chunks):
        c = chunks[i]
        at = round(float(c["at"]), 1)
        next_at = round(float(chunks[i + 1]["at"]), 1) if i + 1 < len(chunks) else duration
        edge = (next_at - gap_min - 0.05) if i + 1 < len(chunks) else (next_at - 0.12)
        max_dur = math.floor(((edge - at) * 10) + 1e-6) / 10.0
        last_start = max(float(cue["start"]) for cue in c["cues"]) if c["cues"] else at
        desired = max(c["speech_end"] - at, last_start - at + hold_min + 0.2, hold_min + 0.6, 6.1)
        dur = math.floor((min(max(max_dur, 0.0), desired) * 10) + 1e-6) / 10.0
        if dur < hold_min + 0.2:
            if i + 1 < len(chunks):
                nxt = chunks[i + 1]
                nxt["cues"] = c["cues"] + nxt["cues"]
                nxt["at"] = c["at"]
                chunks.pop(i)
                continue
            chunks.pop(i)
            break
        c["at"] = at
        c["dur"] = dur
        c["end"] = round(at + dur, 1)
        i += 1
    chunks.sort(key=lambda x: x["at"])
    return chunks


def build_chunks(cues: list[dict], duration: float, gap_min: float, hold_min: float) -> list[dict]:
    units = build_units(cues)
    return build_chunks_from_groups([[c for cue in u for c in cue] for u in units], duration, gap_min, hold_min)


def pick_job(index: int, total: int, text: str) -> str:
    if total == 1:
        return "揭示"
    if index == 0:
        return "钩子"
    if index == total - 1:
        return "收尾"
    scores = {j: 1 for j in JOBS}
    scores["钩子"] = 0
    scores["收尾"] = 0
    scores["结果"] += 2 * (1 if re.search(r"\d", text) else 0)
    scores["对比"] += 2 * sum(text.count(w) for w in ("但是", "对比", "以前", "现在", "反而", "不如", "区别", "改成", "换成"))
    scores["机制"] += 2 * sum(text.count(w) for w in ("第一", "第二", "第三", "然后", "接着", "路由", "流程", "步骤", "推", "接进", "连接"))
    scores["证明"] += 1 * sum(text.count(w) for w in ("因为", "所以", "说明", "证明", "其实", "确实", "保证", "能"))
    scores["揭示"] += 1 * sum(text.count(w) for w in ("是什么", "为什么", "本质", "概念", "叫", "其实是"))
    order = ["揭示", "机制", "对比", "结果", "证明"]
    tie = order[(index - 1) % len(order)]
    best_job = tie
    best_score = scores.get(tie, 1)
    for job in order:
        if scores.get(job, 0) > best_score:
            best_score = scores[job]
            best_job = job
    return best_job


# ---------------------------------------------------------------------------
# 元素构造与模板
# ---------------------------------------------------------------------------


def _txt_chars_element(el: dict) -> str:
    """估算一个元素上屏幕显示的文字。"""

    fn = el["fn"]
    args = el["args"]
    out: list[str] = []
    if fn in ("text", "note", "stamp") and len(args) >= 3 and isinstance(args[2], str):
        out.append(args[2])
    if isinstance(args[-1], dict):
        opts = args[-1]
        for k in ("label", "text", "caption", "prefix", "suffix"):
            if isinstance(opts.get(k), str):
                out.append(opts[k])
    return "".join(out)


def _write_d(text_len: int) -> float:
    return min(2.6, max(0.45, text_len * 0.085))


def estimate_head_end(title: str) -> float:
    """卡片标题区（kicker、手写标题、双下划线）完成时刻，相对本段开始，含 0.05 秒余量。"""

    return _write_d(len(title or "")) + 1.07


def estimate_element_duration(el: dict) -> float:
    """按 hd.mjs 的默认动作时长和标签串联规则，估算元素从开始到完成的耗时。"""

    fn = el.get("fn") or ""
    args = el.get("args") or []
    opts = args[-1] if args and isinstance(args[-1], dict) else {}
    if fn in ("focus", "hide", "reset", "tint"):
        return 0.0
    text = ""
    if fn in ("text", "note", "stamp") and len(args) >= 3 and isinstance(args[2], str):
        text = args[2]
    label = opts.get("label") if isinstance(opts.get("label"), str) else ""
    if fn == "text":
        fx = opts.get("fx") or "write"
        if opts.get("d") is not None:
            return float(opts["d"])
        return _write_d(len(text)) if fx == "write" else 0.5
    if fn in ("box", "ellipse"):
        base = float(opts.get("d", 0.8))
        if label:
            return max(base, base * 0.7 + _write_d(len(label)))
        return base
    if fn == "icon":
        base = float(opts.get("d", 0.9))
        if label:
            return max(base, base * 0.7 + _write_d(len(label)))
        return base
    if fn == "arrow":
        return float(opts.get("d", 0.6))
    if fn == "line":
        return float(opts.get("d", 0.5))
    if fn == "circle":
        return float(opts.get("d", 0.7))
    if fn == "under":
        return float(opts.get("d", 0.45))
    if fn == "mark":
        return float(opts.get("d", 0.45))
    if fn in ("check", "cross"):
        return float(opts.get("d", 0.35))
    if fn == "hatch":
        return float(opts.get("d", 0.6))
    if fn in ("note", "img"):
        return float(opts.get("d", 0.45))
    if fn == "stamp":
        return float(opts.get("d", 0.35))
    if fn == "count":
        return max(float(opts.get("d", 1.6)), 0.3)
    if fn == "bar":
        return 0.6 + float(opts.get("fillD", 1.6))
    return 0.5


def estimate_content_end(elements: list[dict], times: list[float]) -> float:
    end = 0.0
    for el, t in zip(elements, times):
        d = estimate_element_duration(el)
        if d > 0:
            end = max(end, float(t) + d)
    return end


def _assign_times(elements: list[dict], cues: list[dict], at: float, cap_start: float) -> list[float]:
    n = len(elements)
    cap = max(round(at + 0.1, 1), round(cap_start, 1))
    anchors: list[float] = []
    for c in cues:
        if c["end"] < at - 0.05:
            continue
        t = c["start"]
        if t < at + 0.05:
            t = at + 0.1
        if t > cap:
            t = cap
        t = round(t, 1)
        anchors.append(t)
        if t + 0.3 <= cap + 1e-6:
            anchors.append(round(t + 0.3, 1))
    clean: list[float] = []
    for t in sorted(anchors):
        t = round(max(at + 0.1, min(cap, t)), 1)
        if not clean or t > clean[-1] + 1e-6:
            clean.append(t)
    if not clean:
        clean = [round(min(at + 0.2, cap), 1)]
    while len(clean) < n:
        nxt = round(clean[-1] + 0.35, 1)
        clean.append(min(nxt, cap))
    used: list[float] = []
    for i, el in enumerate(elements):
        t = clean[i] if i < len(clean) else cap
        t = round(min(max(t, at + 0.1), cap), 1)
        opts = el["args"][-1]
        opts["t"] = f"@{t:.1f}"
        used.append(t)
    for i in range(1, len(used)):
        if used[i] < used[i - 1]:
            used[i] = used[i - 1]
            elements[i]["args"][-1]["t"] = f"@{used[i]:.1f}"
    return used


def _el(fn: str, args: list, kind: str, text_len: int = 0, span: int = 0) -> dict:
    return {"fn": fn, "args": args, "kind": kind, "text_len": text_len, "span": span}


def _icon(name: str, cx: int, cy: int, size: int, label: str, label_size: int, eid: str | None = None, pen: bool = True) -> dict:
    """签名对照 hd.mjs：d.icon(名字, cx, cy, { size, label, labelSize })；指南文本的签名里名字在前。"""

    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    opts["size"] = size
    opts["label"] = label
    opts["labelSize"] = label_size
    if not pen:
        opts["pen"] = False
    return _el("icon", [name, cx, cy, opts], "icon", len(label), size)


def _arrow(p1: list[int], p2: list[int], bend: float, eid: str | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    opts["bend"] = bend
    span = max(abs(p2[0] - p1[0]), abs(p2[1] - p1[1])) + 40
    return _el("arrow", [p1, p2, opts], "arrow", 0, span)


def _box(x: int, y: int, w: int, h: int, label: str, label_size: int, eid: str | None = None, fill: str | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    opts["label"] = label
    opts["labelSize"] = label_size
    if fill:
        opts["fill"] = fill
    return _el("box", [x, y, w, h, opts], "box", len(label), max(w, h))


def _ellipse(cx: int, cy: int, w: int, h: int, label: str = "", eid: str | None = None, fill: str | None = None, color: Any = None, d: float | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    if label:
        opts["label"] = label
    if fill:
        opts["fill"] = fill
    if color is not None:
        opts["color"] = color
    if d is not None:
        opts["d"] = d
    return _el("ellipse", [cx, cy, w, h, opts], "ellipse", len(label), max(w, h))


def _text(x: int, y: int, text: str, size: int, align: str | None = None, w: int | None = None, color: Any = None, fx: str | None = None, eid: str | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    opts["size"] = size
    if align:
        opts["align"] = align
    if w:
        opts["w"] = w
    if color is not None:
        opts["color"] = color
    if fx:
        opts["fx"] = fx
    span = max(size * 2, min(w or size * len(text), 700))
    return _el("text", [x, y, text, opts], "text", len(text), span)


def _circle(cx: int, cy: int, w: int, h: int, eid: str | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    return _el("circle", [cx, cy, w, h, opts], "circle", 0, max(w, h))


def _under(x: int, y: int, w: int, eid: str | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    return _el("under", [x, y, w, opts], "under", 0, w)


def _mark(x: int, y: int, w: int, eid: str | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    return _el("mark", [x, y, w, opts], "mark", 0, w)


def _check(x: int, y: int, eid: str | None = None) -> dict:
    opts: dict[str, Any] = {}
    if eid:
        opts["id"] = eid
    return _el("check", [x, y, opts], "check", 0, 50)


def _note(x: int, y: int, text: str, w: int, rot: float, eid: str | None = None) -> dict:
    opts: dict[str, Any] = {"w": w, "rot": rot}
    if eid:
        opts["id"] = eid
    return _el("note", [x, y, text, opts], "note", len(text), w)


def _count(x: int, y: int, to: Any, suffix: str) -> dict:
    opts: dict[str, Any] = {"suffix": suffix} if suffix else {}
    opts["size"] = 150
    opts["align"] = "center"
    opts["w"] = 860
    span = max(300, 110 + 72 * len(str(to)) + 22 * len(suffix))
    return _el("count", [x, y, 0, to, opts], "count", len(str(to)) + len(suffix), min(560, span))


def _bar(x: int, y: int, w: int, h: int, pct: float = 0.85, fill_d: float = 1.1) -> dict:
    return _el("bar", [x, y, w, h, {"pct": pct, "fillD": fill_d}], "bar", 0, w)


def _focus(target: str, group: list[str], dim: float = 0.35) -> dict:
    return _el("focus", [target, group, {"dim": dim}], "action", 0, 0)


def _line(points: list[list[int]], color: Any = None, width: int | None = None) -> dict:
    opts: dict[str, Any] = {}
    if color is not None:
        opts["color"] = color
    if width is not None:
        opts["w"] = width
    return _el("line", [points, opts], "line", 0, 200)


class TemplateContext:
    def __init__(self, lay: dict, phrases: list[str], icons: list[str], number: dict | None, title: str):
        self.lay = lay
        self.card_w = int(lay.get("safeW") or 1400)
        self.card_h = int(lay.get("safeH") or 1180)
        self.content_top = 280
        self.content_bottom = max(self.content_top + 260, self.card_h - 60)
        self.content_h = self.content_bottom - self.content_top
        self.phrases = phrases or ["要点"]
        self.icons = icons or ["target", "star", "flag"]
        self.number = number
        self.title = title

    def Y(self, ratio: float) -> int:
        return int(round(self.content_top + ratio * self.content_h))

    def p(self, i: int) -> str:
        return self.phrases[i % len(self.phrases)]


def _tpl_hook(ctx: TemplateContext) -> tuple[list[dict], str]:
    my = ctx.Y(0.48)
    n = len(ctx.phrases)
    els = [
        _icon(ctx.icons[0], 320, my, 300, ctx.p(0), 44, eid="m0"),
        _arrow([530, my], [850, my], 0.08, eid="m-arrow"),
        _icon(ctx.icons[1], 1080, my, 300, ctx.p(n - 1), 44, eid="m1", pen=False),
        _circle(1080, my, 420, 420, eid="m-ring"),
    ]
    if n >= 3:
        els.append(_note(690, ctx.Y(0.93), ctx.p(1), 520, -2, eid="m-note"))
    return els, "左侧主对象指向右侧目标"


def _tpl_reveal(ctx: TemplateContext) -> tuple[list[dict], str]:
    cy = ctx.Y(0.30)
    box_h = max(110, min(150, int(ctx.content_h * 0.2)))
    box_y = ctx.content_bottom - box_h
    els = [
        _ellipse(700, cy, 380, 230, label=ctx.p(0), eid="core", fill="hatch"),
        _ellipse(700, cy, 700, 380, eid="ring", color=Raw("d.GRAY"), d=1.0),
        _text(700, ctx.Y(0.58), ctx.p(1), 42, align="center", w=820, color=Raw("d.GRAY")),
        _box(110, box_y, 540, box_h, ctx.p(min(2, len(ctx.phrases) - 1)), 40, eid="rp-left"),
        _box(750, box_y, 540, box_h, ctx.p(len(ctx.phrases) - 1), 40, eid="rp-right"),
        _focus("rp-right", ["rp-left", "rp-right"]),
    ]
    return els, "中心椭圆与外围环"


def _tpl_compare(ctx: TemplateContext) -> tuple[list[dict], str]:
    box_h = 320
    box_y = ctx.Y(0.24)
    els = [
        _box(80, box_y, 520, box_h, ctx.p(0), 44, eid="left", fill="solid"),
        _line([[700, box_y + 20], [700, box_y + box_h - 10]], color=Raw("d.GRAY"), width=4),
        _box(800, box_y, 520, box_h, ctx.p(len(ctx.phrases) - 1), 44, eid="right"),
        _arrow([620, box_y + box_h // 2], [790, box_y + box_h // 2], 0.05, eid="cmp-arrow"),
        _circle(1060, box_y + box_h // 2, 470, box_h + 40, eid="cmp-ring"),
        _text(700, ctx.Y(0.86), ctx.p(1), 46, align="center", w=980, color=Raw("d.ACC")),
    ]
    return els, "左右对比框与中间箭头"


def _tpl_mechanism(ctx: TemplateContext) -> tuple[list[dict], str]:
    my = ctx.Y(0.45)
    els = [
        _icon(ctx.icons[0], 250, my, 280, ctx.p(0), 40, eid="s0", pen=False),
        _arrow([410, my], [600, my], 0.08, eid="s0-a"),
        _icon(ctx.icons[1], 760, my, 280, ctx.p(len(ctx.phrases) // 2), 40, eid="s1", pen=False),
        _arrow([920, my], [1105, my], 0.08, eid="s1-a"),
        _icon(ctx.icons[2], 1170, my, 280, ctx.p(len(ctx.phrases) - 1), 40, eid="s2", pen=False),
        _focus("s2", ["s0", "s1", "s2"]),
        _under(380, ctx.Y(0.9), 640, eid="s-under"),
    ]
    return els, "三栏图标与两段箭头"


def _tpl_result(ctx: TemplateContext) -> tuple[list[dict], str]:
    if ctx.number:
        els = [
            _count(700, ctx.Y(0.24), ctx.number["to"], ctx.number["suffix"]),
            _bar(280, ctx.Y(0.56), 840, 64, pct=0.85, fill_d=1.1),
            _text(700, ctx.Y(0.7), ctx.p(0), 46, align="center", w=980),
            _under(360, ctx.Y(0.82), 680, eid="res-under"),
        ]
        return els, "滚动大数字与进度条"
    my = ctx.Y(0.42)
    els = [
        _icon(ctx.icons[0], 320, my, 300, ctx.p(0), 42, eid="r0"),
        _arrow([530, my], [850, my], 0.06, eid="r-a"),
        _icon(ctx.icons[1], 1080, my, 300, ctx.p(len(ctx.phrases) - 1), 42, eid="r1", pen=False),
        _bar(280, ctx.Y(0.82), 840, 64, pct=0.85, fill_d=1.1),
        _text(700, ctx.Y(0.94), ctx.p(1), 42, align="center", w=980, color=Raw("d.ACC")),
    ]
    return els, "左侧对象通过箭头到右侧结果，进度条刷满"


def _tpl_proof(ctx: TemplateContext) -> tuple[list[dict], str]:
    rows = ctx.phrases[:2] if len(ctx.phrases) >= 2 else [ctx.p(0)]
    y0 = ctx.Y(0.34)
    dy = max(120, min(160, int(ctx.content_h * 0.17)))
    els: list[dict] = []
    for i, row in enumerate(rows):
        y = y0 + i * dy
        els.append(_text(170, y, row, 44, w=1150, eid=f"r{i}"))
        els.append(_check(100, y + 20, eid=f"c{i}"))
    mark_w = min(1150, max(160, len(rows[0]) * 46 + 40))
    els.append(_mark(160, y0 + 26, mark_w, eid="p-mark"))
    if len(rows) == 1:
        els.append(_under(160, y0 + 110, mark_w, eid="p-under"))
    return els, "清单行与逐项打勾"


def _tpl_close(ctx: TemplateContext) -> tuple[list[dict], str]:
    my = ctx.Y(0.42)
    n = len(ctx.phrases)
    pm = ctx.p(n // 2)
    pl = ctx.p(n - 1)
    els = [
        _icon(ctx.icons[0], 230, my, 280, ctx.p(0), 40, eid="e0", pen=False),
        _arrow([380, my], [550, my], 0.06, eid="e0-a"),
        _icon(ctx.icons[1 % len(ctx.icons)], 700, my, 280, pm, 40, eid="e1", pen=False),
        _arrow([850, my], [1020, my], 0.06, eid="e1-a"),
        _icon(ctx.icons[2 % len(ctx.icons)], 1170, my, 280, pl, 40, eid="e2", pen=False),
        _text(700, ctx.Y(0.74), ctx.p(0), 46, align="center", w=1000),
        _under(300, ctx.Y(0.86), 800, eid="e-under"),
    ]
    return els, "三枚图标从左到右连成一条线"


TEMPLATES = {
    "钩子": _tpl_hook,
    "揭示": _tpl_reveal,
    "对比": _tpl_compare,
    "机制": _tpl_mechanism,
    "结果": _tpl_result,
    "证明": _tpl_proof,
    "收尾": _tpl_close,
}


# ---------------------------------------------------------------------------
# 全屏层方案
# ---------------------------------------------------------------------------


def _choose_metaphor(text: str) -> dict:
    low = text.lower()
    best = METAPHORS[0]
    best_score = -1
    for m in METAPHORS:
        score = sum(low.count(k.lower()) for k in m["keywords"])
        if score > best_score:
            best_score = score
            best = m
    return {"id": best["id"], "name": best["name"], "from": best["from"], "to": best["to"], "claim": best["claim"], "score": max(best_score, 0)}


def build_thesis(text: str, cues: list[dict], custom: str | None) -> dict:
    thesis_text = sanitize_text(text)
    metaphor = _choose_metaphor(thesis_text)
    first = key_phrases(cues[0]["text"], 14, 1)[0] if cues else "开头"
    last = key_phrases(cues[-1]["text"], 14, 1)[0] if cues else "结尾"
    if custom:
        sentence = sanitize_text(custom)
        if not sentence:
            raise InputError("--thesis 内容为空")
        if "证明" not in sentence and "主张" not in sentence:
            sentence = sentence.rstrip("。") + "，来证明这个主张。"
        if not sentence.endswith("。"):
            sentence += "。"
    else:
        sentence = (
            f"这条视频靠「{metaphor['name']}」从「{metaphor['from']}」变成「{metaphor['to']}」，"
            f"来证明：{metaphor['claim']}（口播从“{first}”推进到“{last}”）。"
        )
    return {
        "sentence": sentence,
        "metaphor": metaphor["name"],
        "metaphor_id": metaphor["id"],
        "from_state": metaphor["from"],
        "to_state": metaphor["to"],
        "claim": metaphor["claim"],
        "score": metaphor["score"],
    }


def plan_cover_beats(
    project: dict,
    lay: dict,
    cues: list[dict],
    duration: float,
    platform: str,
    theme: str,
    rules: dict,
    guide_wanted: int | None,
) -> tuple[list[dict], str]:
    profile = rules["platforms"][platform]
    gate = rules["gate"]
    gap_min = float(gate["gap_min_s"])
    hold_min = float(gate["hold_min_s"])
    units = build_units(cues)
    if not units:
        raise GateError("工程没有可用字幕或脚本时间，无法排 B-roll。先用 SpaceCut 生成字幕。")
    total_units = len(units)
    target = int(round(duration * float(profile["beats_per_minute"]) / 60.0))
    lo = min(int(profile["beats_min"]), total_units)
    hi = min(int(profile["beats_max"]), total_units)
    target = max(lo, min(hi, target))
    if guide_wanted:
        target = max(target, min(hi, int(guide_wanted)))
    target = max(1, min(total_units, target))
    label_max = int(profile.get("label_chars_max") or 10)
    title_max = min(int(gate["title_max_chars"]), int(profile.get("title_max_chars") or 16))
    card_w = int(lay.get("safeW") or 1400)
    valid_icons = rules.get("cover_icons") or []

    chosen_specs: list[dict] | None = None
    last_reason = ""
    # 从目标段数往下试，直到每段都能放下标题和 3 秒收尾停留（SpaceCut build 还扣 0.45 秒缓冲）
    for try_target in range(target, 0, -1):
        groups = partition_units(units, try_target)
        groups_cues = [[c for u in g for c in u] for g in groups]
        chunks = build_chunks_from_groups(groups_cues, duration, gap_min, hold_min)
        if not chunks:
            continue
        specs: list[dict] = []
        feasible = True
        for idx, chunk in enumerate(chunks):
            at = round(float(chunk["at"]), 1)
            dur = round(float(chunk["dur"]), 1)
            end = round(at + dur, 1)
            cues_in = chunk["cues"]
            text = " ".join(c["text"] for c in cues_in)
            job = pick_job(idx, len(chunks), text)
            title = make_title(text, title_max)
            phrases = key_phrases(text, label_max, 6)
            icons = _match_icons(text, ICON_RULES, valid_icons, DEFAULT_ICONS_BY_JOB.get(job, ["target", "star", "flag"]), 3)
            number = extract_number(text) if job == "结果" else None
            ctx = TemplateContext(lay, phrases, icons, number, title)
            elements, mover_desc = TEMPLATES[job](ctx)
            max_d = max([estimate_element_duration(el) for el in elements] or [0.0])
            head_end = estimate_head_end(title)
            hold_limit = end - 0.45 - hold_min
            cap_start = math.floor((hold_limit - 0.05 - max_d) * 10 + 1e-6) / 10.0
            if at + head_end > hold_limit + 1e-6 or cap_start < at + 0.1 - 1e-6:
                feasible = False
                last_reason = f"第 {idx + 1} 段时长 {dur:.1f} 秒放不下标题和 {hold_min:.0f} 秒收尾停留"
                break
            specs.append({
                "idx": idx, "at": at, "dur": dur, "end": end, "cues": cues_in,
                "text": text, "job": job, "title": title, "phrases": phrases,
                "elements": elements, "mover_desc": mover_desc, "cap_start": cap_start,
                "head_end": head_end, "number": number,
            })
        if feasible:
            chosen_specs = specs
            break
    if not chosen_specs:
        detail = f"（{last_reason}）" if last_reason else ""
        raise GateError(f"字幕时间太短，放不下满足「内容出齐后至少再停 {hold_min:.0f} 秒」的全屏 B-roll{detail}。请减少段数、把画面提前或延长口播片段。")

    beats: list[dict] = []
    code_parts: list[str] = []
    total = len(chosen_specs)
    for sp in chosen_specs:
        idx = sp["idx"]
        at = sp["at"]
        dur = sp["dur"]
        end = sp["end"]
        cues_in = sp["cues"]
        elements = sp["elements"]
        title = sp["title"]
        job = sp["job"]
        cap_start = sp["cap_start"]
        action_times = _assign_times(elements, cues_in, at, cap_start)
        content_end = max(at + sp["head_end"], estimate_content_end(elements, action_times))
        content_end = round(min(content_end, end), 2)
        hold = round(end - 0.45 - content_end, 2)
        last_action = content_end
        code_lines = ",\n".join("        " + _call(el) for el in elements)
        beat_code = (
            "  {\n"
            f"    id: {json.dumps('b' + str(idx + 1), ensure_ascii=False)}, at: {_fmt_num(at)}, dur: {_fmt_num(dur)}, "
            f"kicker: {json.dumps(f'{idx + 1:02d} · {job}', ensure_ascii=False)}, title: {json.dumps(title, ensure_ascii=False)},\n"
            "    draw: (d) => [\n"
            f"{code_lines},\n"
            "    ],\n"
            "  },"
        )
        code_parts.append(beat_code)
        kind, effects, change = JOB_MOTION[job]
        mover_span = max([el["span"] for el in elements if el["fn"] in ("icon", "box", "ellipse", "count", "bar", "circle", "img", "text", "note")] or [0])
        text_chars = sum(el["text_len"] for el in elements)
        els_meta = [
            {
                "fn": el["fn"],
                "kind": el["kind"],
                "text": _txt_chars_element(el),
                "text_chars": el["text_len"],
                "span_px": el["span"],
                "t": el["args"][-1].get("t") if isinstance(el["args"][-1], dict) else None,
                "duration_s": round(estimate_element_duration(el), 2),
            }
            for el in elements
        ]
        beats.append({
            "id": f"b{idx + 1}",
            "start_s": at,
            "end_s": end,
            "source_start": at,
            "dur_s": dur,
            "job": job,
            "mover": sp["mover_desc"],
            "change": change,
            "camera": "固定卡片，靠元素状态变化带动视线",
            "text": f"标题：{title}；画面标签：{'、'.join(sp['phrases'])}",
            "asset": "SpaceCut 手绘组件（d.icon、d.arrow、d.box 等代码绘制）",
            "motion_kind": kind,
            "state_change": kind in STATE_CHANGE_KINDS,
            "motion_effects": effects,
            "mover_span_px": mover_span,
            "mover_ratio": round(mover_span / card_w, 3) if card_w else 0,
            "text_chars": text_chars,
            "element_count": len(elements),
            "title": title,
            "kicker": f"{idx + 1:02d} · {job}",
            "cues": cues_in,
            "last_action_s": last_action,
            "content_end_s": content_end,
            "hold_s": hold,
            "elements": els_meta,
        })
    code = "[\n" + "\n".join(code_parts) + "\n]"
    return beats, code


# ---------------------------------------------------------------------------
# 点缀层方案
# ---------------------------------------------------------------------------


def _overlay_form_for(text: str, index: int, allowed: list[str], last_two: list[str], ordinal_info: dict) -> str:
    has_ordinal = bool(re.search(r"第\s*[一二三四五六七八九十0-9]|首先|其次|然后|接着|最后", text))
    has_list = ("、" in text) or (text.count("和") >= 1 and len(text) <= 20) or (text.count("跟") >= 1)
    strong = bool(re.search(r"最|关键|其实|真的|就是|一定|必须|核心|彻底|完全|千万|绝", text))
    short = len(text) <= 8 or ("！" in text or "!" in text)
    if has_ordinal and "chip" in allowed:
        pref = "chip"
    elif strong and "headline" in allowed:
        pref = "headline"
    elif has_list and "icons" in allowed:
        pref = "icons"
    elif short and "sticker" in allowed:
        pref = "sticker"
    else:
        cycle = [f for f in ("headline", "chip", "icons", "sticker") if f in allowed]
        pref = cycle[index % len(cycle)] if cycle else allowed[0]
    if pref not in allowed:
        for f in ("headline", "chip", "icons", "sticker"):
            if f in allowed:
                pref = f
                break
    if len(last_two) >= 2 and last_two[-1] == pref and last_two[-2] == pref:
        for f in ("headline", "chip", "icons", "sticker"):
            if f in allowed and f != pref:
                pref = f
                break
    return pref


def _split_headline_lines(text: str, max_chars: int, max_lines: int) -> list[str]:
    s = sanitize_text(text)
    s = re.sub(r"[\s]+", "", s)
    clauses = [c for c in _split_clauses(s) if c]
    lines: list[str] = []
    for c in clauses:
        if len(c) <= max_chars:
            if c not in lines:
                lines.append(c)
        else:
            # 在靠近中间的连接词处断开
            mid = len(c) // 2
            cut = mid
            for off in range(0, mid):
                for pos in (mid - off, mid + off):
                    if 1 <= pos < len(c) and c[pos] in "的和与就才把被让给":
                        cut = pos
                        break
                else:
                    continue
                break
            left, right = c[:cut], c[cut:]
            if len(left) <= max_chars and len(right) <= max_chars:
                lines.extend([left, right])
            else:
                while c and len(lines) < max_lines:
                    lines.append(c[:max_chars])
                    c = c[max_chars:]
        if len(lines) >= max_lines:
            break
    lines = [ln.strip("，,。.！!？?；;：:、 ") for ln in lines if ln.strip("，,。.！!？?；;：:、 ")]
    if not lines:
        lines = [clip_text(s, max_chars) or "要点"]
    # 保证每行不超过上限
    fixed: list[str] = []
    for ln in lines[:max_lines]:
        if len(ln) <= max_chars:
            fixed.append(ln)
        else:
            fixed.append(ln[:max_chars])
    return fixed or ["要点"]


def _pick_highlight(lines: list[str], text: str) -> list[str]:
    joined = "".join(lines)
    candidates = ["不自己", "关键", "其实", "真的", "就是", "一定", "必须", "核心", "现在", "以后", "所有", "全部", "统一", "自动", "免费", "开源", "最", "值得", "够用", "省事"]
    for c in sorted(candidates, key=len, reverse=True):
        if c in joined:
            return [c]
    # 从最长的一行里取一个不超过 4 字的词
    longest = max(lines, key=len)
    if len(longest) >= 4:
        pick = longest[:4]
    elif len(longest) >= 2:
        pick = longest[-2:]
    else:
        pick = longest
    return [pick] if pick else []


def _chinese_number(s: str) -> int | None:
    mapping = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s in mapping:
        return mapping[s]
    return None


def plan_overlay_beats(
    project: dict,
    cues: list[dict],
    duration: float,
    platform: str,
    rules: dict,
    guide: dict,
    wanted: int | None,
) -> tuple[list[dict], str, list[str]]:
    profile = rules["platforms"][platform]
    gate = rules["gate"]
    og = gate["overlay"]
    gap_min = float(gate["gap_min_s"])
    dur_min = float(og["dur_min_s"])
    dur_max = float(og["dur_max_s"])
    allowed_forms = [f for f in rules["overlay_forms"] if f in (guide.get("allowed_forms") or rules["overlay_forms"])]
    if not allowed_forms:
        allowed_forms = list(rules["overlay_forms"])
    busy = [(float(a), float(b)) for a, b in (guide.get("busy") or [])]

    def overlaps_busy(a: float, b: float) -> bool:
        for x, y in busy:
            if a < y - 0.01 and b > x + 0.01:
                return True
        return False

    target = wanted or max(3, min(16, int(round(duration / 60.0 * 6))))
    target = max(1, min(int(profile["beats_max"]), target))
    if len(set(allowed_forms)) == 1:
        # 只有一种形式可用时，受「同一种形式最多连续两次」约束
        target = min(target, int(og.get("same_form_max_repeat", 2)))
        # 目标处数同时受平台上限约束

    # 候选点：逐条字幕的开始时间
    candidates: list[dict] = []
    for c in cues:
        at = round(c["start"], 1)
        if at >= duration - 2.0:
            continue
        if overlaps_busy(at, at + 2.0):
            continue
        if candidates and at - candidates[-1]["at"] < 2.2:
            continue
        candidates.append({"at": at, "cue": c})
    if not candidates:
        raise GateError("没有合适的点缀时间点：字幕时间与全屏 B-roll 重叠或时长太短。")
    # 均匀取目标数量
    if len(candidates) > target:
        idxs = sorted({int(round(i * (len(candidates) - 1) / max(target - 1, 1))) for i in range(target)})
        candidates = [candidates[i] for i in idxs]

    # 排序并计算每处停留时间
    spots: list[dict] = []
    for i, cand in enumerate(candidates):
        at = cand["at"]
        next_at = candidates[i + 1]["at"] if i + 1 < len(candidates) else duration
        edge = (next_at - gap_min - 0.05) if i + 1 < len(candidates) else (next_at - 0.12)
        max_dur = math.floor(((edge - at) * 10) + 1e-6) / 10.0
        max_dur = min(dur_max, max_dur)
        if max_dur < dur_min:
            continue
        desired = (cand["cue"]["end"] - at) + 1.0
        dur = round(min(max_dur, max(dur_min, desired)), 1)
        dur = math.floor((dur * 10) + 1e-6) / 10.0
        if dur < dur_min:
            continue
        if overlaps_busy(at, at + dur):
            continue
        spots.append({"at": at, "dur": dur, "end": round(at + dur, 1), "cue": cand["cue"]})
    if not spots:
        raise GateError("字幕附近放不下至少 2 秒且不与全屏 B-roll 重叠的点缀。")

    # 序数信息
    transcripts_text = " ".join(c["text"] for c in cues)
    explicit_total = None
    m = re.search(r"([一二两三四五六七八九十0-9]+)\s*(?:个|点|步|层|块|件|条)", transcripts_text)
    if m:
        explicit_total = _chinese_number(m.group(1))
    ordinal_spots = []
    for i, sp in enumerate(spots):
        om = re.search(r"第\s*([一二三四五六七八九十0-9]+)", sp["cue"]["text"])
        ordinal_spots.append((i, om.group(1) if om else None))
    ord_count = len([1 for _, v in ordinal_spots if v])

    beats: list[dict] = []
    code_objs: list[dict] = []
    used_forms: list[str] = []
    last_two: list[str] = []
    last_hl = None
    for i, sp in enumerate(spots):
        text = sp["cue"]["text"]
        form = _overlay_form_for(text, i, allowed_forms, last_two, {})
        obj: dict[str, Any] = {
            "id": f"o{i + 1}",
            "at": sp["at"],
            "dur": sp["dur"],
            "form": form,
        }
        shown = ""
        change = ""
        if form == "headline":
            lines = _split_headline_lines(text, int(og["headline_line_chars_max"]), int(og["headline_lines_max"]))
            hl = _pick_highlight(lines, text)
            if last_hl is not None and hl == last_hl and len(hl) == 1:
                joined = "".join(lines)
                stripped = joined.replace(hl[0], "", 1)
                if len(stripped) >= 2:
                    alt = stripped[:4] if len(stripped) >= 4 else stripped[-2:]
                    if alt and alt in joined and alt not in hl:
                        hl = [alt]
            obj["lines"] = lines
            if hl:
                obj["hl"] = hl
            shown = " / ".join(lines)
            change = "大字逐行出现，关键词高亮"
            last_hl = tuple(hl) if hl else None
        elif form == "chip":
            chip_text = clip_text(key_phrases(text, 10, 1)[0], 10)
            obj["text"] = chip_text
            ord_val = dict(ordinal_spots).get(i)
            if ord_val is not None:
                step = _chinese_number(ord_val) or (i + 1)
                of = explicit_total if explicit_total and explicit_total >= step else max(step, ord_count or len(spots))
                obj["step"] = step
                obj["of"] = of
                shown = f"{chip_text} {step}/{of}"
            else:
                shown = chip_text
            change = "顶部标签滑入并显示进度" if obj.get("of") else "顶部标签滑入并停在画面顶部"
        elif form == "icons":
            icons = _match_icons(text, OVERLAY_ICON_RULES, rules["overlay_icons"], ["sparkle", "check"], 3)
            if len(icons) < int(og["icons_min"]):
                for pad in ("sparkle", "check", "star", "bulb"):
                    if pad in rules["overlay_icons"] and pad not in icons:
                        icons.append(pad)
                    if len(icons) >= int(og["icons_min"]):
                        break
            obj["icons"] = icons[: int(og["icons_max"])]
            shown = "、".join(icons)
            change = "图标从画面两边弹出并漂浮"
        else:
            sticker_text = clip_text(key_phrases(text, 8, 1)[0], 8)
            obj["text"] = sticker_text
            clauses = key_phrases(text, 16, 2)
            if len(clauses) >= 2 and clauses[1] != sticker_text:
                obj["sub"] = clauses[1]
            obj["rot"] = -6 if i % 2 == 0 else 5
            shown = sticker_text + (f"（{obj['sub']}）" if obj.get("sub") else "")
            change = "倾斜贴纸弹出并轻晃"
        code_objs.append(obj)
        used_forms.append(form)
        last_two.append(form)
        beats.append({
            "id": obj["id"],
            "start_s": sp["at"],
            "end_s": sp["end"],
            "source_start": sp["at"],
            "dur_s": sp["dur"],
            "job": "点缀",
            "form": form,
            "mover": f"{form} 形式的主文字或图标",
            "change": change,
            "camera": "无，透明叠加在原画面和人像上",
            "text": shown,
            "asset": "SpaceCut 点缀引擎（Resources/engines/overlay）",
            "motion_kind": "grow" if form == "icons" else "light",
            "state_change": True,
            "motion_effects": ["grow"] if form == "icons" else ["light"],
            "mover_span_px": 0,
            "mover_ratio": 0,
            "text_chars": len(shown),
            "element_count": 0,
            "form_fields": {k: v for k, v in obj.items() if k not in ("id", "at", "dur", "form")},
            "cues": [sp["cue"]],
            "last_action_s": sp["at"],
            "elements": [],
        })
    code = "[\n" + "\n".join("  " + js_value(o) + "," for o in code_objs) + "\n]"
    forms = [f for f in rules["overlay_forms"] if f in set(used_forms)]
    return beats, code, forms


# ---------------------------------------------------------------------------
# 素材清单
# ---------------------------------------------------------------------------


def parse_refs_arg(raw: str | None) -> list[dict] | None:
    if raw is None:
        return None
    items = [x.strip() for x in re.split(r"[,\n；;]+", raw) if x.strip()]
    out: list[dict] = []
    seen: set[str] = set()
    for v in items:
        if re.match(r"^https?://", v, re.I):
            kind = "url"
            value = v
        else:
            p = Path(v).expanduser()
            value = str(p) if p.exists() else v
            kind = "folder" if (p.exists() and p.is_dir()) else "file"
        rid = "r" + canonical_hash({"kind": kind, "value": value})[:6]
        base = rid
        n = 2
        while rid in seen:
            rid = base[:6] + str(n)
            n += 1
        seen.add(rid)
        out.append({"id": rid, "kind": kind, "value": value})
    return out


# ---------------------------------------------------------------------------
# 方案组装与落盘
# ---------------------------------------------------------------------------


def build_plan(
    project_dir: str | Path,
    platform: str,
    layer: str = "cover",
    script: str | Path | None = None,
    theme: str | None = None,
    thesis: str | None = None,
    refs: str | None = None,
    spacecut_bin: str | Path | None = None,
    rules: dict | None = None,
) -> dict:
    rules = rules or load_rules()
    if layer not in LAYERS:
        raise InputError(f"layer 只能是 cover 或 overlay，当前为 {layer!r}")
    if platform not in rules["platforms"]:
        raise InputError(f"未知平台：{platform}。可选：{'、'.join(rules['platforms'].keys())}")
    pdir = resolve_project(project_dir)
    project = load_project(pdir)
    duration = float(project.get("duration") or 0.0)
    if duration <= 0:
        raise GateError("工程 duration 缺失或为 0，无法排 B-roll")
    sub_cues = project_subtitles_cues(project)
    guide = get_guide(pdir, layer=layer, spacecut_bin=spacecut_bin, rules=rules)
    guide_cues = guide.get("cues") or []
    cues = guide_cues or sub_cues
    cues_from_script = False
    if script:
        script_cues = parse_script(script)
        if _script_has_times(script) or not cues:
            cues = script_cues
            cues_from_script = True
        # 脚本没有时间标注且工程已有字幕时，时间轴仍跟工程字幕走
    if not cues:
        raise GateError("这条工程还没有字幕。先用 SpaceCut 转写生成字幕，B-roll 要按逐字稿排时间；或提供带时间的 --script。")
    if layer == "overlay":
        chosen_theme = "overlay"
    else:
        cur_theme = (project.get("broll") or {}).get("theme")
        chosen_theme = theme or (cur_theme if cur_theme in rules["cover_themes"] else None) or rules["platforms"][platform].get("recommended_theme") or "whiteboard"
        if chosen_theme not in rules["cover_themes"]:
            raise InputError(f"theme 取值必须是 {'、'.join(rules['cover_themes'])} 之一，当前为 {chosen_theme!r}")
    profile = rules["platforms"][platform]
    lay = dict(guide.get("layout") or project_layout(project))
    lay.setdefault("safeW", 1400)
    lay.setdefault("safeH", project_layout(project)["safeH"])
    lay.setdefault("top", project_layout(project)["top"])
    full_text = " ".join(c["text"] for c in cues)
    thesis_info = build_thesis(full_text, cues, thesis)
    wanted = guide.get("wanted")
    if layer == "overlay":
        beats, code, used_forms = plan_overlay_beats(project, cues, duration, platform, rules, guide, wanted)
        cur_forms = list(((project.get("overlay") or {}).get("forms")) or [])
        forms_written = cur_forms if cur_forms else used_forms
    else:
        beats, code = plan_cover_beats(project, lay, cues, duration, platform, chosen_theme, rules, wanted)
        forms_written = []
    current_refs = list(((project.get("broll") or {}).get("refSources")) or [])
    planned_refs = parse_refs_arg(refs)
    if planned_refs is None:
        planned_refs = current_refs
    write_spec = {
        "layer": layer,
        "theme": chosen_theme,
        "refSources": planned_refs,
        "forms": forms_written,
        "beats_file": LAYER_BEATS_FILE[layer],
        "beats_code": code,
        "beats_user_mjs": wrap_beats_user(code),
    }
    plan: dict[str, Any] = {
        "version": 1,
        "kind": "spacecut-broll-plan",
        "created": datetime.now().isoformat(timespec="seconds"),
        "project": {
            "dir": str(pdir),
            "name": project.get("name") or pdir.name,
            "duration": round(duration, 2),
            "subtitles": len(sub_cues),
            "canvas_w": lay.get("w"),
            "canvas_h": lay.get("h"),
        },
        "layer": layer,
        "platform": platform,
        "platform_name": profile.get("name", platform),
        "theme": chosen_theme,
        "theme_info": rules["themes"].get(chosen_theme, {}),
        "motion_thesis": thesis_info,
        "layout": {
            "card_w": int(lay.get("safeW") or 1400),
            "card_h": int(lay.get("safeH") or 1180),
            "top": int(lay.get("top") or 0),
            "canvas_w": lay.get("w"),
            "canvas_h": lay.get("h"),
        },
        "guide_source": guide.get("source"),
        "timeline_source": "script" if cues_from_script else ("SpaceCut 逐字稿" if (guide.get("from_cli") and guide_cues) else "工程字幕"),
        "transcript_cues": cues,
        "busy_intervals": guide.get("busy") or [],
        "allowed_forms": guide.get("allowed_forms") or [],
        "beats": beats,
        "beats_code": code,
        "write_spec": write_spec,
    }
    plan["plan_hash"] = canonical_hash({k: v for k, v in plan.items() if k != "plan_hash"})
    return plan


def project_subtitles_cues(project: dict) -> list[dict]:
    from br_model import project_subtitles
    return project_subtitles(project)


def save_plan(plan: dict, data_dir: Path) -> Path:
    plans_dir = data_dir / "broll" / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    pdir = Path(plan["project"]["dir"])
    slug = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", pdir.name)[:60] or "project"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    cand = plans_dir / f"{slug}-{plan['layer']}-{plan['platform']}-{stamp}.json"
    n = 2
    while cand.exists():
        cand = plans_dir / f"{slug}-{plan['layer']}-{plan['platform']}-{stamp}-{n}.json"
        n += 1
    atomic_write_json(cand, plan)
    return cand


def plan_summary(plan: dict) -> str:
    lines = []
    lines.append(f"方案编号: {plan.get('plan_hash', '')[:12]}")
    prj = plan.get("project") or {}
    lines.append(f"工程: {prj.get('dir')}（{prj.get('name')}，{prj.get('duration')} 秒，字幕 {prj.get('subtitles')} 条）")
    layer_name = {"cover": "全屏 cover", "overlay": "点缀 overlay"}.get(plan.get("layer"), plan.get("layer"))
    lines.append(f"层: {layer_name}")
    lines.append(f"平台: {plan.get('platform_name')}（{plan.get('platform')}）")
    theme_info = plan.get("theme_info") or {}
    lines.append(f"主题: {plan.get('theme')}（{theme_info.get('name', '')}：{theme_info.get('desc', '')}）")
    lines.append(f"指南来源: {plan.get('guide_source')}")
    lines.append(f"时间来源: {plan.get('timeline_source')}")
    th = plan.get("motion_thesis") or {}
    lines.append(f"运动论点: {th.get('sentence', '')}")
    lines.append(f"隐喻: {th.get('metaphor', '')}（从 {th.get('from_state', '')} 到 {th.get('to_state', '')}）")
    beats = plan.get("beats") or []
    lines.append(f"beat 图（共 {len(beats)} 段）:")
    if plan.get("layer") == "overlay":
        lines.append("  序号 | 时间段(源秒) | 形式 | 屏幕上出现 | 变化")
        for i, b in enumerate(beats, 1):
            lines.append(f"  {i} | {b['start_s']:.1f} 到 {b['end_s']:.1f} | {b.get('form')} | {b.get('text')} | {b.get('change')}")
    else:
        lines.append("  序号 | 时间段(源秒) | 任务 | 主对象 | 变化 | 镜头 | 屏幕文字 | 素材")
        for i, b in enumerate(beats, 1):
            lines.append(
                f"  {i} | {b['start_s']:.1f} 到 {b['end_s']:.1f} | {b['job']} | {b['mover']} | {b['change']} | "
                f"{b['camera']} | {b['title']} | {b['asset']}"
            )
    lines.append("完整 beats 代码:")
    lines.append("```js")
    lines.append(plan.get("beats_code", ""))
    lines.append("```")
    return "\n".join(lines)
