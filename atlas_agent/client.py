"""Small REST client for the documented MemoryOS tenant API."""

from __future__ import annotations

import ipaddress
import json
import math
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class MemoryAPIError(Exception):
    """An error safe to include in evidence logs (no response body or credential)."""

    def __init__(self, message: str, *, code: str, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # urllib may forward Authorization to the new host if redirects are allowed.
        return None


def _positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number.")


class MemoryClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.memoryo.dev",
        timeout: float = 5.0,
    ):
        if not api_key or any(char.isspace() for char in api_key):
            raise ValueError("API key must be nonempty and contain no whitespace.")
        _positive(timeout, "timeout")
        try:
            url = urlsplit(base_url)
            host = url.hostname
            url.port  # Reject malformed ports before issuing a request.
            local = host == "localhost"
            if host and not local:
                try:
                    local = ipaddress.ip_address(host).is_loopback
                except ValueError:
                    pass
            valid = (
                bool(host)
                and (url.scheme == "https" or (url.scheme == "http" and local))
                and url.username is None
                and url.password is None
                and not url.query
                and not url.fragment
                and url.path in ("", "/")
            )
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Use an HTTPS API root (HTTP is allowed only for localhost).")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._api_key = api_key
        self._opener = build_opener(_NoRedirect())

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> dict:
        headers = {"Authorization": f"ApiKey {self._api_key}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key is not None:
            if not idempotency_key or any(c.isspace() for c in idempotency_key):
                raise ValueError("Idempotency key must be nonempty and contain no whitespace.")
            headers["Idempotency-Key"] = idempotency_key
        request = Request(
            self.base_url + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers,
            method=method,
        )
        try:
            with self._opener.open(request, timeout=timeout or self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            status = exc.code
            exc.close()
            raise MemoryAPIError(
                f"MemoryOS returned HTTP {status}.", code=f"http_{status}", status=status
            ) from None
        except (TimeoutError, URLError, OSError, HTTPException) as exc:
            reason = exc.reason if isinstance(exc, URLError) else exc
            timed_out = isinstance(reason, TimeoutError)
            raise MemoryAPIError(
                "MemoryOS request timed out." if timed_out else "MemoryOS request failed.",
                code="request_timeout" if timed_out else "unavailable",
            ) from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise MemoryAPIError("MemoryOS returned invalid JSON.", code="invalid_response") from None
        if not isinstance(result, dict):
            raise MemoryAPIError("MemoryOS returned an invalid envelope.", code="invalid_response")
        return result

    def add(
        self,
        owner: str,
        text: str,
        *,
        idempotency_key: str,
        conversation_id: str,
    ) -> dict:
        # Callers persist this request/key before sending; a lost response is not a new write.
        return self._request(
            "POST",
            "/v1/memories/add",
            {
                "external_user_id": owner,
                "conversation_id": conversation_id,
                "messages": [{
                    "role": "user",
                    "content": text,
                    "external_turn_id": idempotency_key + ":0",
                    "source_kind": "direct_user_input",
                }],
            },
            idempotency_key=idempotency_key,
        )

    def retrieve(self, owner: str, query: str) -> dict:
        result = self._request(
            "POST", "/v1/memories/retrieve", {"external_user_id": owner, "query": query}
        )
        if not isinstance(result.get("data"), list):
            raise MemoryAPIError("MemoryOS returned an invalid retrieval.", code="invalid_response")
        return result

    def answer_clarification(self, owner: str, clarification_id: str, answer: str) -> dict:
        """Submit an actual user-selected option, then let the caller retrieve again."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", clarification_id):
            raise ValueError("Invalid clarification ID.")
        if answer not in {"A", "B", "both", "neither"}:
            raise ValueError("Clarification answer must be A, B, both, or neither.")
        result = self._request(
            "POST",
            f"/v1/memories/clarifications/{clarification_id}/answer",
            {"external_user_id": owner, "answer": answer},
        )
        if not isinstance(result.get("data"), dict):
            raise MemoryAPIError("MemoryOS returned an invalid clarification.", code="invalid_response")
        return result["data"]

    def answer_source_review(self, owner: str, review_id: str, version: str, action: str) -> dict:
        """Submit the user's offered action with the displayed card's unchanged version."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", review_id):
            raise ValueError("Invalid source review ID.")
        if not re.fullmatch(r"[0-9a-f]{64}", version):
            raise ValueError("Source review version must be the exact 64-character lowercase hex token.")
        if action not in {"keep_current", "dismiss", "restate"}:
            raise ValueError("Source review action must be keep_current, dismiss, or restate.")
        result = self._request(
            "POST",
            f"/v1/memories/source-reviews/{review_id}/answer",
            {"external_user_id": owner, "version": version, "action": action},
        )
        if not isinstance(result.get("data"), dict):
            raise MemoryAPIError("MemoryOS returned an invalid source review.", code="invalid_response")
        # `restate` normally leaves resolved=false and requests a separate add_memory.
        return result["data"]

    def _get_job(self, job_id: str, timeout: float) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
            raise ValueError("Invalid job ID.")
        result = self._request("GET", f"/v1/memories/jobs/{job_id}", timeout=timeout)
        data = result.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("status"), str):
            raise MemoryAPIError("MemoryOS returned an invalid job.", code="invalid_response")
        return data

    def job(self, job_id: str) -> dict:
        return self._get_job(job_id, self.timeout)

    def wait_for_job(self, job_id: str, *, timeout: float = 120.0, interval: float = 2.0) -> dict:
        """Verification only: a completed job still requires a fresh current read."""
        _positive(timeout, "job timeout")
        _positive(interval, "poll interval")
        deadline = time.monotonic() + timeout
        terminal = {"completed", "dead", "dead_letter", "dead_lettered", "cancelled"}
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                result = self._get_job(job_id, min(self.timeout, remaining))
            except MemoryAPIError as exc:
                if exc.code == "request_timeout" and time.monotonic() >= deadline:
                    break
                raise
            if result["status"] in terminal:
                return result
            # `failed` can mean retry-waiting; do not treat it as terminal.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(interval, remaining))
        raise MemoryAPIError(
            "Job polling timed out; inspect the original job before any new write.",
            code="job_timeout",
        )
