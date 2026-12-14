"""Request an advisory judgment for a locally drafted support reply."""

import os
from uuid import uuid4

from warmwinter import WarmWinter


ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def assess_reply(*, confidence, proposal_id):
    return ww.decide(
        domain="support",
        decision_type="support_reply",
        stated_confidence=confidence,
        stakes="medium",
        idempotency_key=proposal_id,
    )


if __name__ == "__main__":
    decision = assess_reply(confidence=0.74, proposal_id=uuid4().hex)
    print(decision.decision_id, decision.verdict)
