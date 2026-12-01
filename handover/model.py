"""冻情交接工具的领域模型。

所有领域对象都是不可变数据类，综合阶段只读不改：需要修订状态时
生成新的对象副本，并在出处上保留原记录编号，保证能追回原文。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Optional


class Modality(str, Enum):
    """语句种类：实况、条件预判、状态备注（含未证实/未报告）。"""

    ACTUAL = "actual"
    FORECAST = "forecast"
    NOTE = "note"


class ClaimStatus(str, Enum):
    """单条陈述当前的证据状态。"""

    LIVE = "live"                # 仍成立的现场陈述
    UNCONFIRMED = "unconfirmed"  # 明确写了未确认/未见/未报告
    DERIVED = "derived"          # 转述来的判断，不是独立现场证据
    RETRACTED = "retracted"      # 被更正明确否定
    SUPERSEDED = "superseded"    # 被同对象的新观测替代


class CardKind(str, Enum):
    """交接卡事项种类。会商卡需要片区留联络时段。"""

    CONSULTATION = "consultation"
    OBSERVATION = "observation"


@dataclass(frozen=True)
class TimeExpr:
    """原文时间的结构化表达，数值时间可比较，相对时间保留原词。"""

    text: str
    hour: Optional[int] = None
    minute: Optional[int] = None
    phase: Optional[str] = None          # 后半夜/当前 等业务时段原词
    is_clock: bool = False

    @property
    def minutes(self) -> Optional[int]:
        if self.hour is None:
            return None
        return self.hour * 60 + (self.minute or 0)


@dataclass(frozen=True)
class TimeWindow:
    """联络/出席窗口，端点均按分钟计；None 表示原文只给了时段词。"""

    start: TimeExpr
    end: TimeExpr
    start_inclusive: bool = True
    end_inclusive: bool = True

    def overlap_minutes(self, other: "TimeWindow") -> Optional["TimeWindow"]:
        """两个窗口的交集；没有数值端点或交集为空时返回 None。

        半开区间（“7时以后/7时前”）的边界点不计入，所以两个只在
        整点相接的窗口不会被误判为可会商。
        """
        if self.start.minutes is None or self.end.minutes is None:
            return None
        if other.start.minutes is None or other.end.minutes is None:
            return None
        lo = max(self.start.minutes, other.start.minutes)
        hi = min(self.end.minutes, other.end.minutes)
        # 边界若落在某一侧的开端点上，该端点不可用
        if lo == self.start.minutes and not self.start_inclusive:
            lo += 1
        if lo == other.start.minutes and not other.start_inclusive:
            lo += 1
        if hi == self.end.minutes and not self.end_inclusive:
            hi -= 1
        if hi == other.end.minutes and not other.end_inclusive:
            hi -= 1
        if lo > hi:
            return None
        return TimeWindow(
            start=TimeExpr(f"{lo // 60}时{lo % 60:02d}分", lo // 60, lo % 60, is_clock=True),
            end=TimeExpr(f"{hi // 60}时{hi % 60:02d}分", hi // 60, hi % 60, is_clock=True),
        )


@dataclass(frozen=True)
class Location:
    """适用河段与岸别/部位。reach_id 是河段名册解析后的稳定标识。"""

    reach_id: str
    reach_label: str
    bank: Optional[str] = None          # 东岸/西岸
    position: Optional[str] = None      # 上游/下游/桥下
    raw: str = ""                       # 原文里的河段称呼，用于追溯


@dataclass(frozen=True)
class Claim:
    """从一条简报的一个分句中定位出的冻情陈述。"""

    claim_id: str
    record_id: str
    source_namespace: str
    modality: Modality
    status: ClaimStatus
    ice_object: str                     # 浮冰/封河/开水面/首凌…
    location: Optional[Location]
    observed_time: Optional[TimeExpr]   # 观测时间；预判时为预计时间
    condition: Optional[str]            # 条件原词，条件预判与实况分开保留
    negation: Optional[str]             # 否定原词（没见到/未报告/未证实…）
    quote: str                          # 所在分句原文
    refs: tuple[str, ...] = field(default_factory=tuple)
    derived_from: Optional[str] = None  # 转述指向的原始陈述记录
    supersedes: tuple[str, ...] = field(default_factory=tuple)
    note: Optional[str] = None          # 不构成独立陈述的补充说明


@dataclass(frozen=True)
class Reach:
    """河段名册中的一个河段。"""

    reach_id: str
    label: str
    names: frozenset[str]
    namespaces: frozenset[str]          # 哪些提供方默认称呼该河段
    note: str = ""


@dataclass(frozen=True)
class MeetingAvailability:
    """一个站点的有效出席窗口及回执出处。"""

    site: str
    window: TimeWindow
    record_id: str
    quote: str
    acknowledged: bool = True


@dataclass(frozen=True)
class HandoverCard:
    """交接卡（会商或观察事项）及其回执跟踪状态。"""

    card_id: str
    kind: CardKind
    record_id: str
    namespace: str
    title: str
    summary: str
    reach_id: Optional[str]
    affected_scope: str                 # 受影响范围（原文+解析）
    notified_at_order: int              # 原卡通知时间（来件顺序）
    acknowledged: bool                  # 接班是否确认/签收
    contact_window: Optional[TimeWindow]
    required_sites: tuple[str, ...]
    availability: tuple[MeetingAvailability, ...] = field(default_factory=tuple)
    linked_claims: tuple[str, ...] = field(default_factory=tuple)
    merge_hold: bool = False            # 回执明确暂不合并
    unconfirmed: bool = False           # 未确认事项需突出显示
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class MergeDecision:
    """两张会商卡能否合并会商的判定及理由。"""

    left_card: str
    right_card: str
    feasible: bool
    reason: str
    common_window: Optional[TimeWindow] = None
    scope_preserved: bool = True


@dataclass(frozen=True)
class Clarification:
    """看似矛盾、实则不同河段/岸别/种类，或确有冲突的说明。"""

    kind: str                           # different_reach/different_bank/different_kind/conflict
    claim_ids: tuple[str, ...]
    explanation: str
    record_ids: tuple[str, ...]
    is_conflict: bool = False


def with_status(claim: Claim, status: ClaimStatus, **changes) -> Claim:
    """综合阶段修订陈述状态，保留出处，不改原始抽取结果。"""
    return replace(claim, status=status, **changes)
