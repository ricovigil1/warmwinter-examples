"""Assess a caller-owned tool proposal and return its advisory disposition."""

import os
from uuid import uuid4

from warmwinter import WarmWinter


ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def assess_tool(name, *, confidence, proposal_id, irreversible=False):
    """Use an allowlisted name and an opaque ID supplied by the application."""
    decision = ww.decide(
        domain="agent",
        decision_type=f"tool:{name}",
        stated_confidence=confidence,
        stakes="high" if irreversible else "medium",
        on_ungrounded="abstain",
        idempotency_key=proposal_id,
    )
    if decision.replayed:
        disposition = "reconcile"
    else:
        disposition = {
            "act": "consider_under_caller_policy",
            "escalate": "request_authorized_review",
            "abstain": "withhold",
        }.get(decision.verdict, "hold")
    return {"decision_id": decision.decision_id, "disposition": disposition}


if __name__ == "__main__":
    print(assess_tool("issue_refund", confidence=0.62, proposal_id=uuid4().hex,
                      irreversible=True))
