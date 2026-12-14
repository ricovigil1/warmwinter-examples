"""Illustrate application-owned reply and review callbacks with SDK guard().

The reopen callback is an example caller outcome check. In use, a meaningful
reopen criterion requires a defined observation window and outcome coverage.
"""
import os
from warmwinter import WarmWinter

ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def handle_ticket(ticket, draft, *, confidence, send_reply, route_to_human, reopened):
    """Route a verdict through application-supplied callbacks and a caller check."""
    return ww.guard(
        domain="support",
        decision_type="support_reply",
        stated_confidence=confidence,
        cheap=lambda: send_reply(ticket, draft),    # caller-owned reply callback
        escalate=lambda: route_to_human(ticket),    # caller-owned review callback
        verify=lambda _: not reopened(ticket),       # demo check supplied by the caller
    )


if __name__ == "__main__":
    out = handle_ticket(
        ticket={"id": 42}, draft="Here's how to reset your password…",
        confidence=0.74,
        send_reply=lambda t, d: print("  auto-replied to", t["id"]),
        route_to_human=lambda t: print("  routed", t["id"], "to a human"),
        reopened=lambda t: False,
    )
