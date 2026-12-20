# Testing and evaluation

## Independent unit tests

Run:

```bash
python -m unittest discover -v
```

The suite uses Python's built-in `unittest` and temporary CSV/SQLite data. Tests assert expected outcomes and values directly rather than treating the evaluator as the test oracle. Coverage includes:

- eligible and ineligible scopes;
- `as_of` filtering and pending reports;
- confirmed zero values and zero denominators;
- cost per outcome and net-value contribution math;
- scope caps, ad caps, and remaining fulfillment capacity;
- signed creative clearance;
- missing and duplicate campaign briefs;
- missing database files and safe database paths;
- malformed and duplicate request CSVs;
- budget reconciliation, duplicate allocations, and JSON output shape;
- evidence-reference resolution;
- completed comparisons and priced proposed tests.

## Evaluator

Run the evaluator against an output produced from the same data directory:

```bash
python src/evaluator.py --output work/output.csv --report work/evaluation.md
```

The evaluator checks CSV coverage and fields, JSON structure, budget arithmetic, placement eligibility and caps, metric names/limits/statuses and values recalculated from cutoff-filtered source reports, evidence references, and completed comparison IDs and design fields. It does not fully automate semantic review of natural-language creative claims.

## Results from preparation

- Independent suite: 25 tests passed against temporary synthetic data.
- Included synthetic demo: 1 request generated and evaluator passed 1/1.
- Original challenge pack, run before removal from this repository: 37/37 sample requests passed; allocations matched the supplied worked output in 37/37 cases. The full 500-request run passed 500/500 evaluator cases.

The original challenge pack is excluded from this repository, so the historical 37- and 500-case results cannot be reproduced from the public files alone. They describe actual local executions against the challenge-provided data, not the included synthetic example.
