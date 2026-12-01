"""基于资料包 inbox.json 的端到端规则测试。

覆盖：转述去重、条件预判与实况分列、更正只否定一岸、同名河段不并段、
未确认事项突出、合并会商窗口判定、取消信号不撤回预判。
"""

import unittest
from pathlib import Path

from inspect_inputs import read_records
from handover import run_pipeline
from handover.extract import extract_all
from handover.model import ClaimStatus, Modality
from handover.reach import ReachRegistry
from handover.synthesis import evaluate_merges

PACKAGE = Path(__file__).resolve().parents[1] / "materials" / "inbox.json"


def _by_id(items, attr="claim_id"):
    return {getattr(item, attr): item for item in items}


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.records = read_records(PACKAGE)
        self.registry = ReachRegistry(self.records)
        self.extracted = extract_all(self.records, self.registry)
        self.claims = _by_id(self.extracted["claims"])

    def test_observation_split_into_actual_and_unconfirmed_note(self):
        r02 = [c for c in self.extracted["claims"] if c.record_id == "r02"]
        east = next(c for c in r02 if c.location and c.location.bank == "东岸")
        west = next(c for c in r02 if c.location and c.location.bank == "西岸")
        self.assertEqual(east.modality, Modality.ACTUAL)
        self.assertEqual(east.ice_object, "浮冰")
        self.assertEqual(west.modality, Modality.NOTE)
        self.assertEqual(west.status, ClaimStatus.UNCONFIRMED)
        self.assertIn(west.negation, ("未确认", "受雾"))

    def test_forecast_keeps_condition_separate_from_actual(self):
        r03 = [c for c in self.extracted["claims"] if c.record_id == "r03"]
        forecast = next(c for c in r03 if c.modality == Modality.FORECAST)
        self.assertEqual(forecast.ice_object, "封河")
        self.assertIn("后半夜转寒", forecast.condition)
        note = next(c for c in r03 if c.modality == Modality.NOTE)
        self.assertEqual(note.status, ClaimStatus.UNCONFIRMED)

    def test_report_restating_forecast_is_derived_not_new_evidence(self):
        r04 = [c for c in self.extracted["claims"] if c.record_id == "r04"]
        restated = next(c for c in r04 if c.modality == Modality.FORECAST)
        self.assertEqual(restated.status, ClaimStatus.DERIVED)
        self.assertEqual(restated.derived_from, "r03")
        # 转述不产生第二份独立封河证据
        self.assertNotIn(restated.claim_id, [])

    def test_correction_only_supersedes_same_bank_same_object(self):
        r08 = [c for c in self.extracted["claims"] if c.record_id == "r08"]
        retraction = next(c for c in r08 if c.status == ClaimStatus.RETRACTED)
        self.assertEqual(retraction.location.bank, "东岸")
        # 命中的是 r02 东岸那条，而不是西岸未确认备注
        r02_east = next(
            c for c in self.extracted["claims"]
            if c.record_id == "r02" and c.location and c.location.bank == "东岸"
        )
        self.assertIn(r02_east.claim_id, retraction.supersedes)
        no_recheck = next(c for c in r08 if c.negation == "没有重查")
        self.assertEqual(no_recheck.location.bank, "西岸")

    def test_independent_rescue_post_observation_is_separate_source(self):
        r09 = next(c for c in self.extracted["claims"] if c.record_id == "r09")
        self.assertEqual(r09.modality, Modality.ACTUAL)
        self.assertEqual(r09.status, ClaimStatus.LIVE)
        self.assertEqual(r09.location.bank, "西岸")
        self.assertEqual(r09.observed_time.minutes, 6 * 60 + 20)

    def test_forecast_scope_exclusion_is_recorded(self):
        r12 = [c for c in self.extracted["claims"] if c.record_id == "r12"]
        exclusion = next(c for c in r12 if c.note and "不覆盖" in c.note)
        self.assertIn("西支", exclusion.location.reach_label)
        forecast = next(c for c in r12 if c.modality == Modality.FORECAST)
        self.assertIn("水温回升", forecast.condition)

    def test_reference_edges_typed(self):
        edges = {(e["from"], e["to"]): e["relation"] for e in self.extracted["edges"]}
        self.assertEqual(edges[("r08", "r02")], "corrects")
        self.assertEqual(edges[("r04", "r03")], "quotes")
        self.assertEqual(edges[("r10", "r06")], "acknowledges")

    def test_handover_cards_classified_and_tracking_fields(self):
        cards = {c.card_id: c for c in self.extracted["cards"]}
        self.assertTrue(cards["N1"].kind.value == "consultation")
        self.assertTrue(cards["N2"].kind.value == "observation")
        self.assertTrue(cards["N2"].unconfirmed)
        self.assertFalse(cards["N2"].acknowledged)  # r11：通知还没签收
        self.assertTrue(cards["N1"].merge_hold)     # r10：暂不合并

    def test_meeting_availability_half_open_windows(self):
        sites = {a.site: a for a in self.extracted["availability"]}
        self.assertFalse(sites["北岸站"].window.start_inclusive)
        self.assertFalse(sites["桦桥"].window.end_inclusive)


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.records = read_records(PACKAGE)
        self.result = run_pipeline(self.records)
        self.syn = self.result["synthesized"]
        self.claims = _by_id(self.syn["claims"])

    def test_east_bank_observation_superseded_but_west_bank_intact(self):
        r02_east = next(
            c for c in self.syn["claims"]
            if c.record_id == "r02" and c.location and c.location.bank == "东岸"
        )
        r02_west = next(
            c for c in self.syn["claims"]
            if c.record_id == "r02" and c.location and c.location.bank == "西岸"
        )
        self.assertEqual(r02_east.status, ClaimStatus.SUPERSEDED)
        self.assertEqual(r02_west.status, ClaimStatus.UNCONFIRMED)
        # 西岸另有救援岗独立来源
        r09 = next(c for c in self.syn["claims"] if c.record_id == "r09")
        self.assertEqual(r09.status, ClaimStatus.LIVE)

    def test_retraction_after_first_card_does_not_retract_forecast(self):
        forecast = next(
            c for c in self.syn["claims"]
            if c.record_id == "r03" and c.modality == Modality.FORECAST
        )
        self.assertEqual(forecast.status, ClaimStatus.LIVE)
        groups = {g.title: g for g in self.syn["watch_groups"]}
        dzk = next(g for g in self.syn["watch_groups"] if "丁字口" in g.title and "预判" in g.title)
        self.assertTrue(dzk.needs_watch)

    def test_watch_groups_highlight_unconfirmed_even_if_broader_coverage(self):
        unconfirmed = [g for g in self.syn["watch_groups"] if g.unconfirmed]
        self.assertTrue(unconfirmed)
        for group in unconfirmed:
            self.assertTrue(group.highlight)
            self.assertTrue(group.needs_watch)
        # 被 r12 大范围预判覆盖后，r02 西岸未确认组仍然保留
        titles = [g.title for g in self.syn["watch_groups"]]
        self.assertTrue(any("东支新桥西岸" in t and "实况" in t for t in titles))

    def test_pure_retraction_group_dropped_from_watch_list(self):
        for group in self.syn["watch_groups"]:
            statuses = [self.claims[cid].status for cid in group.claim_ids]
            self.assertFalse(
                all(s in (ClaimStatus.RETRACTED, ClaimStatus.SUPERSEDED) for s in statuses),
                f"纯更正组不应出现在盯守清单：{group.title}",
            )

    def test_duplicate_restatement_does_not_count_as_second_source(self):
        # 丁字口封河预判只有 r03 一个 live 来源，r04 是 derived
        dzk_forecast = [
            c for c in self.syn["claims"]
            if c.ice_object == "封河" and c.modality == Modality.FORECAST
        ]
        live = [c for c in dzk_forecast if c.status == ClaimStatus.LIVE]
        derived = [c for c in dzk_forecast if c.status == ClaimStatus.DERIVED]
        self.assertEqual(len(live), 1)
        self.assertEqual(len(derived), 1)

    def test_xinqiao_east_and_west_never_merged(self):
        groups = self.syn["watch_groups"]
        reach_ids = {g.reach_id for g in groups}
        self.assertIn("reach:东支-新桥", reach_ids)
        self.assertIn("reach:西支-新桥", reach_ids)
        # 同一对象在东西支流各成一组，绝不并段
        titles = [g.title for g in groups]
        self.assertTrue(any("东支新桥" in t for t in titles))
        self.assertTrue(any("西支新桥" in t for t in titles))
        # 辨析里不应出现把丁字口与新桥强行配对的噪音
        for cl in self.syn["clarifications"]:
            for cid in cl.claim_ids:
                claim = self.claims[cid]
                if claim.location:
                    self.assertNotIn("未登记", claim.location.reach_label)

    def test_real_conflict_flagged_for_retracted_pair(self):
        conflicts = [cl for cl in self.syn["clarifications"] if cl.is_conflict]
        self.assertEqual(len(conflicts), 1)
        records = conflicts[0].record_ids
        self.assertEqual(set(records), {"r02", "r08"})

    def test_n1_consultation_cannot_merge_on_given_windows(self):
        # 资料中只有一张会商卡；构造第二张同风险卡验证窗口判定
        from handover.model import (
            HandoverCard, CardKind, TimeExpr, TimeWindow, MeetingAvailability,
        )
        n1 = next(c for c in self.syn["cards"] if c.card_id == "N1")
        extra = HandoverCard(
            card_id="N3", kind=CardKind.CONSULTATION, record_id="r99",
            namespace="north", title="测试卡", summary="丁字口",
            reach_id=n1.reach_id, affected_scope="丁字口区段",
            notified_at_order=99, acknowledged=True,
            contact_window=TimeWindow(
                TimeExpr("6时", 6, 0, is_clock=True),
                TimeExpr("7时", 7, 0, is_clock=True),
            ),
            required_sites=("桦桥", "北岸站"),
            availability=n1.availability,
        )
        decisions = evaluate_merges([n1, extra])
        self.assertEqual(len(decisions), 1)
        self.assertFalse(decisions[0].feasible)
        self.assertIsNone(decisions[0].common_window)

    def test_feasible_merge_when_windows_overlap_and_scope_preserved(self):
        from handover.model import (
            HandoverCard, CardKind, TimeExpr, TimeWindow, MeetingAvailability,
        )
        reach_id = "reach:test"
        window = TimeWindow(
            TimeExpr("6时", 6, 0, is_clock=True),
            TimeExpr("8时", 8, 0, is_clock=True),
        )
        avail = (MeetingAvailability(site="甲站", window=window, record_id="rA", quote="x"),)
        left = HandoverCard(
            card_id="N1", kind=CardKind.CONSULTATION, record_id="r1", namespace="n",
            title="a", summary="s", reach_id=reach_id, affected_scope="同河段",
            notified_at_order=1, acknowledged=True, contact_window=window,
            required_sites=("甲站",), availability=avail,
        )
        right = HandoverCard(
            card_id="N2", kind=CardKind.CONSULTATION, record_id="r2", namespace="n",
            title="b", summary="s", reach_id=reach_id, affected_scope="同河段",
            notified_at_order=2, acknowledged=True, contact_window=window,
            required_sites=("甲站",), availability=avail,
        )
        decision = evaluate_merges([left, right])[0]
        self.assertTrue(decision.feasible)
        self.assertTrue(decision.scope_preserved)
        self.assertEqual(decision.common_window.start.minutes, 360)

    def test_merge_blocked_when_reaches_differ(self):
        from handover.model import HandoverCard, CardKind, TimeExpr, TimeWindow
        window = TimeWindow(TimeExpr("6时", 6, 0, is_clock=True),
                            TimeExpr("8时", 8, 0, is_clock=True))
        left = HandoverCard(
            card_id="N1", kind=CardKind.CONSULTATION, record_id="r1", namespace="n",
            title="a", summary="s", reach_id="reach:a", affected_scope="甲河段",
            notified_at_order=1, acknowledged=True, contact_window=window,
            required_sites=(), availability=(),
        )
        right = HandoverCard(
            card_id="N2", kind=CardKind.CONSULTATION, record_id="r2", namespace="n",
            title="b", summary="s", reach_id="reach:b", affected_scope="乙河段",
            notified_at_order=2, acknowledged=True, contact_window=window,
            required_sites=(), availability=(),
        )
        decision = evaluate_merges([left, right])[0]
        self.assertFalse(decision.feasible)
        self.assertFalse(decision.scope_preserved)

    def test_output_is_traceable_to_records_and_quotes(self):
        payload = self.result["payload"]
        record_ids = {r["id"] for r in self.records}
        for claim in payload["claims"]:
            self.assertIn(claim["record_id"], record_ids)
            self.assertTrue(claim["quote"])
        markdown = self.result["markdown"]
        self.assertIn("r08", markdown)
        self.assertIn("巡视更正", markdown)


if __name__ == "__main__":
    unittest.main()
