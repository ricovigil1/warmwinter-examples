# Advisory judgment for tool calls

Use [gate_tool.py](gate_tool.py) to assess an allowlisted tool name with an
application-generated proposal ID. Use higher stakes for consequential calls.
Keep tool arguments local.

```python
from gate_tool import assess_tool

assessment = assess_tool("issue_refund", confidence=confidence,
                         proposal_id=proposal_id, irreversible=True)
```

The result contains the decision ID and a disposition. On
`consider_under_caller_policy`, your executor still validates arguments,
permissions and approvals. Route `request_authorized_review` to a reviewer,
withhold on `withhold`, and keep the action pending on `hold`. On `reconcile`,
check the existing proposal and execution record before considering an attempt.

[langgraph_tool.py](langgraph_tool.py) wraps the same assessment in a
LangGraph-compatible tool. Install `langchain-core` for this version and keep
both files together. Create a tool for one proposal using the application's
confidence and proposal ID:

```python
from langgraph_tool import refund_assessment_tool

assessment_tool = refund_assessment_tool(confidence=confidence,
                                         proposal_id=proposal_id)
assessment = assessment_tool.invoke({})
```

Store the decision ID with the proposal. Report a known outcome only for the
original proposal. Keep a pending result open and record a fallback separately.
An ordinary report is caller evidence. See the
[SDK tool recipe](https://github.com/ricovigil1/warmwinter-sdk/blob/main/RECIPES.md).
