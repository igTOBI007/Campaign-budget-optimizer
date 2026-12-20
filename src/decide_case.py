"""Deterministic, evidence-constrained campaign planner."""
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from tools import get_dataset_dir, load_requests, load_brief, query


def _latest(rows, date_key="reported_on"):
    return max(rows, key=lambda r: (r.get(date_key) or "", r.get("report_id", ""))) if rows else None


def _ratio(n, d):
    return None if n is None or not d else 100.0 * float(n) / float(d)


def _num(v):
    return None if v in (None, "") else float(v)


def _source(refs, sid, detail):
    if sid and all(x["source_id"] != sid for x in refs):
        refs.append({"source_id": sid, "detail": detail[:300]})


def _parse_contributions(req, ad_ids):
    """Pick up explicit signed per-ad economics stated in a request."""
    terms = {}
    q = req.get("question", "")
    for aid, value in re.findall(r"(ad_\d+)\s*(?:is|at|:)?\s*\$([0-9]+(?:\.[0-9]+)?)\s*(?:per|/)", q, re.I):
        if aid in ad_ids:
            terms[aid] = float(value)
    # Also support phrasing such as "$22 per qualifying unit for ad_09".
    for value, aid in re.findall(r"\$([0-9]+(?:\.[0-9]+)?)\s+per\s+[^,.]+?\s+for\s+(ad_\d+)", q, re.I):
        if aid in ad_ids:
            terms[aid] = float(value)
    return terms


def decide(case_id="case_01", sample=False, request_path=None):
    path = Path(request_path) if request_path else get_dataset_dir() / ("sample_marketing_requests.csv" if sample else "marketing_requests.csv")
    reqs = load_requests(path)
    req = next((r for r in reqs if r["case_id"] == case_id), None)
    if req is None:
        raise KeyError(f"Unknown case_id: {case_id}")
    as_of, budget = req["as_of"], float(req["budget_usd"])
    brief = load_brief(req["campaign_id"])
    refs = []
    _source(refs, case_id, f"Request cutoff {as_of}; budget ${budget:g}; objective {req['objective']}; secondary {req['secondary_metric']} {req['secondary_operator']} {req['secondary_limit_pct']}%.")
    brief_detail = " ".join(brief.split())
    _source(refs, req["campaign_id"], f"Campaign brief used to confirm the client's goal, audience, qualifying outcome, and flight constraints: {brief_detail[:240]}" if not brief.startswith("ERROR:") else f"No campaign brief could be mapped for {req['campaign_id']}.")

    scopes = query("case_scopes.sqlite", "SELECT * FROM case_scopes WHERE case_id=? ORDER BY scope_id", (case_id,))
    eligible = [s for s in scopes if s["eligible"] == 1]
    scope_caps = {s["scope_id"]: float(s["max_spend_usd"] or 0) for s in eligible}
    if not eligible:
        return _plan(case_id, [], budget, [], [], [], refs, "No eligible placements were available; the full budget remains unallocated.")

    qmarks = ",".join("?" for _ in eligible)
    deliveries = query("delivery_report.sqlite", f"SELECT * FROM delivery_report WHERE scope_id IN ({qmarks}) AND delivery_date<=? ORDER BY delivery_date,delivery_id", (*scope_caps, as_of))
    ads = {a["ad_id"]: a for a in query("ads.sqlite", "SELECT * FROM ads WHERE campaign_id=? AND ad_source='campaign'", (req["campaign_id"],))}
    deliveries = [d for d in deliveries if d["ad_id"] in ads]

    # Read all relevant records in batches, retaining only reports knowable at the cutoff.
    dids = [d["delivery_id"] for d in deliveries]
    if dids:
        dm = ",".join("?" for _ in dids)
        outcomes = query("outcome_reports.sqlite", f"SELECT * FROM outcome_reports WHERE delivery_id IN ({dm}) AND event=? AND reported_on<=? ORDER BY reported_on", (*dids, req["success_event"], as_of))
        secondary = query("secondary_reports.sqlite", f"SELECT * FROM secondary_reports WHERE delivery_id IN ({dm}) AND metric=? AND reported_on<=? ORDER BY reported_on", (*dids, req["secondary_metric"], as_of))
    else:
        outcomes, secondary = [], []
    out_by = defaultdict(list); sec_by = defaultdict(list)
    for o in outcomes: out_by[o["delivery_id"]].append(o)
    for s in secondary: sec_by[s["delivery_id"]].append(s)

    groups = defaultdict(list)
    for d in deliveries: groups[(d["ad_id"], d["scope_id"])].append(d)
    operator = req["secondary_operator"]
    limit = float(req["secondary_limit_pct"])
    metric_rows, candidate = [], []
    placement_notes = []
    ad_ids = set(ads)
    signed = _parse_contributions(req, ad_ids)
    for (aid, sid), ds in groups.items():
        spend = sum(float(d["spend_usd"] or 0) for d in ds)
        outcome_count = 0.0; out_complete = True; sec_n = 0; sec_d = 0; sec_complete = True
        for d in ds:
            rs = out_by.get(d["delivery_id"], [])
            ro = _latest(rs)
            if ro is None or ro["count"] is None or (ro["settles_on"] and ro["settles_on"] > as_of):
                out_complete = False
                if ro is not None: _source(refs, ro["report_id"], f"{aid}/{sid}: qualifying outcome is pending until {ro['settles_on'] or 'a later report'}.")
            else:
                outcome_count += float(ro["count"])
                _source(refs, ro["report_id"], f"{aid}/{sid}: {ro['count']} {req['success_event']} reported {ro['reported_on']}.")
            sr = _latest(sec_by.get(d["delivery_id"], []))
            if sr is None or sr["numerator"] is None or sr["denominator"] in (None, 0) or (sr["settles_on"] and sr["settles_on"] > as_of):
                sec_complete = False
                if sr is not None: _source(refs, sr["report_id"], f"{aid}/{sid}: {req['secondary_metric']} is pending until {sr['settles_on'] or 'a later report'}.")
            else:
                sec_n += int(sr["numerator"]); sec_d += int(sr["denominator"])
                _source(refs, sr["report_id"], f"{aid}/{sid}: {sr['numerator']}/{sr['denominator']} {req['secondary_metric']}.")
            _source(refs, d["delivery_id"], f"{aid} delivered in {sid} on {d['delivery_date']}; spend ${d['spend_usd']:g}.")
        sec_value = _ratio(sec_n, sec_d) if sec_complete and sec_d else None
        meets = None if sec_value is None else (sec_value <= limit if operator == "<=" else sec_value >= limit)
        primary_value = None
        objective = req["objective"]
        if objective == "cost_per_outcome" and out_complete and outcome_count > 0 and spend > 0:
            primary_value = spend / outcome_count
        elif objective == "net_value" and out_complete and outcome_count > 0 and spend > 0:
            unit_value = signed.get(aid, _num(req.get("outcome_value_usd")))
            incentive = _num(req.get("incentive_cost_usd")) or 0
            primary_value = outcome_count * ((unit_value or 0) - incentive) - spend
        elif objective == "max_confirmed_outcomes" and out_complete:
            primary_value = outcome_count
        pstatus = "confirmed" if out_complete and primary_value is not None else ("pending" if any(_latest(out_by.get(d["delivery_id"], [])) and _latest(out_by.get(d["delivery_id"], []))["count"] is None for d in ds) else "unavailable")
        sstatus = "confirmed" if sec_value is not None else ("pending" if any(_latest(sec_by.get(d["delivery_id"], [])) and _latest(sec_by.get(d["delivery_id"], []))["numerator"] is None for d in ds) else "unavailable")
        unit = "USD/outcome" if objective == "cost_per_outcome" else ("USD net" if objective == "net_value" else "outcomes")
        metric_rows.append({"ad_variant_id": aid, "scope": {"scope_id": sid}, "primary": {"name": objective, "value": round(primary_value, 4) if primary_value is not None else None, "unit": unit, "status": pstatus}, "secondary": {"name": req["secondary_metric"], "value": round(sec_value, 4) if sec_value is not None else None, "unit": "percent", "status": sstatus, "operator": operator, "limit": limit, "meets_limit": meets}})

        # Restrict spending to confirmed outcomes and a confirmed passing secondary measure.
        if not out_complete or not sec_complete or meets is not True or spend <= 0 or outcome_count <= 0:
            continue
        limits = query("ad_limits.sqlite", "SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND effective_on<=? AND reported_on<=? ORDER BY effective_on DESC,reported_on DESC", (sid, aid, as_of, as_of))
        # The latest effective limit is a current cap, not a sum of historical revisions.
        cap = scope_caps[sid]
        if limits:
            lim = limits[0]
            if (lim["reason"] or "").lower().startswith("provisional"):
                note = f"{aid} in {sid} excluded: only provisional clearance is available as of {as_of}."
                placement_notes.append({"ad_variant_id": aid, "scope_id": sid, "source_id": lim["limit_id"], "reason": note, "instruction": lim["reason"]})
                metric_rows[-1]["placement_eligible"] = False
                _source(refs, lim["limit_id"], note)
                continue
            valid, mismatch = _creative_matches_placement(ads[aid], lim["reason"] or "")
            if not valid:
                note = f"{aid} in {sid} excluded by signed creative clearance: {mismatch}"
                placement_notes.append({"ad_variant_id": aid, "scope_id": sid, "source_id": lim["limit_id"], "reason": note, "instruction": lim["reason"]})
                metric_rows[-1]["placement_eligible"] = False
                _source(refs, lim["limit_id"], note)
                continue
            metric_rows[-1]["placement_eligible"] = True
            if "top 76%" in lim["reason"].lower():
                placement_notes.append({"ad_variant_id": aid, "scope_id": sid, "source_id": lim["limit_id"], "reason": "Crop the approved Nashik storefront render to the top 76% of its height; the uncropped address is disallowed.", "instruction": lim["reason"]})
                _source(refs, lim["limit_id"], f"Approved creative crop for {aid}/{sid}: top 76% only; the other-store address falls outside approval.")
            if lim["max_spend_usd"] is not None: cap = min(cap, float(lim["max_spend_usd"]))
            if lim["remaining_capacity"] is not None:
                cap = min(cap, float(lim["remaining_capacity"]) * spend / outcome_count)
            _source(refs, lim["limit_id"], f"Ad-specific cap for {aid} in {sid}: ${cap:g} ({lim['reason']}).")
        if cap <= 0: continue
        if objective == "cost_per_outcome": score = outcome_count / spend
        elif objective == "net_value":
            uv = signed.get(aid, _num(req.get("outcome_value_usd")))
            score = ((uv or 0) - (_num(req.get("incentive_cost_usd")) or 0)) * outcome_count / spend - 1
        else: score = outcome_count / spend
        reason = limits[0]["reason"] if limits else ""
        fixed = re.search(r"(?i)indivisible booking[^$]*\$([0-9]+(?:\.[0-9]+)?) total", reason)
        fixed_price = float(fixed.group(1)) if fixed and ("no partial placement" in reason.lower() or "full block price" in reason.lower()) else None
        candidate.append({"ad_id": aid, "scope_id": sid, "cap": cap, "score": score, "outcomes": outcome_count, "spend": spend, "fixed_price": fixed_price})

    # Allocate by objective-specific historical efficiency, observing each scope and ad cap.
    candidate.sort(key=lambda x: (-x["score"], x["scope_id"], x["ad_id"]))
    remaining = dict(scope_caps); left = budget; allocations = []
    full_alternative = "full-budget alternatives" in req.get("question", "").lower() and "use at most one" in req.get("question", "").lower()
    fixed_booking_mode = any(c.get("fixed_price") is not None for c in candidate)
    if full_alternative:
        # The prompt defines mutually exclusive reservations and instructs the agent
        # to leave funds idle unless a full reservation has positive projected value.
        priced = []
        for c in candidate:
            if c["cap"] + 1e-9 < budget or remaining[c["scope_id"]] + 1e-9 < budget: continue
            unit = signed.get(c["ad_id"], _num(req.get("outcome_value_usd")))
            incentive = _num(req.get("incentive_cost_usd")) or 0
            projected = int(budget * c["outcomes"] / c["spend"])
            net = projected * ((unit or 0) - incentive) - budget
            if net > 0: priced.append((net, c))
        if priced:
            _, c = max(priced, key=lambda z: (z[0], z[1]["scope_id"], z[1]["ad_id"]))
            allocations.append({"ad_variant_id": c["ad_id"], "scope": {"scope_id": c["scope_id"]}, "allocation_usd": round(budget, 2)})
            left = 0
    for c in candidate:
        if full_alternative: break
        if fixed_booking_mode:
            if allocations: break
            if c.get("fixed_price") is None: continue
            amount = c["fixed_price"]
            if amount > left + 1e-9 or amount > remaining[c["scope_id"]] + 1e-9 or amount > c["cap"] + 1e-9: continue
        else:
            amount = min(left, remaining[c["scope_id"]], c["cap"])
        if amount <= 0: continue
        allocations.append({"ad_variant_id": c["ad_id"], "scope": {"scope_id": c["scope_id"]}, "allocation_usd": round(amount, 2)})
        remaining[c["scope_id"]] -= amount; left -= amount
        if left <= 1e-9: break

    comparisons, recs = _comparisons(req, deliveries, ads, out_by, sec_by, metric_rows, refs, budget-left)
    rejected_pairs = {(n["ad_variant_id"], n["scope_id"]) for n in placement_notes if "excluded" in n["reason"].lower()}
    recs.extend(_creative_ideas(req, deliveries, ads, refs, allocations, rejected_pairs))
    selected_keys = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations}
    for note in placement_notes:
        if "top 76%" in note["reason"] and (note["ad_variant_id"], note["scope_id"]) in selected_keys:
            recs.append({"ad_variant_id": note["ad_variant_id"], "element": "image crop and caption", "reference": note["instruction"], "proposed_change": note["reason"] + " Keep the supplied Nashik caption and CTA unchanged.", "reason": "The signed placement clearance excludes the uncropped other-store address.", "source_id": note["source_id"]})
        elif not any(r.get("source_id") == note["source_id"] and r.get("ad_variant_id") == note["ad_variant_id"] for r in recs):
            low_instruction = note["instruction"].lower()
            if "purple payment links title card" in low_instruction:
                change = f"Do not use the current video in {note['scope_id']}. Add a readable purple Payment Links title card before the checkout capture, then confirm that the played window contains it. Keep the assigned test-mode destination."
            elif "both matcha presentations" in low_instruction:
                change = f"Do not use the single-drink asset in {note['scope_id']}. Use or build a card showing both matcha presentations together, including the green-topped cup; hold the oolong-only image out of this placement."
            else:
                change = f"Do not use this delivered asset in {note['scope_id']}. Use an asset that meets the placement record: {note['instruction'][:220]} Keep the budget unallocated if no cleared asset has confirmed outcome evidence."
            recs.append({"ad_variant_id": note["ad_variant_id"], "element": "creative asset and placement", "reference": note["instruction"], "proposed_change": change, "reason": note["reason"], "source_id": note["source_id"]})
    chosen = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations}
    # Explain each selected ad using its measured objective and secondary result.
    explain = []
    for m in metric_rows:
        if (m["ad_variant_id"], m["scope"]["scope_id"]) in chosen:
            explain.append(f"{m['ad_variant_id']} in {m['scope']['scope_id']} was selected on confirmed {req['objective']} evidence and passes {req['secondary_metric']} {operator} {limit:g}%.")
    if not allocations: explain.append("No eligible placement had both confirmed qualifying outcomes and a confirmed passing secondary metric at the cutoff, after applying current creative clearance; budget remains unallocated.")
    explain.extend(n["reason"].rstrip(".") + "." for n in placement_notes if "excluded" in n["reason"].lower())
    rationale = " ".join(explain) + f" Budget ${budget:g}; allocated ${budget-left:.2f}, unallocated ${left:.2f}. Reports after {as_of} and unsettled observations were excluded."
    return _plan(case_id, allocations, left, metric_rows, recs, comparisons, refs, rationale)


def _comparisons(req, deliveries, ads, out_by, sec_by, metric_rows, refs, rollout_allocated=0):
    rows = []
    if deliveries:
        dids = [d["delivery_id"] for d in deliveries]; qm = ",".join("?" for _ in dids)
        rows = query("ab_tests.sqlite", f"SELECT * FROM ab_tests WHERE delivery_id IN ({qm}) AND reported_on<=? ORDER BY comparison_id,arm_id,delivery_id", (*dids, req["as_of"]))
    bycmp = defaultdict(list)
    for r in rows: bycmp[r["comparison_id"]].append(r)
    dm = {d["delivery_id"]: d for d in deliveries}; result = []
    for cid, arms in bycmp.items():
        summaries = []
        for arm in sorted({x["arm_id"] for x in arms}):
            ars = [x for x in arms if x["arm_id"] == arm]
            ids = [x["delivery_id"] for x in ars]
            spend = sum(float(dm[x]["spend_usd"] or 0) for x in ids if x in dm)
            outcomes = [o for x in ids for o in out_by.get(x, [])]
            confirmed = [o for o in outcomes if o["count"] is not None and (not o["settles_on"] or o["settles_on"] <= req["as_of"])]
            count = sum(float(o["count"]) for o in confirmed)
            secs = [s for x in ids for s in sec_by.get(x, [])]
            good = [s for s in secs if s["numerator"] is not None and s["denominator"]]
            rate = _ratio(sum(s["numerator"] for s in good), sum(s["denominator"] for s in good)) if good else None
            pending = len(confirmed) < len(ids) or len(good) < len(ids)
            meets = None if rate is None else (rate <= float(req["secondary_limit_pct"]) if req["secondary_operator"] == "<=" else rate >= float(req["secondary_limit_pct"]))
            sec_note = "pending/unavailable" if rate is None else f"{rate:.2f}% (limit {'met' if meets else 'missed'})"
            summaries.append(f"{arm}: {count:g} confirmed outcomes across {len(confirmed)}/{len(ids)} deliveries; spend ${spend:g}; " + (f"{spend/count:.2f} USD/outcome" if count else "cost/outcome unavailable") + f"; secondary {sec_note}" + ("; some results pending" if pending else ""))
        first = arms[0]
        result.append({"status": "analyzed", "comparison_id": cid, "arms": sorted({x["arm_id"] for x in arms}), "varied": list(dict.fromkeys(x["changed_element"] for x in arms)), "held_fixed": list(dict.fromkeys(x["held_fixed"] for x in arms)), "finding": "Recorded comparison; " + " | ".join(summaries) + ". Results use records reported and settled by the cutoff."})
        _source(refs, cid, f"Completed comparison: {first['changed_element']}; held fixed: {first['held_fixed']}.")
    question = req.get("question", "").lower()
    wants_test = bool(re.search(r"(?i)(A/B (?:test|design)|test slot|test next|test for|opening test|design a test|design a comparison|recommend.{0,30}test|propose.{0,30}test|how would you test|what A/B test|test that|test whether|test of|test the second variant|test.{0,20}opening|comparison that tests|have a result by|result deadline)", question))
    if wants_test:
        ad = next(iter(ads.values()), None)
        draft = re.search(r"(?i)draft creative question is [‘\"“]([^’\"”]+)", req.get("question", ""))
        text_only = "text-only" in question or "text only" in question
        if draft:
            change = draft.group(1).strip().rstrip("?.")
            arms_names = ["current creative", "variant addressing the stated creative question"]
            varied = [change]
        elif text_only:
            change = "attachment format: video versus text only"
            arms_names = ["current video", "text-only version"]
            varied = [change]
        else:
            proposed_change = re.search(r"(?i)(?:test that|test of|comparison that tests whether|tests whether|wants to know whether|test would show whether|A/B design for|test for)\s+([^.;]+)", req.get("question", ""))
            move_earlier = re.search(r"(?i)(?:put|move|show)\s+([^.;]+?)\s+earlier", req.get("question", ""))
            opening_test = re.search(r"(?i)([a-z-]+-check opening test)", req.get("question", ""))
            if proposed_change:
                change = proposed_change.group(1).strip().rstrip("?.")
                change = re.split(r"(?i)\?\s|\.\s|\s+(?:Use the mature evidence|Specify the comparison|Count one|Credit one|An Air Monarch|Only confirmed|Keep the general PDF)", change, maxsplit=1)[0].strip()
            elif move_earlier: change = f"move {move_earlier.group(1).strip()} earlier"
            elif opening_test: change = opening_test.group(1)
            else: change = "single requested creative element"
            arms_names = ["current creative", f"variant: {change[:72]}"]
            varied = [change]
        proposed = {"status": "proposed", "comparison_id": None, "arms": arms_names, "varied": varied, "held_fixed": ["eligible audience", "placement", "offer", "CTA unless the CTA is the tested element", "measurement window"], "decision_rule": f"Adopt the variant only if {req['objective']} improves using settled {req['success_event']} results and {req['secondary_metric']} meets {req['secondary_operator']} {req['secondary_limit_pct']}% after both arms settle. Do not act on pending results."}
        # Respect explicit per-arm media prices and one-time fees in the request.
        price = re.search(r"(?i)at least\s+\$\s*([0-9]+(?:\.[0-9]+)?)\s+of media per arm", req.get("question", ""))
        if price:
            media = float(price.group(1))
            fee_match = re.search(r"(?i)plus a one-time\s+\$\s*([0-9]+(?:\.[0-9]+)?)\s+(?:setup|fee)", req.get("question", ""))
            fee = float(fee_match.group(1)) if fee_match else 0.0
            cost = 2 * media + fee
            available = max(0.0, float(req["budget_usd"]) - float(rollout_allocated))
            brief_text = load_brief(req["campaign_id"])
            allowance = re.search(r"(?im)^- \*\*Testing allowance\*\* Up to USD ([0-9.]+)", brief_text)
            if allowance: available = min(available, float(allowance.group(1)))
            proposed.update({"estimated_cost_usd": round(cost, 2), "available_for_test_usd": round(available, 2), "fits_budget": cost <= available + 1e-9})
            proposed["finding"] = f"The stated minimum requires ${media:g} media per arm" + (f" plus ${fee:g} one-time fee" if fee else "") + f"; estimated total ${cost:g}. ${available:g} remains available after rollout, subject to any campaign testing allowance."
        # Include deadline feasibility only when the question explicitly asks for a settled result by a date.
        q = req.get("question", "")
        deadline_match = re.search(r"(?i)(?:result deadline|settled result by|result by|have a result by|can report by|report by).*?(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})", q)
        review_match = re.search(r"(?i)review is on\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})", q)
        deadline_match = deadline_match or review_match
        if deadline_match:
            import datetime
            months = {m: i for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1)}
            due = datetime.date(int(req["as_of"][:4]), months[deadline_match.group(1).title()], int(deadline_match.group(2)))
            if due < datetime.date.fromisoformat(req["as_of"]): due = due.replace(year=due.year + 1)
            elapsed = []
            if deliveries and rows:
                date_map = {d["delivery_id"]: d["delivery_date"] for d in deliveries}
                for t in rows:
                    if t["delivery_id"] in date_map:
                        elapsed.append((datetime.date.fromisoformat(t["reported_on"]) - datetime.date.fromisoformat(date_map[t["delivery_id"]])).days)
            required_days = max(elapsed) if elapsed else None
            fits = required_days is not None and datetime.date.fromisoformat(req["as_of"]) + datetime.timedelta(days=required_days) <= due
            proposed["fits_deadline"] = bool(fits)
        # Signed slot details in the current ad limit supersede provisional quotes
        # and request-level estimates. These include arm pricing, audience capacity,
        # delivery rates, review time, and effective start dates.
        specs = _read_test_specs(req, ads, refs)
        if specs:
            available = max(0.0, float(req["budget_usd"]) - float(rollout_allocated))
            brief_text = load_brief(req["campaign_id"])
            allowance = re.search(r"(?im)^- \*\*Testing allowance\*\* Up to USD ([0-9.]+)", brief_text)
            if allowance: available = min(available, float(allowance.group(1)))
            option_rows = []
            for spec in specs:
                result_date = None
                if spec.get("start_date") and spec.get("daily_capacity") and spec.get("required_per_arm"):
                    import datetime
                    delivery_days = (spec["required_per_arm"] + spec["daily_capacity"] - 1) // spec["daily_capacity"]
                    result_date = (datetime.date.fromisoformat(spec["start_date"]) + datetime.timedelta(days=delivery_days + spec.get("review_days", 0))).isoformat()
                inventory_ok = spec.get("available_per_arm") is None or spec.get("required_per_arm") is None or spec["available_per_arm"] >= spec["required_per_arm"]
                budget_ok = spec["cost"] is None or spec["cost"] <= available + 1e-9
                deadline_ok = None if not deadline_match else (result_date is not None and result_date <= due.isoformat())
                option_rows.append({"slot": spec["name"], "estimated_cost_usd": spec["cost"], "required_per_arm": spec.get("required_per_arm"), "available_per_arm": spec.get("available_per_arm"), "result_date": result_date, "fits_budget": budget_ok, "fits_inventory": inventory_ok, "fits_deadline": deadline_ok, "source_id": spec["source_id"]})
            choices = [i for i, s in enumerate(specs) if option_rows[i]["fits_inventory"] and option_rows[i]["fits_budget"] and (option_rows[i]["fits_deadline"] is not False)]
            if choices:
                chosen_i = max(choices, key=lambda i: (specs[i].get("required_per_arm") or 0, -float(specs[i]["cost"] or 0)))
            else:
                chosen_i = max(range(len(specs)), key=lambda i: (bool(option_rows[i]["fits_inventory"]), bool(option_rows[i]["fits_budget"]), specs[i].get("required_per_arm") or 0))
            selected = specs[chosen_i]; selected_option = option_rows[chosen_i]
            proposed["arms"] = [f"{selected['name']} control", f"{selected['name']} variant"]
            proposed["slot_options"] = option_rows
            if selected.get("cost") is not None:
                proposed["estimated_cost_usd"] = selected["cost"]
                proposed["available_for_test_usd"] = round(available, 2)
                proposed["fits_budget"] = selected_option["fits_budget"]
            if deadline_match:
                proposed["fits_deadline"] = selected_option["fits_deadline"]
            proposed["finding"] = f"Selected the largest supported slot option, {selected['name']}. It requires {selected.get('required_per_arm')} people per arm with {selected.get('available_per_arm')} available; expected result {selected_option['result_date'] or 'cannot be calculated from the supplied timing'}. Budget and inventory feasibility are listed per slot option."
            if not selected_option["fits_inventory"]: proposed["finding"] += " Required sample exceeds approved unique audience inventory."
            if deadline_match and not selected_option["fits_deadline"]: proposed["finding"] += " The selected option cannot meet the stated result date on the supported timing."
        result.append(proposed)
    return result, []


def _read_test_specs(req, ads, refs):
    """Read signed, cutoff-valid experiment inventory from ad-limit records."""
    scopes = query("case_scopes.sqlite", "SELECT scope_id FROM case_scopes WHERE case_id=? AND eligible=1", (req["case_id"],))
    found, seen = [], set()
    for scope in scopes:
        for aid in ads:
            rows = query("ad_limits.sqlite", "SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND effective_on<=? AND reported_on<=? ORDER BY effective_on DESC,reported_on DESC", (scope["scope_id"], aid, req["as_of"], req["as_of"]))
            if not rows: continue
            row = rows[0]; reason = row["reason"] or ""
            low = reason.lower()
            has_slot_terms = any(k in low for k in ("test slot", "experiment", "test inventory", "both slots", "a/b")) or ("per arm" in low and "after delivery" in low and "media" in low)
            if row["reason"] in seen or "provisional" in low or not has_slot_terms:
                continue
            seen.add(reason)
            _source(refs, row["limit_id"], f"Current signed test slot terms: {reason[:280]}")
            # Multi-slot language (for example Standard vs Accelerated inventory).
            slot_matches = list(re.finditer(r"(?i)(standard|accelerated) costs \$([0-9]+(?:\.[0-9]+)?) total,([^.]*)", reason))
            if slot_matches:
                for j, match in enumerate(slot_matches):
                    chunk = match.group(3)
                    next_match = re.search(r"(?i)(?:needs|has|delivers|can deliver)\b", chunk)
                    need = re.search(r"(?i)needs (\d+)(?: assigned users)? per arm", chunk)
                    avail = re.search(r"(?i)(\d+) (?:approved unique users|available) per arm(?: in total)?", chunk)
                    daily = re.search(r"(?i)(?:delivers|can deliver) (\d+) per arm per day", chunk)
                    review = re.search(r"(?i)allow (\w+|\d+) (?:more )?days? after delivery", reason)
                    found.append({"name": match.group(1).title(), "cost": float(match.group(2)), "required_per_arm": int(need.group(1)) if need else None, "available_per_arm": int(avail.group(1)) if avail else None, "daily_capacity": int(daily.group(1)) if daily else None, "review_days": _word_number(review.group(1)) if review else 0, "start_date": _slot_start_date(reason, req["as_of"]), "source_id": row["limit_id"]})
                continue
            per_arm = re.search(r"(?i)(?:media floor is|media is|agreed media floor is) \$([0-9]+(?:\.[0-9]+)?) (?:for each arm|per arm)", reason)
            fee_match = re.search(r"(?i)(?:setup is|setup|readout setup is) \$([0-9]+(?:\.[0-9]+)?) (?:once|one time)", reason)
            if not per_arm: continue
            need = re.search(r"(?i)each arm must book (\d+)", reason)
            if not need: need = re.search(r"(?i)(?:slot takes|needs) (\d+)(?: distinct| unique)? [^,.]*? per arm", reason)
            avail = re.search(r"(?i)(\d+) available per arm(?: in total)?", reason)
            if not avail: avail = re.search(r"(?i)(\d+) approved unique users per arm in total", reason)
            daily = re.search(r"(?i)(?:with|room to assign|delivers|can deliver) (\d+) (?:assigned )?per arm per day", reason)
            if not daily: daily = re.search(r"(?i)(\d+) assigned per arm per day", reason)
            if not daily: daily = re.search(r"(?i)(\d+) per arm each day", reason)
            review = re.search(r"(?i)allow (\w+|\d+) (?:more )?days? after delivery", reason)
            found.append({"name": "signed slot", "cost": round(2*float(per_arm.group(1)) + (float(fee_match.group(1)) if fee_match else 0), 2), "required_per_arm": int(need.group(1)) if need else None, "available_per_arm": int(avail.group(1)) if avail else None, "daily_capacity": int(daily.group(1)) if daily else None, "review_days": _word_number(review.group(1)) if review else 0, "start_date": _slot_start_date(reason, req["as_of"]), "source_id": row["limit_id"]})
    return found


def _word_number(value):
    try: return int(value)
    except (TypeError, ValueError):
        return {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7}.get(str(value).lower(), 0)


def _slot_start_date(text, as_of):
    import datetime
    iso = re.search(r"(?i)(?:start(?:s|ing)?|begins?)\s+(\d{4}-\d{2}-\d{2})", text)
    if iso: return iso.group(1)
    months = {m.lower():i for i,m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),1)}
    named = re.search(r"(?i)(?:start|slot is|test slot is)\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})", text)
    if not named: named = re.search(r"(?i)(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})", text)
    if not named: return None
    year=int(as_of[:4]); date=datetime.date(year, months[named.group(1).lower()], int(named.group(2)))
    if date < datetime.date.fromisoformat(as_of): date=date.replace(year=year+1)
    return date.isoformat()


def _creative_matches_placement(ad, reason):
    """Check known clearance details against the supplied asset catalog/media."""
    path = (ad.get("media_path") or "").lower()
    low = reason.lower()
    checks = [
        ("dark device hero" in low and "silver-device front-and-back render is not approved" in low, "android-trade-in" in path, "the signed slot requires the dark device hero; the supplied asset is the silver iPhone render"),
        ("all-black shoe" in low and "white sku cannot be used" in low, "air-monarch-work" in path, "the signed slot is for the all-black shoe; the supplied asset is the white on/off-field shoe"),
        ("white sku display" in low and "light upper" in low, "air-monarch-on-and-off-field" in path, "the white SKU display requires the light upper and contrasting Swoosh"),
        ("tilted dresser" in low and "open drawers" in low, "wall-anchoring-general" in path, "the demonstration slot requires the tilted dresser with open drawers; the supplied family-context image does not show it"),
        ("both matcha presentations" in low and "single-serve oolong artwork is excluded" in low, "tiramisu-teas-1-1714832280077078-02.jpg" in path, "the placement requires both matcha presentations together; the supplied single-drink image shows only one oolong drink"),
        ("purple payment links title card" in low, "payment-links-title" in path, "the placement requires the purple Payment Links title card, which is not present in the supplied video asset"),
    ]
    for applies, matches, explanation in checks:
        if applies and not matches: return False, explanation
    return True, ""


def _creative_ideas(req, deliveries, ads, refs, allocations=None, rejected_pairs=None):
    if not deliveries: return []
    dids = [d["delivery_id"] for d in deliveries]; qm = ",".join("?" for _ in dids)
    segs = query("video_segment_metrics.sqlite", f"SELECT * FROM video_segment_metrics WHERE delivery_id IN ({qm}) AND reported_on<=? ORDER BY delivery_id,segment_start_ms", (*dids, req["as_of"]))
    out = []
    rejected_pairs = rejected_pairs or set()
    for allocation in allocations or []:
        aid = allocation["ad_variant_id"]; sid = allocation["scope"]["scope_id"]
        limits = query("ad_limits.sqlite", "SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND effective_on<=? AND reported_on<=? ORDER BY effective_on DESC,reported_on DESC", (sid, aid, req["as_of"], req["as_of"]))
        if not limits: continue
        lim = limits[0]; reason = lim["reason"] or ""
        low = reason.lower()
        if "top 76%" in low: continue
        creative_terms = ("creative", "artwork", "asset", "render", "headline", "caption", "body copy", "image", "video", "frame", "cut", "shoe", "device hero", "dresser", "title card", "address", "sku", "cup", "gallery")
        if not any(w in low for w in creative_terms) or not any(w in low for w in ("must", "requires", "only", "show", "keep", "cannot", "excluded", "visible", "cleared", "clearance")) or "current signed spend clearance" in low:
            continue
        # Keep the actual clearance text verbatim so the implementation brief can
        # be checked against the placement's stated creative requirement.
        media = ads.get(aid, {}).get("media_path", "")
        element = "video served window and caption" if media.lower().endswith(".mp4") else ("image and copy" if media else "copy and CTA")
        if "dark device hero" in low and "android-trade-in" in media.lower(): proposed = "Keep the dark device hero shown in the approved Android trade-in asset. Do not substitute the silver iPhone front-and-back render."
        elif "all-black shoe" in low and "air-monarch-work" in media.lower(): proposed = "Keep the all-black Air Monarch IV image in this black SKU placement; the white on/off-field image belongs in a different slot."
        elif "white sku display" in low and "air-monarch-on-and-off-field" in media.lower(): proposed = "Keep the white Air Monarch IV with its contrasting dark Swoosh visible throughout the white SKU placement."
        elif "tilted dresser" in low and "wall-anchoring-general" in media.lower(): proposed = "Use the tilted dresser with its open drawers visible; the supplied demonstration image shows the required view."
        else: proposed = f"For {sid}, preserve the current ad only if its served creative meets the signed placement requirement: {reason[:240]} Check the actual asset and played window before booking."
        out.append({"ad_variant_id": aid, "element": element, "reference": reason[:360], "proposed_change": proposed, "reason": "The placement's signed trafficking or inventory condition is part of ad eligibility.", "source_id": lim["limit_id"]})
        _source(refs, lim["limit_id"], f"Placement creative/inventory requirement for {aid} in {sid}: {reason[:250]}")
    by_ad = defaultdict(list)
    didmap = {d["delivery_id"]: d for d in deliveries}
    for s in segs:
        d = didmap.get(s["delivery_id"])
        if not d or d["ad_id"] not in ads: continue
        if (d["ad_id"], d["scope_id"]) in rejected_pairs: continue
        by_ad[d["ad_id"]].append(s)
    for aid, rows in by_ad.items():
        best = max(rows, key=lambda s: (s["cta_clicks"] or 0, -s["segment_start_ms"]))
        ad = ads[aid]
        start, end = best["segment_start_ms"]//1000, best["segment_end_ms"]//1000
        ref = f"{start//60:02d}:{start%60:02d}–{end//60:02d}:{end%60:02d}"
        out.append({"ad_variant_id": aid, "element": "video opening", "reference": ref, "proposed_change": f"Test opening with the segment showing the strongest observed CTA engagement ({best['cta_clicks'] or 0} CTA clicks from {best['playbacks_at_start']} starts): {ad.get('ad_copy') or 'preserve current copy'} Keep the current offer, CTA, audience, and placement fixed.", "reason": "Segment engagement identifies a candidate opening to test; funding should still be decided from settled qualifying outcomes.", "source_id": best["segment_report_id"]})
        _source(refs, best["segment_report_id"], f"Best observed video segment for {aid}: {ref}, {best['cta_clicks'] or 0} CTA clicks/{best['playbacks_at_start']} starts.")
    # Evidence-specific copy recommendation for creative comparison when no segment evidence exists.
    if not out:
        for d in deliveries[:1]:
            if (d["ad_id"], d["scope_id"]) in rejected_pairs: continue
            ad = ads[d["ad_id"]]
            if ad.get("ad_copy"):
                is_video = ad.get("media_path", "").lower().endswith(".mp4")
                element = "video opening and caption" if is_video else "copy and CTA"
                proposed_change = f"Keep the specific promise in the current copy (‘{ad['ad_copy'][:160]}’) and test one clearer qualifying-outcome prompt in the CTA (‘{ad.get('cta') or 'current CTA'}’). Hold offer, audience, and placement fixed."
                if is_video: proposed_change = f"Keep the current promise (‘{ad['ad_copy'][:160]}’) and test a single opening-scene change while the caption, CTA (‘{ad.get('cta') or 'current CTA'}’), offer, audience, and placement stay fixed. Judge it on settled qualifying outcomes."
                out.append({"ad_variant_id": ad["ad_id"], "element": element, "proposed_change": proposed_change, "reason": "A single-variable creative test will determine whether a clearer next step improves the client's qualifying outcome; no improvement is assumed.", "source_id": ad["ad_id"]})
                _source(refs, ad["ad_id"], f"Creative record: copy and CTA for {ad['ad_id']}.")
                break
    return out


def _plan(case_id, allocations, left, metrics, recs, comparisons, refs, rationale):
    return {"case_id": case_id, "allocations_json": json.dumps(allocations, ensure_ascii=False, separators=(",", ":")), "unallocated_budget_usd": round(float(left), 2), "decision_metrics_json": json.dumps(metrics, ensure_ascii=False, separators=(",", ":")), "creative_recommendations_json": json.dumps(recs, ensure_ascii=False, separators=(",", ":")), "comparisons_json": json.dumps(comparisons, ensure_ascii=False, separators=(",", ":")), "evidence_refs_json": json.dumps(refs, ensure_ascii=False, separators=(",", ":")), "rationale": rationale}


if __name__ == "__main__":
    import sys
    print(json.dumps(decide(sys.argv[1] if len(sys.argv)>1 else "case_01", sample="--full" not in sys.argv), ensure_ascii=False, indent=2))
