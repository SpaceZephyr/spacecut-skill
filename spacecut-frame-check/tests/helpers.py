"""测试用的小工厂与辅助函数。"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.dont_write_bytecode = True

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import fc_engine  # noqa: E402

RULES_PATH = SCRIPTS_DIR / "rules" / "frame_rules.json"


def default_rules() -> dict:
    return fc_engine.load_rules(RULES_PATH)


def line(text, conf=0.9, box=(0.1, 0.1, 0.5, 0.05)):
    return {"text": text, "conf": conf, "box": list(box)}


def qr(payload="https://shop.example.com/pay", box=(0.4, 0.4, 0.2, 0.2), sym="QR", conf=1.0):
    return {"sym": sym, "payload": payload, "conf": conf, "box": list(box)}


def desktop(score=0.0, is_untrimmed=None, menubar=0.0, dock=0.0, border=0.0, wallpaper=0.0):
    if is_untrimmed is None:
        is_untrimmed = score >= 0.55
    return {
        "menubar": menubar, "dock": dock, "border": border, "wallpaper": wallpaper,
        "untrimmed_score": score, "is_untrimmed": bool(is_untrimmed),
    }


def band(edge="top", y0=0.0, y1=0.08, color=None, uniformity=0.9):
    return {"edge": edge, "y0": y0, "y1": y1, "color": list(color or [20, 40, 120]), "uniformity": uniformity}


def visual(dominant_ratio=0.2, black_ratio=0.01, mean_luma=0.5, is_black=False, is_solid=False,
           desktop_info=None, bands=None):
    return {
        "width": 1280, "height": 720,
        "mean_luma": mean_luma, "dominant_ratio": dominant_ratio, "black_ratio": black_ratio,
        "is_black": bool(is_black), "is_solid": bool(is_solid),
        "desktop": desktop_info or desktop(0.0),
        "bands": list(bands or []),
    }


def frame(time=0.0, name=None, lines=None, barcodes=None, v=None, width=1280, height=720, error=None):
    if name is None:
        name = "f_{:03d}_{:06.1f}.jpg".format(int(round(time * 10)), time)
    f = {
        "frame": name, "time": float(time), "width": width, "height": height,
        "text_lines": list(lines or []), "barcodes": list(barcodes or []), "visual": v,
    }
    if error:
        f["error"] = error
    return f


def run_eval(frames, profile=None, platform="xiaohongshu", *, has_barcodes=True, has_visual=True,
             rules=None):
    doc = rules or default_rules()
    return fc_engine.evaluate(doc, profile, frames, platform,
                              has_barcodes=has_barcodes, has_visual=has_visual)


def findings_by_rule(result, rule_id):
    return [f for f in result["findings"] if f["rule_id"] == rule_id]


def rule_ids(result):
    return [f["rule_id"] for f in result["findings"]]


def deep_copy(obj):
    return copy.deepcopy(obj)


PROFILE = {
    "brand": "SpaceCut",
    "domains": ["spacecut.cn"],
    "no_external_link_platforms": ["xiaohongshu", "douyin"],
}
