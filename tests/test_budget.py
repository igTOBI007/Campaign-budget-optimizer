import json
import tempfile
import unittest
from pathlib import Path

import tools
from decide_case import decide
from main import load_requests, validate_rows
from tests.support import create_dataset


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.previous_data_dir = tools.get_dataset_dir()
        self.request_path = create_dataset(self.root, scope_cap=35)
        tools.set_dataset_dir(self.root)

    def tearDown(self):
        tools.set_dataset_dir(self.previous_data_dir)
        self.temporary.cleanup()

    def test_scope_cap_and_remaining_budget(self):
        plan = decide("case_demo", request_path=self.request_path)
        self.assertEqual(json.loads(plan["allocations_json"])[0]["allocation_usd"], 35.0)
        self.assertEqual(float(plan["unallocated_budget_usd"]), 65.0)

    def test_output_validation_rejects_budget_mismatch(self):
        plan = decide("case_demo", request_path=self.request_path)
        requests = load_requests(self.request_path)
        plan["unallocated_budget_usd"] = 1
        with self.assertRaisesRegex(ValueError, "budget does not reconcile"):
            validate_rows([plan], requests)

    def test_output_validation_rejects_duplicate_placement(self):
        plan = decide("case_demo", request_path=self.request_path)
        plan["allocations_json"] = json.dumps([
            {"ad_variant_id": "ad_01", "scope": {"scope_id": "scope_demo"}, "allocation_usd": 10},
            {"ad_variant_id": "ad_01", "scope": {"scope_id": "scope_demo"}, "allocation_usd": 10},
        ])
        plan["unallocated_budget_usd"] = 80
        with self.assertRaisesRegex(ValueError, "duplicate allocation"):
            validate_rows([plan], load_requests(self.request_path))

    def test_output_validation_rejects_invalid_json_shape(self):
        plan = decide("case_demo", request_path=self.request_path)
        plan["comparisons_json"] = "{}"
        with self.assertRaisesRegex(ValueError, "comparisons_json must be a JSON array"):
            validate_rows([plan], load_requests(self.request_path))


if __name__ == "__main__":
    unittest.main()
