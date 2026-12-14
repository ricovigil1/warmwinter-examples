# Advisory model routing

Consult Gate about using a lower-cost model for a particular request.
[gate_route.py](gate_route.py) illustrates application-owned routing with
`decide()` and the SDK's callback-based `guard()`. The toy demo uses placeholder
model callbacks and requires a configured Gate key for its decision request.

Consider the proposed lower-cost model on `act` under your application's model and data
policies. Any fallback model needs its own authorization. Evaluate quality and
cost on comparable requests in your own workload. Shared reference backtests
describe their original data and conditions.

In SDK 0.3.1, the guard helper calls the original model callback on act. Apply
caller policy within the callback before invoking a model. A grade is caller
evidence about the evaluated response. Keep the original
proposal's outcome separate from a fallback's result. Use the
[SDK recipes](https://github.com/ricovigil1/warmwinter-sdk/blob/main/RECIPES.md)
for handling independent verdicts and reporting outcomes.
