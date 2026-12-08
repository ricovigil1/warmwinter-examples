# Gate a Claude Code agent through Warm Winter

Consult the Warm Winter Gate before Claude Code runs a tool. Start in shadow mode
to observe the Gate's verdicts and report tool outcomes.

## How it works

A `PreToolUse` hook fires before each configured tool call. It asks the Warm Winter
Gate for a verdict. In enforce mode, the hook maps `act | escalate | abstain` to
Claude Code's `allow | ask | ask`.

```
agent wants to run a tool
  → PreToolUse hook → POST /api/v1/gate/decide { decision_type, stakes, ... }
       act      → allow
       escalate → ask     (check with you)
       abstain  → ask     ("no grounded signal here — you decide")
  → tool runs → PostToolUse hook → POST /api/v1/gate/outcome (success/failure)
  → the (domain × decision_type) cell recalibrates
```

At **cold start every cell is ungrounded.** So don't let the gate steer yet — start
in **shadow mode** (the default): the hook *records* every decision and outcome but
emits no permission decision, leaving Claude Code's normal allow/ask flow untouched.
The server treats caller outcomes as weak self-reports. `verified` is a
cell state that can reflect weak or legacy evidence. Cell qualification requires
coverage, calibration, resolution, and freshness. The coverage floor is 30 resolved
outcomes, or 150 for high-stakes decisions. Before enabling `WW_GATE_MODE=enforce`,
check current cell qualification and independently authenticated evidence for the
actions in scope, and confirm execution authority for those actions separately.

## Setup — one command

```bash
pip install warmwinter
python init.py --device                 # approve in your browser — nothing to paste
# or:  python init.py --key ww_your_key  (mint a key at https://www.warmwinter.io)
# add --scope project to gate only this repo; --dry-run to preview; defaults to shadow
```

`--device` starts a keyless flow: it prints a link, you approve it in your logged-in
browser at `/activate`, and the key is minted and handed straight to the installer — no
secret on your clipboard.

`init.py` copies the hook to a stable location, finds your interpreter, merges the
`PreToolUse`/`PostToolUse` hooks into your `.claude/settings.json`, and sets the key +
shadow mode. It's idempotent (safe to re-run) and keeps the key out of git for project
scope. **Restart Claude Code afterward** so it loads the settings, then just code —
inspect cell states and coverage with `python check_progress.py`.

<details><summary>Manual setup (if you'd rather not run the installer)</summary>

1. `pip install warmwinter`; mint a key at `/api/v1/gate/keys`; export `WARMWINTER_API_KEY`.
   (Hosted API `https://api.warmwinter.io`; override with `WARMWINTER_BASE_URL`.)
2. Merge `settings.snippet.json` into your `.claude/settings.json` (fix the path).
3. Leave `WW_GATE_MODE` unset for shadow mode.
</details>

## Honesty notes (read these)

- **Cost:** the gate has no LLM in it — each decision is a cell lookup, so this is
  effectively free against your own deployment. `escalate` = "ask the human", not
  "spend more compute".
- **Fails open:** if the gate is unreachable the hook never blocks or rubber-stamps —
  in `enforce` it returns `ask`; in `shadow` it stays invisible (your normal flow runs).
- **Outcome reports** from `post` capture tool exit for actions such as `file_edit`
  and `shell_cmd`. The hook leaves `git_push`, `pr_merge`, and `deploy` decisions
  open for later reports by commit SHA. The server records all three recipes'
  reports as weak self-reports.
  - For **push CI**, copy the legacy [`strong_label_ci.yml`](strong_label_ci.yml) into
    `.github/workflows/warmwinter-strong-label.yml` and name your CI workflow.
  - For a **merge smoke test**, run [`verify_and_label.py`](verify_and_label.py) with the
    repository's required smoke/build command.
  - For **deploy health**, run [`deploy_health_label.py`](deploy_health_label.py)
    after deploy. By default, it checks that the target commit is live and stable.

  These paths pass `decision_type` as well as the SHA, so push, merge, and deploy
  decisions for one revision stay distinct. The SHA and key identify which decision
  the caller report joins. Strong CI/deploy evidence requires a separately
  authenticated protected observer.
- **Confidence:** the hook cannot read the model's internal confidence. It derives a
  varying prior from observable action features instead of sending one constant for
  every call; real outcomes still recalibrate that prior. A deeper integration can
  supply the agent's own `stated_confidence`.
