"""Unit tests for src/utils/metadata_create.py. No network — `post_with_retry` is patched."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from src.utils import metadata_create
from src.utils.metadata_create import main, register_component

_IDENTITY: dict[str, Any] = {
    "project_id": "proj-1",
    "workspace_id": "ws-1",
}


def _merged_config(**root_overrides: Any) -> dict[str, Any]:
    root: dict[str, Any] = {
        "name": "orchestrator",
        "description": "routes queries",
        "multiagent": True,
        "agent_type": "Agent",
        **_IDENTITY,
    }
    root.update(root_overrides)
    return {"root_agent": root}


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "agent-config.yaml"
    path.write_text(yaml.dump(_merged_config()), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _service_function(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("METADATA_SERVICE_FUNCTION", "aura-agent-metadata-service")


class TestRegisterComponent:
    def test_returns_none_when_service_function_unset(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("METADATA_SERVICE_FUNCTION", raising=False)
        assert register_component(
            repo_name="r", display_name="d", **_IDENTITY
        ) == (None, None)

    def test_sends_no_region_field(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Neither name is sent. The service writes to the tables of the region it is deployed
        in, so it declares no region field at all — and `CreateComponentRequest` is
        `additionalProperties: false`, so sending one would now be a 422.
        """
        captured: dict[str, Any] = {}

        def fake_post(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
            captured.update(payload)
            return {"agent_id": "a1", "version_id": "v1"}

        monkeypatch.setattr(metadata_create, "post_with_retry", fake_post)
        register_component(repo_name="r", display_name="d", **_IDENTITY)

        assert "aws_region" not in captured
        assert "region" not in captured

    def test_sends_every_required_service_field(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        def fake_post(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
            captured.update(payload)
            return {"agent_id": "a1", "version_id": "v1"}

        monkeypatch.setattr(metadata_create, "post_with_retry", fake_post)
        register_component(repo_name="r", display_name="d", **_IDENTITY)

        # CreateComponentRequest sets additionalProperties=false, so extras would 422 too.
        for field in ("repo_name", "display_name", "project_id", "workspace_id"):
            assert captured[field], f"{field} must be sent and non-empty"

    def test_posts_to_agents_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A path, not a URL: metadata_client owns the transport and builds the event."""
        seen: list[str] = []

        def fake_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
            seen.append(path)
            return {"agent_id": "a1", "version_id": "v1"}

        monkeypatch.setattr(metadata_create, "post_with_retry", fake_post)
        register_component(repo_name="r", display_name="d", **_IDENTITY)
        assert seen == ["/agents"]

    def test_returns_ids_on_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            metadata_create,
            "post_with_retry",
            lambda _e, _p: {"agent_id": "a1", "version_id": "v1"},
        )
        assert register_component(repo_name="r", display_name="d", **_IDENTITY) == ("a1", "v1")

    def test_returns_none_when_post_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(metadata_create, "post_with_retry", lambda _e, _p: None)
        assert register_component(repo_name="r", display_name="d", **_IDENTITY) == (None, None)

    def test_returns_none_when_response_missing_ids(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(metadata_create, "post_with_retry", lambda _e, _p: {"action": "x"})
        assert register_component(repo_name="r", display_name="d", **_IDENTITY) == (None, None)

    @pytest.mark.parametrize("field", ["project_id", "workspace_id"])
    def test_rejects_blank_identity_field_before_calling_service(
        self, monkeypatch: pytest.MonkeyPatch, field: str
    ) -> None:
        """The service requires these (minLength 1) — fail locally rather than take a 422."""
        called = False

        def fake_post(_e: str, _p: dict[str, Any]) -> dict[str, Any]:
            nonlocal called
            called = True
            return {}

        monkeypatch.setattr(metadata_create, "post_with_retry", fake_post)
        identity = {**_IDENTITY, field: ""}
        assert register_component(repo_name="r", display_name="d", **identity) == (None, None)
        assert not called

    def test_rejects_blank_repo_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(metadata_create, "post_with_retry", lambda _e, _p: {})
        assert register_component(repo_name="", display_name="d", **_IDENTITY) == (None, None)


class TestMain:
    def _run(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> dict[str, Any]:
        captured: dict[str, Any] = {}

        def fake_post(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
            captured.update(payload)
            return {"agent_id": "a1", "version_id": "v1"}

        monkeypatch.setattr(metadata_create, "post_with_retry", fake_post)
        monkeypatch.setenv("AGENT_CONFIG_PATH", str(config_file))
        monkeypatch.setenv("METADATA_IDS_PATH", str(tmp_path / "metadata_ids.json"))
        monkeypatch.setenv("REPO_NAME", "test-repo-sn")
        assert main() == 0
        return captured

    def test_reads_identity_from_merged_yaml(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> None:
        captured = self._run(monkeypatch, config_file, tmp_path)
        assert captured["project_id"] == "proj-1"
        assert captured["workspace_id"] == "ws-1"
        assert "aws_region" not in captured

    def test_display_name_comes_from_root_agent_name(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> None:
        captured = self._run(monkeypatch, config_file, tmp_path)
        assert captured["display_name"] == "orchestrator"
        assert captured["description"] == "routes queries"

    def test_repo_name_and_scaffold_type_come_from_env(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> None:
        """They are not agent config, so they are deliberately absent from the YAML."""
        monkeypatch.setenv("SCAFFOLD_TYPE", "multiagent_orchestrator")
        captured = self._run(monkeypatch, config_file, tmp_path)
        assert captured["repo_name"] == "test-repo-sn"
        assert captured["scaffold_type"] == "multiagent_orchestrator"

    def test_spec_is_the_whole_merged_config(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> None:
        captured = self._run(monkeypatch, config_file, tmp_path)
        assert captured["spec"] == _merged_config()

    def test_writes_ids_handoff_file(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> None:
        self._run(monkeypatch, config_file, tmp_path)
        written = json.loads((tmp_path / "metadata_ids.json").read_text(encoding="utf-8"))
        assert written == {"agent_id": "a1", "version_id": "v1"}

    def test_null_metadata_fields_becomes_empty_dict(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The template renders `metadata_fields: null` when the payload carries none."""
        config = tmp_path / "agent-config.yaml"
        config.write_text(yaml.dump(_merged_config(metadata_fields=None)), encoding="utf-8")
        captured = self._run(monkeypatch, config, tmp_path)
        assert captured["metadata_fields"] == {}

    def test_passes_through_metadata_fields(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        config = tmp_path / "agent-config.yaml"
        config.write_text(
            yaml.dump(_merged_config(metadata_fields={"domain": "utilities"})), encoding="utf-8"
        )
        captured = self._run(monkeypatch, config, tmp_path)
        assert captured["metadata_fields"] == {"domain": "utilities"}

    def test_exits_one_when_config_missing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A missing merged config must not crash, but must fail the build."""
        monkeypatch.setattr(metadata_create, "post_with_retry", lambda _e, _p: None)
        monkeypatch.setenv("AGENT_CONFIG_PATH", str(tmp_path / "nope.yaml"))
        ids = tmp_path / "metadata_ids.json"
        monkeypatch.setenv("METADATA_IDS_PATH", str(ids))
        monkeypatch.setenv("REPO_NAME", "r")

        assert main() == 1
        # Still written, so STEP 6 reads an explicit "no record" rather than a missing file.
        assert json.loads(ids.read_text(encoding="utf-8")) == {"agent_id": "", "version_id": ""}

    def test_exits_one_when_service_function_unset(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> None:
        """An unset service function is a misconfigured project, not an opt-out."""
        monkeypatch.delenv("METADATA_SERVICE_FUNCTION", raising=False)
        monkeypatch.setenv("AGENT_CONFIG_PATH", str(config_file))
        monkeypatch.setenv("METADATA_IDS_PATH", str(tmp_path / "metadata_ids.json"))
        monkeypatch.setenv("REPO_NAME", "r")

        assert main() == 1

    def test_exits_one_when_service_call_fails(
        self, monkeypatch: pytest.MonkeyPatch, config_file: Path, tmp_path: Path
    ) -> None:
        """An unreachable service after all retries fails the build too."""
        monkeypatch.setattr(metadata_create, "post_with_retry", lambda _e, _p: None)
        monkeypatch.setenv("AGENT_CONFIG_PATH", str(config_file))
        monkeypatch.setenv("METADATA_IDS_PATH", str(tmp_path / "metadata_ids.json"))
        monkeypatch.setenv("REPO_NAME", "r")

        assert main() == 1
