"""Unit tests for src/config/config_reader.py."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.config.config_reader import agent_config_path, load_root_agent, load_yaml, read_secret


class TestLoadYaml:
    def test_loads_mapping(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text("root_agent:\n  name: orchestrator\n", encoding="utf-8")
        assert load_yaml(cfg) == {"root_agent": {"name": "orchestrator"}}

    def test_empty_file_is_empty_dict(self, tmp_path: Path) -> None:
        cfg = tmp_path / "empty.yaml"
        cfg.write_text("", encoding="utf-8")
        assert load_yaml(cfg) == {}

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_yaml(tmp_path / "nonexistent.yaml")

    def test_invalid_yaml_raises_value_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "bad.yaml"
        cfg.write_text("root_agent: [unclosed", encoding="utf-8")
        with pytest.raises(ValueError, match="not valid YAML"):
            load_yaml(cfg)

    def test_non_mapping_raises_value_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "list.yaml"
        cfg.write_text("- a\n- b\n", encoding="utf-8")
        with pytest.raises(ValueError, match="must contain a YAML mapping"):
            load_yaml(cfg)


class TestAgentConfigPath:
    def test_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AGENT_CONFIG_PATH", raising=False)
        assert agent_config_path() == Path("src/config/agent-config.yaml")

    def test_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENT_CONFIG_PATH", "custom/path.yaml")
        assert agent_config_path() == Path("custom/path.yaml")


class TestLoadRootAgent:
    def test_returns_root_agent_block(self, tmp_path: Path) -> None:
        cfg = tmp_path / "agent-config.yaml"
        cfg.write_text("root_agent:\n  name: orchestrator\n", encoding="utf-8")
        assert load_root_agent(cfg) == {"name": "orchestrator"}

    def test_missing_or_unreadable_file_is_empty(self, tmp_path: Path) -> None:
        assert load_root_agent(tmp_path / "missing.yaml") == {}
        bad = tmp_path / "bad.yaml"
        bad.write_text("root_agent: [unclosed", encoding="utf-8")
        assert load_root_agent(bad) == {}


_ARN = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:fiddler"


def _client(**get_secret_value: object) -> MagicMock:
    client = MagicMock()
    client.get_secret_value.configure_mock(**get_secret_value)
    return client


class TestReadSecret:
    def test_reads_json_with_region_from_arn(self) -> None:
        client = _client(return_value={"SecretString": '{"FIDDLER_TOKEN": "t0k", "EMPTY": ""}'})
        with patch("src.config.config_reader.boto3.client", return_value=client) as make_client:
            assert read_secret(_ARN) == {"FIDDLER_TOKEN": "t0k"}
        make_client.assert_called_once_with("secretsmanager", region_name="eu-west-1")
        client.get_secret_value.assert_called_once_with(SecretId=_ARN)

    def test_failure_returns_empty(self) -> None:
        client = _client(side_effect=RuntimeError("AccessDenied"))
        with patch("src.config.config_reader.boto3.client", return_value=client):
            assert read_secret(_ARN) == {}

    def test_non_object_returns_empty(self) -> None:
        client = _client(return_value={"SecretString": '"just-a-string"'})
        with patch("src.config.config_reader.boto3.client", return_value=client):
            assert read_secret(_ARN) == {}
