# Limitations

- **Rule based:** Recommendations come from explicit deterministic rules. The project does not use an LLM, machine learning, external APIs, or network services.
- **Data required:** A complete run needs a compatible request CSV, campaign briefs, and the SQLite report files. The public repository includes only a one-case synthetic fixture.
- **Creative inspection:** Known placement clearance checks match a small set of documented creative conditions to catalog media paths. The repository does not include source media, inspect arbitrary images or video, or verify which frames were actually served.
- **Allocator:** Candidate allocation is greedy and deterministic. It honors implemented eligibility and capacity rules but does not prove global optimality for arbitrary budget allocation problems.
- **Comparisons:** Recorded arm data is summarized, but the tool does not run statistical significance tests, confidence intervals, or causal inference. A test design is a recommendation, not evidence that a creative change will work.
- **Evaluator:** The evaluator checks data shape, metric arithmetic and status, allocation constraints, and linkage to source records. It cannot fully judge whether a free-text creative recommendation is useful or whether a natural-language comparison explanation is persuasive.
- **Economic inputs:** Net value depends on contribution values supplied in request text or request fields. Missing or ambiguous economics cannot be inferred reliably.
- **License:** No license is supplied because redistribution rights for challenge-derived code and decision rules have not been confirmed. Confirm ownership and applicable terms before selecting a license.
