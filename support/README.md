# Advisory judgment for support replies

[gate_support.py](gate_support.py) asks Gate to assess a proposed reply using the
caller’s confidence and an opaque proposal ID. Keep the draft and customer
information local.

On `act`, apply the caller's policy, permissions and approvals before sending.
Route `escalate` to authorized support staff and withhold the reply on
`abstain`. Reconcile a replay with the saved proposal before considering a send.

A reopen check is meaningful after a defined observation window with adequate
coverage. Keep pending results open and track a fallback separately. The
demo prints a decision ID and verdict and requires a Gate key.
