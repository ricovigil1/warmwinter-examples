"""Illustrate an advisory Gate verdict on a proposed retrieval-backed answer.

The caller supplies the retrieval signal, answer function and outcome check.
"""
import os
from warmwinter import WarmWinter

ww = WarmWinter(api_key=os.environ.get("WARMWINTER_API_KEY", "ww_..."))


def answer_with_rag(question, *, retrieve, retrieval_score, generate, was_corrected):
    hits = retrieve(question)

    d = ww.decide(
        domain="rag",
        decision_type="rag_answer",
        stated_confidence=retrieval_score(hits),   # your confidence the context supports an answer
        on_ungrounded="abstain",                    # don't guess off the frontier
    )

    if d.verdict != "act":
        return "I don't know that yet."             # withhold the proposed answer

    ans = generate(question, hits)
    # This demo reports the supplied check immediately as caller evidence.
    ww.outcome(d.decision_id, "failure" if was_corrected(ans) else "success")
    return ans


if __name__ == "__main__":
    print(answer_with_rag(
        "what's our refund window?",
        retrieve=lambda q: ["context about refunds"],
        retrieval_score=lambda hits: 0.83,
        generate=lambda q, hits: "30 days.",
        was_corrected=lambda ans: False,
    ))
