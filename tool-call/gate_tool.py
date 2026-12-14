"""Illustrate routing an advisory verdict through caller-supplied callbacks.

The caller owns tool permissions, argument validation, approvals and outcomes.
The demonstration executes simulated callbacks.
"""
import os
from warmwinter import WarmWinter

ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def guarded_call(name, args, *, agent_confidence, irreversible=False,
                 execute=None, escalate=None):
    """Route a verdict to the supplied execution or review callback."""
    d = ww.decide(
        domain="agent",
        decision_type=f"tool:{name}",
        stated_confidence=agent_confidence,
        stakes="high" if irreversible else "medium",
        on_ungrounded="abstain",   # withhold an ungrounded proposal
    )

    if d.verdict == "act":
        result = execute(name, args)
        ok = result is not None            # illustrative check, not independent evidence
        ww.outcome(d.decision_id, "success" if ok else "failure")
        return result

    # escalate / abstain → don't execute; route to a human (or a safer path)
    return escalate(name, args) if escalate else None


if __name__ == "__main__":
    # Toy demo: both callbacks print simulated actions.
    def execute(name, args): print(f"  executed {name}({args})"); return {"ok": True}
    def escalate(name, args): print(f"  escalated {name}({args}) to a human"); return None

    guarded_call("search_docs", {"q": "refund policy"}, agent_confidence=0.88,
                 irreversible=False, execute=execute, escalate=escalate)
    guarded_call("issue_refund", {"amount": 500}, agent_confidence=0.62,
                 irreversible=True, execute=execute, escalate=escalate)
