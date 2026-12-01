"""证据综合：更正、去重、盯守分组、合并会商与矛盾辨析。

综合阶段只依据抽取阶段的结构化陈述做判断，所有判断都带回陈述编号，
输出仍可逐条追回原文与观测出处。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import combinations
from typing import Optional

from .model import (
    CardKind,
    Claim,
    ClaimStatus,
    Clarification,
    HandoverCard,
    MeetingAvailability,
    MergeDecision,
    Modality,
    with_status,
)
from .reach import ReachRegistry


@dataclass
class WatchGroup:
    """同一冻情对象、同一河段/岸别、同一种类（实况或预判）的盯守组。"""

    group_id: str
    title: str
    ice_object: str
    reach_id: str
    scope_label: str
    modality: Modality
    claim_ids: list[str] = field(default_factory=list)
    needs_watch: bool = False
    unconfirmed: bool = False
    highlight: bool = False
    independent_sources: list[str] = field(default_factory=list)
    retracted_claims: list[str] = field(default_factory=list)
    rationale: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "group_id": self.group_id,
            "title": self.title,
            "ice_object": self.ice_object,
            "reach_id": self.reach_id,
            "scope": self.scope_label,
            "modality": self.modality.value,
            "claims": self.claim_ids,
            "needs_watch": self.needs_watch,
            "unconfirmed": self.unconfirmed,
            "highlight": self.highlight,
            "independent_sources": self.independent_sources,
            "retracted_or_superseded_claims": self.retracted_claims,
            "rationale": self.rationale,
        }


def apply_corrections(claims: list[Claim]) -> list[Claim]:
    """更正只替代其 supersedes 指向的同岸同对象实况，其余陈述原样保留。"""
    retract_targets: dict[str, Claim] = {}
    for claim in claims:
        if claim.status == ClaimStatus.RETRACTED:
            for target in claim.supersedes:
                retract_targets[target] = claim
    result = []
    for claim in claims:
        if claim.claim_id in retract_targets and claim.status == ClaimStatus.LIVE:
            correction = retract_targets[claim.claim_id]
            result.append(with_status(
                claim, ClaimStatus.SUPERSEDED,
                note=f"被 {correction.record_id} 的现场更正替代（仅限同岸同对象）",
            ))
        else:
            result.append(claim)
    return result


def mark_duplicate_actuals(claims: list[Claim]) -> list[Claim]:
    """同一来源对同一河段/岸别/对象的连续观测只保留一条独立确认。

    不同记录编号、不同来源（如救援岗与巡视）各自独立；转述在抽取阶段
    已标 derived，这里只处理实况内部的重复。
    """
    seen: dict[tuple, str] = {}
    result = []
    for claim in claims:
        if claim.modality != Modality.ACTUAL or claim.status != ClaimStatus.LIVE:
            result.append(claim)
            continue
        loc = claim.location
        key = (
            claim.source_namespace,
            claim.ice_object,
            loc.reach_id if loc else "",
            loc.bank if loc else "",
        )
        if key in seen:
            result.append(with_status(
                claim, ClaimStatus.DERIVED,
                note=f"与 {seen[key]} 为同站连续观测，不计第二个独立确认",
            ))
        else:
            seen[key] = claim.claim_id
            result.append(claim)
    return result


def _scope_key(claim: Claim) -> tuple[str, str]:
    """分组键只到河段×岸别；部位（桥下/上下游）用于展示，不参与并组。"""
    loc = claim.location
    return (
        loc.reach_id if loc else "reach:unknown",
        loc.bank or "全河段",
    )


def build_watch_groups(claims: list[Claim], registry: ReachRegistry) -> list[WatchGroup]:
    """按对象×河段×岸别×种类分组，判定是否继续盯守。"""
    groups: dict[tuple, WatchGroup] = {}
    for claim in claims:
        if not claim.ice_object:
            continue
        reach_id, bank = _scope_key(claim)
        loc = claim.location
        scope_label = f"{loc.reach_label if loc else reach_id}{bank if bank != '全河段' else ''}"
        key = (claim.ice_object, reach_id, bank, claim.modality)
        if key not in groups:
            groups[key] = WatchGroup(
                group_id=f"G{len(groups) + 1:02d}",
                title=f"{scope_label}·{claim.ice_object}·"
                       f"{'条件预判' if claim.modality == Modality.FORECAST else '实况'}",
                ice_object=claim.ice_object,
                reach_id=reach_id,
                scope_label=scope_label,
                modality=claim.modality,
            )
        group = groups[key]
        group.claim_ids.append(claim.claim_id)
        if claim.status == ClaimStatus.UNCONFIRMED:
            group.unconfirmed = True
            group.rationale.append(
                f"{claim.claim_id}（{claim.record_id}）原文写明“{claim.negation}”，仍需盯守"
            )
        if claim.status in (ClaimStatus.RETRACTED, ClaimStatus.SUPERSEDED):
            group.retracted_claims.append(claim.claim_id)
        if claim.status == ClaimStatus.LIVE and claim.modality == Modality.ACTUAL:
            group.independent_sources.append(claim.claim_id)
        if claim.status == ClaimStatus.LIVE and claim.modality == Modality.FORECAST:
            group.rationale.append(
                f"{claim.claim_id}（{claim.record_id}）为带条件预判"
                f"（{claim.condition or '见原文'}），与实况分开保留"
            )

    finalized: list[WatchGroup] = []
    for group in groups.values():
        live_forecast = any(
            c.modality == Modality.FORECAST and c.status == ClaimStatus.LIVE
            for c in claims if c.claim_id in group.claim_ids
        )
        live_actual = bool(group.independent_sources)
        # 纯更正组（只剩 RETRACTED/SUPERSEDED）不进盯守清单
        only_retractions = all(
            next(c for c in claims if c.claim_id == cid).status
            in (ClaimStatus.RETRACTED, ClaimStatus.SUPERSEDED)
            for cid in group.claim_ids
        )
        group.needs_watch = not only_retractions and (
            live_forecast or live_actual or group.unconfirmed
        )
        # 未确认事项即使被更大范围卡片部分覆盖，仍突出显示
        group.highlight = group.unconfirmed or (
            group.modality == Modality.FORECAST and live_forecast
        )
        if group.retracted_claims and not live_actual and not group.unconfirmed:
            group.rationale.append(
                f"{', '.join(group.retracted_claims)} 已被更正否定；同岸若无独立来源，不作为现行实况"
            )
        if not only_retractions:
            finalized.append(group)
    return sorted(finalized, key=lambda g: (not g.needs_watch, not g.highlight, g.group_id))


def link_cards(
    cards: list[HandoverCard],
    claims: list[Claim],
    availability: list[MeetingAvailability],
    records: Optional[list[dict]] = None,
) -> list[HandoverCard]:
    """把交接卡挂到相关陈述，并补齐出席窗口、当前联络对象。

    出席回执优先按“回执 references 指向该卡记录”关联；同一提供方的
    回执作为兜底（站点简称可能写作“新桥东站”而非卡面全称）。
    """
    record_ids = {r["id"] for r in (records or [])}
    refs_by_meeting: dict[str, tuple[str, ...]] = {}
    ns_by_meeting: dict[str, str] = {}
    for record in records or []:
        if record.get("kind") == "meeting":
            refs_by_meeting[record["id"]] = tuple(record.get("references", []))
            ns_by_meeting[record["id"]] = record["namespace"]

    enriched = []
    for card in cards:
        linked = tuple(
            c.claim_id for c in claims
            if c.location and card.reach_id and c.location.reach_id == card.reach_id
            and (
                card.kind == CardKind.CONSULTATION
                or c.ice_object in card.summary
                or c.ice_object and (c.location.bank or "") in card.summary
            )
        )
        card_avail = tuple(
            a for a in availability
            if a.site in card.required_sites
            or card.record_id in refs_by_meeting.get(a.record_id, ())
            or ns_by_meeting.get(a.record_id) == card.namespace
        )
        required = card.required_sites
        if not required and card_avail:
            required = tuple(dict.fromkeys(a.site for a in card_avail))
        enriched.append(
            HandoverCard(
                **{**card.__dict__,
                   "linked_claims": linked,
                   "availability": card_avail,
                   "required_sites": required}
            )
        )
    return enriched


def evaluate_merges(cards: list[HandoverCard]) -> list[MergeDecision]:
    """两两评估会商卡合并：站点都能在有效窗口出席，且原卡范围完整。"""
    decisions = []
    consultations = [c for c in cards if c.kind == CardKind.CONSULTATION]
    for left, right in combinations(consultations, 2):
        same_risk = left.reach_id == right.reach_id
        scope_preserved = same_risk
        if not same_risk:
            decisions.append(MergeDecision(
                left.card_id, right.card_id, feasible=False,
                reason=f"受影响河段不同（{left.affected_scope} / {right.affected_scope}），"
                       "合并不满足“原卡涉及范围仍完整”",
                scope_preserved=False,
            ))
            continue
        common = None
        missing: list[str] = []
        all_sites = tuple(dict.fromkeys(left.required_sites + right.required_sites))
        for site in all_sites:
            site_windows = [
                a.window for card in (left, right)
                for a in card.availability if a.site == site
            ]
            contacts = [card.contact_window for card in (left, right)
                        if site in card.required_sites and card.contact_window is not None]
            if not site_windows or len(contacts) != sum(
                    1 for card in (left, right) if site in card.required_sites):
                missing.append(site)
                continue
            for win in site_windows:
                for contact in contacts:
                    piece = win.overlap_minutes(contact)
                    if piece is None:
                        continue
                    common = piece if common is None else common.overlap_minutes(piece)
        feasible = common is not None and not missing and not (left.merge_hold or right.merge_hold)
        reason_bits = []
        if common is None:
            reason_bits.append("需要参与的站点无法同时落在有效联络窗口内")
        if missing:
            reason_bits.append("缺少出席回执：" + "、".join(dict.fromkeys(missing)))
        if left.merge_hold or right.merge_hold:
            reason_bits.append("回执明确“暂不合并”，重复引用不再占会商资源")
        decisions.append(MergeDecision(
            left.card_id, right.card_id, feasible=feasible,
            reason="；".join(reason_bits) or "窗口与范围均满足，可合并会商",
            common_window=common, scope_preserved=scope_preserved,
        ))
    return decisions


def _shared_local_name(left_raw: str, right_raw: str) -> str:
    """两个河段称呼里共同的本地简称；没有共同简称（如丁字口 vs 新桥）返回空串。"""
    left = {token for token in re.split(r"[东|西]?支流?", left_raw) if token}
    right = {token for token in re.split(r"[东|西]?支流?", right_raw) if token}
    common = left & right - {"默认河段"}
    return next(iter(common), "")


def build_clarifications(claims: list[Claim], registry: ReachRegistry) -> list[Clarification]:
    """解释“看似矛盾”的陈述对；真正同范围冲突才标 is_conflict。

    只保留业务上可能被误读为矛盾的组合：
    同名简称跨支流、同河段跨岸别、同对象预判与实况、同范围硬否定。
    """
    clarifications: list[Clarification] = []
    material = [c for c in claims if c.ice_object]
    # 被更正的陈述（RETRACTED/SUPERSEDED）只与它的更正配对做“真冲突”，
    # 不参与跨河段、跨岸、跨种类的泛化辨析，避免给接班人制造噪音。
    dead_status = {ClaimStatus.RETRACTED, ClaimStatus.SUPERSEDED}
    for left, right in combinations(material, 2):
        if left.record_id == right.record_id:
            continue
        either_dead = bool({left.status, right.status} & dead_status)
        l_loc, r_loc = left.location, right.location
        l_reach = l_loc.reach_id if l_loc else None
        r_reach = r_loc.reach_id if r_loc else None
        pair = (left.claim_id, right.claim_id)
        records = tuple(dict.fromkeys((left.record_id, right.record_id)))
        same_object = left.ice_object == right.ice_object
        # 同范围、同对象、实况层面的硬否定：真冲突，放在最前面判定
        if same_object and left.modality == Modality.ACTUAL \
                and right.modality == Modality.ACTUAL \
                and registry.bank_scope(l_loc) == registry.bank_scope(r_loc) \
                and either_dead and left.status != right.status:
            clarifications.append(Clarification(
                kind="conflict", claim_ids=pair, record_ids=records, is_conflict=True,
                explanation=(
                    f"同一范围（{registry.bank_scope(l_loc)}）的“{left.ice_object}”存在观测与硬否定；"
                    "已按更晚的现场更正处理，旧观测标记为被替代，接班需留意复核。"
                ),
            ))
            continue
        if either_dead:
            continue
        # 同名简称指向两条支流：只有同对象、且两处共用同一简称（如都叫“新桥”）
        # 才提示“称呼相同不能并段”；明显不同的河段名不制造辨析噪音。
        if l_reach and r_reach and l_reach != r_reach:
            shared_name = _shared_local_name(l_loc.raw, r_loc.raw)
            if same_object and shared_name:
                clarifications.append(Clarification(
                    kind="different_reach", claim_ids=pair, record_ids=records,
                    explanation=(
                        f"两处都称“{shared_name}”的“{left.ice_object}”分处"
                        f"{l_loc.reach_label}与{r_loc.reach_label}，"
                        "属不同河段（同名简称分指东、西支流），不构成矛盾，也不能并段。"
                    ),
                ))
            continue
        # 同河段不同岸别：一岸的更正不替代另一岸的独立来源
        if same_object and l_reach == r_reach and l_loc and r_loc \
                and l_loc.bank and r_loc.bank and l_loc.bank != r_loc.bank:
            clarifications.append(Clarification(
                kind="different_bank", claim_ids=pair, record_ids=records,
                explanation=(
                    f"同处{l_loc.reach_label}的“{left.ice_object}”分属{l_loc.bank}与{r_loc.bank}；"
                    "一岸观测被更正不否定另一岸，另一岸是否有独立来源需另行判断。"
                ),
            ))
            continue
        # 条件预判 vs 实况：只有真预判（带条件/预计措辞）才分开保留
        if not either_dead and same_object and l_reach == r_reach \
                and {left.modality, right.modality} == {Modality.FORECAST, Modality.ACTUAL} \
                and Modality.NOTE not in (left.modality, right.modality):
            forecast = left if left.modality == Modality.FORECAST else right
            actual = right if forecast is left else left
            if forecast.status != ClaimStatus.RETRACTED:
                clarifications.append(Clarification(
                    kind="different_kind", claim_ids=pair, record_ids=records,
                    explanation=(
                        f"{forecast.record_id} 是带条件预判（{forecast.condition or '见原文'}），"
                        f"{actual.record_id} 是当前实况；预判不因当前实况退出观察，两者分开保留。"
                    ),
                ))
            continue
    # 去重（同一对只保留一条）
    seen_pairs = set()
    unique = []
    for item in clarifications:
        key = tuple(sorted(item.claim_ids))
        if key not in seen_pairs:
            seen_pairs.add(key)
            unique.append(item)
    return unique


def synthesize(records: list[dict], registry: ReachRegistry, extracted: dict) -> dict:
    """综合入口：返回盯守分组、卡片、合并判定、辨析与完整陈述。"""
    claims = apply_corrections(extracted["claims"])
    claims = mark_duplicate_actuals(claims)
    groups = build_watch_groups(claims, registry)
    cards = link_cards(extracted["cards"], claims, extracted["availability"], records)
    merges = evaluate_merges(cards)
    clarifications = build_clarifications(claims, registry)
    return {
        "claims": claims,
        "watch_groups": groups,
        "cards": cards,
        "merge_decisions": merges,
        "clarifications": clarifications,
        "edges": extracted["edges"],
        "availability": extracted["availability"],
    }
