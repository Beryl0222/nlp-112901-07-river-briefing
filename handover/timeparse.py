"""原文时间解析：保留中文原词，尽量给出可比较的钟点。"""

from __future__ import annotations

import re
from typing import Optional

from .model import TimeExpr, TimeWindow

_CLOCK = re.compile(r"(?P<h>\d{1,2})\s*时\s*(?:(?P<m>\d{1,2})\s*分?)?")
_BARE_TIME = re.compile(r"(?<!\d)(?P<h>\d{1,2})\s*时(?!间)")
_PHASES = ("后半夜", "下半夜", "当前", "目前", "现在", "今晨", "早晨", "凌晨", "夜间")
_RELATIVE_CUES = ("预计", "可能", "除非")


def parse_clock(text: str) -> Optional[TimeExpr]:
    """解析“6时20”“7时30分”这类钟点；非钟点时段返回 None。"""
    match = _CLOCK.search(text)
    if not match:
        match = _BARE_TIME.search(text)
        if not match:
            return None
    hour = int(match.group("h"))
    minute_raw = match.groupdict().get("m")
    minute = int(minute_raw) if minute_raw is not None else 0
    phrase = match.group(0).replace(" ", "")
    return TimeExpr(text=phrase, hour=hour, minute=minute, is_clock=True)


def extract_phase(text: str) -> Optional[str]:
    """提取后半夜、当前等无法直接换算的业务时段原词。"""
    for phase in _PHASES:
        if phase in text:
            return phase
    return None


def parse_time(text: str) -> Optional[TimeExpr]:
    """先取钟点，取不到则保留业务时段原词；都没有返回 None。"""
    clock = parse_clock(text)
    if clock is not None:
        return clock
    phase = extract_phase(text)
    if phase:
        return TimeExpr(text=phase, phase=phase)
    return None


def parse_window(text: str) -> Optional[TimeWindow]:
    """解析“6时至7时”“6时30至8时”“6时30至7时30”联络区间。"""
    match = re.search(
        r"(?P<s>\d{1,2})\s*时\s*(?:(?P<sm>\d{1,2})\s*分?)?\s*(?:至|到|-|—|~)\s*"
        r"(?P<e>\d{1,2})\s*时\s*(?:(?P<em>\d{1,2})\s*分?)?",
        text,
    )
    if not match:
        return None
    sh = int(match.group("s"))
    sm = int(match.group("sm") or 0)
    eh = int(match.group("e"))
    em = int(match.group("em") or 0)
    start_text = f"{sh}时{sm:02d}分" if sm else f"{sh}时"
    end_text = f"{eh}时{em:02d}分" if em else f"{eh}时"
    start = TimeExpr(start_text, sh, sm, is_clock=True)
    end = TimeExpr(end_text, eh, em, is_clock=True)
    return TimeWindow(start=start, end=end)


def has_relative_cue(text: str) -> bool:
    """是否含预计/可能/除非等预判或条件措辞。"""
    return any(cue in text for cue in _RELATIVE_CUES)
