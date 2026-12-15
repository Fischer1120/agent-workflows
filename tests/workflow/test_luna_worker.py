"""Offline tests for the bounded Codex app-server worker, including legacy Luna jobs."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".agents/skills/codex-tiered-workflow/scripts"))

import luna_worker


class FakeAppServer:
    def __init__(self, thread_response, events=()):
        self.thread_response = thread_response
        self.events = list(events)
        self.pending = []
        self.calls = []
        self.sent = []
        self.closed = False

    def request(self, method, params, timeout=30):
        self.calls.append((method, params))
        if method == "initialize":
            return {}
        if method == "thread/start":
            return self.thread_response
        if method == "turn/start":
            return {"turn": {"id": "turn-1"}}
        raise AssertionError(f"Unexpected AppServer request: {method}")

    def send(self, message):
        self.sent.append(message)

    def receive(self, deadline):
        if not self.events:
            raise AssertionError("Worker requested an unexpected AppServer event")
        return self.events.pop(0)

    def close(self):
        self.closed = True


class CodexWorkerTests(unittest.TestCase):
    def make_job(self, root, **overrides):
        root = Path(root)
        self.cwd = str(root)
        job = {"backend":"sol", "model":"gpt-6.2-sol", "requested_effort":"xhigh",
               "requested_service_tier":"default", "cwd": str(root), "sandbox": "workspace-write", "timeout": 1}
        job.update(overrides)
        (root / "job.json").write_text(json.dumps(job))
        (root / "brief.txt").write_text("Complete the small task.")
        return job

    def thread_response(self, service_tier):
        return {
            "model": "gpt-6.2-sol",
            "reasoningEffort": "xhigh",
            "serviceTier": service_tier,
            "cwd": self.cwd,
            "sandbox": {"type": "workspaceWrite"},
            "approvalPolicy": "on-request",
            "approvalsReviewer": "user",
            "thread": {"id": "thread-1"},
        }

    def run_with_server(self, job_dir, server):
        with mock.patch.object(luna_worker, "AppServer", return_value=server) as app_server:
            luna_worker.run(Path(job_dir))
        app_server.assert_called_once()
        return app_server.call_args.args

    def read_status(self, job_dir):
        return json.loads((Path(job_dir) / "status.json").read_text())

    def make_review(self, root, **overrides):
        settings = {"backend": "astra", "phase": "review", "sandbox": "read-only",
                    "model": "gpt-6.3-astra", "final_reviewer": "gpt-6.3-astra",
                    "requested_effort": "high", "requested_service_tier": "default"}
        settings.update(overrides)
        return self.make_job(root, **settings)

    def review_response(self, **overrides):
        response = self.thread_response("default")
        response.update(model="gpt-6.3-astra", reasoningEffort="high",
                        sandbox={"type": "readOnly"}, approvalPolicy="never")
        response.update(overrides)
        return response

    def message(self, text, *, thread="thread-1", turn="turn-1", phase="final_answer"):
        return {"method": "item/completed", "params": {
            "threadId": thread, "turnId": turn,
            "item": {"type": "agentMessage", "text": text, "phase": phase}}}

    def completed(self, *, status="completed"):
        return {"method": "turn/completed", "params": {
            "threadId": "thread-1", "turn": {"id": "turn-1", "status": status}}}

    def test_priority_service_tier_fails_before_turn_start(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_job(temp_dir)
            server = FakeAppServer(self.thread_response("priority"))

            self.run_with_server(temp_dir, server)

            status = self.read_status(temp_dir)
            self.assertEqual(status["status"], "failed")
            self.assertEqual(status["effective"]["serviceTier"], "priority")
            self.assertTrue(status["error"])
            self.assertIn("thread/start", [method for method, _ in server.calls])
            self.assertNotIn("turn/start", [method for method, _ in server.calls])
            self.assertTrue(server.closed)

    def test_default_tier_agent_message_and_completed_turn_save_result(self):
        events = [self.message("Task result"), self.completed()]
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_job(temp_dir)
            server = FakeAppServer(self.thread_response("default"), events)

            self.run_with_server(temp_dir, server)

            status = self.read_status(temp_dir)
            self.assertEqual(status["effective"]["model"], "gpt-6.2-sol")
            self.assertEqual(status["effective"]["reasoningEffort"], "xhigh")
            self.assertEqual(status["effective"]["serviceTier"], "default")
            self.assertEqual(status["status"], "completed")
            self.assertEqual(status["turn_status"], "completed")
            self.assertEqual((Path(temp_dir) / "result.txt").read_text(), "Task result\n")
            self.assertIn("turn/start", [method for method, _ in server.calls])

    def test_review_uses_verified_read_only_thread_and_its_active_turn(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_review(temp_dir)
            server = FakeAppServer(self.review_response(), [
                self.message("Wrong thread", thread="thread-2"),
                self.message("Prior turn", turn="prior-turn"),
                self.message("Progress", phase="commentary"),
                self.message("Review passed"),
                self.completed(),
            ])

            self.assertEqual(self.run_with_server(temp_dir, server),
                             (self.cwd, "gpt-6.3-astra", "high", "default"))

            requests = dict(server.calls)
            start = requests["thread/start"]
            self.assertEqual(start["model"], "gpt-6.3-astra")
            self.assertEqual(start["sandbox"], "read-only")
            self.assertEqual(start["serviceTier"], "default")
            self.assertEqual(start["approvalPolicy"], "never")
            self.assertTrue(start["ephemeral"])
            self.assertFalse(start["config"]["features.fast_mode"])
            self.assertFalse(start["config"]["features.multi_agent"])
            self.assertEqual(start["config"]["model_reasoning_effort"], "high")
            self.assertEqual(requests["turn/start"], {
                "threadId": "thread-1",
                "input": [{"type": "text", "text": "Complete the small task."}],
            })
            self.assertEqual(self.read_status(temp_dir)["status"], "completed")
            self.assertEqual((Path(temp_dir) / "result.txt").read_text(), "Review passed\n")

    def test_review_mismatches_fail_before_sending_brief(self):
        for response_field, value in {
            "model": "gpt-6.2-sol",
            "reasoningEffort": "xhigh",
            "serviceTier": "priority",
            "sandbox": {"type": "workspaceWrite"},
            "approvalPolicy": "on-request",
        }.items():
            with self.subTest(response_field=response_field), tempfile.TemporaryDirectory() as temp_dir:
                self.make_review(temp_dir)
                server = FakeAppServer(self.review_response(**{response_field: value}))

                self.run_with_server(temp_dir, server)

                status = self.read_status(temp_dir)
                self.assertEqual(status["status"], "failed")
                self.assertEqual(status["effective"][response_field], value)
                self.assertNotIn("turn/start", dict(server.calls))
                self.assertFalse((Path(temp_dir) / "result.txt").exists())

    def test_sol_review(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            model = "gpt-6.2-sol"
            self.make_review(temp_dir, backend="sol", model=model, final_reviewer=model,
                             requested_effort="xhigh")
            server = FakeAppServer(self.review_response(model=model, reasoningEffort="xhigh"),
                                   [self.message("passed"), self.completed()])
            self.run_with_server(temp_dir, server)
            self.assertEqual(self.read_status(temp_dir)["status"], "completed")

    def test_tampered_review_job_cannot_start_a_writable_worker(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_review(temp_dir, sandbox="workspace-write")
            with mock.patch.object(luna_worker, "AppServer") as app_server:
                luna_worker.run(Path(temp_dir))
            app_server.assert_not_called()
            self.assertEqual(self.read_status(temp_dir)["status"], "failed")

    def test_blank_completed_review_requires_attention(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_review(temp_dir)
            server = FakeAppServer(self.review_response(), [self.message(" \n "), self.completed()])

            self.run_with_server(temp_dir, server)

            status = self.read_status(temp_dir)
            self.assertEqual(status["status"], "needs_attention")
            self.assertEqual(status["turn_status"], "completed")
            self.assertFalse((Path(temp_dir) / "result.txt").exists())

    def test_server_permission_request_needs_attention_without_approval(self):
        permission_request = {
            "id": 42,
            "method": "item/commandExecution/requestApproval",
            "params": {"threadId": "thread-1", "turnId": "turn-1"},
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_job(temp_dir)
            server = FakeAppServer(self.thread_response("default"), [permission_request])

            self.run_with_server(temp_dir, server)

            status = self.read_status(temp_dir)
            self.assertEqual(status["status"], "needs_attention")
            self.assertEqual(status["request_method"], "item/commandExecution/requestApproval")
            self.assertFalse(any("id" in message for message in server.sent))
            self.assertTrue(server.closed)

    def test_broader_sandbox_is_rejected_before_task(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_job(temp_dir)
            response = self.thread_response("default")
            response["sandbox"] = {"type": "dangerFullAccess"}
            server = FakeAppServer(response)
            self.run_with_server(temp_dir, server)
            self.assertEqual(self.read_status(temp_dir)["status"], "failed")
            self.assertNotIn("turn/start", [method for method, _ in server.calls])

    def test_wrong_project_is_rejected_before_task(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self.make_job(temp_dir)
            response = self.thread_response("default")
            response["cwd"] = str(Path(temp_dir).parent)
            server = FakeAppServer(response)
            self.run_with_server(temp_dir, server)
            self.assertEqual(self.read_status(temp_dir)["status"], "failed")
            self.assertNotIn("turn/start", [method for method, _ in server.calls])


if __name__ == "__main__":
    unittest.main()
