"""命令行、隔离模式与首凌/封河多河段多时间样例测试。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from handover import run_pipeline

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "materials" / "inbox.json"


# 用户给出的典型句子：两句话关乎不同河段和不同时间，必须拆成两条
SHOULING_RECORDS = [
    {
        "id": "s01", "kind": "site", "namespace": "basin", "received_order": 1,
        "title": "名册",
        "text": "上游站与本站相邻，共同观察首凌区段。东支流的新桥和西支流的新桥不同，之间无共同河段。",
        "references": [],
    },
    {
        "id": "s02", "kind": "observation", "namespace": "north", "received_order": 2,
        "title": "巡前简报",
        "text": "上游已首凌，预计下半夜近站开始封河。",
        "references": ["s01"],
    },
]


class ShouLingExampleTests(unittest.TestCase):
    def test_two_clauses_split_by_reach_time_and_modality(self):
        result = run_pipeline(SHOULING_RECORDS)
        claims = result["synthesized"]["claims"]
        self.assertEqual(len(claims), 2)
        actual, forecast = claims
        self.assertEqual(actual.ice_object, "首凌")
        self.assertEqual(actual.modality.value, "actual")
        self.assertEqual(forecast.ice_object, "封河")
        self.assertEqual(forecast.modality.value, "forecast")
        self.assertIsNotNone(forecast.observed_time)
        self.assertEqual(forecast.observed_time.phase, "下半夜")
        self.assertNotEqual(actual.claim_id, forecast.claim_id)


SAME_NAME_RECORDS = [
    {
        "id": "t01", "kind": "site", "namespace": "basin", "received_order": 1,
        "title": "名册",
        "text": "桦桥与北岸站相邻，共同观察丁字口区段。东支流的新桥和西支流的新桥不同，之间无共同河段。",
        "references": [],
    },
    {
        "id": "t02", "kind": "observation", "namespace": "east", "received_order": 2,
        "title": "东支巡视", "text": "新桥见浮冰。", "references": ["t01"],
    },
    {
        "id": "t03", "kind": "observation", "namespace": "west", "received_order": 3,
        "title": "西支巡视", "text": "新桥见浮冰。", "references": ["t01"],
    },
]


class SameNameReachTests(unittest.TestCase):
    def test_same_local_name_different_tributaries_flagged_not_conflict(self):
        result = run_pipeline(SAME_NAME_RECORDS)
        clarifications = result["synthesized"]["clarifications"]
        diff_reach = [cl for cl in clarifications if cl.kind == "different_reach"]
        self.assertEqual(len(diff_reach), 1)
        self.assertFalse(diff_reach[0].is_conflict)
        reach_ids = {g.reach_id for g in result["synthesized"]["watch_groups"]}
        self.assertIn("reach:东支-新桥", reach_ids)
        self.assertIn("reach:西支-新桥", reach_ids)


class CliTests(unittest.TestCase):
    def test_markdown_cli(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "run_handover.py"), str(PACKAGE)],
            check=True, capture_output=True, text=True, encoding="utf-8",
        )
        self.assertIn("冻情值守交接卡", proc.stdout)
        self.assertIn("N1", proc.stdout)
        self.assertIn("N2", proc.stdout)

    def test_json_cli_to_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "card.json"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "run_handover.py"), str(PACKAGE),
                 "--format", "json", "--output", str(out)],
                check=True, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertTrue(out.exists())
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["format"], "handover-1")
            self.assertIn("watch_groups", payload)

    def test_isolated_mode_runs_and_ignores_planted_module(self):
        # python -I 下启动器仍可运行；在来件目录放一个假 json.py 验证不会被导入
        with tempfile.TemporaryDirectory() as tmp:
            planted = Path(tmp) / "json.py"
            planted.write_text("raise RuntimeError('planted module loaded')\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-I", str(ROOT / "run_handover.py"), str(PACKAGE),
                 "--format", "json"],
                check=True, capture_output=True, text=True, encoding="utf-8",
                cwd=tmp,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["format"], "handover-1")

    def test_module_invocation(self):
        proc = subprocess.run(
            [sys.executable, "-m", "handover", str(PACKAGE)],
            check=True, capture_output=True, text=True, encoding="utf-8", cwd=ROOT,
        )
        self.assertIn("交接卡", proc.stdout)


if __name__ == "__main__":
    unittest.main()
