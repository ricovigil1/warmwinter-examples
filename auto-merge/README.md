# Advisory judgment for a merge proposal

Use [gate_merge.py](gate_merge.py) to read a Gate verdict for a proposed repository
change. An `act` verdict is an input to the caller's policy for that exact
revision. The caller owns branch protection, required checks, approvals and
executor permissions. Send `escalate` to authorized review and leave the change
unmerged on `abstain`. A changed revision needs a fresh assessment.

[report_outcome.py](report_outcome.py) records a caller report about a completed
merge, for example whether a later check found that the change was reverted.
Set the outcome explicitly because the legacy reporter defaults to success.
The report is caller evidence. Independent CI evidence requires
a separately authenticated protected observer and server-side qualification.

The retained [auto-merge workflow](auto-merge-gate.yml) contains a verdict-driven auto-merge step. It is a legacy implementation outside the public
advisory setup. Use the [SDK repository-change recipe](https://github.com/ricovigil1/warmwinter-sdk/blob/main/RECIPES.md)
for public integration.
