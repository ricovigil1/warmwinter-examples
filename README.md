# Warm Winter examples

[Warm Winter](https://www.warmwinter.io) provides advisory judgments about proposed
actions. Your application owns permission checks, approvals, and execution.
Treat `act` as a recommendation to consider the original proposal under those
controls. Route `escalate` to authorized review and withhold the proposal on
`abstain`.

![Consult Gate, read its verdict, apply caller policy, report the observed outcome, and review the evidence.](full-cycle.svg)

```bash
pip install warmwinter
npm install warmwinter
```

Mint a Gate key through the signed-in [dashboard](https://www.warmwinter.io/dashboard).

| Example | What it illustrates |
|---|---|
| [Claude Code](claude-code/) | Observe supported tool calls in shadow mode. Claude Code retains its permission flow. |
| [Codex](codex/) | Observe supported local tool calls. Codex retains its sandbox, approvals, and hook trust. |
| [Model routing](model-routing/) | Consult Gate about a model choice under your application's routing and data policies. |
| [RAG](rag/) | Consult Gate about retrieval grounding and withhold an answer when evidence is insufficient. |
| [Tool calls](tool-call/) | Route an advisory verdict to your application's policy or review process. |
| [Support](support/) | Assess a proposed reply and report an outcome under caller-defined criteria. |
| [Repository changes](auto-merge/) | Read a merge proposal's advisory verdict and understand the limits of caller-reported CI evidence. |

Ordinary outcome submissions are caller evidence. Gate records CI results and
health checks submitted through `/api/v1/gate/outcome/by-ref`,
with `label_strength=weak` and `source_class=self_reported`. A commit SHA
associates the report with a decision. Independent CI evidence requires an
authenticated protected observer and server-side qualification for the relevant
revision and decision.

A `verified` cell describes the service's assessment of evidence for a decision
type. Its inputs can include weak or legacy evidence. Cell state, calibration,
elapsed time, and reported outcomes confer no execution authority. Shared
reference backtests describe the reference data and conditions.

See the [SDK contract](https://github.com/ricovigil1/warmwinter-sdk#readme),
[SDK recipes](https://github.com/ricovigil1/warmwinter-sdk/blob/main/RECIPES.md),
and [developer contract](https://www.warmwinter.io/developers). For consultation,
check the authenticated capability lookup and the installed SDK release for
availability. Observation and consultation have separate grant requirements.
