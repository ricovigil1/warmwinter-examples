"""Read an advisory verdict for a proposed repository change.

WARMWINTER_API_KEY authenticates the judgment request. CI_CONFIDENCE is the
caller's estimate for this proposal. The caller owns review, approval, and any
merge. The retained auto-merge workflow is outside the public advisory setup.
"""
import os
from warmwinter import WarmWinter

ww = WarmWinter(api_key=os.environ["WARMWINTER_API_KEY"])

# Use an estimate appropriate to the proposed revision and its checks.
confidence = float(os.environ.get("CI_CONFIDENCE", "0.0"))

d = ww.decide(
    domain="agent",
    decision_type="auto_merge",
    stated_confidence=confidence,
    stakes="high",            # merging unsupervised is high-stakes
    on_ungrounded="abstain",  # withhold the proposal when evidence is insufficient
)

print(f"Warm Winter: verdict={d.verdict} cell={d.cell_state} "
      f"calibrated={d.calibrated_confidence} id={d.decision_id}")
for r in d.reasons:
    print(f"  · {r}")

# Emit the advisory verdict and the decision ID for later outcome reporting.
gh_out = os.environ.get("GITHUB_OUTPUT")
if gh_out:
    with open(gh_out, "a") as out:
        out.write(f"verdict={d.verdict}\n")
        out.write(f"decision_id={d.decision_id}\n")
