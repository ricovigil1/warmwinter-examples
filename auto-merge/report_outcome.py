"""Report a caller-observed result for a completed merge.

Set WARMWINTER_API_KEY, WW_DECISION_ID and WW_OUTCOME from the caller's
execution record and outcome criteria. This legacy script defaults to success
when WW_OUTCOME is unset. Supply a known result explicitly. The server treats
the submission as caller evidence.
"""
import os
from warmwinter import WarmWinter

ww = WarmWinter(api_key=os.environ["WARMWINTER_API_KEY"])

decision_id = os.environ["WW_DECISION_ID"]
outcome = os.environ.get("WW_OUTCOME", "success")

# Legacy request metadata. The server sets the evidence class for this report.
res = ww.outcome(
    decision_id, outcome,
    observed={"signal": "main_ci_after_merge", "label_strength": "strong"},
)
print(f"Warm Winter: reported {outcome} for {decision_id} → {res}")
