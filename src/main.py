"""Run the campaign planner and validate its CSV contract before replacement."""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

from agent import run_case
from tools import get_dataset_dir, load_requests as load_request_rows, set_dataset_dir

ROOT = Path(__file__).resolve().parent.parent
FIELDNAMES = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json", "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def load_requests(path):
    return load_request_rows(path)


def generate_plan(req, input_path):
    return run_case(req, input_path)


def validate_rows(plans, requests):
    expected = [r["case_id"] for r in requests]
    actual = [p["case_id"] for p in plans]
    if actual != expected:
        raise ValueError("Output case coverage or order does not match the request file")
    by_case = {r["case_id"]: r for r in requests}
    for p in plans:
        case_id = p["case_id"]
        req = by_case[case_id]
        try:
            budget = float(req["budget_usd"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{case_id}: request budget is missing or invalid") from exc
        if not math.isfinite(budget) or budget < 0:
            raise ValueError(f"{case_id}: request budget must be finite and nonnegative")
        try:
            allocation = json.loads(p["allocations_json"])
        except (KeyError, json.JSONDecodeError) as exc:
            raise ValueError(f"{case_id}: allocations_json is missing or invalid JSON") from exc
        if not isinstance(allocation, list): raise ValueError(f"{case_id}: allocations must be an array")
        total = 0.0
        seen = set()
        for a in allocation:
            scope = a.get("scope") if isinstance(a, dict) else None
            amount = a.get("allocation_usd") if isinstance(a, dict) else None
            if (not isinstance(a, dict) or not isinstance(a.get("ad_variant_id"), str)
                    or not a["ad_variant_id"].strip() or not isinstance(scope, dict)
                    or not isinstance(scope.get("scope_id"), str) or not scope["scope_id"].strip()
                    or isinstance(amount, bool) or not isinstance(amount, (int, float))
                    or not math.isfinite(amount) or amount <= 0):
                raise ValueError(f"{case_id}: invalid allocation object")
            key = (a["ad_variant_id"], scope["scope_id"])
            if key in seen:
                raise ValueError(f"{case_id}: duplicate allocation for {key[0]}/{key[1]}")
            seen.add(key)
            total += amount
        try:
            left = float(p["unallocated_budget_usd"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{case_id}: unallocated budget is missing or invalid") from exc
        if not math.isfinite(left) or left < -0.01 or total > budget + 0.01 or abs(total + left - budget) > 0.02:
            raise ValueError(f"{case_id}: budget does not reconcile (alloc={total}, left={left}, budget={budget})")
        for field in FIELDNAMES[1:2] + FIELDNAMES[3:7]:
            try:
                val = json.loads(p[field])
            except (KeyError, json.JSONDecodeError) as exc:
                raise ValueError(f"{case_id}: {field} is missing or invalid JSON") from exc
            if not isinstance(val, list) or any(not isinstance(x, dict) for x in val):
                raise ValueError(f"{case_id}: {field} must be a JSON array of objects")
        if not isinstance(p.get("rationale"), str) or not p["rationale"].strip():
            raise ValueError(f"{case_id}: rationale is empty")


def write_scored_traces(plans, requests, trace_path):
    """Export a compact, reproducible decision trace for every scored case."""
    path = Path(trace_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    request_map = {r["case_id"]: r for r in requests}
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as f:
            for p in plans:
                req = request_map[p["case_id"]]
                f.write(json.dumps({
                    "case_id": p["case_id"],
                    "request": {k: req.get(k) for k in ("campaign_id", "as_of", "budget_usd", "objective", "success_event", "secondary_metric", "secondary_operator", "secondary_limit_pct")},
                    "steps": ["load_campaign_brief_and_request", "filter_evidence_at_as_of", "compare_confirmed_primary_and_secondary_metrics", "apply_eligibility_and_spend_caps", "allocate_or_hold_budget"],
                    "allocations": json.loads(p["allocations_json"]),
                    "unallocated_budget_usd": p["unallocated_budget_usd"],
                    "decision_metrics": json.loads(p["decision_metrics_json"]),
                    "comparisons": json.loads(p["comparisons_json"]),
                    "evidence_refs": json.loads(p["evidence_refs_json"]),
                    "rationale": p["rationale"],
                    "model_calls": 0,
                }, ensure_ascii=False, separators=(",", ":")) + "\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def run(input_path=None, output_path=None, data_dir=None, trace_output=None):
    if data_dir is not None:
        set_dataset_dir(data_dir)
    data_dir = get_dataset_dir()
    input_path = Path(input_path) if input_path is not None else data_dir / "marketing_requests.csv"
    output_path = Path(output_path) if output_path is not None else ROOT / "output.csv"
    requests = load_requests(input_path)
    plans = []
    for i, req in enumerate(requests, 1):
        try:
            plans.append(generate_plan(req, input_path))
        except Exception as exc:
            raise RuntimeError(f"Failed case {req['case_id']} ({i}/{len(requests)}): {exc}") from exc
        if i % 50 == 0 or i == len(requests): print(f"Processed {i}/{len(requests)}", file=sys.stderr)
    validate_rows(plans, requests)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    try:
        with open(temp, "w", newline="", encoding="utf-8", errors="strict") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES, lineterminator="\n", extrasaction="raise")
            writer.writeheader(); writer.writerows(plans)
        # Parse what was written before atomically replacing the requested destination.
        with open(temp, newline="", encoding="utf-8") as f:
            written = list(csv.DictReader(f))
        if len(written) != len(requests) or list(written[0]) != FIELDNAMES:
            raise ValueError("Written CSV failed header/row-count verification")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    print(f"Wrote {len(plans)} plans to {target}")
    if trace_output is not None:
        write_scored_traces(plans, requests, trace_output)
        print(f"Wrote per-case traces to {trace_output}")
    return len(plans)


def main():
    parser = argparse.ArgumentParser(description="Create deterministic campaign budget recommendations.")
    parser.add_argument("--data-dir", help="Directory containing the request CSV, campaign_briefs/, and SQLite files.")
    parser.add_argument("--input", help="Request CSV path (defaults to marketing_requests.csv under --data-dir).")
    parser.add_argument("--output", default=str(ROOT / "output.csv"))
    parser.add_argument("--trace-output", help="Optional JSONL path for one decision trace per request.")
    args = parser.parse_args()
    run(args.input, args.output, args.data_dir, args.trace_output)


if __name__ == "__main__": main()
