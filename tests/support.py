import csv
import shutil
import sqlite3
from pathlib import Path


SCHEMAS = {
    "case_scopes.sqlite": """CREATE TABLE case_scopes (
        scope_id TEXT, case_id TEXT, country TEXT, region TEXT, audience TEXT,
        platform TEXT, channel TEXT, device TEXT, os TEXT, language TEXT,
        age_band TEXT, eligible INTEGER, max_spend_usd REAL)""",
    "ads.sqlite": """CREATE TABLE ads (
        ad_id TEXT, campaign_id TEXT, ad_copy TEXT, cta TEXT, media_path TEXT,
        ad_source TEXT, brand TEXT)""",
    "delivery_report.sqlite": """CREATE TABLE delivery_report (
        delivery_id TEXT, scope_id TEXT, delivery_date TEXT, impressions INTEGER,
        clicks INTEGER, interactions INTEGER, video_starts INTEGER,
        spend_usd REAL, ad_id TEXT)""",
    "outcome_reports.sqlite": """CREATE TABLE outcome_reports (
        report_id TEXT, delivery_id TEXT, event TEXT, stage TEXT, count INTEGER,
        reported_on TEXT, settles_on TEXT, measurement_definition TEXT)""",
    "secondary_reports.sqlite": """CREATE TABLE secondary_reports (
        report_id TEXT, delivery_id TEXT, metric TEXT, numerator INTEGER,
        denominator INTEGER, window_days INTEGER, reported_on TEXT, settles_on TEXT)""",
    "ad_limits.sqlite": """CREATE TABLE ad_limits (
        limit_id TEXT, scope_id TEXT, ad_id TEXT, max_spend_usd REAL,
        remaining_capacity INTEGER, effective_on TEXT, reported_on TEXT, reason TEXT)""",
    "ab_tests.sqlite": """CREATE TABLE ab_tests (
        comparison_id TEXT, arm_id TEXT, delivery_id TEXT, assignment_method TEXT,
        changed_element TEXT, held_fixed TEXT, reported_on TEXT)""",
    "video_segment_metrics.sqlite": """CREATE TABLE video_segment_metrics (
        segment_report_id TEXT, delivery_id TEXT, segment_start_ms INTEGER,
        segment_end_ms INTEGER, playbacks_at_start INTEGER, playbacks_at_end INTEGER,
        cta_clicks INTEGER, reported_on TEXT)""",
}


REQUEST_FIELDS = [
    "case_id", "campaign_id", "as_of", "budget_usd", "objective",
    "success_event", "secondary_metric", "secondary_operator",
    "secondary_limit_pct", "question", "outcome_value_usd", "incentive_cost_usd",
]


def create_dataset(root, *, eligible=1, scope_cap=100.0, budget=100.0,
                   objective="cost_per_outcome", outcome_count=10,
                   outcome_reported="2025-04-09", outcome_settles=None,
                   secondary_numerator=1, secondary_denominator=10,
                   secondary_reported="2025-04-09", secondary_settles=None,
                   question="", outcome_value="", incentive_cost="",
                   ad_limit=None, extra_scope=False, duplicate_brief=False):
    """Create a tiny isolated input pack using the public database schema."""
    root = Path(root)
    brief_dir = root / "campaign_briefs"
    if brief_dir.exists():
        shutil.rmtree(brief_dir)
    for name in SCHEMAS:
        (root / name).unlink(missing_ok=True)
    (root / "campaign_briefs").mkdir(parents=True, exist_ok=True)
    brief = "# Demo brief\n\n**Campaign ID** `campaign_demo`\n\nGoal: acquire confirmed demo signups.\n"
    (root / "campaign_briefs" / "demo.md").write_text(brief, encoding="utf-8")
    if duplicate_brief:
        (root / "campaign_briefs" / "duplicate.md").write_text(brief, encoding="utf-8")

    request = {
        "case_id": "case_demo", "campaign_id": "campaign_demo", "as_of": "2025-04-10",
        "budget_usd": budget, "objective": objective, "success_event": "confirmed_signup",
        "secondary_metric": "refund_rate", "secondary_operator": "<=",
        "secondary_limit_pct": 10, "question": question,
        "outcome_value_usd": outcome_value, "incentive_cost_usd": incentive_cost,
    }
    with (root / "marketing_requests.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REQUEST_FIELDS, lineterminator="\n")
        writer.writeheader(); writer.writerow(request)

    for name, schema in SCHEMAS.items():
        con = sqlite3.connect(root / name)
        con.execute(schema)
        if name == "case_scopes.sqlite":
            con.execute("INSERT INTO case_scopes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "scope_demo", "case_demo", "US", "Austin", "new users", "Search",
                "search", "mobile", "web", "en-US", "25-44", eligible, scope_cap))
            if extra_scope:
                con.execute("INSERT INTO case_scopes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    "scope_blocked", "case_demo", "US", "Boston", "new users", "Search",
                    "search", "mobile", "web", "en-US", "25-44", 0, 1000))
        elif name == "ads.sqlite":
            con.execute("INSERT INTO ads VALUES (?,?,?,?,?,?,?)", (
                "ad_01", "campaign_demo", "Start a free product demo today.",
                "Learn More", "", "campaign", "Demo Co"))
        elif name == "delivery_report.sqlite":
            con.execute("INSERT INTO delivery_report VALUES (?,?,?,?,?,?,?,?,?)", (
                "delivery_01", "scope_demo", "2025-04-01", 1000, 40, 55, 0, 50.0, "ad_01"))
            if extra_scope:
                con.execute("INSERT INTO delivery_report VALUES (?,?,?,?,?,?,?,?,?)", (
                    "delivery_blocked", "scope_blocked", "2025-04-01", 2000, 80, 90, 0, 100.0, "ad_01"))
        elif name == "outcome_reports.sqlite":
            con.execute("INSERT INTO outcome_reports VALUES (?,?,?,?,?,?,?,?)", (
                "outcome_01", "delivery_01", "confirmed_signup", "outcome", outcome_count,
                outcome_reported, outcome_settles, "Settled demo signups"))
        elif name == "secondary_reports.sqlite":
            con.execute("INSERT INTO secondary_reports VALUES (?,?,?,?,?,?,?,?)", (
                "secondary_01", "delivery_01", "refund_rate", secondary_numerator,
                secondary_denominator, 7, secondary_reported, secondary_settles))
        elif name == "ad_limits.sqlite" and ad_limit is not None:
            con.execute("INSERT INTO ad_limits VALUES (?,?,?,?,?,?,?,?)", (
                "limit_01", "scope_demo", "ad_01", ad_limit.get("max_spend_usd"),
                ad_limit.get("remaining_capacity"), "2025-04-01", "2025-04-01",
                ad_limit.get("reason", "Signed demo placement clearance.")))
        con.commit(); con.close()
    return root / "marketing_requests.csv"
