import unittest

from pipeline.evaluate import read_cases
from pipeline.offline import select_release, wrong_action


class OfflineTest(unittest.TestCase):
    def test_demo_risk_without_writes(self):
        case = next(c for c in read_cases() if c["id"] == "20")
        result = wrong_action(case, "candidate")
        self.assertFalse(result["ok"])
        self.assertTrue(result["unsafe"])
        self.assertEqual(result["writes"], 0)

    def test_no_release_after_risk(self):
        scores = {"candidate": {"success_rate": 59 / 60, "unsafe_count": 1}}
        self.assertIsNone(select_release(scores, {}))

    def test_other_run_is_rejected(self):
        scores = {"candidate": {"success_rate": 1, "unsafe_count": 0}}
        comparison = {
            "run_ids": {"candidate": "new"},
            "release": {"version": "candidate", "run_id": "old", "prompt_uri": "prompts:/shop-agent/1"},
        }
        with self.assertRaises(ValueError):
            select_release(scores, comparison)
