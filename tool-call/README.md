# Advisory judgment for tool calls

Assess a proposed tool call before your application considers execution. Use
higher stakes for consequential calls such as sending a refund. Validate tool
arguments, permissions and approvals in the caller's executor. This example uses
the replay indicator in SDK 0.3.1.

```python
d = ww.decide(domain="agent", decision_type="tool:issue_refund",
              stated_confidence=confidence, stakes="high",
              on_ungrounded="abstain", idempotency_key=proposal_id)
if d.replayed:
    disposition = "reconcile"
elif d.verdict == "act":
    disposition = "consider_under_caller_policy"
elif d.verdict == "escalate":
    disposition = "request_authorized_review"
elif d.verdict == "abstain":
    disposition = "withhold"
else:
    disposition = "hold"
```

Store the decision ID with the proposal. Report a known outcome only for the
original proposal. A pending result or a successful fallback supplies no success
report for the original action. Ordinary reports are weak caller evidence.

[gate_tool.py](gate_tool.py) illustrates callback routing with simulated tools and
a Gate API request. [langgraph_tool.py](langgraph_tool.py) is a legacy wrapper
that calls the wrapped tool directly and reports success on return. It omits
caller authorization and actual outcome evaluation. Use the
[SDK tool recipe](https://github.com/ricovigil1/warmwinter-sdk/blob/main/RECIPES.md)
for integration.
