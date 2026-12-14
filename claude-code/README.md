# Observe Claude Code with Warm Winter

The Claude Code hook observes Gate judgments on configured tool calls. It
emits no permission decisions. Claude Code retains its normal permission flow.

```text
PreToolUse → request an advisory verdict → leave permissions to Claude Code
PostToolUse → report the observed tool result, or leave the decision open for a later report
```

A missing key or unavailable Gate leaves Claude Code's permission flow in place.
A `verified` cell is an evidence state that can reflect weak or legacy evidence.
Cell state, elapsed time, calibration and outcomes confer no execution authority.

## Setup

```bash
pip install warmwinter
python init.py --device
# Or use a Gate key from the dashboard:
python init.py --key ww_your_key
```

Add `--scope project` for one repository or `--dry-run` to preview the
installer's changes. The installer copies the hook to a stable location and adds
the `PreToolUse` and `PostToolUse` entries. It stores the key and mode in Claude
Code settings. Project scope stores them in `.claude/settings.local.json` and adds
that file to the project's `.gitignore`. Restart Claude Code afterward.

For manual setup, merge [settings.snippet.json](settings.snippet.json) into
your Claude Code settings, replace the absolute-path placeholders, and set
`WARMWINTER_API_KEY`. Run
`python check_progress.py` with a Gate key to inspect live cell counts, reported
reliability, and shared reference cells. These are diagnostics.

After updating this example, rerun the installer to refresh its managed copy,
or replace your manually copied `ww_claude_code_gate.py` at the configured path.
Restart Claude Code. The updated hook ignores `WW_GATE_MODE`, including any stale
`enforce` value. Older copies still use their original behavior.

## Outcome evidence

The hook reports tool exits as weak self-reports. An exit result describes what
the tool reported about its immediate execution. For `git_push`, `pr_merge`
and `deploy`, the hook leaves the decision open for a later result. The
following helpers submit caller evidence by commit SHA and decision type.

- [CI outcome workflow](strong_label_ci.yml) reports a completed push CI result.
  Its workflow identifier retains the historical name.
- [Merge check](verify_and_label.py) reports the exit result of a check provided
  by the caller.
- [Deploy health check](deploy_health_label.py) polls for the target revision and
  reports the health result.

The server records these reports as `weak` and `self_reported`. A SHA and decision
type associate the report with the relevant decision. Independent CI evidence
requires a separately authenticated protected observer and server-side
qualification.

The hook sends coarse example priors based on observable tool features.
Assess calibration on comparable, resolved cases in your own workload.
