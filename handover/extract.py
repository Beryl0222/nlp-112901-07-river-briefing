"""从来件语句中抽取冻情陈述、交接卡与会商回执。

抽取阶段只做“原话定位”，不做证据合并：
冻情对象、观测/预报时间、适用河段、引用关系、否定与条件各自落位，
同对象多来源的合并与更正放到 synthesis 阶段。
"""

from __future__ import annotations

import re
from typing import Optional

from .model import (
    CardKind,
    Claim,
    ClaimStatus,
    HandoverCard,
    MeetingAvailability,
    Modality,
    TimeExpr,
    with_status,
)
from .reach import ReachRegistry
from .timeparse import parse_time, parse_window

# 冻情对象，长词优先匹配
ICE_OBJECTS = ("封河", "首凌", "开水面", "浮冰", "流冰", "凌情")
FORECAST_CUES = ("预计", "预判", "可能")
HARD_NEGATIONS = ("没见到", "没有见到", "未见", "不见", "实际没", "并没有")
SOFT_NEGATIONS = ("暂未证实", "未证实", "未确认", "未报告", "没签收", "还没签收",
                  "没有重查", "未重查", "受雾")
QUOTE_CUE = re.compile(r"^据(?P<src>[一-龥]{1,8}?)预计")
CONDITION_IF = re.compile(r"如果(?P<cond>[^，,。；\n]+)")
CONDITION_UNLESS = re.compile(r"除非(?P<cond>[^，,。；\n]+)")
SENTENCE_SPLIT = re.compile(r"[。；\n]+")
BANK_SIDE = {"西侧": "西岸", "东侧": "东岸", "南侧": "南岸", "北侧": "北岸"}
CARD_NO = re.compile(r"N\s*(\d+)")


def split_sentences(text: str) -> list[str]:
    """按句号、分号、原文换行切句；句内再按逗号切分。

    条件引导的片段（如果…/除非…）与相邻片段重新合并，保证
    “如果后半夜转寒，丁字口预计封河”仍是一条带条件的完整预判；
    而“东岸见浮冰，西岸受雾未确认”会拆成两条独立陈述。
    """
    coarse = [part.strip() for part in SENTENCE_SPLIT.split(text) if part.strip()]
    result: list[str] = []
    for sentence in coarse:
        fragments = [frag.strip() for frag in sentence.split("，") if frag.strip()]
        merged: list[str] = []
        for index, frag in enumerate(fragments):
            if "如果" in frag:
                # 条件片段与后一片段合并，形成完整的“如果…，…”预判
                if index + 1 < len(fragments):
                    merged.append(frag + "，" + fragments[index + 1])
                else:
                    merged.append(frag)
            elif index > 0 and "如果" in fragments[index - 1]:
                continue  # 已并入上一片段
            elif frag.startswith("除非") and merged:
                merged[-1] = merged[-1] + "，" + frag
            else:
                merged.append(frag)
        result.extend(merged)
    return result


def _detect_object(clause: str) -> str:
    for obj in ICE_OBJECTS:
        if obj in clause:
            return obj
    return ""


def _detect_condition(clause: str) -> Optional[str]:
    match = CONDITION_IF.search(clause)
    if match:
        return "如果" + match.group("cond")
    match = CONDITION_UNLESS.search(clause)
    if match:
        return "除非" + match.group("cond")
    return None


def _detect_negation(clause: str) -> tuple[Optional[str], bool]:
    """返回（否定原词, 是否软否定）。软否定=未确认/未报告/暂未证实一类。"""
    for word in SOFT_NEGATIONS:
        if word in clause:
            return word, True
    for word in HARD_NEGATIONS:
        if word in clause:
            return word, False
    return None, False


def _bank_alias(clause: str) -> str:
    for alias, bank in BANK_SIDE.items():
        if alias in clause:
            clause = clause.replace(alias, bank)
    return clause


def _title_time(title: str) -> Optional[TimeExpr]:
    parsed = parse_time(title)
    if parsed and not parsed.is_clock:
        return TimeExpr(text=f"{parsed.text}（标题载明）", phase=parsed.phase)
    return None


class Extractor:
    """持有名册与记录索引的抽取器。"""

    def __init__(self, records: list[dict], registry: ReachRegistry):
        self.records = {r["id"]: r for r in records}
        self.registry = registry
        self.claims: list[Claim] = []
        self.cards: list[HandoverCard] = []
        self.availability: list[MeetingAvailability] = []
        self.edges: list[dict] = []
        self._seq = 0

    def _next_id(self, record_id: str) -> str:
        self._seq += 1
        return f"c{self._seq:03d}"

    def _add(self, **kwargs) -> Claim:
        claim = Claim(claim_id=self._next_id(kwargs["record_id"]), **kwargs)
        self.claims.append(claim)
        return claim

    # ---------- 通用分句扫描 ----------
    def _scan_clause(self, record: dict, clause: str, kind_modality: Modality) -> Optional[Claim]:
        rid = record["id"]
        ns = record["namespace"]
        clause = _bank_alias(clause)
        obj = _detect_object(clause)
        negation, soft = _detect_negation(clause)
        condition = _detect_condition(clause)
        location = self.registry.resolve(clause, ns)
        time_expr = parse_time(clause) or _title_time(record.get("title", ""))
        is_forecast = kind_modality == Modality.FORECAST or any(cue in clause for cue in FORECAST_CUES)

        quote_match = QUOTE_CUE.search(clause)
        derived_from = None
        if quote_match or (clause.startswith("据") and is_forecast):
            for ref in record.get("references", []):
                if self.records.get(ref, {}).get("kind") == "forecast":
                    derived_from = ref
                    break

        if not obj and not (negation or condition):
            return None

        if soft:
            modality = Modality.NOTE
            status = ClaimStatus.UNCONFIRMED
        elif is_forecast:
            modality = Modality.FORECAST
            status = ClaimStatus.DERIVED if derived_from else ClaimStatus.LIVE
        else:
            modality = Modality.ACTUAL
            status = ClaimStatus.LIVE

        if clause.startswith("据") and not is_forecast:
            status = ClaimStatus.DERIVED

        return self._add(
            record_id=rid,
            source_namespace=ns,
            modality=modality,
            status=status,
            ice_object=obj,
            location=location,
            observed_time=time_expr,
            condition=condition,
            negation=negation,
            quote=clause,
            refs=tuple(record.get("references", [])),
            derived_from=derived_from,
        )

    # ---------- 更正处理：只否定被指向的岸别 ----------
    def _extract_correction(self, record: dict) -> None:
        rid = record["id"]
        ns = record["namespace"]
        target_ids = tuple(ref for ref in record.get("references", [])
                           if self.records.get(ref, {}).get("kind") == "observation")
        prior_claims = [c for c in self.claims
                        if c.record_id in target_ids and c.modality == Modality.ACTUAL]
        for clause in split_sentences(record["text"]):
            clause_norm = _bank_alias(clause)
            location = self.registry.resolve(clause_norm, ns)
            if "没见到" in clause_norm or "应为" in clause_norm or "反射" in clause_norm:
                # 更正只替代同河段、同岸别的旧观测；对象词缺失时
                # 从被更正记录里取，部位（下游/桥下）不参与匹配。
                scope = self.registry.bank_scope(location)
                obj = _detect_object(clause_norm)
                hit = tuple(
                    c.claim_id for c in prior_claims
                    if self.registry.bank_scope(c.location) == scope
                    and (not obj or c.ice_object == obj)
                )
                if not obj and hit:
                    obj = next(c.ice_object for c in prior_claims if c.claim_id in hit)
                # 同一条更正里多个分句否定同一对象时只留一条：
                # 无岸别的总述句并入前面带岸别的更正，不重复占证据位。
                existing = next(
                    (c for c in self.claims if c.record_id == rid
                     and c.status == ClaimStatus.RETRACTED
                     and c.ice_object == (obj or "浮冰")),
                    None,
                )
                if existing is not None:
                    merged = tuple(dict.fromkeys(existing.supersedes + hit))
                    self.claims[self.claims.index(existing)] = with_status(
                        existing, ClaimStatus.RETRACTED, supersedes=merged,
                        note=(existing.note or "") + "；总述句“" + clause + "”并入本更正",
                    )
                    continue
                self._add(
                    record_id=rid, source_namespace=ns,
                    modality=Modality.ACTUAL, status=ClaimStatus.RETRACTED,
                    ice_object=obj or "浮冰",
                    location=location, observed_time=parse_time(clause_norm),
                    condition=None, negation=_detect_negation(clause_norm)[0] or "实际没见到",
                    quote=clause, refs=tuple(record.get("references", [])),
                    supersedes=hit,
                    note="现场更正仅否定该岸该对象，另一岸不受影响",
                )
            elif "没有重查" in clause_norm or "未重查" in clause_norm:
                self._add(
                    record_id=rid, source_namespace=ns,
                    modality=Modality.NOTE, status=ClaimStatus.LIVE,
                    ice_object="", location=location,
                    observed_time=None, condition=None, negation="没有重查",
                    quote=clause, refs=tuple(record.get("references", [])),
                    note="未重查意味着原未确认状态不能被本次更正替代",
                )

    # ---------- 会商回执 ----------
    def _extract_meeting(self, record: dict) -> dict:
        rid = record["id"]
        directives = {"merge_hold": False, "ack": {}, "availability_records": []}
        for clause in split_sentences(record["text"]):
            window = parse_window(clause)
            site_match = re.search(r"([一-龥]{2,6}?站|桦桥)", clause)
            if window and site_match:
                avail = MeetingAvailability(
                    site=site_match.group(1),
                    window=window,
                    record_id=rid,
                    quote=clause,
                )
                self.availability.append(avail)
                directives["availability_records"].append(avail)
            # “7时以后可参加”“7时前可参加”这类半开区间
            after = re.search(r"([一-龥]{2,6}?站|桦桥)(\d{1,2})时以后可参加", clause)
            before = re.search(r"([一-龥]{2,6}?站|桦桥)(\d{1,2})时(?:以前|前)可参加", clause)
            if after:
                from .model import TimeWindow, TimeExpr as _T
                site, hour = after.group(1), int(after.group(2))
                win = TimeWindow(
                    start=_T(f"{hour}时", hour, 0, is_clock=True),
                    end=_T("窗口结束未载明"),
                    start_inclusive=False,
                )
                avail = MeetingAvailability(site=site, window=win, record_id=rid, quote=clause)
                self.availability.append(avail)
                directives["availability_records"].append(avail)
            if before:
                from .model import TimeWindow, TimeExpr as _T
                site, hour = before.group(1), int(before.group(2))
                win = TimeWindow(
                    start=_T("窗口开始未载明"),
                    end=_T(f"{hour}时", hour, 0, is_clock=True),
                    end_inclusive=False,
                )
                avail = MeetingAvailability(site=site, window=win, record_id=rid, quote=clause)
                self.availability.append(avail)
                directives["availability_records"].append(avail)
            if "暂不合并" in clause:
                directives["merge_hold"] = True
            if "没签收" in clause or "未签收" in clause:
                directives["ack"] = {ref: False for ref in record.get("references", [])}
        return directives

    # ---------- 交接卡 ----------
    def _extract_card(self, record: dict, meeting_directives: dict) -> None:
        rid = record["id"]
        text = record["text"]
        no_match = CARD_NO.search(record.get("title", ""))
        card_id = f"N{no_match.group(1)}" if no_match else rid
        kind = CardKind.CONSULTATION if "会商" in text else CardKind.OBSERVATION
        window = parse_window(text)
        sites = tuple(dict.fromkeys(re.findall(r"桦桥|北岸站|[一-龥]{1,4}?东站|[一-龥]{1,4}?西站", text)))
        location = self.registry.resolve(text, record["namespace"])
        unconfirmed = ("未确认" in text) or ("待定位" in text)
        refs = tuple(record.get("references", []))
        card = HandoverCard(
            card_id=card_id,
            kind=kind,
            record_id=rid,
            namespace=record["namespace"],
            title=record["title"],
            summary=text,
            reach_id=location.reach_id if location else None,
            affected_scope=(
                f"{location.reach_label}{location.bank or ''}{location.position or ''}"
                if location else "原文未指明河段"
            ) + f"（原文：{text}）",
            notified_at_order=record["received_order"],
            acknowledged=rid not in meeting_directives.get("ack", {}),
            contact_window=window,
            required_sites=sites,
            unconfirmed=unconfirmed,
        )
        self.cards.append(card)

    # ---------- 主流程 ----------
    def run(self) -> dict:
        meeting_directives: list[dict] = []
        for record in sorted(self.records.values(), key=lambda r: r["received_order"]):
            kind = record["kind"]
            for ref in record.get("references", []):
                self.edges.append({
                    "from": record["id"], "to": ref,
                    "relation": _edge_relation(kind, self.records.get(ref, {})),
                })
            if kind in ("observation", "report"):
                for clause in split_sentences(record["text"]):
                    scanned = self._scan_clause(record, clause, Modality.ACTUAL)
                    fragment_time = parse_time(clause)
                    if scanned is None:
                        # “6时20拍到”这类纯时间片段：补到同记录最近一条
                        # 没有观测时间的陈述上（口语转写常把时间放在句尾）
                        if fragment_time is not None:
                            for prior in reversed(self.claims):
                                if prior.record_id == record["id"] and prior.observed_time is None:
                                    from dataclasses import replace
                                    index = self.claims.index(prior)
                                    self.claims[index] = replace(prior, observed_time=fragment_time)
                                    break
                        continue
                    if fragment_time is not None and scanned.observed_time is None:
                        from dataclasses import replace
                        scanned = replace(scanned, observed_time=fragment_time)
                        self.claims[-1] = scanned
                    # “西岸受雾未确认”这类分句没有冻情对象，借同条记录
                    # 已定位的河段补全对象，避免未确认事项在分组时丢失。
                    if not scanned.ice_object and scanned.status == ClaimStatus.UNCONFIRMED:
                        sibling = next(
                            (c for c in self.claims
                             if c.record_id == record["id"] and c.ice_object
                             and c.location and scanned.location
                             and c.location.reach_id == scanned.location.reach_id),
                            None,
                        )
                        if sibling is not None:
                            from dataclasses import replace
                            scanned = replace(scanned, ice_object=sibling.ice_object)
                            self.claims[-1] = scanned
            elif kind == "forecast":
                for clause in split_sentences(record["text"]):
                    scanned = self._scan_clause(record, clause, Modality.FORECAST)
                    if scanned is None and "不覆盖" in clause:
                        # 预判范围的排除说明单独留痕，防止把范围外河段误纳入
                        self._add(
                            record_id=record["id"], source_namespace=record["namespace"],
                            modality=Modality.NOTE, status=ClaimStatus.LIVE,
                            ice_object="",
                            location=self.registry.resolve(clause, record["namespace"]),
                            observed_time=parse_time(clause), condition=None,
                            negation=None, quote=clause,
                            refs=tuple(record.get("references", [])),
                            note=f"范围排除：{clause}",
                        )
                    elif scanned is not None and "不覆盖" in clause:
                        self.claims[-1] = _with_note(scanned, f"范围排除：{clause}")
            elif kind == "correction":
                self._extract_correction(record)
            elif kind == "meeting":
                meeting_directives.append({"record": record, **self._extract_meeting(record)})
        # 交接卡在全部回执解析后再补确认状态
        ack_map: dict[str, bool] = {}
        hold_refs: set[str] = set()
        for directive in meeting_directives:
            for ref, ok in directive["ack"].items():
                ack_map[ref] = ok
            if directive["merge_hold"]:
                hold_refs.update(directive["record"].get("references", []))
        for record in sorted(self.records.values(), key=lambda r: r["received_order"]):
            if record["kind"] == "handover":
                fake = {"ack": ack_map}
                self._extract_card(record, fake)
        for card in self.cards:
            if card.record_id in hold_refs:
                object.__setattr__(card, "merge_hold", True)
        return {
            "claims": self.claims,
            "cards": self.cards,
            "availability": self.availability,
            "edges": self.edges,
        }


def _with_note(claim: Claim, note: str) -> Claim:
    from dataclasses import replace
    return replace(claim, note=note, modality=Modality.NOTE, status=ClaimStatus.LIVE,
                   ice_object="")


def _edge_relation(kind: str, target: dict) -> str:
    if kind == "correction":
        return "corrects"
    if kind == "meeting":
        return "acknowledges"
    if kind in ("report", "forecast") and target.get("kind") == "forecast":
        return "quotes"
    if kind == "observation" and target.get("kind") == "observation":
        return "related-observation"
    return "refers"


def extract_all(records: list[dict], registry: ReachRegistry) -> dict:
    """抽取入口：返回陈述、交接卡、出席窗口与引用边。"""
    return Extractor(records, registry).run()
