"""Unit tests for src/utils/metadata_update.py. No network — `patch_with_retry` is patched."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.utils import metadata_update
from src.utils.metadata_update import main, update_status


@pytest.fixture(autouse=True)
def _service_function(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("METADATA_SERVICE_FUNCTION", "aura-agent-metadata-service")


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Capture the endpoint + payload handed to patch_with_retry."""
    seen: dict[str, Any] = {}

    def fake_patch(endpoint: str, payload: dict[str, Any]) -> bool:
        seen["endpoint"] = endpoint
        seen["payload"] = payload
        return True

    monkeypatch.setattr(metadata_update, "patch_with_retry", fake_patch)
    return seen


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


class TestUpdateStatus:
    def test_builds_version_callback_path(self, spy: dict[str, Any]) -> None:
        """A path, not a URL: metadata_client owns the transport and builds the event."""
        update_status("deployed", agent_id="a1", version_id="v1")
        assert spy["endpoint"] == "/agents/a1/versions/v1"

    def test_deployed_payload_carries_resource_and_endpoint(self, spy: dict[str, Any]) -> None:
        update_status(
            "deployed",
            agent_id="a1",
            version_id="v1",
            resource_name="orchestrator",
            endpoint="arn:aws:bedrock:...",
        )
        assert spy["payload"] == {
            "status": "deployed",
            "resource_name": "orchestrator",
            "endpoint": "arn:aws:bedrock:...",
        }

    def test_failed_payload_carries_error_and_detail(self, spy: dict[str, Any]) -> None:
        update_status(
            "failed", agent_id="a1", version_id="v1", error="ValueError", detail="boom"
        )
        assert spy["payload"] == {"status": "failed", "error": "ValueError", "detail": "boom"}

    def test_unknown_status_collapses_to_failed(self, spy: dict[str, Any]) -> None:
        """The service accepts only deployed|failed — in_progress as input is a 422."""
        update_status("in_progress", agent_id="a1", version_id="v1")
        assert spy["payload"]["status"] == "failed"

    def test_returns_false_when_service_function_unset(
        self, monkeypatch: pytest.MonkeyPatch, spy: dict[str, Any]
    ) -> None:
        monkeypatch.delenv("METADATA_SERVICE_FUNCTION", raising=False)
        assert update_status("deployed", agent_id="a1", version_id="v1") is False
        assert spy == {}

    @pytest.mark.parametrize(("agent_id", "version_id"), [("", "v1"), ("a1", ""), ("", "")])
    def test_returns_false_when_ids_missing(
        self, spy: dict[str, Any], agent_id: str, version_id: str
    ) -> None:
        assert update_status("deployed", agent_id=agent_id, version_id=version_id) is False
        assert spy == {}

    def test_returns_false_when_patch_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(metadata_update, "patch_with_retry", lambda _e, _p: False)
        assert update_status("deployed", agent_id="a1", version_id="v1") is False


class TestMain:
    def _paths(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
        ids, result = tmp_path / "metadata_ids.json", tmp_path / "deploy_result.json"
        monkeypatch.setenv("METADATA_IDS_PATH", str(ids))
        monkeypatch.setenv("DEPLOY_RESULT_PATH", str(result))
        return ids, result

    def test_returns_zero_on_deployed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spy: dict[str, Any]
    ) -> None:
        ids, result = self._paths(monkeypatch, tmp_path)
        _write(ids, {"agent_id": "a1", "version_id": "v1"})
        _write(result, {"status": "deployed", "resource_name": "orch", "endpoint": "arn:x"})

        assert main() == 0
        assert spy["payload"]["status"] == "deployed"

    def test_returns_one_on_failed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spy: dict[str, Any]
    ) -> None:
        """Exit code mirrors the real deploy outcome — agent_deploy always exits 0."""
        ids, result = self._paths(monkeypatch, tmp_path)
        _write(ids, {"agent_id": "a1", "version_id": "v1"})
        _write(result, {"status": "failed", "error": "E", "detail": "d"})

        assert main() == 1
        assert spy["payload"] == {"status": "failed", "error": "E", "detail": "d"}

    def test_returns_one_when_deploy_result_missing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spy: dict[str, Any]
    ) -> None:
        ids, _ = self._paths(monkeypatch, tmp_path)
        _write(ids, {"agent_id": "a1", "version_id": "v1"})

        assert main() == 1
        assert spy == {}

    def test_returns_one_when_ids_file_missing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spy: dict[str, Any]
    ) -> None:
        """A deploy nobody could record is not a green build, even though it succeeded."""
        _, result = self._paths(monkeypatch, tmp_path)
        _write(result, {"status": "deployed"})

        assert main() == 1
        assert spy == {}

    def test_malformed_ids_file_does_not_crash_but_fails(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spy: dict[str, Any]
    ) -> None:
        ids, result = self._paths(monkeypatch, tmp_path)
        ids.write_text("{not json", encoding="utf-8")
        _write(result, {"status": "deployed"})

        assert main() == 1
        assert spy == {}

    def test_returns_one_when_deployed_but_patch_fails(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The deploy worked; the service did not acknowledge. The build must not be green."""
        monkeypatch.setattr(metadata_update, "patch_with_retry", lambda _e, _p: False)
        ids, result = self._paths(monkeypatch, tmp_path)
        _write(ids, {"agent_id": "a1", "version_id": "v1"})
        _write(result, {"status": "deployed", "resource_name": "orch", "endpoint": "arn:x"})

        assert main() == 1

    def test_returns_one_when_service_function_unset(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spy: dict[str, Any]
    ) -> None:
        monkeypatch.delenv("METADATA_SERVICE_FUNCTION", raising=False)
        ids, result = self._paths(monkeypatch, tmp_path)
        _write(ids, {"agent_id": "a1", "version_id": "v1"})
        _write(result, {"status": "deployed"})

        assert main() == 1
        assert spy == {}
