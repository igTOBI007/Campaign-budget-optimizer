import json
import tempfile
import unittest
from pathlib import Path

import tools
from decide_case import decide
from tests.support import create_dataset


class AsOfFilteringTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.previous_data_dir = tools.get_dataset_dir()
        tools.set_dataset_dir(self.root)

    def tearDown(self):
        tools.set_dataset_dir(self.previous_data_dir)
        self.temporary.cleanup()

    def test_post_cutoff_reports_are_not_used(self):
        request_path = create_dataset(
            self.root, outcome_reported="2025-04-11", secondary_reported="2025-04-11",
        )
        plan = decide("case_demo", request_path=request_path)
        self.assertEqual(json.loads(plan["allocations_json"]), [])
        metrics = json.loads(plan["decision_metrics_json"])[0]
        self.assertEqual(metrics["primary"]["status"], "unavailable")
        self.assertEqual(metrics["secondary"]["status"], "unavailable")
        cited = {ref["source_id"] for ref in json.loads(plan["evidence_refs_json"])}
        self.assertNotIn("outcome_01", cited)
        self.assertNotIn("secondary_01", cited)

    def test_explicit_pending_reports_do_not_qualify_for_spend(self):
        request_path = create_dataset(
            self.root, outcome_count=None, outcome_settles="2025-04-12",
            secondary_numerator=None, secondary_settles="2025-04-12",
        )
        plan = decide("case_demo", request_path=request_path)
        self.assertEqual(json.loads(plan["allocations_json"]), [])
        metrics = json.loads(plan["decision_metrics_json"])[0]
        self.assertEqual(metrics["primary"]["status"], "pending")
        self.assertEqual(metrics["secondary"]["status"], "pending")

    def test_zero_is_a_confirmed_measurement_not_missing_data(self):
        request_path = create_dataset(
            self.root, objective="max_confirmed_outcomes", outcome_count=0,
            secondary_numerator=0, secondary_denominator=10,
        )
        plan = decide("case_demo", request_path=request_path)
        metrics = json.loads(plan["decision_metrics_json"])[0]
        self.assertEqual(metrics["primary"]["status"], "confirmed")
        self.assertEqual(metrics["primary"]["value"], 0)
        self.assertEqual(metrics["secondary"]["status"], "confirmed")
        self.assertEqual(metrics["secondary"]["value"], 0)
        self.assertEqual(json.loads(plan["allocations_json"]), [])

    def test_zero_denominator_is_unavailable(self):
        request_path = create_dataset(self.root, secondary_numerator=0, secondary_denominator=0)
        metrics = json.loads(decide("case_demo", request_path=request_path)["decision_metrics_json"])[0]
        self.assertEqual(metrics["secondary"]["status"], "unavailable")
        self.assertIsNone(metrics["secondary"]["value"])


if __name__ == "__main__":
    unittest.main()
