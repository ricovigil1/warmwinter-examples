# Advisory judgment for retrieval grounding

[gate_rag.py](gate_rag.py) asks Gate for a judgment using the caller's retrieval
score and an opaque proposal ID. The application keeps the query and retrieval
results local, and owns answer generation and release.

On `act`, apply your local grounding and response policy before generating an
answer. Route `escalate` for review or more evidence, and withhold the proposed
answer on `abstain`. Reconcile a replay with the saved proposal first.

Report an outcome after an evaluation or correction establishes what happened
for the original proposal. Keep an unknown result pending. The demo prints a
decision ID and verdict and requires a Gate key.
