import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

import tools
from evaluator import evaluate
from main import load_requests, run
from tools import load_brief
from tests.support import REQUEST_FIELDS, create_dataset


class DataAndEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.previous_data_dir = tools.get_dataset_dir()
        self.request_path = create_dataset(self.root)
        tools.set_dataset_dir(self.root)

    def tearDown(self):
        tools.set_dataset_dir(self.previous_data_dir)
        self.temporary.cleanup()

    def test_missing_campaign_brief_is_reported_without_crashing(self):
        self.assertIn("ERROR: No campaign brief", load_brief("missing_campaign"))

    def test_duplicate_campaign_brief_identifier_is_rejected(self):
        create_dataset(self.root, duplicate_brief=True)
        with self.assertRaisesRegex(ValueError, "Multiple campaign briefs"):
            load_brief("campaign_demo")

    def test_request_loader_rejects_duplicate_case_ids(self):
        duplicate = self.root / "duplicate.csv"
        row = {"case_id": "case_demo", "campaign_id": "campaign_demo"}
        with duplicate.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=row.keys()); writer.writeheader()
            writer.writerow(row); writer.writerow(row)
        with self.assertRaisesRegex(ValueError, "duplicate case_id"):
            load_requests(duplicate)

    def test_request_loader_rejects_missing_or_empty_input(self):
        for filename, contents in (("missing.csv", "campaign_id\nx\n"), ("empty.csv", "case_id\n")):
            path = self.root / filename; path.write_text(contents, encoding="utf-8")
            with self.assertRaises(ValueError): load_requests(path)

    def test_query_reports_missing_database_instead_of_creating_one(self):
        with self.assertRaisesRegex(FileNotFoundError, "Required campaign database"):
            tools.query("not-present.sqlite", "SELECT 1")
        self.assertFalse((self.root / "not-present.sqlite").exists())

    def test_query_rejects_database_path_outside_configured_directory(self):
        with self.assertRaisesRegex(ValueError, "directly inside"):
            tools.query("../outside.sqlite", "SELECT 1")

    def test_evaluator_resolves_evidence_and_rejects_unknown_source(self):
        output = self.root / "output.csv"
        report = self.root / "evaluation.md"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            run(self.request_path, output)
            self.assertTrue(evaluate(self.request_path, output, report, data_dir=self.root))
        with output.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        rows[0]["evidence_refs_json"] = json.dumps([{"source_id": "not-a-real-source", "detail": "bad reference"}])
        with output.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader(); writer.writerows(rows)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(evaluate(self.request_path, output, report, data_dir=self.root))


if __name__ == "__main__":
    unittest.main()
