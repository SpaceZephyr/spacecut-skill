#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试公共工具：加载自带规则包，构造工程和文档。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from sc_engine import Document, Line, ScriptChecker, load_rules  # noqa: E402

RULES_PATH = SCRIPTS / "rules" / "script_rules.json"


def rules_pack():
    return load_rules(RULES_PATH)


def checker(profile=None):
    return ScriptChecker(rules_pack(), profile=profile or {})


def doc(title="", desc="", tags=None, script=None, platform="xiaohongshu",
        coop="none", duration=None, time_source="estimate"):
    return Document(
        platform=platform,
        title=title,
        desc=desc,
        tags=list(tags or []),
        script=list(script or []),
        coop=coop,
        time_source=time_source,
        duration=duration,
    )


def lines(texts, start=0.0, step=1.0):
    """给每行一个固定时长的真实时间，方便测时间窗。"""
    out = []
    t = start
    for i, text in enumerate(texts, start=1):
        out.append(Line("script", i, text, t, t + step))
        t += step
    return out


def ids(result):
    return [f.rule_id for f in result.findings]
