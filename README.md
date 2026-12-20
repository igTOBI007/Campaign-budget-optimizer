# Campaign Budget Optimizer

A deterministic Python tool that turns campaign requests and historical performance records into evidence-linked budget recommendations.

The optimizer reviews each request's objective and protected metric, filters reports to its `as_of` date, checks placement eligibility and spend limits, and writes a CSV plan. It can summarize recorded A/B comparisons and propose a follow-up test when the request calls for one.

This is a rule-based application. It does not use an LLM, machine learning, external APIs, network calls, or third-party Python packages.

## Why this project

Campaign teams often have to make spend decisions while reports are incomplete, metrics settle at different times, and placements have their own limits. This project makes those rules explicit and produces a reproducible record of the evidence and budget math behind each recommendation.

## Features

- Uses only evidence reported and settled by each request's cutoff date.
- Distinguishes confirmed, pending, and unavailable metric values. Pending or missing results cannot qualify a placement for spend.
- Supports cost per outcome, net value, and confirmed outcome volume objectives.
- Checks eligible scopes, scope spend caps, ad spend caps, and fulfillment capacity.
- Applies known creative clearance rules before allocating budget.
- Summarizes completed comparisons and proposes tests with decision rules and cost checks when the request supplies those details.
- Writes the documented CSV contract with compact JSON arrays, reconciled budgets, and source references.
- Includes an independent evaluator and standard-library `unittest` suite.

## Quick start

Python 3.8 or newer is required. The included demo data is synthetic and small enough to inspect. No package installation is needed.

```bash
python src/main.py --output work/output.csv
python src/evaluator.py --output work/output.csv --report work/evaluation.md
python -m unittest discover -v
```

The first command reads `examples/data/marketing_requests.csv` and its adjacent brief and SQLite files by default. It writes the generated CSV to the repository root unless `--output` is provided. `work/` is ignored by Git.

To use a permitted data pack of your own:

```bash
python src/main.py \
  --data-dir /path/to/data-pack \
  --input /path/to/data-pack/marketing_requests.csv \
  --output work/output.csv

python src/evaluator.py \
  --data-dir /path/to/data-pack \
  --input /path/to/data-pack/marketing_requests.csv \
  --output work/output.csv \
  --report work/evaluation.md
```

The data directory needs a `campaign_briefs/` folder and the SQLite files listed under [Input data](#input-data). The request CSV can be stored elsewhere when `--input` is supplied. Use `--trace-output work/traces.jsonl` with the runner to write one JSONL decision trace per request.

## Demonstration

[`examples/sample_output.csv`](examples/sample_output.csv) is generated from the included one-request synthetic fixture. It demonstrates the full output shape without exposing challenge data.

| case_id | placement | allocation | unallocated |
| --- | --- | ---: | ---: |
| case_demo | ad_01 in scope_demo | $100.00 | $0.00 |

## How it works

1. Load a request and its campaign brief.
2. Read eligible scopes and delivered campaign ads for those scopes.
3. Filter deliveries and reports by delivery date, report date, and settlement date.
4. Aggregate qualifying outcomes and the protected metric for each ad and scope.
5. Reject placements without confirmed qualifying results, a passing confirmed secondary metric, or valid clearance.
6. Rank remaining candidates by the request's objective and apply scope, ad, and fulfillment caps.
7. Write allocations, unspent budget, metrics, comparisons, recommendations, and evidence references to CSV.

The allocator is deterministic and greedy. It respects implemented constraints but does not claim to find a global mathematical optimum.

## Architecture

See [docs/architecture.md](docs/architecture.md) for module responsibilities and data flow.

```mermaid
flowchart LR
    A[Request CSV] --> B[Input loader]
    C[Campaign briefs] --> D[Campaign planner]
    E[SQLite reports and limits] --> D
    B --> D
    D --> F[CSV output]
    D --> G[Optional JSONL traces]
    F --> H[Independent evaluator]
    E --> H
    I[Unit tests with temporary data] --> D
    I --> H
```

## Technology

- Python 3.8+
- Python standard library: `csv`, `json`, `sqlite3`, `argparse`, `unittest`, and related modules
- SQLite input files and CSV request/output files

## Project layout

```text
src/                  Agent, planner, data access, runner, and evaluator
tests/                Independent unit and integration tests
docs/                 Architecture, testing, and known limitations
examples/data/        One synthetic request, brief, and minimal SQLite fixture
examples/sample_output.csv
requirements.txt      Documents that no third-party dependencies are needed
```

## Input data

The public repository does not include the original challenge data or media. That pack contains challenge-specific records and creative assets, so this repository does not assume redistribution rights.

A full run expects these files in the configured data directory:

```text
marketing_requests.csv
campaign_briefs/*.md
case_scopes.sqlite
ads.sqlite
delivery_report.sqlite
outcome_reports.sqlite
secondary_reports.sqlite
ad_limits.sqlite
ab_tests.sqlite
video_segment_metrics.sqlite
```

The included synthetic fixture uses the same table names and core columns for a single demonstration case. It is for local smoke testing and is not representative of a full campaign archive.

## Testing and evaluation

Run the independent tests with:

```bash
python -m unittest discover -v
```

The tests build temporary CSVs and SQLite databases and check expected values directly. The evaluator reviews output against the configured source data, including JSON structure, case coverage, budget reconciliation, placement constraints, cutoff-filtered metric calculations and statuses, source references, and completed comparison records. These are separate checks; passing the evaluator does not replace unit tests.

See [docs/testing.md](docs/testing.md) for the test inventory and historical challenge-pack results. See [docs/limitations.md](docs/limitations.md) for known limits.

## Design decisions

- Keep the decision path local and deterministic so a run can be repeated with the same data.
- Leave unsupported budget unallocated instead of inferring a pass from pending evidence.
- Query SQLite with parameterized values and fail clearly when a required database is missing.
- Keep the input data directory configurable so the code can run with permitted data packs without embedding original challenge files.
- Use the standard library and avoid a dependency installation step.

## Contribution statement

This project was developed with assistance from OpenAI Codex. The human developer defined the project direction, requirements, and design decisions, reviewed implementation changes, and validated results. The project does not claim that every line was written independently by the human developer.

## License status

No `LICENSE` file is included. Redistribution rights for challenge-derived code and rules have not been confirmed, so this repository does not assume an open-source license. Confirm those rights before adding a license or publishing code that may be covered by challenge terms.

## Publishing to GitHub

Create a new empty repository named `campaign-budget-optimizer` from your GitHub account. Check that it is yours and that it contains no existing work before connecting it. This local checkout intentionally has no challenge remote.

After reviewing the files and license status, add the new remote and push from the checkout:

```bash
git remote add origin https://github.com/<your-account>/campaign-budget-optimizer.git
git status --short
git add .
git commit -m "Prepare campaign budget optimizer portfolio project"
git push -u origin HEAD
```

No GitHub repository is created or changed by this project setup.
