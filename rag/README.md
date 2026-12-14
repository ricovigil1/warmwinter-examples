# Advisory judgment for retrieval grounding

[gate_rag.py](gate_rag.py) asks Gate for an advisory judgment based on the
caller's retrieval-confidence signal. The example withholds the proposed answer
on non-`act` verdicts. Your application owns the release of an answer and any
fallback or review path.

Report an outcome when an evaluation, correction, or other defined criterion
establishes what happened for the original proposal. An ordinary report is weak
caller evidence. Keep an unknown result pending. The toy demo uses placeholder
retrieval and generation callbacks and requires a Gate key for its decision request.
