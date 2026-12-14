"""Illustrate model routing with an advisory Gate verdict.

The application owns model selection and data policy. Shared reference
backtests describe their original conditions. Evaluate cost and quality on
comparable requests in the intended workload.
"""
import os
from warmwinter import WarmWinter

ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def answer(prompt, *, confidence, cheap_model, big_model, grade):
    """Illustrate a caller-selected fallback and a caller-defined grade.

    This simplified variant grades the returned response against the request
    decision, including on fallback. Track proposal and fallback separately
    in an integration that reports outcomes.
    """
    d = ww.decide(
        domain="compute",
        decision_type="model_route",
        stated_confidence=confidence,   # how sure you are the cheap model suffices
        stakes="medium",
    )
    out = cheap_model(prompt) if d.verdict == "act" else big_model(prompt)
    ww.outcome(d.decision_id, "success" if grade(out) else "failure")
    return out


# SDK callback variant for an application-authorized fallback.
def answer_guarded(prompt, *, confidence, cheap_model, big_model, grade):
    return ww.guard(
        domain="compute", decision_type="model_route", stated_confidence=confidence,
        cheap=lambda: cheap_model(prompt),
        escalate=lambda: big_model(prompt),
        verify=lambda out: grade(out),
    )


if __name__ == "__main__":
    cheap = lambda p: f"[cheap] {p[:40]}"
    big = lambda p: f"[big] {p[:40]}"
    print(answer("summarize this ticket", confidence=0.82,
                 cheap_model=cheap, big_model=big, grade=lambda o: o is not None))
