"""Legacy LangGraph callback wrapper.

This example invokes the wrapped tool on act and reports success on return.
It omits caller authorization and outcome checks. Use the public SDK tool
recipe to build an advisory integration.
"""
import os
from warmwinter import WarmWinter
from langchain_core.tools import tool, BaseTool

ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def gated(t: BaseTool, *, irreversible: bool = False, confidence: float = 0.7) -> BaseTool:
    """Return a tool that asks Warm Winter before it runs the wrapped tool `t`."""
    @tool(t.name, description=t.description)
    def _wrapped(**kwargs):
        d = ww.decide(
            domain="agent", decision_type=f"tool:{t.name}",
            stated_confidence=confidence,
            stakes="high" if irreversible else "medium",
            on_ungrounded="abstain",
        )
        if d.verdict != "act":
            return (f"[held by the example wrapper: {d.verdict} — "
                    f"refer to caller policy and authorized review]")
        result = t.invoke(kwargs)
        ww.outcome(d.decision_id, "success")   # demo reports success without evaluating the result
        return result
    return _wrapped


# Simulated deletion tool. This function returns a string.
@tool
def delete_account(user_id: str) -> str:
    """Permanently delete a user account."""
    return f"deleted {user_id}"


safe_delete = gated(delete_account, irreversible=True)
