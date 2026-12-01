"""河段名册与同名简称消歧测试。"""

import unittest

from handover.reach import ReachRegistry

ROSTER = {
    "id": "r01", "kind": "site", "namespace": "basin", "received_order": 1,
    "title": "河段名册",
    "text": "桦桥与北岸站相邻，共同观察丁字口区段。东支流的新桥和西支流的新桥不同，之间无共同河段。",
    "references": [],
}


class ReachRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = ReachRegistry([ROSTER])

    def test_same_name_xinqiao_resolves_to_different_tributaries(self):
        east = self.registry.resolve("新桥下游东岸见浮冰", "east")
        west = self.registry.resolve("西支新桥桥下现开水面", "west")
        self.assertIsNotNone(east)
        self.assertIsNotNone(west)
        self.assertNotEqual(east.reach_id, west.reach_id)
        self.assertIn("东支", east.reach_label)
        self.assertIn("西支", west.reach_label)

    def test_explicit_qualifier_overrides_namespace(self):
        # east 提供方提到西支时，必须按修饰词走西支，不能按默认并段
        loc = self.registry.resolve("后半夜预判不覆盖西支新桥", "east")
        self.assertIn("西支", loc.reach_label)

    def test_adjacent_stations_share_one_reach(self):
        loc = self.registry.resolve("丁字口预计封河", "north")
        self.assertIn("丁字口", loc.reach_label)
        self.assertEqual(loc.reach_id, self.registry.resolve("桦桥预计", "north").reach_id)

    def test_correction_clause_without_river_name_uses_namespace_default(self):
        loc = self.registry.resolve("东岸灯光反射，实际没见到", "east")
        self.assertIn("东支", loc.reach_label)
        self.assertEqual(loc.bank, "东岸")

    def test_different_reaches_never_contain_each_other(self):
        east = self.registry.resolve("新桥", "east")
        west = self.registry.resolve("新桥", "west")
        self.assertFalse(self.registry.contains(east.reach_id, west.reach_id))
        self.assertTrue(self.registry.contains(east.reach_id, east.reach_id))

    def test_bank_scope_ignores_position(self):
        downstream = self.registry.resolve("新桥下游二百米东岸见浮冰", "east")
        correction = self.registry.resolve("东岸灯光反射", "east")
        self.assertEqual(
            self.registry.bank_scope(downstream),
            self.registry.bank_scope(correction),
        )


if __name__ == "__main__":
    unittest.main()
