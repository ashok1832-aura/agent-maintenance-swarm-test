"""Unit tests for src/utils/metadata_client.py.

No AWS: `boto3.client` is patched where the module looks it up, so `invoke` is a fake that
records what it was called with. `time.sleep` is patched out so the retry paths don't wait the
2s/4s backoff.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.utils.metadata_client import (
    metadata_service_function,
    patch_with_retry,
    post_with_retry,
)

_FUNCTION = "aura-agent-metadata-service"


class _FakePayload:
    """Stands in for the streaming body boto3 returns under 'Payload'."""

    def __init__(self, data: Any) -> None:
        self._data = data if isinstance(data, (bytes, str)) else json.dumps(data)

    def read(self) -> bytes:
        return self._data.encode() if isinstance(self._data, str) else self._data


class _FakeLambda:
    """Returns queued responses in order, and records every invoke kwargs."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def invoke(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        r = self._responses.pop(0) if self._responses else {}
        if isinstance(r, Exception):
            raise r
        return r


def _ok(status: int = 201, body: Any | None = None) -> dict[str, Any]:
    """An invoke result carrying an HTTP-shaped response from the adapter."""
    return {
        "StatusCode": 200,
        "Payload": _FakePayload({"statusCode": status, "body": json.dumps(body or {})}),
    }


def _http(status: int) -> dict[str, Any]:
    return {"StatusCode": 200, "Payload": _FakePayload({"statusCode": status, "body": "{}"})}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.utils.metadata_client.time.sleep", lambda _s: None)


@pytest.fixture(autouse=True)
def _function_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("METADATA_SERVICE_FUNCTION", _FUNCTION)


@pytest.fixture
def lam(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Install a fake Lambda client built from a queue of responses."""

    def _install(responses: list[Any]) -> _FakeLambda:
        fake = _FakeLambda(responses)
        monkeypatch.setattr(
            "src.utils.metadata_client.boto3.client", lambda *a, **k: fake
        )
        return fake

    return _install


class TestMetadataServiceFunction:
    def test_returns_empty_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("METADATA_SERVICE_FUNCTION", raising=False)
        assert metadata_service_function() == ""

    def test_returns_the_name(self) -> None:
        assert metadata_service_function() == _FUNCTION

    def test_rejects_a_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A URL here is the old function-URL config left behind — disable, don't guess."""
        monkeypatch.setenv(
            "METADATA_SERVICE_FUNCTION", "https://abc.lambda-url.us-east-1.on.aws/"
        )
        assert metadata_service_function() == ""


class TestPostWithRetry:
    def test_returns_body_on_success(self, lam: Any) -> None:
        lam([_ok(201, {"agent_id": "a1", "version_id": "v1"})])
        assert post_with_retry("/agents", {"x": 1}) == {"agent_id": "a1", "version_id": "v1"}

    def test_skips_entirely_when_function_unset(
        self, lam: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("METADATA_SERVICE_FUNCTION", raising=False)
        fake = lam([_ok()])
        assert post_with_retry("/agents", {}) is None
        assert fake.calls == []

    def test_sends_an_http_shaped_event(self, lam: Any) -> None:
        """The adapter needs a payload-format-2.0 event, or the service sees no request."""
        fake = lam([_ok(201, {"agent_id": "a1", "version_id": "v1"})])
        post_with_retry("/agents", {"repo_name": "r"})

        assert fake.calls[0]["FunctionName"] == _FUNCTION
        assert fake.calls[0]["InvocationType"] == "RequestResponse"
        event = json.loads(fake.calls[0]["Payload"])
        assert event["version"] == "2.0"
        assert event["rawPath"] == "/agents"
        assert event["requestContext"]["http"]["method"] == "POST"
        # The caller's payload travels as a JSON *string*, exactly as HTTP would deliver it.
        assert json.loads(event["body"]) == {"repo_name": "r"}

    def test_retries_then_succeeds(self, lam: Any) -> None:
        fake = lam([_http(500), _ok(201, {"agent_id": "a1", "version_id": "v1"})])
        assert post_with_retry("/agents", {}) == {"agent_id": "a1", "version_id": "v1"}
        assert len(fake.calls) == 2

    def test_returns_none_after_all_attempts_fail(self, lam: Any) -> None:
        fake = lam([_http(502), _http(502), _http(502)])
        assert post_with_retry("/agents", {}) is None
        assert len(fake.calls) == 3

    def test_returns_none_on_function_error(self, lam: Any) -> None:
        """An unhandled exception still returns invoke 200 — FunctionError is the only signal."""
        fake = lam(
            [
                {
                    "StatusCode": 200,
                    "FunctionError": "Unhandled",
                    "Payload": _FakePayload('{"errorMessage":"boom"}'),
                }
            ]
            * 3
        )
        assert post_with_retry("/agents", {}) is None
        assert len(fake.calls) == 3

    def test_returns_none_on_non_json_body(self, lam: Any) -> None:
        lam([{"StatusCode": 200, "Payload": _FakePayload({"statusCode": 201, "body": "nope"})}])
        assert post_with_retry("/agents", {}) is None

    def test_returns_none_when_invoke_raises(self, lam: Any) -> None:
        fake = lam([RuntimeError("denied")] * 3)
        assert post_with_retry("/agents", {}) is None
        assert len(fake.calls) == 3


class TestPatchWithRetry:
    def test_true_on_success(self, lam: Any) -> None:
        lam([_http(200)])
        assert patch_with_retry("/agents/a1/versions/v1", {"status": "deployed"}) is True

    def test_sends_patch_and_the_path(self, lam: Any) -> None:
        fake = lam([_http(200)])
        patch_with_retry("/agents/a1/versions/v1", {"status": "deployed"})

        event = json.loads(fake.calls[0]["Payload"])
        assert event["requestContext"]["http"]["method"] == "PATCH"
        assert event["rawPath"] == "/agents/a1/versions/v1"

    def test_false_after_all_attempts_fail(self, lam: Any) -> None:
        fake = lam([_http(500)] * 3)
        assert patch_with_retry("/agents/a1/versions/v1", {"status": "failed"}) is False
        assert len(fake.calls) == 3

    def test_retries_then_succeeds(self, lam: Any) -> None:
        fake = lam([_http(503), _http(200)])
        assert patch_with_retry("/agents/a1/versions/v1", {"status": "deployed"}) is True
        assert len(fake.calls) == 2
