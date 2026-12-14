# Advisory model routing

[gate_route.py](gate_route.py) requests a judgment about whether a lower-cost
model is suitable for a proposal. It submits the caller's confidence and an
opaque proposal ID. Keep the prompt and model inputs local.

Consider the proposed model on `act` under your application's routing and data
policies. Route `escalate` for review and withhold the original proposal on
`abstain`. Any fallback model needs its own authorization and evaluation.
Reconcile a replay with the existing proposal record before considering a model
call.

Evaluate quality and cost on comparable requests in your own workload. A grade
is caller evidence for the response it evaluated. See the
[SDK recipes](https://github.com/ricovigil1/warmwinter-sdk/blob/main/RECIPES.md)
for reporting known outcomes. The demo prints a decision ID and verdict and
requires a Gate key.
