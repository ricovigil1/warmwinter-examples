# Advisory judgment for support replies

[gate_support.py](gate_support.py) illustrates using the SDK's `guard()` helper
with application-supplied reply and review callbacks. On an act verdict,
the helper calls the reply callback directly. Apply your policy, permission and
approval checks in the callback before sending. With verification enabled in SDK
0.3.1, a completed fallback records the original proposal as abstained. Use `decide()` if
you need separate paths for authorized review and withholding the proposal.

The example uses a reopen check as a caller-defined outcome signal. The absence of
a reopen is meaningful only after a defined observation window and with adequate
coverage. Keep pending results open, and use a separate record for the fallback's
outcome. The toy demo uses placeholder callbacks and requires a Gate key for
its decision request.
