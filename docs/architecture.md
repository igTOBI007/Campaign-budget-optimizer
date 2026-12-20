# Architecture

## System overview

The application is a small deterministic pipeline. It reads requests from CSV, looks up campaign briefs and evidence in local files, creates one plan per request, writes CSV output, and can evaluate the result against the same configured evidence pack.

```mermaid
flowchart TD
    A[Request CSV] --> B[main.py input loader]
    C[Campaign brief Markdown] --> D[decide_case.py planner]
    E[SQLite reports, limits, ads, tests] --> D
    B --> F[agent.py interface]
    F --> D
    D --> G[Plan objects]
    G --> H[Output validation]
    H --> I[CSV writer]
    G --> J[Optional JSONL trace writer]
    I --> K[evaluator.py]
    E --> K
    L[unittest fixtures in temporary directories] --> D
    L --> K
```

## Modules

- `src/agent.py` exposes `CampaignAgent` and the functional `run_case` adapter used by the runner.
- `src/decide_case.py` builds a plan for one request. It groups deliveries by ad and scope, computes the requested primary metric and protected secondary metric, applies eligibility and clearance rules, selects an allocation, and creates comparison and creative recommendations.
- `src/tools.py` reads request CSVs and campaign briefs and executes parameterized SQLite queries. The data directory is configurable with `--data-dir` or `CAMPAIGN_DATA_DIR`.
- `src/main.py` processes each request, validates plan shape and budget reconciliation, and writes output atomically. Optional decision traces use `--trace-output`.
- `src/evaluator.py` checks output coverage and structure, recomputes report metrics using source rows available by the cutoff, checks allocation and cap constraints, resolves evidence references, and compares completed test records with the source design.

## Input processing

`main.py` loads request rows and rejects empty files, missing or blank case IDs, and duplicate case IDs. `tools.py` loads a brief by matching its campaign identifier. Duplicate brief matches raise an error. Each SQLite query uses bound parameters; database names must remain directly inside the configured data directory.

## Campaign analysis

For a request, the planner loads eligible case scopes, campaign ads, and deliveries dated no later than `as_of`. It then retains outcome and secondary reports reported by `as_of`. A report that has not settled by that date cannot qualify spend. Per-ad and per-scope metrics aggregate delivery-level spend and qualifying counts.

## Eligibility and evidence

The planner checks scope eligibility and caps, campaign ad membership, ad-specific spend limits, remaining fulfillment capacity, and the known creative clearance rules. Each metric, recommendation, or comparison cites a source ID when one is available. A placement receives budget only when its primary evidence is confirmed and its secondary metric has a confirmed passing result.

## Budget allocation

Candidates are ordered by objective-specific efficiency. The allocator spends up to the request budget and remaining scope and ad caps. Requests describing mutually exclusive full-budget alternatives or indivisible booking blocks follow their explicit constraints. Unsupported spend remains unallocated.

## Output and evaluation

The runner emits the required CSV columns, with JSON-array columns serialized as one-line JSON. It writes to a temporary file, validates it, then replaces the destination. The evaluator reads the output and source records independently to check structural and budget constraints, metric arithmetic/status, cutoff references, allocation evidence, and completed comparison linkage.
