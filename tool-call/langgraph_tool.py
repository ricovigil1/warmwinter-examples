"""Expose an advisory assessment for a caller-owned refund proposal."""

from langchain_core.tools import tool

from gate_tool import assess_tool


def refund_assessment_tool(*, confidence, proposal_id):
    """Bind a LangGraph assessment tool to one application-supplied proposal."""

    @tool("assess_refund")
    def assess_refund() -> dict[str, str]:
        """Assess the current refund proposal and return its advisory disposition."""
        return assess_tool("issue_refund", confidence=confidence,
                           proposal_id=proposal_id, irreversible=True)

    return assess_refund
