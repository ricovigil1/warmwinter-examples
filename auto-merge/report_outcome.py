"""
Close the loop on an auto-merge decision.

After a gated PR lands, report the result from the workflow that
watches `main` (or on a short delay): if main stayed green and the PR wasn't
reverted, report success. Otherwise, report failure. The server treats this caller
outcome as a weak self-report.

Env:
  WARMWINTER_API_KEY   your gate key
  WW_DECISION_ID       the decision_id emitted by gate_merge.py for this PR
  WW_OUTCOME           "success" or "failure"
"""
import os
from warmwinter import WarmWinter

ww = WarmWinter(api_key=os.environ["WARMWINTER_API_KEY"])

decision_id = os.environ["WW_DECISION_ID"]
outcome = os.environ.get("WW_OUTCOME", "success")

res = ww.outcome(
    decision_id, outcome,
    observed={"signal": "main_ci_after_merge", "label_strength": "weak"},
)
print(f"Warm Winter: reported {outcome} for {decision_id} → {res}")
