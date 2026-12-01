"""时间与窗口解析测试。"""

import unittest

from handover.timeparse import parse_clock, parse_time, parse_window
from handover.extract import split_sentences as split_clauses


class TimeParseTests(unittest.TestCase):
    def test_clock_with_and_without_minutes(self):
        clock = parse_clock("6时20拍到")
        self.assertEqual((clock.hour, clock.minute), (6, 20))
        self.assertTrue(clock.is_clock)

        on_hour = parse_clock("联络区间6时至7时")
        self.assertEqual((on_hour.hour, on_hour.minute), (6, 0))

    def test_relative_phase_kept_verbatim(self):
        phase = parse_time("如果后半夜转寒")
        self.assertIsNotNone(phase)
        self.assertFalse(phase.is_clock)
        self.assertEqual(phase.phase, "后半夜")

    def test_window_and_half_open_overlap(self):
        window = parse_window("6时30至7时30")
        self.assertEqual(window.start.minutes, 390)
        self.assertEqual(window.end.minutes, 450)

        after_seven = parse_window("7时以后可参加")  # 普通解析器不处理半开区间
        # 半开区间由抽取层构造，这里直接验证边界相接不算重叠
        from handover.model import TimeExpr, TimeWindow
        north = TimeWindow(
            start=TimeExpr("7时", 7, 0, is_clock=True),
            end=TimeExpr("结束未载明"),
            start_inclusive=False,
        )
        contact = TimeWindow(
            start=TimeExpr("6时", 6, 0, is_clock=True),
            end=TimeExpr("7时", 7, 0, is_clock=True),
        )
        self.assertIsNone(north.overlap_minutes(contact))

        bridge = TimeWindow(
            start=TimeExpr("开始未载明"),
            end=TimeExpr("7时", 7, 0, is_clock=True),
            end_inclusive=False,
        )
        self.assertIsNone(bridge.overlap_minutes(contact))

    def test_split_clauses_keeps_condition_together(self):
        clauses = split_clauses("如果后半夜转寒，丁字口预计封河。北岸站当前未报告封河。")
        self.assertEqual(clauses, ["如果后半夜转寒，丁字口预计封河", "北岸站当前未报告封河"])

    def test_split_clauses_separates_two_banks(self):
        clauses = split_clauses("新桥下游二百米东岸见浮冰，西岸受雾未确认。")
        self.assertEqual(clauses, ["新桥下游二百米东岸见浮冰", "西岸受雾未确认"])


if __name__ == "__main__":
    unittest.main()
