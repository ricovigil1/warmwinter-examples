"""Exercise the public recipes through the SDK with inert HTTP responses."""

import io
import json
import os
from pathlib import Path
import runpy
import socket
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent.parent
API = "/api/v1/gate"


class PublicExamplesTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.reply = {"decision_id": "decision-1", "verdict": "act", "cell_state": "verified"}
        self.enterContext(patch.dict(os.environ, {
            "WARMWINTER_API_KEY": "ww_fixture",
            "WARMWINTER_BASE_URL": "https://gate.invalid",
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
            "WW_DECISION_ID": "decision-1",
        }))
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("live connection")))
        self.enterContext(patch("urllib.request.urlopen", side_effect=self.respond))
        self.enterContext(redirect_stdout(io.StringIO()))

    def respond(self, request, *, timeout):
        path = urlsplit(request.full_url).path
        self.assertEqual(request.get_method(), "POST")
        self.assertIn(path, (f"{API}/decide", f"{API}/outcome", f"{API}/outcome/by-ref"))
        self.requests.append((path, json.loads(request.data)))
        reply = self.reply if path.endswith("/decide") else {"outcome": "recorded"}
        return io.BytesIO(json.dumps(reply).encode())

    def assert_advisory_request(self, domain, decision_type, proposal_id):
        self.assertEqual(len(self.requests), 1, self.requests)
        path, request = self.requests.pop()
        self.assertEqual(path, f"{API}/decide")
        self.assertEqual((request["domain"], request["decision_type"]), (domain, decision_type))
        self.assertEqual(request["idempotency_key"], proposal_id)

    def test_tool_acts_are_advisory_and_replays_reconcile(self):
        assess = runpy.run_path(str(ROOT / "tool-call/gate_tool.py"))["assess_tool"]
        cases = (
            ("act", False, "consider_under_caller_policy"),
            ("act", True, "reconcile"),
            ("escalate", False, "request_authorized_review"),
            ("abstain", False, "withhold"),
            ("unknown", False, "hold"),
        )
        for verdict, replayed, disposition in cases:
            with self.subTest(verdict=verdict, replayed=replayed):
                self.reply.update(verdict=verdict, replayed=replayed)
                result = assess("issue_refund", confidence=0.8, proposal_id="proposal-1", irreversible=True)
                self.assertEqual(result, {"decision_id": "decision-1", "disposition": disposition})
                self.assert_advisory_request("agent", "tool:issue_refund", "proposal-1")

    def test_langgraph_tool_only_returns_an_assessment(self):
        with patch.object(sys, "path", [str(ROOT / "tool-call"), *sys.path]):
            create = runpy.run_path(str(ROOT / "tool-call/langgraph_tool.py"))["refund_assessment_tool"]
        assessment_tool = create(confidence=0.8, proposal_id="proposal-2")
        result = assessment_tool.invoke({})
        self.assertEqual(result, {"decision_id": "decision-1", "disposition": "consider_under_caller_policy"})
        self.assert_advisory_request("agent", "tool:issue_refund", "proposal-2")

    def test_model_routing_rag_and_support_return_advice_only(self):
        cases = (
            ("model-routing/gate_route.py", "assess_model_route", "confidence", "compute", "model_route"),
            ("rag/gate_rag.py", "assess_rag", "retrieval_score", "rag", "rag_answer"),
            ("support/gate_support.py", "assess_reply", "confidence", "support", "support_reply"),
        )
        for path, function, score, domain, decision_type in cases:
            with self.subTest(path=path):
                assess = runpy.run_path(str(ROOT / path))[function]
                decision = assess(proposal_id="proposal-3", **{score: 0.8})
                self.assertEqual((decision.decision_id, decision.verdict), ("decision-1", "act"))
                self.assert_advisory_request(domain, decision_type, "proposal-3")

    def test_merge_report_rejects_missing_blank_or_invalid_outcomes(self):
        path = str(ROOT / "auto-merge/report_outcome.py")
        for outcome in (None, "", " \t", "pending", " failure "):
            with self.subTest(outcome=outcome):
                if outcome is None:
                    os.environ.pop("WW_OUTCOME", None)
                else:
                    os.environ["WW_OUTCOME"] = outcome
                with self.assertRaisesRegex(SystemExit, "Set WW_OUTCOME"):
                    runpy.run_path(path, run_name="__main__")
                self.assertEqual(self.requests, [])

    def test_merge_report_preserves_explicit_outcome_decision_id_and_signal(self):
        path = str(ROOT / "auto-merge/report_outcome.py")
        for outcome in ("success", "failure", "abstained", "SUCCESS"):
            with self.subTest(outcome=outcome), patch.dict(os.environ, {"WW_OUTCOME": outcome}):
                runpy.run_path(path, run_name="__main__")
                self.assertEqual(self.requests, [(f"{API}/outcome", {
                    "decision_id": "decision-1",
                    "outcome": outcome,
                    "observed": {"signal": "main_ci_after_merge"},
                })])
                self.requests.clear()

    def test_local_check_reports_success_or_failure_by_commit(self):
        path = str(ROOT / "claude-code/verify_and_label.py")
        sha = "a" * 40
        for exit_code, outcome in ((0, "success"), (3, "failure")):
            with self.subTest(exit_code=exit_code):
                args = [path, "--commit", sha, "--decision-type", "pr_merge", "--",
                        sys.executable, "-I", "-c", f"raise SystemExit({exit_code})"]
                with patch.object(sys, "argv", args), self.assertRaises(SystemExit) as exited:
                    runpy.run_path(path, run_name="__main__")
                self.assertEqual(exited.exception.code, exit_code)
                self.assertEqual(self.requests, [(f"{API}/outcome/by-ref", {
                    "commit_sha": sha,
                    "decision_type": "pr_merge",
                    "outcome": outcome,
                    "observed": {"source": "local_verifier", "verifier": sys.executable,
                                 "exit_code": exit_code},
                })])
                self.requests.clear()


if __name__ == "__main__":
    unittest.main()
