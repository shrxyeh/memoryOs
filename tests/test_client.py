import io
import json
import unittest
from http.client import HTTPResponse
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from atlas_agent.client import MemoryAPIError, MemoryClient, _NoRedirect


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = MemoryClient("synthetic-test-key")
        self.client._opener = Mock()

    def respond(self, value):
        self.client._opener.open.return_value = io.BytesIO(json.dumps(value).encode())

    def test_add_preserves_user_evidence_and_request_identity(self):
        self.respond({"job_id": "job-1", "status": "queued"})
        result = self.client.add(
            "atlas-user", "For project Atlas, send status updates as bullet points.",
            idempotency_key="run-1-save", conversation_id="session-1",
        )
        request = self.client._opener.open.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.memoryo.dev/v1/memories/add")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "ApiKey synthetic-test-key")
        self.assertEqual(request.get_header("Idempotency-key"), "run-1-save")
        self.assertEqual(body["external_user_id"], "atlas-user")
        self.assertEqual(body["conversation_id"], "session-1")
        self.assertEqual(body["messages"], [{
            "role": "user",
            "content": "For project Atlas, send status updates as bullet points.",
            "external_turn_id": "run-1-save:0",
            "source_kind": "direct_user_input",
        }])
        self.assertEqual(result["job_id"], "job-1")

    def test_retrieval_keeps_visibility_and_sends_no_previous_transcript(self):
        response = {"data": [], "memory_visibility": {"state": "processing"}}
        self.respond(response)
        self.assertEqual(self.client.retrieve("atlas-user", "Atlas status?"), response)
        request = self.client._opener.open.call_args.args[0]
        self.assertEqual(json.loads(request.data), {
            "external_user_id": "atlas-user", "query": "Atlas status?",
        })

    def test_job_unwraps_data(self):
        self.respond({"data": {"job_id": "job-1", "status": "completed"}})
        self.assertEqual(self.client.job("job-1"), {"job_id": "job-1", "status": "completed"})
        self.assertEqual(self.client._opener.open.call_args.args[0].get_method(), "GET")

    def test_clarification_submits_user_choice_and_unwraps_response(self):
        self.respond({"data": {"resolved": True, "resolution": "B"}})
        result = self.client.answer_clarification("atlas-user", "clarification-1", "B")
        request = self.client._opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.memoryo.dev/v1/memories/clarifications/clarification-1/answer")
        self.assertEqual(json.loads(request.data), {"external_user_id": "atlas-user", "answer": "B"})
        self.assertEqual(result, {"resolved": True, "resolution": "B"})
        with self.assertRaises(ValueError):
            self.client.answer_clarification("atlas-user", "clarification-1", "model-invented-choice")

    def test_source_review_preserves_binding_and_unresolved_restatement(self):
        version = "0123456789abcdef" * 4
        data = {"review_id": "review-1", "resolved": False, "action": "restate", "next_step": "add_memory"}
        self.respond({"data": data})
        self.assertEqual(self.client.answer_source_review("atlas-user", "review-1", version, "restate"), data)
        request = self.client._opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://api.memoryo.dev/v1/memories/source-reviews/review-1/answer")
        self.assertEqual(json.loads(request.data), {
            "external_user_id": "atlas-user", "version": version, "action": "restate",
        })
        self.assertEqual(self.client._opener.open.call_count, 1)

    def test_source_review_rejects_invalid_bindings_before_sending(self):
        for review_id, version, action in (
            ("../review", "a" * 64, "restate"),
            ("review-1", "a" * 63, "restate"),
            ("review-1", "A" * 64, "restate"),
            ("review-1", "g" * 64, "restate"),
            ("review-1", "a" * 64, "apply"),
        ):
            with self.subTest(review_id=review_id, version=version, action=action):
                with self.assertRaises(ValueError):
                    self.client.answer_source_review("atlas-user", review_id, version, action)
        self.client._opener.open.assert_not_called()

    def test_source_review_refusal_does_not_retry_or_choose_another_action(self):
        for status in (404, 409, 422):
            with self.subTest(status=status):
                self.client._opener.open.reset_mock()
                self.client._opener.open.side_effect = HTTPError(
                    "https://api.memoryo.dev", status, "refused", {},
                    io.BytesIO(b'{"error":"synthetic-test-key private detail"}'),
                )
                with self.assertRaises(MemoryAPIError) as caught:
                    self.client.answer_source_review("atlas-user", "review-1", "a" * 64, "restate")
                self.assertEqual(caught.exception.code, f"http_{status}")
                self.assertEqual(caught.exception.status, status)
                self.assertNotIn("synthetic-test-key", str(caught.exception))
                self.assertEqual(self.client._opener.open.call_count, 1)

    def test_http_error_omits_reflected_secret_and_response_body(self):
        self.client._opener.open.side_effect = HTTPError(
            "https://api.memoryo.dev", 401, "synthetic-test-key", {},
            io.BytesIO(b'{"error":"synthetic-test-key private body"}'),
        )
        with self.assertRaises(MemoryAPIError) as caught:
            self.client.retrieve("atlas-user", "Atlas status?")
        self.assertEqual(caught.exception.code, "http_401")
        self.assertEqual(caught.exception.status, 401)
        self.assertNotIn("synthetic-test-key", str(caught.exception))
        self.assertNotIn("private body", str(caught.exception))
        self.assertEqual(self.client._opener.open.call_count, 1)

    def test_timeouts_and_network_errors_are_safe_and_not_retried(self):
        for error, code in (
            (TimeoutError("synthetic-test-key"), "request_timeout"),
            (URLError(TimeoutError("synthetic-test-key")), "request_timeout"),
            (URLError("synthetic-test-key"), "unavailable"),
        ):
            with self.subTest(code=code, error=type(error).__name__):
                self.client._opener.open.reset_mock()
                self.client._opener.open.side_effect = error
                with self.assertRaises(MemoryAPIError) as caught:
                    self.client.add("atlas-user", "a preference", idempotency_key="key", conversation_id="s")
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("synthetic-test-key", str(caught.exception))
                self.assertEqual(self.client._opener.open.call_count, 1)

    def test_invalid_json_and_envelopes_fail_closed(self):
        for raw in (b"not json", b"[]", b"\xff", b'{"data":{}}'):
            with self.subTest(raw=raw):
                self.client._opener.open.return_value = io.BytesIO(raw)
                with self.assertRaises(MemoryAPIError) as caught:
                    self.client.retrieve("atlas-user", "Atlas status?")
                self.assertEqual(caught.exception.code, "invalid_response")

    def test_truncated_http_body_becomes_safe_unavailable_error(self):
        socket = Mock()
        socket.makefile.return_value = io.BytesIO(
            b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"partial":"synthetic-test-key"}'
        )
        response = HTTPResponse(socket)
        response.begin()
        self.client._opener.open.return_value = response
        with self.assertRaises(MemoryAPIError) as caught:
            self.client.retrieve("atlas-user", "Atlas status?")
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertNotIn("synthetic-test-key", str(caught.exception))
        self.assertEqual(self.client._opener.open.call_count, 1)

    def test_redirect_is_refused_instead_of_forwarding_credentials(self):
        request = Request("https://api.memoryo.dev", headers={"Authorization": "ApiKey secret"})
        handler = _NoRedirect()
        self.assertIsNone(handler.redirect_request(request, None, 302, "Found", {}, "https://other.test"))
        with patch("atlas_agent.client.build_opener") as build:
            MemoryClient("synthetic-test-key")
        self.assertIsInstance(build.call_args.args[0], _NoRedirect)

    def test_invalid_base_urls_and_timeouts_are_rejected(self):
        for url in (
            "http://api.memoryo.dev", "https://user:secret@api.memoryo.dev",
            "https://api.memoryo.dev/v1", "https://api.memoryo.dev?key=secret",
            "https://api.memoryo.dev#fragment", "https://api.memoryo.dev:invalid",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                MemoryClient("synthetic-test-key", base_url=url)
        for timeout in (0, -1, float("nan"), float("inf")):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                MemoryClient("synthetic-test-key", timeout=timeout)
        self.assertEqual(MemoryClient("key", "http://127.0.0.1:8000/").base_url, "http://127.0.0.1:8000")
        self.assertEqual(MemoryClient("key", "http://localhost:8000").base_url, "http://localhost:8000")

    def test_failed_job_can_retry_then_complete(self):
        self.client._get_job = Mock(side_effect=[
            {"status": "failed"}, {"status": "processing"}, {"status": "completed", "memories_created": 1},
        ])
        with patch("atlas_agent.client.time.sleep") as sleep:
            result = self.client.wait_for_job("job-1", timeout=10, interval=1)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.client._get_job.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_dead_job_returns_for_caller_to_report_failure(self):
        self.client._get_job = Mock(return_value={"status": "dead"})
        with patch("atlas_agent.client.time.sleep") as sleep:
            self.assertEqual(self.client.wait_for_job("job-1"), {"status": "dead"})
        sleep.assert_not_called()

    def test_poll_deadline_caps_request_and_sleep(self):
        self.client._get_job = Mock(return_value={"status": "processing"})
        with patch("atlas_agent.client.time.monotonic", side_effect=[0, 0, 0.8, 1.0]), \
             patch("atlas_agent.client.time.sleep") as sleep:
            with self.assertRaises(MemoryAPIError) as caught:
                self.client.wait_for_job("job-1", timeout=1, interval=2)
        self.assertEqual(caught.exception.code, "job_timeout")
        self.client._get_job.assert_called_once_with("job-1", 1)
        self.assertAlmostEqual(sleep.call_args.args[0], 0.2)

    def test_request_timeout_at_job_deadline_is_job_timeout(self):
        self.client._get_job = Mock(side_effect=MemoryAPIError("Timed out.", code="request_timeout"))
        with patch("atlas_agent.client.time.monotonic", side_effect=[0, 0, 1]):
            with self.assertRaises(MemoryAPIError) as caught:
                self.client.wait_for_job("job-1", timeout=1)
        self.assertEqual(caught.exception.code, "job_timeout")


if __name__ == "__main__":
    unittest.main()
