"""Request an advisory judgment using a caller-supplied retrieval score."""

import os
from uuid import uuid4

from warmwinter import WarmWinter


ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def assess_rag(*, retrieval_score, proposal_id):
    return ww.decide(
        domain="rag",
        decision_type="rag_answer",
        stated_confidence=retrieval_score,
        stakes="medium",
        on_ungrounded="abstain",
        idempotency_key=proposal_id,
    )


if __name__ == "__main__":
    decision = assess_rag(retrieval_score=0.83, proposal_id=uuid4().hex)
    print(decision.decision_id, decision.verdict)
