"""Public campaign agent interface consumed by the execution pipeline."""
from typing import Any, Dict

from decide_case import decide


class CampaignAgent:
    """Create one evidence-backed plan for each independent request."""
    def run(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return decide(request["case_id"], request_path=request["_request_file"])


def run_case(request: Dict[str, Any], request_file: str) -> Dict[str, Any]:
    """Functional API for callers that do not want to retain an instance."""
    enriched = dict(request)
    enriched["_request_file"] = str(request_file)
    return CampaignAgent().run(enriched)
