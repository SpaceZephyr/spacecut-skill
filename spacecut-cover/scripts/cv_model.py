"""SpaceCut 封面规格、模板与字体目录、字段范围校验。

只依赖 Python 标准库。所有坐标和比例的语义与 SpaceCut 的 Cover.swift 保持一致：
cover 字段可空，texts 的 id 为 t 加 6 位小写十六进制，slot 从 100 起。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
DEFAULT_RULES_PATH = SCRIPTS_DIR / "rules" / "cover_rules.json"
DATA_DIR_ENV = "SPACECUT_SKILLS_HOME"

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
TEXT_ID_RE = re.compile(r"^t[0-9a-f]{6}$")

FONT_IDS = ["hei", "smiley", "butter", "happy", "brush", "song", "script", "mono"]

FONTS: List[Dict[str, str]] = [
    {
        "id": "hei",
        "name": "粗黑",
        "desc": "最粗最稳，缩略图下辨识度最高",
        "suitable": "干货、观点、科技主标题首选；中文标题拿不准时用它",
    },
    {
        "id": "smiley",
        "name": "得意黑",
        "desc": "斜切、有速度感，笔画偏细",
        "suitable": "潮流、生活、vlog 标题；适合大字，不适合小字和长句",
    },
    {
        "id": "butter",
        "name": "黄油体",
        "desc": "圆润粗壮，带一点复古包装感",
        "suitable": "美食、生活、撞色边框类封面；搭配粗描边更清楚",
    },
    {
        "id": "happy",
        "name": "快乐体",
        "desc": "手写圆体，活泼亲近",
        "suitable": "生活记录、轻教程、亲子内容；字号要保持偏大",
    },
    {
        "id": "brush",
        "name": "毛笔",
        "desc": "书法笔触，粗细变化大",
        "suitable": "旅行、文艺、日记类短标题；复杂背景上要加阴影",
    },
    {
        "id": "song",
        "name": "粗宋",
        "desc": "宋体横细竖粗，有杂志编辑感",
        "suitable": "观点、文化、书影音、竖排文艺封面",
    },
    {
        "id": "script",
        "name": "英文手写",
        "desc": "英文花体，只适合拉丁字母",
        "suitable": "英文点缀和副信息；不要拿来写中文主标题",
    },
    {
        "id": "mono",
        "name": "等宽",
        "desc": "等宽代码字体，终端气质",
        "suitable": "科技类英文短句、命令行标签；中文长标题不用它",
    },
]

FONT_BY_ID = {f["id"]: f for f in FONTS}


def style(
    color: str,
    color2: str = "",
    stroke: Optional[Tuple[str, float]] = None,
    outer: Optional[Tuple[str, float]] = None,
    depth: Optional[Tuple[str, float, float]] = None,
    shadow: float = 0.0,
    glow: str = "",
    plate: Optional[Tuple[str, str]] = None,
) -> Dict[str, Any]:
    """按 SpaceCut 的 CoverStyle 字段顺序构造完整样式对象。"""
    return {
        "color": color,
        "color2": color2,
        "stroke": stroke[0] if stroke else "",
        "strokeW": float(stroke[1]) if stroke else 0.0,
        "outer": outer[0] if outer else "",
        "outerW": float(outer[1]) if outer else 0.0,
        "depth": depth[0] if depth else "",
        "depthX": float(depth[1]) if depth else 0.0,
        "depthY": float(depth[2]) if depth else 0.0,
        "shadow": float(shadow),
        "glow": glow,
        "plate": plate[0] if plate else "",
        "plateColor": plate[1] if plate else "",
    }


def _line(
    font: str,
    size: float,
    align: str,
    zone: str,
    main: Dict[str, Any],
    sub_place: str = "below",
    max_w: float = 0.70,
    angle: float = 0.0,
    spacing: float = 0.0,
    vertical: bool = False,
    sub_max_w: float = 0.70,
) -> Dict[str, Any]:
    return {
        "font": font,
        "size": float(size),
        "align": align,
        "zone": zone,
        "max_w": max_w,
        "angle": float(angle),
        "spacing": float(spacing),
        "vertical": bool(vertical),
        "style": main,
        "sub_place": sub_place,
        "sub_max_w": sub_max_w,
    }


def _tpl(
    tid: str,
    name: str,
    group: str,
    suitable: str,
    keywords: List[str],
    main: Dict[str, Any],
    sub: Dict[str, Any],
    shade: str = "",
    border: str = "",
) -> Dict[str, Any]:
    return {
        "id": tid,
        "name": name,
        "group": group,
        "suitable": suitable,
        "keywords": keywords,
        "shade": shade,
        "border": border,
        "main": main,
        "sub": sub,
    }


TEMPLATES: List[Dict[str, Any]] = [
    # 干货组
    _tpl(
        "variety", "综艺黄字", "干货",
        "教程、清单、强情绪干货；黄字加大描边，最抓眼",
        ["必看", "教程", "学会", "干货", "新手", "保姆级", "技巧", "方法", "三步"],
        _line("hei", 0.175, "center", "top",
              style("#FFF45C", "#FFC21A", stroke=("#151515", 0.07), outer=("#FFFFFF", 0.035),
                    depth=("#151515", 0.05, 0.07)), angle=-4),
        {"font": "hei", "size": 0.085, "align": "center", "angle": -4, "spacing": 0.0, "vertical": False,
         "style": style("#FFFFFF", stroke=("#E8281E", 0.08), depth=("#E8281E", 0.025, 0.035))},
    ),
    _tpl(
        "number", "数字冲击", "干货",
        "数字开头的结果、数量、免费资源；大数字先抓眼",
        ["个", "款", "步", "招", "种", "免费", "神器", "数字", "倍"],
        _line("hei", 0.19, "left", "top",
              style("#FF4B1F", stroke=("#FFFFFF", 0.05), shadow=0.45), spacing=-0.04),
        {"font": "hei", "size": 0.095, "align": "left", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#FFFFFF", stroke=("#151515", 0.075), depth=("#151515", 0.03, 0.05))},
    ),
    _tpl(
        "label", "黑黄标签", "干货",
        "直接给结论的教程、保姆级方法；黑黄标签像拦路牌",
        ["教程", "学会", "方法", "结论", "看完", "步骤", "指南", "入门"],
        _line("hei", 0.16, "left", "bottom",
              style("#151515", plate=("skew", "#FFE21A")), angle=-3),
        {"font": "hei", "size": 0.105, "align": "left", "angle": -3, "spacing": 0.0, "vertical": False,
         "style": style("#FFE21A", plate=("skew", "#151515"))},
    ),
    _tpl(
        "steps", "三步清单", "干货",
        "三步法、清单、流程总结；底部压暗适合口播和桌面录屏",
        ["三步", "步骤", "第一步", "清单", "流程", "合集", "盘点"],
        _line("hei", 0.165, "center", "bottom",
              style("#FFFFFF", shadow=0.5)),
        {"font": "hei", "size": 0.075, "align": "center", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#FFFFFF", plate=("round", "#4B5BF2"))},
        shade="bottom",
    ),
    _tpl(
        "marker", "荧光笔", "干货",
        "工具推荐、实用技巧；荧光笔高亮关键词，轻松不死板",
        ["工具", "好用", "推荐", "神器", "效率", "技巧", "收藏"],
        _line("hei", 0.18, "center", "top",
              style("#151515", stroke=("#FFFFFF", 0.03), plate=("marker", "#FFDD00"))),
        {"font": "hei", "size": 0.09, "align": "center", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#151515", stroke=("#FFFFFF", 0.09), shadow=0.25)},
    ),
    # 观点组
    _tpl(
        "sandwich", "上下大字", "观点",
        "反常识观点、别再踩坑；上下大字制造压迫感",
        ["别再", "九成", "用错", "误区", "其实", "真相", "不是", "而是", "千万别"],
        _line("hei", 0.225, "center", "top",
              style("#FFFFFF", shadow=0.6), spacing=0.06, sub_place="bottom_edge"),
        {"font": "hei", "size": 0.085, "align": "center", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#FFE21A", stroke=("#151515", 0.09))},
    ),
    _tpl(
        "why", "灵魂拷问", "观点",
        "提问式观点、原因拆解；左边大字像当面发问",
        ["为什么", "怎么", "凭什么", "?", "？", "到底", "还要"],
        _line("hei", 0.185, "left", "top",
              style("#FFFFFF", stroke=("#151515", 0.07), depth=("#151515", 0.03, 0.05))),
        {"font": "hei", "size": 0.105, "align": "left", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#FFE21A", stroke=("#151515", 0.085), depth=("#151515", 0.03, 0.05))},
    ),
    _tpl(
        "magazine", "杂志宋体", "观点",
        "慢生活、个人成长、审美类观点；宋体配底部压暗有编辑感",
        ["生活", "成长", "审美", "日子", "慢", "自己", "书", "电影", "思考"],
        _line("song", 0.155, "left", "bottom",
              style("#FFFFFF")),
        {"font": "song", "size": 0.08, "align": "left", "angle": 0.0, "spacing": 0.04, "vertical": False,
         "style": style("#F6D59A")},
        shade="bottom",
    ),
    _tpl(
        "quote", "金句引号", "观点",
        "金句、态度、总结陈词；下行用暖橙突出重点",
        ["金句", "先完成", "再完美", "记住", "一句话", "道理", "态度"],
        _line("song", 0.15, "left", "bottom",
              style("#FFFFFF"), spacing=0.02),
        {"font": "song", "size": 0.11, "align": "left", "angle": 0.0, "spacing": 0.02, "vertical": False,
         "style": style("#FF9A52")},
        shade="bottom",
    ),
    _tpl(
        "news", "重磅快讯", "观点",
        "新消息、行业变化、版本更新；左对齐快讯体",
        ["重磅", "快讯", "发布", "更新", "变了", "消息", "官宣", "新规"],
        _line("hei", 0.145, "left", "bottom",
              style("#FFFFFF", shadow=0.4)),
        {"font": "hei", "size": 0.075, "align": "left", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#FFE21A")},
        shade="bottom",
    ),
    # 科技组
    _tpl(
        "neon", "荧光科技", "科技",
        "AI、工具、效率、自动化；深底荧光绿，中部大字",
        ["AI", "ai", "Agent", "agent", "效率", "自动化", "科技", "工作流", "模型"],
        _line("hei", 0.22, "center", "middle",
              style("#C9FFDF", "#3DFF93", glow="#12D96B")),
        {"font": "hei", "size": 0.105, "align": "center", "angle": 0.0, "spacing": 0.03, "vertical": False,
         "style": style("#FFFFFF", shadow=0.5)},
        shade="all",
    ),
    _tpl(
        "gradient", "蓝紫渐变", "科技",
        "软件、方法、一键成片；蓝紫渐变加白描边，成熟科技感",
        ["一键", "成片", "剪辑", "软件", "工具", "自动", "生成", "不用学"],
        _line("hei", 0.185, "center", "top",
              style("#22D3FF", "#6A35FF", stroke=("#FFFFFF", 0.065), outer=("#3A22C9", 0.05), shadow=0.35)),
        {"font": "hei", "size": 0.085, "align": "center", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#FFFFFF", plate=("round", "#4B2FE0"))},
    ),
    _tpl(
        "solid", "立体大字", "科技",
        "实测、测评、数码体验；立体厚度大字，偏左更动感",
        ["实测", "测评", "值不值", "体验", "上手", "数码", "对比", "到底"],
        _line("hei", 0.21, "left", "top",
              style("#FFFFFF", stroke=("#1B2BD6", 0.035), depth=("#1B2BD6", 0.07, 0.07)), angle=-5),
        {"font": "hei", "size": 0.105, "align": "left", "angle": -5, "spacing": 0.0, "vertical": False,
         "style": style("#FFE21A", stroke=("#1B2BD6", 0.07), depth=("#1B2BD6", 0.05, 0.06))},
    ),
    _tpl(
        "terminal", "终端命令", "科技",
        "代码、命令行、开发者工具；等宽气质配荧光绿",
        ["代码", "终端", "命令", "npx", "CLI", "开源", "开发", "脚本", "编程"],
        _line("hei", 0.175, "left", "bottom",
              style("#FFFFFF", stroke=("#0D110F", 0.075))),
        {"font": "hei", "size": 0.10, "align": "left", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#5BFF9C", stroke=("#0D110F", 0.08))},
    ),
    _tpl(
        "versus", "前后对比", "科技",
        "改造前后、效率对比、方案对照；两个时间数字最有说服力",
        ["以前", "现在", "对比", "前后", "从", "小时", "分钟", "效率"],
        _line("hei", 0.19, "left", "bottom",
              style("#FFE21A", shadow=0.4), spacing=-0.03, sub_place="above"),
        {"font": "hei", "size": 0.075, "align": "left", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#FFFFFF", plate=("round", "#6E6E76"))},
        shade="bottom",
    ),
    # 生活组
    _tpl(
        "vlog", "周末 Vlog", "生活",
        "周末、旅行、一日计划；左下大字配手写斜体感",
        ["周末", "vlog", "Vlog", "去哪", "旅行", "一日", "逃离", "计划", "城市"],
        _line("smiley", 0.175, "left", "bottom",
              style("#FFF38A", stroke=("#151515", 0.05), depth=("#151515", 0.025, 0.035))),
        {"font": "smiley", "size": 0.095, "align": "left", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#151515", stroke=("#FFF38A", 0.05))},
    ),
    _tpl(
        "handwrite", "手写日记", "生活",
        "旅行日记、随笔、心情；毛笔手写配柔和阴影",
        ["日记", "旅行", "风", "心情", "随笔", "山", "海", "edition", "day"],
        _line("brush", 0.16, "center", "top",
              style("#FFFFFF", shadow=0.75), angle=-3),
        {"font": "smiley", "size": 0.085, "align": "center", "angle": -4, "spacing": 0.0, "vertical": False,
         "style": style("#FFE58A", shadow=0.6)},
    ),
    _tpl(
        "sticker", "可爱贴纸", "生活",
        "美食、日常、轻松分享；圆体贴纸加胶带标签",
        ["吃什么", "好吃", "美食", "可爱", "今天", "日常", "探店", "咖啡", "甜品"],
        _line("happy", 0.17, "center", "top",
              style("#FF4F8B", stroke=("#FFFFFF", 0.09), outer=("#FF4F8B", 0.035), shadow=0.25), angle=-5),
        {"font": "happy", "size": 0.095, "align": "center", "angle": 3, "spacing": 0.0, "vertical": False,
         "style": style("#6B3A1E", plate=("tape", "#FFE9A8"))},
    ),
    _tpl(
        "vertical", "竖排文艺", "生活",
        "书影音、城市、山野、文艺短句；右侧竖排宋体",
        ["山野", "来信", "书", "电影", "文艺", "夜", "诗", "远方", "安静"],
        _line("song", 0.14, "right", "middle",
              style("#FFFFFF", shadow=0.7), vertical=True, sub_place="bottom_edge", sub_max_w=0.56),
        {"font": "song", "size": 0.055, "align": "right", "angle": 0.0, "spacing": 0.08, "vertical": False,
         "style": style("#FFFFFF", shadow=0.7)},
    ),
    _tpl(
        "y2k", "撞色边框", "生活",
        "个性、潮流、态度、经验分享；荧光绿和玫红撞色加边框",
        ["开挂", "试试", "人生", "潮流", "个性", "态度", "建议", "体验"],
        _line("butter", 0.19, "center", "top",
              style("#B8FF3C", stroke=("#151515", 0.05), depth=("#FF2BA6", 0.045, 0.045)), sub_place="bottom_edge"),
        {"font": "butter", "size": 0.10, "align": "center", "angle": 0.0, "spacing": 0.0, "vertical": False,
         "style": style("#B8FF3C", plate=("box", "#FF2BA6"))},
        border="#FF2BA6",
    ),
]

TEMPLATE_IDS = [t["id"] for t in TEMPLATES]
TEMPLATE_BY_ID = {t["id"]: t for t in TEMPLATES}
TEMPLATE_GROUPS = ["干货", "观点", "科技", "生活"]

GROUP_FAMILY: Dict[str, Dict[str, Any]] = {
    "干货": {
        "name": "干货教程家族",
        "primary_color": "#151515",
        "secondary_color": "#FFE21A",
        "main_font": "hei",
        "title_zone": "上方或下方主视觉区，关键词独占一行",
        "description": "黑黄对比最强，适合让拇指停下；每条只讲一个方法或结论。",
    },
    "观点": {
        "name": "观点表达家族",
        "primary_color": "#141414",
        "secondary_color": "#F6D59A",
        "main_font": "song",
        "title_zone": "下方留白区或上方大字区，给主体留出空间",
        "description": "墨黑配米金，宋体或粗黑压住情绪，画面可以留白但立场要清楚。",
    },
    "科技": {
        "name": "科技效率家族",
        "primary_color": "#0D110F",
        "secondary_color": "#3DFF93",
        "main_font": "hei",
        "title_zone": "中部或上方，一句话说清工具带来的变化",
        "description": "深底配荧光绿或蓝紫渐变，关键词可带发光或厚度。",
    },
    "生活": {
        "name": "生活记录家族",
        "primary_color": "#2A1F1A",
        "secondary_color": "#FFE9A8",
        "main_font": "smiley",
        "title_zone": "下方或上方，贴着手写或贴纸气质排字",
        "description": "暖色、手写和贴纸感，文字像从画面里长出来。",
    },
}

GROUP_KEYWORDS = {
    "干货": ["教程", "方法", "步骤", "清单", "工具", "技巧", "入门", "必看", "学会",
             "免费", "神器", "合集", "指南", "怎么", "如何", "三步", "保姆级", "推荐", "效率"],
    "观点": ["为什么", "别再", "误区", "真相", "观点", "其实", "不是", "而是", "认为",
             "应该", "普通人", "焦虑", "思考", "金句", "重磅", "消息", "发布", "变化", "？", "?"],
    "科技": ["AI", "ai", "Agent", "agent", "模型", "代码", "工具", "效率", "自动化", "工作流",
             "软件", "编程", "实测", "对比", "版本", "终端", "开源", "数字", "科技", "剪辑"],
    "生活": ["周末", "旅行", "日常", "美食", "生活", "日记", "手作", "咖啡", "城市", "探店",
             "穿搭", "心情", "慢", "风景", "读书", "电影", "山野", "vlog", "Vlog", "好吃"],
}

COVER_STYLE_KEYS = [
    "color", "color2", "stroke", "strokeW", "outer", "outerW",
    "depth", "depthX", "depthY", "shadow", "glow", "plate", "plateColor",
]
COVER_TEXT_KEYS = [
    "id", "slot", "edited", "text", "font", "size", "maxW",
    "cx", "cy", "align", "angle", "spacing", "vertical", "style",
]
COVER_KEYS = ["time", "image", "ratio", "template", "texts", "shade", "border"]
SHADE_VALUES = ["", "top", "bottom", "all"]
PLATE_VALUES = ["", "box", "round", "skew", "marker", "tape"]
ALIGN_VALUES = ["center", "left", "right"]


class InputError(Exception):
    """参数或输入数据错误，退出码 2。"""


class EnvError(Exception):
    """环境不满足，退出码 3。"""


# MARK: - 规则与目录


def load_rules(path: Optional[Path] = None) -> Dict[str, Any]:
    p = Path(path) if path else DEFAULT_RULES_PATH
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise InputError("找不到规则文件: {}".format(p))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError("规则文件无法读取: {} ({})".format(p, exc))
    if not isinstance(data, dict) or "platforms" not in data:
        raise InputError("规则文件格式不对: {}".format(p))
    return data


def list_templates() -> List[Dict[str, Any]]:
    return [
        {"id": t["id"], "name": t["name"], "group": t["group"], "suitable": t["suitable"]}
        for t in TEMPLATES
    ]


def list_fonts() -> List[Dict[str, str]]:
    return [dict(f) for f in FONTS]


def default_data_dir() -> Path:
    import os
    env = os.environ.get(DATA_DIR_ENV)
    if env:
        return Path(env).expanduser()
    return Path.home() / ".spacecut-skills"


def resolve_data_dir(value: Optional[str]) -> Path:
    if value:
        return Path(value).expanduser()
    return default_data_dir()


def resolve_project_dir(path_value: str) -> Path:
    """只接受明确给出的工程目录或其中的 project.json，不做默认选择。"""
    if not path_value:
        raise InputError("缺少 --project，请明确指定要处理的工程目录")
    p = Path(path_value).expanduser()
    if p.is_file() and p.name == "project.json":
        p = p.parent
    if not p.exists():
        raise InputError("工程目录不存在: {}".format(p))
    if not p.is_dir():
        raise InputError("工程路径不是目录: {}".format(p))
    if not (p / "project.json").is_file():
        raise InputError("目录里没有 project.json: {}".format(p))
    return p.resolve()


def load_project(project_dir: Path) -> Tuple[Dict[str, Any], bytes]:
    pj = project_dir / "project.json"
    try:
        raw = pj.read_bytes()
    except OSError as exc:
        raise InputError("无法读取 project.json: {}".format(exc))
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError("project.json 不是合法 JSON: {}".format(exc))
    if not isinstance(data, dict):
        raise InputError("project.json 顶层不是 JSON 对象")
    if "duration" not in data or "media" not in data:
        raise InputError("project.json 缺少 duration 或 media 字段，不像是 SpaceCut 工程")
    return data, raw


def candidate_projects(root: Optional[str] = None) -> List[Dict[str, Any]]:
    """列出候选工程目录，只读，不替用户选择。"""
    base = Path(root).expanduser() if root else (Path.home() / "Movies" / "SpaceCut")
    out: List[Dict[str, Any]] = []
    if not base.is_dir():
        return out
    for d in sorted(base.glob("*.srproj")):
        pj = d / "project.json"
        if not pj.is_file():
            continue
        item: Dict[str, Any] = {"directory": str(d.resolve()), "name": d.name, "valid": False}
        try:
            data = json.loads(pj.read_text(encoding="utf-8"))
            item["valid"] = True
            item["project_name"] = data.get("name")
            item["duration"] = data.get("duration")
            item["aspect"] = (data.get("canvas") or {}).get("aspect", "3:4")
            item["has_cover"] = bool(data.get("cover"))
            item["modified"] = int(pj.stat().st_mtime)
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            item["error"] = str(exc)
        out.append(item)
    return out


# MARK: - 画布比例与拟合


def _crop_rect(project: Dict[str, Any]) -> Tuple[float, float, float, float]:
    canvas = project.get("canvas") or {}
    crop = canvas.get("crop")
    if not isinstance(crop, dict):
        return 1.0, 1.0
    try:
        w = float(crop.get("w", 1.0))
        h = float(crop.get("h", 1.0))
    except (TypeError, ValueError):
        return 1.0, 1.0
    if not (w == w) or not (h == h):
        return 1.0, 1.0
    w = min(1.0, max(0.05, w))
    h = min(1.0, max(0.05, h))
    return w, h


def canvas_info(project: Dict[str, Any], rules: Dict[str, Any]) -> Dict[str, Any]:
    """算出工程画布比例和像素尺寸。对应 SpaceCut 的 CanvasSpec 与 canvasSize()。"""
    canvas = project.get("canvas") or {}
    aspect = str(canvas.get("aspect") or "3:4")
    media = project.get("media") or {}
    aspects = rules.get("canvas_aspects", {})
    if aspect in aspects:
        info = aspects[aspect]
        ratio = float(info["ratio"])
        pixels = list(info.get("pixels") or [1620, 2160])
        # 16:9 在宽素材下是 2560x1440
        if aspect == "16:9":
            try:
                if int(media.get("screenWidth") or 1920) >= 2400:
                    pixels = [2560, 1440]
            except (TypeError, ValueError):
                pass
        return {"aspect": aspect, "ratio": ratio, "pixels": pixels, "source": False}
    # source 或未知比例：按录制画面乘裁剪框推导
    try:
        sw = float(media.get("screenWidth") or 1920)
        sh = float(media.get("screenHeight") or 1080)
    except (TypeError, ValueError):
        sw, sh = 1920.0, 1080.0
    if sw <= 0 or sh <= 0:
        sw, sh = 1920.0, 1080.0
    cw, ch = _crop_rect(project)
    sw, sh = sw * cw, sh * ch
    m = max(sw, sh)
    if m > 3840:
        sw *= 3840 / m
        sh *= 3840 / m
    if canvas.get("crop") is not None and min(sw, sh) < 1080:
        k = min(1080 / min(sw, sh), 3840 / max(sw, sh))
        sw *= k
        sh *= k
    if sw <= 0 or sh <= 0:
        ratio = 0.75
        pixels = [1620, 2160]
    else:
        ratio = sw / sh
        pixels = [int(round(sw / 2) * 2), int(round(sh / 2) * 2)]
    return {"aspect": aspect, "ratio": ratio, "pixels": pixels, "source": True}


def ratio_from_label(label: str) -> float:
    s = str(label).strip()
    if ":" in s:
        a, b = s.split(":", 1)
        try:
            x, y = float(a), float(b)
            if x > 0 and y > 0:
                return x / y
        except ValueError:
            pass
    try:
        v = float(s)
        if v > 0:
            return v
    except ValueError:
        pass
    raise InputError("无法识别的比例: {}".format(label))


def fitted_texts(texts: List[Dict[str, Any]], from_ratio: float, to_ratio: float) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """复现 SpaceCut CoverSpec.fitted(to:) 的坐标换算。

    规则：每块字离最近边的距离不变，中间的留在中间；左对齐按宽度比例换 cx，
    右对齐按右边距换 cx，其余按到中线的偏移换 cx，cy 一律按高度比例换。
    """
    out = [dict(t) for t in texts]
    if abs(to_ratio - from_ratio) <= 0.005:
        return out, []

    def box(r: float) -> Tuple[float, float]:
        return (r, 1.0) if r >= 1 else (1.0, 1.0 / r)

    a = box(from_ratio)
    b = box(to_ratio)

    def move(v: float, frm: float, to: float) -> float:
        if v < 0.4:
            return v * frm / to
        if v > 0.6:
            return 1.0 - (1.0 - v) * frm / to
        return 0.5 + (v - 0.5) * frm / to

    changes: List[Dict[str, Any]] = []
    for i, t in enumerate(out):
        old_cx, old_cy = t.get("cx", 0.5), t.get("cy", 0.5)
        new_cy = round(move(float(old_cy), a[1], b[1]), 4)
        align = t.get("align", "center")
        if align == "left":
            new_cx = round(float(old_cx) * a[0] / b[0], 4)
        elif align == "right":
            new_cx = round(1.0 - (1.0 - float(old_cx)) * a[0] / b[0], 4)
        else:
            new_cx = round(move(float(old_cx), a[0], b[0]), 4)
        if abs(new_cx - float(old_cx)) > 0.00005 or abs(new_cy - float(old_cy)) > 0.00005:
            changes.append({
                "index": i,
                "slot": t.get("slot"),
                "text": t.get("text"),
                "before": {"cx": old_cx, "cy": old_cy},
                "after": {"cx": new_cx, "cy": new_cy},
            })
        t["cx"] = new_cx
        t["cy"] = new_cy
    return out, changes


# MARK: - 基础校验


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_hex(v: Any) -> bool:
    return isinstance(v, str) and bool(HEX_RE.match(v))


def _issue(issues: List[Dict[str, str]], path: str, severity: str, message: str) -> None:
    issues.append({"path": path, "severity": severity, "message": message})


def _check_color(issues: List[Dict[str, str]], path: str, value: Any, required: bool = False) -> None:
    if not isinstance(value, str):
        _issue(issues, path, "error", "必须是颜色字符串，例如 #FFFFFF")
        return
    if value == "":
        if required:
            _issue(issues, path, "error", "不能为空，需要 #RRGGBB 颜色")
        return
    if not HEX_RE.match(value):
        _issue(issues, path, "error", "颜色格式应为 #RRGGBB，当前是 {}".format(value))


def style_issues(style_obj: Any, path: str) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    if not isinstance(style_obj, dict):
        _issue(issues, path, "error", "style 必须是对象")
        return issues
    for k in style_obj:
        if k not in COVER_STYLE_KEYS:
            _issue(issues, "{}.{}".format(path, k), "error", "未知样式字段")
    for k in COVER_STYLE_KEYS:
        if k not in style_obj:
            _issue(issues, "{}.{}".format(path, k), "error", "缺少样式字段")
    _check_color(issues, path + ".color", style_obj.get("color", ""), required=True)
    for k in ("color2", "stroke", "outer", "depth", "glow", "plateColor"):
        if k in style_obj:
            _check_color(issues, "{}.{}".format(path, k), style_obj.get(k, ""))
    for k in ("strokeW", "outerW"):
        v = style_obj.get(k, 0.0)
        if not _is_number(v):
            _issue(issues, "{}.{}".format(path, k), "error", "必须是数字")
        elif not (0.0 <= float(v) <= 1.0):
            _issue(issues, "{}.{}".format(path, k), "error", "范围应为 0 到 1，当前是 {}".format(v))
    for k in ("depthX", "depthY"):
        v = style_obj.get(k, 0.0)
        if not _is_number(v):
            _issue(issues, "{}.{}".format(path, k), "error", "必须是数字")
        elif not (-1.0 <= float(v) <= 1.0):
            _issue(issues, "{}.{}".format(path, k), "error", "范围应为 -1 到 1，当前是 {}".format(v))
    sh = style_obj.get("shadow", 0.0)
    if not _is_number(sh):
        _issue(issues, path + ".shadow", "error", "必须是数字")
    elif not (0.0 <= float(sh) <= 1.0):
        _issue(issues, path + ".shadow", "error", "范围应为 0 到 1，当前是 {}".format(sh))
    plate = style_obj.get("plate", "")
    if plate not in PLATE_VALUES:
        _issue(issues, path + ".plate", "error", "plate 取值只能是空、box、round、skew、marker、tape，当前是 {!r}".format(plate))
    if style_obj.get("stroke", "") == "" and _is_number(style_obj.get("strokeW", 0)) and float(style_obj.get("strokeW", 0)) > 0:
        _issue(issues, path + ".strokeW", "warning", "stroke 为空时 strokeW 不起作用")
    return issues


def text_issues(text: Any, path: str) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    if not isinstance(text, dict):
        _issue(issues, path, "error", "texts 的元素必须是对象")
        return issues
    for k in text:
        if k not in COVER_TEXT_KEYS:
            _issue(issues, "{}.{}".format(path, k), "error", "未知字块字段")
    for k in COVER_TEXT_KEYS:
        if k not in text:
            _issue(issues, "{}.{}".format(path, k), "error", "缺少字块字段")

    tid = text.get("id", "")
    if not isinstance(tid, str) or not TEXT_ID_RE.match(tid):
        _issue(issues, path + ".id", "error", "id 应为 t 加 6 位小写十六进制，例如 t1a2b3c")
    slot = text.get("slot", None)
    if not _is_int(slot):
        _issue(issues, path + ".slot", "error", "slot 必须是整数")
    elif slot < 100:
        _issue(issues, path + ".slot", "error", "本 Skill 新增的字块 slot 从 100 起，当前是 {}".format(slot))
    if "edited" in text and not isinstance(text.get("edited"), bool):
        _issue(issues, path + ".edited", "error", "edited 必须是布尔值")
    value = text.get("text", "")
    if not isinstance(value, str) or not value.strip():
        _issue(issues, path + ".text", "error", "text 不能为空")
    elif "\n" in value:
        lines = [ln for ln in value.split("\n") if ln.strip()]
        if len(lines) > 3:
            _issue(issues, path + ".text", "warning", "单个字块超过 3 行，画面会显得拥挤")
    font = text.get("font", "")
    if font not in FONT_BY_ID:
        _issue(issues, path + ".font", "error", "字体不在 8 个可选字体里: {!r}".format(font))
    size = text.get("size", None)
    if not _is_number(size):
        _issue(issues, path + ".size", "error", "必须是数字")
    elif not (0.02 <= float(size) <= 1.0):
        _issue(issues, path + ".size", "error", "范围应为 0.02 到 1，当前是 {}".format(size))
    elif float(size) < 0.045:
        _issue(issues, path + ".size", "warning", "字号偏小，缩略图下可能看不清")
    max_w = text.get("maxW", None)
    if not _is_number(max_w):
        _issue(issues, path + ".maxW", "error", "必须是数字")
    elif not (0.05 <= float(max_w) <= 2.0):
        _issue(issues, path + ".maxW", "error", "范围应为 0.05 到 2，当前是 {}".format(max_w))
    elif float(max_w) > 0.9:
        _issue(issues, path + ".maxW", "warning", "maxW 超过 0.9，文字可能贴到画面边缘")
    for k in ("cx", "cy"):
        v = text.get(k, None)
        if not _is_number(v):
            _issue(issues, "{}.{}".format(path, k), "error", "必须是数字")
        elif not (-0.5 <= float(v) <= 1.5):
            _issue(issues, "{}.{}".format(path, k), "error", "范围应为 -0.5 到 1.5，当前是 {}".format(v))
        elif not (0.0 <= float(v) <= 1.0):
            _issue(issues, "{}.{}".format(path, k), "warning", "锚点在画布外，文字可能被裁掉")
    align = text.get("align", "")
    if align not in ALIGN_VALUES:
        _issue(issues, path + ".align", "error", "align 只能是 center、left、right，当前是 {!r}".format(align))
    angle = text.get("angle", 0.0)
    if not _is_number(angle):
        _issue(issues, path + ".angle", "error", "必须是数字")
    elif not (-180.0 <= float(angle) <= 180.0):
        _issue(issues, path + ".angle", "error", "范围应为 -180 到 180，当前是 {}".format(angle))
    elif abs(float(angle)) > 30.0:
        _issue(issues, path + ".angle", "warning", "倾斜角超过 30 度，阅读会变吃力")
    spacing = text.get("spacing", 0.0)
    if not _is_number(spacing):
        _issue(issues, path + ".spacing", "error", "必须是数字")
    elif not (-0.3 <= float(spacing) <= 1.0):
        _issue(issues, path + ".spacing", "error", "范围应为 -0.3 到 1，当前是 {}".format(spacing))
    if "vertical" in text and not isinstance(text.get("vertical"), bool):
        _issue(issues, path + ".vertical", "error", "vertical 必须是布尔值")
    issues.extend(style_issues(text.get("style"), path + ".style"))
    return issues


def validate_cover(
    cover: Any,
    rules: Optional[Dict[str, Any]] = None,
    project: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """校验 cover 规格，返回问题列表（severity 为 error 或 warning）。"""
    rules = rules or load_rules()
    issues: List[Dict[str, str]] = []
    if not isinstance(cover, dict):
        _issue(issues, "cover", "error", "cover 必须是对象或 null")
        return issues
    for k in cover:
        if k not in COVER_KEYS:
            _issue(issues, "cover." + k, "error", "未知 cover 字段")
    for k in COVER_KEYS:
        if k not in cover:
            _issue(issues, "cover." + k, "error", "缺少 cover 字段")

    t = cover.get("time", None)
    if not _is_number(t):
        _issue(issues, "cover.time", "error", "time 必须是数字（源时间，秒）")
    elif float(t) < 0:
        _issue(issues, "cover.time", "error", "time 不能小于 0")
    else:
        if project is not None and _is_number(project.get("duration")):
            dur = float(project["duration"])
            if float(t) > dur + 0.001:
                _issue(issues, "cover.time", "error", "time 超过工程总时长 {:.3f} 秒".format(dur))
        if project is not None:
            for c in project.get("cuts") or []:
                if isinstance(c, dict) and _is_number(c.get("start")) and _is_number(c.get("end")):
                    if float(c["start"]) <= float(t) <= float(c["end"]):
                        _issue(issues, "cover.time", "warning",
                               "time 落在被剪掉的区间里；封面仍能取到这一帧，抓帧预览会吸附到剪切点")
                        break

    image = cover.get("image", "")
    if not isinstance(image, str):
        _issue(issues, "cover.image", "error", "image 必须是相对工程目录的路径字符串")
    elif image:
        if image.startswith("/") or ".." in Path(image).parts or "\\" in image:
            _issue(issues, "cover.image", "error", "image 必须是工程里的相对路径，不能是绝对路径或含上级目录")

    ratio = cover.get("ratio", None)
    if not _is_number(ratio):
        _issue(issues, "cover.ratio", "error", "ratio 必须是数字")
    elif not (0.2 <= float(ratio) <= 5.0):
        _issue(issues, "cover.ratio", "error", "范围应为 0.2 到 5，当前是 {}".format(ratio))
    elif project is not None:
        ci = canvas_info(project, rules)
        if abs(float(ratio) - float(ci["ratio"])) > 0.005:
            _issue(issues, "cover.ratio", "error",
                   "cover.ratio={} 与画布比例 {:.4f} 不一致，需按 SpaceCut 拟合规则换算 cx、cy 后再写入".format(ratio, ci["ratio"]))

    tpl = cover.get("template", "")
    if not isinstance(tpl, str):
        _issue(issues, "cover.template", "error", "template 必须是字符串")
    elif tpl and tpl not in TEMPLATE_BY_ID:
        _issue(issues, "cover.template", "error", "未知模板 id: {!r}".format(tpl))

    shade = cover.get("shade", "")
    if shade not in SHADE_VALUES:
        _issue(issues, "cover.shade", "error", "shade 只能是空、top、bottom、all，当前是 {!r}".format(shade))

    border = cover.get("border", "")
    _check_color(issues, "cover.border", border)

    texts = cover.get("texts", None)
    if not isinstance(texts, list):
        _issue(issues, "cover.texts", "error", "texts 必须是数组")
        texts = []
    seen_ids = set()
    for i, item in enumerate(texts):
        p = "cover.texts[{}]".format(i)
        issues.extend(text_issues(item, p))
        if isinstance(item, dict):
            tid = item.get("id")
            if isinstance(tid, str) and tid in seen_ids:
                _issue(issues, p + ".id", "error", "id 重复: {}".format(tid))
            elif isinstance(tid, str):
                seen_ids.add(tid)

    text_rules = rules.get("text", {})
    warn_n = int(text_rules.get("max_text_blocks_warn", 4))
    err_n = int(text_rules.get("max_text_blocks_error", 8))
    if len(texts) > err_n:
        _issue(issues, "cover.texts", "error", "字块超过 {} 块，一个封面只留一个核心点".format(err_n))
    elif len(texts) > warn_n:
        _issue(issues, "cover.texts", "warning", "字块超过 {} 块，可能塞了太多字".format(warn_n))
    return issues


def issues_with(issues: Iterable[Dict[str, str]], severity: str) -> List[Dict[str, str]]:
    return [x for x in issues if x.get("severity") == severity]


def exit_level(issues: Iterable[Dict[str, str]]) -> int:
    """0 无问题，10 有警告，20 有必须修的问题。"""
    has_error = False
    has_warning = False
    for x in issues:
        if x.get("severity") == "error":
            has_error = True
        elif x.get("severity") == "warning":
            has_warning = True
    if has_error:
        return 20
    if has_warning:
        return 10
    return 0


# MARK: - 文案与摘要


def count_copy_chars(text: str) -> int:
    """封面字数：去掉空白和标点后的字符数，英文按字母计。"""
    if not text:
        return 0
    n = 0
    for ch in text:
        if ch.isspace():
            continue
        if ch.isalnum():
            n += 1
    return n


def deterministic_text_id(slot: int, text: str, cx: float, cy: float, taken: Optional[set] = None) -> str:
    """同文案同位置生成稳定 id，保证重复运行幂等。"""
    taken = taken if taken is not None else set()
    seed = 0
    while True:
        raw = "{}|{}|{:.4f}|{:.4f}|{}".format(slot, text, cx, cy, seed).encode("utf-8")
        tid = "t" + hashlib.sha256(raw).hexdigest()[:6]
        if tid not in taken:
            return tid
        seed += 1


def project_context_sha256(project: Dict[str, Any]) -> str:
    """工程除 cover 之外的内容指纹，用于确认出方案后工程没有被改动。"""
    ctx = {k: v for k, v in project.items() if k != "cover"}
    raw = json.dumps(ctx, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def summarize_cover(cover: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(cover, dict):
        return None
    texts = []
    for t in cover.get("texts") or []:
        if not isinstance(t, dict):
            continue
        texts.append({
            "id": t.get("id"),
            "slot": t.get("slot"),
            "text": t.get("text"),
            "font": t.get("font"),
            "size": t.get("size"),
            "cx": t.get("cx"),
            "cy": t.get("cy"),
            "align": t.get("align"),
        })
    return {
        "time": cover.get("time"),
        "image": cover.get("image"),
        "ratio": cover.get("ratio"),
        "template": cover.get("template"),
        "shade": cover.get("shade"),
        "border": cover.get("border"),
        "text_count": len(texts),
        "texts": texts,
    }
