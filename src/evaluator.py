"""Independent structural and evidence-constraint evaluator for output.csv."""
import argparse
import csv
import json
import math
import re
from collections import Counter
from pathlib import Path

from main import FIELDNAMES, ROOT, load_requests
from tools import get_dataset_dir, query, set_dataset_dir


def evaluate(request_path, output_path, report_path=None, sample_reference=None, data_dir=None):
    if data_dir is not None:
        set_dataset_dir(data_dir)
    requests = load_requests(request_path)
    with open(output_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f); rows = list(reader); header = reader.fieldnames
    verdicts = []
    byid = {r["case_id"]: r for r in requests}
    known_sources = set(byid)
    known_sources.update(r["campaign_id"] for r in requests)
    source_dates = {}
    all_deliveries = query("delivery_report.sqlite", "SELECT * FROM delivery_report")
    all_outcomes = query("outcome_reports.sqlite", "SELECT * FROM outcome_reports")
    all_secondaries = query("secondary_reports.sqlite", "SELECT * FROM secondary_reports")
    all_ab_tests = query("ab_tests.sqlite", "SELECT * FROM ab_tests")
    outcomes_by_delivery = {}
    secondaries_by_delivery = {}
    for item in all_outcomes: outcomes_by_delivery.setdefault(item["delivery_id"], []).append(item)
    for item in all_secondaries: secondaries_by_delivery.setdefault(item["delivery_id"], []).append(item)
    for db, table, col in (("case_scopes.sqlite","case_scopes","scope_id"),("ads.sqlite","ads","ad_id"),("delivery_report.sqlite","delivery_report","delivery_id"),("outcome_reports.sqlite","outcome_reports","report_id"),("secondary_reports.sqlite","secondary_reports","report_id"),("ad_limits.sqlite","ad_limits","limit_id"),("ab_tests.sqlite","ab_tests","comparison_id"),("video_segment_metrics.sqlite","video_segment_metrics","segment_report_id")):
        known_sources.update(x[col] for x in query(db, f"SELECT DISTINCT {col} FROM {table}") if x[col])
    for db, table, col, dates in (("delivery_report.sqlite","delivery_report","delivery_id",("delivery_date",)),("outcome_reports.sqlite","outcome_reports","report_id",("reported_on",)),("secondary_reports.sqlite","secondary_reports","report_id",("reported_on",)),("ad_limits.sqlite","ad_limits","limit_id",("effective_on","reported_on")),("ab_tests.sqlite","ab_tests","comparison_id",("reported_on",)),("video_segment_metrics.sqlite","video_segment_metrics","segment_report_id",("reported_on",))):
        for x in query(db, f"SELECT * FROM {table}"):
            source_dates[x[col]] = max((x[d] or "" for d in dates))
    ids = [x.get("case_id") for x in rows]
    good = header == FIELDNAMES and len(rows) == len(requests) and Counter(ids) == Counter(byid.keys())
    for p in rows:
        cid = p.get("case_id"); req = byid.get(cid)
        errors = []
        if not req: errors.append("unknown case_id"); req = {"budget_usd": 0, "as_of": "", "campaign_id": "", "objective": ""}
        try:
            parsed = {k: json.loads(p[k]) for k in FIELDNAMES if k.endswith("_json")}
            for k, val in parsed.items():
                if not isinstance(val, list) or any(not isinstance(x, dict) for x in val): errors.append(f"{k} is not an array of objects")
        except Exception as e:
            errors.append(f"invalid JSON: {e}"); parsed = {}
        allocs = parsed.get("allocations_json", [])
        scopes = {x["scope_id"]: x for x in query("case_scopes.sqlite", "SELECT * FROM case_scopes WHERE case_id=?", (cid,))} if req.get("as_of") else {}
        # Validate the documented object shapes, including non-allocation fields.
        for m in parsed.get("decision_metrics_json", []):
            if not isinstance(m, dict):
                errors.append("decision metric is not an object"); continue
            scope = m.get("scope")
            if not isinstance(scope, dict) or not scope.get("scope_id"):
                errors.append("decision metric has no scope_id")
            elif scope["scope_id"] not in scopes:
                errors.append(f"decision metric references a scope outside this case: {scope['scope_id']}")
            pm = m.get("primary") if isinstance(m.get("primary"), dict) else {}
            sm = m.get("secondary") if isinstance(m.get("secondary"), dict) else {}
            if req and pm.get("name") != req.get("objective"): errors.append("primary metric name does not match request objective")
            if req and (sm.get("name") != req.get("secondary_metric") or sm.get("operator") != req.get("secondary_operator")):
                errors.append("secondary metric name/operator does not match request")
            if req and sm.get("limit") is not None and abs(float(sm["limit"]) - float(req["secondary_limit_pct"])) > .001:
                errors.append("secondary metric limit does not match request")
            for label in ("primary", "secondary"):
                metric = m.get(label)
                if not isinstance(metric, dict):
                    errors.append(f"decision metric has no {label} object"); continue
                for field in ("name", "value", "unit", "status"):
                    if field not in metric: errors.append(f"{label} metric missing {field}")
                if not isinstance(metric.get("name"), str) or not metric.get("name", "").strip(): errors.append(f"{label} metric has empty name")
                if not isinstance(metric.get("unit"), str) or not metric.get("unit", "").strip(): errors.append(f"{label} metric has empty unit")
                if metric.get("value") is not None and (isinstance(metric.get("value"), bool) or not isinstance(metric.get("value"), (int, float)) or not math.isfinite(metric["value"])): errors.append(f"{label} metric value is not a finite number or null")
        # Independently rebuild every ad/scope metric from delivery and report rows
        # available by the request cutoff. This catches future leakage and arithmetic drift.
        metric_rows = parsed.get("decision_metrics_json", [])
        if req and isinstance(metric_rows, list):
            campaign_ads = {x["ad_id"] for x in query("ads.sqlite", "SELECT ad_id FROM ads WHERE campaign_id=? AND ad_source='campaign'", (req.get("campaign_id", ""),))}
            eligible_scopes = {sid for sid, scope_row in scopes.items() if scope_row.get("eligible") == 1}
            relevant = [d for d in all_deliveries if d["scope_id"] in eligible_scopes and d["ad_id"] in campaign_ads and d["delivery_date"] <= req["as_of"]]
            groups = {}
            for d in relevant: groups.setdefault((d["ad_id"], d["scope_id"]), []).append(d)
            actual_groups = {(m.get("ad_variant_id"), m.get("scope", {}).get("scope_id")) for m in metric_rows if isinstance(m, dict) and isinstance(m.get("scope"), dict)}
            if actual_groups != set(groups): errors.append("decision metric ad/scope coverage does not match eligible delivered campaign ads by cutoff")
            unit_match = re.findall(r"(ad_\d+)\s*(?:is|at|:)?\s*\$([0-9]+(?:\.[0-9]+)?)\s*(?:per|/)", req.get("question", ""), re.I)
            signed_values = {ad: float(value) for ad, value in unit_match if ad in campaign_ads}
            for value, ad in re.findall(r"\$([0-9]+(?:\.[0-9]+)?)\s+per\s+[^,.]+?\s+for\s+(ad_\d+)", req.get("question", ""), re.I):
                if ad in campaign_ads: signed_values[ad] = float(value)
            for m in metric_rows:
                if not isinstance(m, dict) or not isinstance(m.get("scope"), dict): continue
                ds = groups.get((m.get("ad_variant_id"), m["scope"].get("scope_id")), [])
                if not ds: continue
                spend = sum(float(d["spend_usd"] or 0) for d in ds)
                out_count = 0.0; out_complete = True; pending_primary = False
                sec_n = 0.0; sec_d = 0.0; sec_complete = True; pending_secondary = False
                for d in ds:
                    ors = [x for x in outcomes_by_delivery.get(d["delivery_id"], []) if x["event"] == req["success_event"] and x["reported_on"] <= req["as_of"]]
                    o = max(ors, key=lambda x: (x.get("reported_on") or "", x.get("report_id") or "")) if ors else None
                    if o is None or o["count"] is None or (o.get("settles_on") and o["settles_on"] > req["as_of"]):
                        out_complete = False; pending_primary = pending_primary or bool(o and o["count"] is None)
                    else: out_count += float(o["count"])
                    srs = [x for x in secondaries_by_delivery.get(d["delivery_id"], []) if x["metric"] == req["secondary_metric"] and x["reported_on"] <= req["as_of"]]
                    s = max(srs, key=lambda x: (x.get("reported_on") or "", x.get("report_id") or "")) if srs else None
                    if s is None or s["numerator"] is None or s["denominator"] in (None, 0) or (s.get("settles_on") and s["settles_on"] > req["as_of"]):
                        sec_complete = False; pending_secondary = pending_secondary or bool(s and s["numerator"] is None)
                    else: sec_n += float(s["numerator"]); sec_d += float(s["denominator"])
                obj = req["objective"]; expected_primary = None
                if obj == "cost_per_outcome" and out_complete and out_count > 0 and spend > 0: expected_primary = spend / out_count
                elif obj == "net_value" and out_complete and out_count > 0 and spend > 0:
                    raw_unit = req.get("outcome_value_usd")
                    unit_value = signed_values.get(m.get("ad_variant_id"), float(raw_unit) if raw_unit not in (None, "") else 0.0)
                    incentive = float(req.get("incentive_cost_usd") or 0)
                    expected_primary = out_count * (unit_value - incentive) - spend
                elif obj == "max_confirmed_outcomes" and out_complete: expected_primary = out_count
                expected_pstatus = "confirmed" if out_complete and expected_primary is not None else ("pending" if pending_primary else "unavailable")
                pmetric = m.get("primary") if isinstance(m.get("primary"), dict) else {}
                if pmetric.get("status") != expected_pstatus: errors.append(f"primary status disagrees with cutoff-filtered reports for {m.get('ad_variant_id')}/{m.get('scope',{}).get('scope_id')}")
                expected_svalue = 100.0 * sec_n / sec_d if sec_complete and sec_d else None
                expected_sstatus = "confirmed" if expected_svalue is not None else ("pending" if pending_secondary else "unavailable")
                smetric = m.get("secondary") if isinstance(m.get("secondary"), dict) else {}
                if smetric.get("status") != expected_sstatus: errors.append(f"secondary status disagrees with cutoff-filtered reports for {m.get('ad_variant_id')}/{m.get('scope',{}).get('scope_id')}")
                for label, got, expected in (("primary", pmetric.get("value"), expected_primary), ("secondary", smetric.get("value"), expected_svalue)):
                    if (got is None) != (expected is None) or (got is not None and expected is not None and abs(float(got) - round(expected, 4)) > .00011): errors.append(f"{label} value disagrees with source calculation for {m.get('ad_variant_id')}/{m.get('scope',{}).get('scope_id')}")
        for rec in parsed.get("creative_recommendations_json", []):
            if not isinstance(rec, dict): continue
            for field in ("element", "proposed_change"):
                if not isinstance(rec.get(field), str) or not rec[field].strip(): errors.append(f"creative recommendation missing/empty {field}")
            if rec.get("ad_variant_id") is not None and not isinstance(rec.get("ad_variant_id"), str): errors.append("creative recommendation ad_variant_id must be a string or null")
            if rec.get("reference") is not None and not isinstance(rec.get("reference"), str): errors.append("creative recommendation reference must be a string or null")
            if rec.get("source_id") and rec["source_id"] not in {x.get("source_id") for x in parsed.get("evidence_refs_json", []) if isinstance(x, dict)}: errors.append("creative recommendation source is absent from evidence_refs_json")
        for comp in parsed.get("comparisons_json", []):
            if not isinstance(comp, dict): continue
            status = comp.get("status")
            if status not in ("analyzed", "proposed"): errors.append("comparison has invalid status")
            for field in ("arms", "varied", "held_fixed"):
                value = comp.get(field)
                if not isinstance(value, list) or not value or any(not isinstance(v, str) or not v.strip() for v in value): errors.append(f"comparison {field} must be a nonempty list of strings")
            if status == "analyzed" and (not comp.get("comparison_id") or not isinstance(comp.get("finding"), str) or not comp.get("finding", "").strip()): errors.append("analyzed comparison missing ID or finding")
            if status == "analyzed" and comp.get("comparison_id") not in {x.get("source_id") for x in parsed.get("evidence_refs_json", []) if isinstance(x, dict)}: errors.append("analyzed comparison source is absent from evidence_refs_json")
            if status == "proposed":
                if comp.get("comparison_id") is not None: errors.append("proposed comparison must have null comparison_id")
                if not isinstance(comp.get("decision_rule"), str) or not comp.get("decision_rule", "").strip(): errors.append("proposed comparison missing decision_rule")
                for field in ("estimated_cost_usd", "available_for_test_usd"):
                    val = comp.get(field)
                    if val is not None and (isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0): errors.append(f"proposed comparison has invalid {field}")
                if comp.get("fits_budget") is not None and not isinstance(comp["fits_budget"], bool): errors.append("proposed comparison fits_budget must be boolean")
                if comp.get("estimated_cost_usd") is not None and comp.get("available_for_test_usd") is not None and comp.get("fits_budget") is not None:
                    expected_fit = comp["estimated_cost_usd"] <= comp["available_for_test_usd"] + .01
                    if comp["fits_budget"] is not expected_fit: errors.append("proposed comparison fits_budget disagrees with cost and available budget")
        for ref in parsed.get("evidence_refs_json", []):
            if not isinstance(ref, dict) or not isinstance(ref.get("source_id"), str) or not ref.get("source_id", "").strip() or not isinstance(ref.get("detail"), str) or not ref.get("detail", "").strip(): errors.append("evidence reference missing source_id or supporting detail")
        seen = set(); total = 0.0
        caps = Counter(); ads = {a["ad_id"]: a for a in query("ads.sqlite", "SELECT * FROM ads WHERE campaign_id=? AND ad_source='campaign'", (req.get("campaign_id", ""),))} if req.get("campaign_id") else {}
        for a in allocs if isinstance(allocs, list) else []:
            try:
                aid, sid = a["ad_variant_id"], a["scope"]["scope_id"]; amount = float(a["allocation_usd"])
                key = (aid, sid)
                if key in seen: errors.append(f"duplicate allocation {aid}/{sid}")
                seen.add(key); total += amount; caps[sid] += amount
                if amount <= 0: errors.append(f"nonpositive allocation {key}")
                if sid not in scopes or scopes[sid]["eligible"] != 1: errors.append(f"ineligible scope {sid}")
                if aid not in ads: errors.append(f"ad {aid} is not a campaign ad")
                applicable = query("ad_limits.sqlite", "SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND effective_on<=? AND reported_on<=? ORDER BY effective_on DESC,reported_on DESC", (sid, aid, req["as_of"], req["as_of"])) if req.get("as_of") else []
                if applicable and applicable[0]["max_spend_usd"] is not None and amount > float(applicable[0]["max_spend_usd"]) + .01:
                    errors.append(f"ad spend cap exceeded for {aid}/{sid}")
                if applicable and applicable[0]["remaining_capacity"] is not None:
                    ds = query("delivery_report.sqlite", "SELECT * FROM delivery_report WHERE scope_id=? AND ad_id=? AND delivery_date<=?", (sid, aid, req["as_of"]))
                    outcomes=[]
                    for d in ds:
                        rs=query("outcome_reports.sqlite", "SELECT * FROM outcome_reports WHERE delivery_id=? AND event=? AND reported_on<=? ORDER BY reported_on DESC", (d["delivery_id"], req["success_event"], req["as_of"]))
                        if rs and rs[0]["count"] is not None and (not rs[0]["settles_on"] or rs[0]["settles_on"]<=req["as_of"]): outcomes.append((d,float(d["spend_usd"] or 0),float(rs[0]["count"])))
                    spend=sum(x[1] for x in outcomes); count=sum(x[2] for x in outcomes)
                    if count and amount > float(applicable[0]["remaining_capacity"]) * spend / count + .01: errors.append(f"ad fulfillment capacity exceeded for {aid}/{sid}")
                if applicable:
                    fixed=re.search(r"(?i)indivisible booking[^$]*\$([0-9]+(?:\.[0-9]+)?) total", applicable[0]["reason"] or "")
                    if fixed and ("no partial placement" in (applicable[0]["reason"] or "").lower() or "full block price" in (applicable[0]["reason"] or "").lower()) and abs(amount-float(fixed.group(1)))>.01:
                        errors.append(f"indivisible booking amount mismatch for {aid}/{sid}")
                matching = [m for m in parsed.get("decision_metrics_json", []) if isinstance(m, dict) and m.get("ad_variant_id") == aid and isinstance(m.get("scope"), dict) and m["scope"].get("scope_id") == sid]
                if not matching:
                    errors.append(f"allocation {aid}/{sid} has no supporting decision metric")
                elif not any(m.get("primary", {}).get("status") == "confirmed" and m.get("primary", {}).get("value") is not None and m.get("secondary", {}).get("status") == "confirmed" and m.get("secondary", {}).get("meets_limit") is True and m.get("placement_eligible") is not False for m in matching if isinstance(m.get("primary"), dict) and isinstance(m.get("secondary"), dict)):
                    errors.append(f"allocation {aid}/{sid} lacks confirmed qualifying primary and passing secondary evidence")
                if any(m.get("placement_eligible") is False for m in matching):
                    errors.append(f"allocation {aid}/{sid} conflicts with a signed placement clearance")
            except Exception as e: errors.append(f"invalid allocation: {e}")
        left = float(p.get("unallocated_budget_usd") or 0)
        budget = float(req.get("budget_usd") or 0)
        if abs(total + left - budget) > .02 or left < -.01: errors.append("budget reconciliation failed")
        for sid, amount in caps.items():
            if sid in scopes and amount > float(scopes[sid]["max_spend_usd"] or 0) + .01: errors.append(f"scope cap exceeded: {sid}")
        # Verify evidence references resolve to supplied records or scoped entities.
        refids = {x.get("source_id") for x in parsed.get("evidence_refs_json", []) if isinstance(x, dict)}
        if allocs and not refids: errors.append("funded plan has no evidence references")
        unknown = sorted(x for x in refids if x and x not in known_sources)
        if unknown: errors.append(f"unresolvable evidence references: {', '.join(unknown[:5])}")
        future_refs = sorted(x for x in refids if x in source_dates and source_dates[x] and source_dates[x] > req.get("as_of", ""))
        if future_refs: errors.append(f"evidence references post-cutoff records: {', '.join(future_refs[:5])}")
        if req:
            relevant_delivery_ids = {d["delivery_id"] for d in all_deliveries if d["scope_id"] in scopes and scopes[d["scope_id"]].get("eligible") == 1 and d["ad_id"] in campaign_ads and d["delivery_date"] <= req["as_of"]}
            expected_tests = [x for x in all_ab_tests if x["delivery_id"] in relevant_delivery_ids and x["reported_on"] <= req["as_of"]]
            expected_test_ids = {x["comparison_id"] for x in expected_tests}
            analyzed = {x.get("comparison_id"): x for x in parsed.get("comparisons_json", []) if isinstance(x, dict) and x.get("status") == "analyzed"}
            if set(analyzed) != expected_test_ids: errors.append("completed comparison coverage does not match relevant cutoff-valid test records")
            for test_id, comp in analyzed.items():
                source_rows = [x for x in expected_tests if x["comparison_id"] == test_id]
                expected_arms = {x["arm_id"] for x in source_rows}
                if set(comp.get("arms", [])) != expected_arms: errors.append(f"comparison arms disagree with source records: {test_id}")
                if list(dict.fromkeys(x["changed_element"] for x in source_rows)) != comp.get("varied"): errors.append(f"comparison varied field disagrees with source records: {test_id}")
                if list(dict.fromkeys(x["held_fixed"] for x in source_rows)) != comp.get("held_fixed"): errors.append(f"comparison held_fixed field disagrees with source records: {test_id}")
        # Required metric shape and secondary operator/value semantics.
        for m in parsed.get("decision_metrics_json", []):
            if not isinstance(m, dict): continue
            for field in ("ad_variant_id", "scope", "primary", "secondary"):
                if field not in m: errors.append(f"metric missing {field}"); break
            s = m.get("secondary", {})
            pmetric=m.get("primary", {})
            if pmetric.get("status") not in ("confirmed","pending","unavailable","partial_window","projected"): errors.append("invalid primary metric status")
            if s.get("status") not in ("confirmed","pending","unavailable","partial_window","projected"): errors.append("invalid secondary metric status")
            if s.get("status") in ("pending", "unavailable") and s.get("meets_limit") is not None: errors.append("unknown secondary result treated as pass/fail")
            if s.get("status") == "confirmed" and s.get("value") is None: errors.append("confirmed secondary has null value")
            if s.get("status") == "confirmed" and s.get("value") is not None and s.get("operator") in ("<=",">="):
                expected = s["value"] <= s["limit"] if s["operator"]=="<=" else s["value"] >= s["limit"]
                if s.get("meets_limit") is not expected: errors.append("secondary meets_limit disagrees with its value and operator")
            if s.get("status") == "confirmed" and s.get("operator") not in ("<=", ">="): errors.append("confirmed secondary has invalid operator")
            if s.get("status") == "confirmed" and (s.get("limit") is None or s.get("meets_limit") not in (True, False)): errors.append("confirmed secondary lacks limit result")
            if pmetric.get("status") == "confirmed" and pmetric.get("value") is None: errors.append("confirmed primary has null value")
        if not p.get("rationale", "").strip(): errors.append("empty rationale")
        verdicts.append((cid, errors))
    if len(ids) != len(set(ids)): good = False
    overall_errors = [] if good else [f"CSV header/coverage mismatch: header={header==FIELDNAMES}, rows={len(rows)}/{len(requests)}, unique={len(set(ids))}"]
    overall_errors.extend(f"{cid}: {', '.join(err)}" for cid, err in verdicts if err)
    reference_note = ""
    if sample_reference and Path(sample_reference).exists() and Path(request_path).resolve() == (get_dataset_dir() / "sample_marketing_requests.csv").resolve():
        with open(sample_reference, newline="", encoding="utf-8") as f: reference = list(csv.DictReader(f))
        actual = {r.get("case_id"): r for r in rows}; ref = {r["case_id"]: r for r in reference}
        shared = set(actual) & set(ref)
        def norm_alloc(raw):
            vals = json.loads(raw)
            return sorted((x["ad_variant_id"], x["scope"]["scope_id"], round(float(x["allocation_usd"]), 2)) for x in vals)
        exact_alloc = sum(norm_alloc(actual[c]["allocations_json"]) == norm_alloc(ref[c]["allocations_json"]) for c in shared)
        reference_note = f"\n\nWorked-plan comparison: {len(shared)}/{len(ref)} sample cases matched; allocations matched after order-independent normalization in {exact_alloc}/{len(shared)}. This is descriptive, not an answer-key override."
    details = []
    for c, errors in verdicts:
        row = next((x for x in rows if x.get("case_id") == c), {})
        parsed = {}
        try:
            parsed = {k: json.loads(row[k]) for k in FIELDNAMES if k.endswith("_json")}
        except Exception: pass
        allocations = parsed.get("allocations_json", [])
        placements = ", ".join(f"{a.get('ad_variant_id')}@{a.get('scope',{}).get('scope_id')}=${a.get('allocation_usd')}" for a in allocations) or "no spend; budget held"
        metrics = parsed.get("decision_metrics_json", [])
        refs = parsed.get("evidence_refs_json", [])
        rationale = row.get("rationale", "").strip()
        reason = f"{placements}; {len(metrics)} decision metric records; {len(refs)} evidence references. {rationale}"
        details.append(f"- {c}: {'PASS' if not errors else 'FAIL — ' + '; '.join(errors)} Reason and steps: {reason}")
    report = "# Evaluation\n\n" + f"Requests: {len(requests)}; output rows: {len(rows)}; structural header and coverage: {'PASS' if good else 'FAIL'}.\n\n" + f"Cases with no evaluator errors: {sum(not e for _,e in verdicts)}/{len(verdicts)}.\n\n" + ("## Errors\n\n" + "\n".join(f"- {x}" for x in overall_errors) if overall_errors else "All CSV/JSON shape, budget and eligibility constraints, cutoff-filtered metric arithmetic/status, completed-comparison linkage, evidence-source linkage, and rationale checks passed.") + reference_note + "\n\n## Per-case verdicts\n\n" + "\n".join(details) + "\n"
    if report_path:
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        with open(report_path, "w", encoding="utf-8", newline="\n") as f: f.write(report)
    print(report)
    return not overall_errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", help="Directory containing the request CSV and source databases.")
    parser.add_argument("--input", help="Request CSV path (defaults to marketing_requests.csv under --data-dir).")
    parser.add_argument("--output", default=str(ROOT / "output.csv"))
    parser.add_argument("--report", default=str(ROOT / "work" / "evaluation.md"))
    parser.add_argument("--sample-reference", help="Optional worked-plan CSV for a sample run.")
    args = parser.parse_args()
    if args.data_dir:
        set_dataset_dir(args.data_dir)
    request_path = args.input or get_dataset_dir() / "marketing_requests.csv"
    sample_reference = args.sample_reference or get_dataset_dir() / "sample_output.csv"
    if "sample" not in Path(request_path).name:
        sample_reference = None
    raise SystemExit(0 if evaluate(request_path, args.output, args.report, sample_reference, args.data_dir) else 1)
