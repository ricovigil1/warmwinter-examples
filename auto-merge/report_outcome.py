"""Report a known caller outcome for a merge proposal.

Set WARMWINTER_API_KEY, WW_DECISION_ID and WW_OUTCOME from the caller's
execution record and outcome criteria. Supply success, failure, or abstained
explicitly. Leave a pending or unknown result unreported.
"""
import os
from warmwinter import WarmWinter

outcome = os.environ.get("WW_OUTCOME")
if outcome is None or outcome.lower() not in ("success", "failure", "abstained"):
    raise SystemExit("Set WW_OUTCOME to success, failure, or abstained.")

ww = WarmWinter(api_key=os.environ["WARMWINTER_API_KEY"])
decision_id = os.environ["WW_DECISION_ID"]

res = ww.outcome(
    decision_id, outcome,
    observed={"signal": "main_ci_after_merge"},
)
print(f"Warm Winter: reported {outcome} for {decision_id} → {res}")
