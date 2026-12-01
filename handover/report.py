"""交接输出：机器可读 JSON 与人工会商用 Markdown 交接卡。

每条结论都带陈述编号与来件编号，原文分句可在“出处与原文”一节追回。
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

from .model import CardKind, Claim, ClaimStatus, Modality


def _plain(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, frozenset):
        return sorted(_plain(item) for item in obj)
    if isinstance(obj, set):
        return sorted(_plain(item) for item in obj)
    if isinstance(obj, (list, tuple)):
        return [_plain(item) for item in obj]
    if isinstance(obj, dict):
        return {key: _plain(value) for key, value in obj.items()}
    if is_dataclass(obj):
        return {key: _plain(value) for key, value in asdict(obj).items()}
    return obj


_STATUS_LABEL = {
    ClaimStatus.LIVE: "现行",
    ClaimStatus.UNCONFIRMED: "未确认",
    ClaimStatus.DERIVED: "转述/重复",
    ClaimStatus.RETRACTED: "更正否定",
    ClaimStatus.SUPERSEDED: "已被替代",
}
_MODALITY_LABEL = {
    Modality.ACTUAL: "实况",
    Modality.FORECAST: "条件预判",
    Modality.NOTE: "状态备注",
}


def build_payload(records: list[dict], registry, synthesized: dict) -> dict:
    """组装完整 JSON 负载，含名册、引用边、陈述与交接视图。"""
    return {
        "format": "handover-1",
        "reaches": [_plain(reach) for reach in registry.reaches.values()],
        "reference_edges": synthesized["edges"],
        "claims": [_plain(claim) for claim in synthesized["claims"]],
        "watch_groups": [group.as_dict() for group in synthesized["watch_groups"]],
        "handover_cards": [_plain(card) for card in synthesized["cards"]],
        "meeting_availability": [_plain(item) for item in synthesized["availability"]],
        "merge_decisions": [_plain(item) for item in synthesized["merge_decisions"]],
        "clarifications": [_plain(item) for item in synthesized["clarifications"]],
    }


def _time_text(expr) -> str:
    return expr.text if expr is not None else "原文未载明"


def render_markdown(records: list[dict], registry, synthesized: dict) -> str:
    """渲染人工会商用交接卡，未确认事项以醒目标记置顶。"""
    record_by_id = {r["id"]: r for r in records}
    lines: list[str] = []
    lines.append("# 冻情值守交接卡（自动整理，供人工会商）")
    lines.append("")
    lines.append("> 标记说明：⚠️ 未确认/仍需盯守；条件预判与实况分列；每条可凭编号追回原文。")
    lines.append("")

    # 1. 仍需盯守
    lines.append("## 一、接班人仍需盯守的事项")
    watch = [g for g in synthesized["watch_groups"] if g.needs_watch]
    if not watch:
        lines.append("- 暂无")
    for group in watch:
        flag = "⚠️ " if group.highlight else "• "
        lines.append(f"- {flag}**{group.title}**（{group.group_id}）")
        for reason in group.rationale:
            lines.append(f"    - {reason}")
        if group.independent_sources:
            lines.append(f"    - 独立现场确认：{', '.join(group.independent_sources)}")
        if group.unconfirmed:
            lines.append("    - 未确认状态保留：即使被更大范围卡片部分覆盖，也不撤下盯守")
    lines.append("")

    # 2. 交接卡与会商资源
    lines.append("## 二、交接卡、通知确认与会商窗口")
    for card in synthesized["cards"]:
        kind_label = "会商事项（需片区留联络时段）" if card.kind == CardKind.CONSULTATION else "观察事项"
        head = f"### {card.card_id}（{kind_label}）"
        lines.append(head + ("　⚠️未确认" if card.unconfirmed else ""))
        lines.append(f"- 来源：{card.record_id}《{card.title}》；通知顺序：第 {card.notified_at_order} 件")
        lines.append(f"- 接班确认：{'已签收/确认' if card.acknowledged else '⚠️ 尚未签收确认'}")
        lines.append(f"- 受影响范围：{card.affected_scope}")
        if card.contact_window:
            lines.append(
                f"- 联络区间：{card.contact_window.start.text} 至 {card.contact_window.end.text}"
            )
        if card.required_sites:
            lines.append(f"- 需参与站点：{'、'.join(card.required_sites)}")
        if card.availability:
            for avail in card.availability:
                lines.append(
                    f"    - {avail.site} 可出席：{avail.window.start.text} 至 {avail.window.end.text}"
                    f"（回执 {avail.record_id}）"
                )
        else:
            lines.append("    - 当前无出席回执，需继续联络")
        lines.append(f"- 当前还该找谁：{'、'.join(card.required_sites) or '原卡提供方 ' + card.namespace}")
        if card.merge_hold:
            lines.append("- 会商状态：回执明确暂不合并；重复引用不再占用会商资源")
        if card.linked_claims:
            lines.append(f"- 关联陈述：{', '.join(card.linked_claims)}")
        lines.append("")

    lines.append("## 三、合并会商判定")
    decisions = synthesized["merge_decisions"]
    if not decisions:
        lines.append("- 当前只有一张会商卡，无合并对象。")
    for decision in decisions:
        verdict = "可合并" if decision.feasible else "不合并"
        window_text = ""
        if decision.common_window:
            window_text = f"；共同窗口 {decision.common_window.start.text}-{decision.common_window.end.text}"
        lines.append(f"- {decision.left_card} × {decision.right_card}：**{verdict}**{window_text}")
        lines.append(f"    - 理由：{decision.reason}")
    lines.append("")

    lines.append("## 四、看似矛盾的说法辨析")
    for item in synthesized["clarifications"]:
        mark = "🚩 真冲突" if item.is_conflict else "不同范围/种类，非矛盾"
        lines.append(f"- [{mark}] {item.explanation}")
        lines.append(f"    - 陈述：{', '.join(item.claim_ids)}；来件：{', '.join(item.record_ids)}")
    lines.append("")

    lines.append("## 五、陈述清单与出处（可追溯原文）")
    for claim in synthesized["claims"]:
        loc = claim.location
        loc_text = (
            f"{loc.reach_label}{loc.bank or ''}{loc.position or ''}" if loc else "河段未定位"
        )
        lines.append(
            f"- `{claim.claim_id}` [{_MODALITY_LABEL[claim.modality]}/"
            f"{_STATUS_LABEL[claim.status]}] {loc_text}·{claim.ice_object or '（无冻情对象）'}"
        )
        time_text = _time_text(claim.observed_time)
        lines.append(f"    - 时间：{time_text}" + (f"；条件：{claim.condition}" if claim.condition else ""))
        if claim.negation:
            lines.append(f"    - 否定/保留措辞：{claim.negation}")
        if claim.derived_from:
            lines.append(f"    - 转述自 {claim.derived_from}，不计独立现场证据")
        if claim.note:
            lines.append(f"    - 备注：{claim.note}")
        source = record_by_id.get(claim.record_id)
        if source:
            lines.append(f"    - 出处：{claim.record_id}《{source['title']}》原文：“{claim.quote}”")
    lines.append("")
    return "\n".join(lines)
