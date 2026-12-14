# Advisory judgment for a merge proposal

Use [gate_merge.py](gate_merge.py) to read a Gate verdict for a proposed repository
change. An `act` verdict is an input to the caller's policy for that exact
revision. The caller owns branch protection, required checks, approvals and
executor permissions. Send `escalate` to authorized review and leave the change
unmerged on `abstain`. A changed revision needs a fresh assessment.

[report_outcome.py](report_outcome.py) reports a known outcome for a merge
proposal. Set `WW_OUTCOME` to `success` or `failure` after evaluating a completed
merge, or `abstained` for a deliberately withheld merge. If the value is missing,
blank, or invalid, the script exits with an error before contacting Gate. Leave
pending or unknown results unreported.

The report is caller evidence. Independent CI evidence requires a separately
authenticated protected observer and server-side qualification.

For integration, use the [SDK repository-change recipe](https://github.com/ricovigil1/warmwinter-sdk/blob/main/RECIPES.md).
