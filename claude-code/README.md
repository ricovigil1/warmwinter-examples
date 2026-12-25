# Observe Claude Code with Warm Winter

The Claude Code hook observes Gate judgments on configured tool calls. It
emits no permission decisions. Claude Code retains its normal permission flow.

```text
PreToolUse → request an advisory verdict → leave permissions to Claude Code
PostToolUse → report the observed tool result, or leave the decision open for a later report
PostToolUseFailure → report that the tool call failed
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
the `PreToolUse`, `PostToolUse` and `PostToolUseFailure` entries. It stores the
key and mode in Claude Code settings. Project scope stores them in `.claude/settings.local.json` and adds
that file to the project's `.gitignore`. Restart Claude Code afterward.

For manual setup, merge [settings.snippet.json](settings.snippet.json) into
your Claude Code settings, replace the absolute-path placeholders, and set
`WARMWINTER_API_KEY`. Run
`python check_progress.py` with a Gate key to inspect live cell counts, reported
reliability, and shared reference cells. These are diagnostics.

After updating this example, rerun the installer to refresh its managed copy,
or replace your manually copied `ww_claude_code_gate.py` at the configured path.
If you configured the hooks by hand, also add the `PostToolUseFailure` entry
from the snippet. Restart Claude Code. The updated hook ignores `WW_GATE_MODE`, including any stale
`enforce` value. Older copies still use their original behavior.

## Matching results to decisions

Each result is matched to its decision by session and `tool_use_id`, so identical
calls that overlap keep their own decisions. If the hook is installed twice, for
example for your user and in the project, every call is judged twice and each
decision gets its own result. If an event carries no
`tool_use_id`, the hook matches on tool name and input only while a single such
call is open. Otherwise it reports nothing and the decision stays open. That
includes later calls with the same input after one that never reported back.

Claude Code sends a failed call to `PostToolUseFailure`, not `PostToolUse`. An
interrupted call is left open. A call that is denied or cancelled sends neither,
so its decision also stays open.

The pending book is `ww_gate_decisions.json` in the system temporary directory,
with a `.lock` file and a `.open` directory beside it. It holds hashes, decision
IDs, decision types and times, never tool input.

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
