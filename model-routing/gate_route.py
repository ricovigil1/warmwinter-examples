"""Request an advisory judgment for a proposed lower-cost model."""

import os
from uuid import uuid4

from warmwinter import WarmWinter


ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def assess_model_route(*, confidence, proposal_id):
    return ww.decide(
        domain="compute",
        decision_type="model_route",
        stated_confidence=confidence,
        stakes="medium",
        idempotency_key=proposal_id,
    )


if __name__ == "__main__":
    decision = assess_model_route(confidence=0.82, proposal_id=uuid4().hex)
    print(decision.decision_id, decision.verdict)
