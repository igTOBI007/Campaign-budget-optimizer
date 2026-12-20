import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import tools
from decide_case import decide
from tests.support import create_dataset


class AllocationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.previous_data_dir = tools.get_dataset_dir()
        self.request_path = create_dataset(self.root)
        tools.set_dataset_dir(self.root)

    def tearDown(self):
        tools.set_dataset_dir(self.previous_data_dir)
        self.temporary.cleanup()

    def test_funds_confirmed_efficient_placement_and_reconciles_budget(self):
        plan = decide("case_demo", request_path=self.request_path)
        allocations = json.loads(plan["allocations_json"])
        self.assertEqual(allocations, [{
            "ad_variant_id": "ad_01",
            "scope": {"scope_id": "scope_demo"},
            "allocation_usd": 100.0,
        }])
        self.assertEqual(float(plan["unallocated_budget_usd"]), 0.0)
        metrics = json.loads(plan["decision_metrics_json"])[0]
        self.assertEqual(metrics["primary"]["value"], 5.0)
        self.assertEqual(metrics["secondary"]["value"], 10.0)
        self.assertIs(metrics["secondary"]["meets_limit"], True)

    def test_net_value_uses_signed_per_ad_contribution(self):
        self.request_path = create_dataset(
            self.root, objective="net_value",
            question="Use ad_01 at $12 per confirmed signup.", incentive_cost="2",
        )
        plan = decide("case_demo", request_path=self.request_path)
        primary = json.loads(plan["decision_metrics_json"])[0]["primary"]
        self.assertEqual(primary["name"], "net_value")
        self.assertEqual(primary["value"], 50.0)
        self.assertEqual(len(json.loads(plan["allocations_json"])), 1)

    def test_no_eligible_scope_keeps_entire_budget(self):
        self.request_path = create_dataset(self.root, eligible=0)
        plan = decide("case_demo", request_path=self.request_path)
        self.assertEqual(json.loads(plan["allocations_json"]), [])
        self.assertEqual(float(plan["unallocated_budget_usd"]), 100.0)

    def test_proposed_test_adds_both_arms_and_setup_fee(self):
        self.request_path = create_dataset(
            self.root, outcome_count=None, outcome_settles="2025-04-12",
            question="Please propose an A/B test. Book at least $20 of media per arm plus a one-time $5 setup fee.",
        )
        plan = decide("case_demo", request_path=self.request_path)
        comparison = json.loads(plan["comparisons_json"])[0]
        self.assertEqual(comparison["status"], "proposed")
        self.assertEqual(comparison["estimated_cost_usd"], 45.0)
        self.assertEqual(comparison["available_for_test_usd"], 100.0)
        self.assertIs(comparison["fits_budget"], True)

    def test_completed_comparison_links_source_arms_and_design(self):
        with sqlite3.connect(self.root / "ab_tests.sqlite") as con:
            con.execute("INSERT INTO ab_tests VALUES (?,?,?,?,?,?,?)", (
                "comparison_01", "arm_control", "delivery_01", "randomized",
                "headline", "audience and offer", "2025-04-09"))
        plan = decide("case_demo", request_path=self.request_path)
        comparison = json.loads(plan["comparisons_json"])[0]
        self.assertEqual(comparison["status"], "analyzed")
        self.assertEqual(comparison["comparison_id"], "comparison_01")
        self.assertEqual(comparison["arms"], ["arm_control"])
        self.assertEqual(comparison["varied"], ["headline"])
        self.assertIn("audience and offer", comparison["held_fixed"])
        self.assertIn("comparison_01", {x["source_id"] for x in json.loads(plan["evidence_refs_json"])})


if __name__ == "__main__":
    unittest.main()
