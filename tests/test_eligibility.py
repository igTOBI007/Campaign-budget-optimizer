import json
import tempfile
import unittest
from pathlib import Path

import tools
from decide_case import _creative_matches_placement, decide
from tests.support import create_dataset


class EligibilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.previous_data_dir = tools.get_dataset_dir()
        self.request_path = create_dataset(self.root, extra_scope=True)
        tools.set_dataset_dir(self.root)

    def tearDown(self):
        tools.set_dataset_dir(self.previous_data_dir)
        self.temporary.cleanup()

    def test_ineligible_scope_never_receives_metrics_or_budget(self):
        plan = decide("case_demo", request_path=self.request_path)
        self.assertTrue(all(a["scope"]["scope_id"] != "scope_blocked"
                            for a in json.loads(plan["allocations_json"])))
        self.assertTrue(all(m["scope"]["scope_id"] != "scope_blocked"
                            for m in json.loads(plan["decision_metrics_json"])))

    def test_ad_spend_cap_limits_allocation(self):
        self.request_path = create_dataset(
            self.root, extra_scope=True,
            ad_limit={"max_spend_usd": 30.0, "reason": "Signed spend cap."},
        )
        plan = decide("case_demo", request_path=self.request_path)
        allocation = json.loads(plan["allocations_json"])[0]
        self.assertEqual(allocation["allocation_usd"], 30.0)
        self.assertEqual(float(plan["unallocated_budget_usd"]), 70.0)

    def test_fulfillment_capacity_scales_from_confirmed_history(self):
        self.request_path = create_dataset(
            self.root,
            ad_limit={"remaining_capacity": 5, "reason": "Five more confirmed signups available."},
        )
        plan = decide("case_demo", request_path=self.request_path)
        self.assertEqual(json.loads(plan["allocations_json"])[0]["allocation_usd"], 25.0)

    def test_signed_creative_clearance_rejects_wrong_asset(self):
        self.request_path = create_dataset(
            self.root,
            ad_limit={"max_spend_usd": 100, "reason": "Requires the dark device hero; the silver-device front-and-back render is not approved."},
        )
        plan = decide("case_demo", request_path=self.request_path)
        self.assertEqual(json.loads(plan["allocations_json"]), [])
        metric = json.loads(plan["decision_metrics_json"])[0]
        self.assertIs(metric["placement_eligible"], False)

    def test_creative_clearance_matches_and_rejects_known_assets(self):
        allowed = {"media_path": "media/apple/android-trade-in.jpg"}
        rejected = {"media_path": "media/apple/iphone-trade-in.jpg"}
        condition = "Dark device hero required; silver-device front-and-back render is not approved."
        self.assertEqual(_creative_matches_placement(allowed, condition), (True, ""))
        valid, reason = _creative_matches_placement(rejected, condition)
        self.assertFalse(valid)
        self.assertIn("dark device hero", reason)


if __name__ == "__main__":
    unittest.main()
