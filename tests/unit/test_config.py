"""Unit tests for src/config/config.py."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from src.config.config import _ENV_VARS, Config, get_config


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _ENV_VARS.values():
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def agent_yaml(tmp_path: Path) -> Path:
    """A merged agent-config.yaml with every value Config can take from YAML."""
    path = tmp_path / "agent-config.yaml"
    root = {
        "name": "orchestrator",
        "model": {"BedrockModel": {"model_id": "m", "region_name": "eu-west-1"}},
        "Observability": {
            "Platform_Name": "fiddler",
            "Fiddler": {"url": "https://yaml.fiddler", "capture_content": True},
        },
    }
    path.write_text(yaml.dump({"root_agent": root}), encoding="utf-8")
    return path


class TestFromEnv:
    def test_no_file_and_no_env_gives_defaults(self, tmp_path: Path) -> None:
        cfg = Config.from_env(tmp_path / "missing.yaml")
        assert cfg.region is None
        assert cfg.agent_name == "strands-agent"
        assert cfg.observability_platform is None
        assert cfg.fiddler_capture_content is False

    def test_values_from_yaml(self, agent_yaml: Path) -> None:
        cfg = Config.from_env(agent_yaml)
        assert cfg.region == "eu-west-1"
        assert cfg.agent_name == "orchestrator"
        assert cfg.observability_platform == "fiddler"
        assert cfg.fiddler_url == "https://yaml.fiddler"
        assert cfg.fiddler_capture_content is True

    def test_env_wins_over_yaml(self, agent_yaml: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AWS_REGION", "us-west-2")
        monkeypatch.setenv("FIDDLER_URL", "https://env.fiddler")
        cfg = Config.from_env(agent_yaml)
        assert cfg.region == "us-west-2"
        assert cfg.fiddler_url == "https://env.fiddler"

    def test_env_only_values(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENTCORE_GATEWAY_URL", "https://gateway.example.com/mcp")
        monkeypatch.setenv("AGENT_IMAGE_URI", "123.dkr.ecr.us-west-2.amazonaws.com/repo:latest")
        cfg = Config.from_env(tmp_path / "missing.yaml")
        assert cfg.agentcore_gateway_url == "https://gateway.example.com/mcp"
        assert cfg.agent_image_uri == "123.dkr.ecr.us-west-2.amazonaws.com/repo:latest"
        assert cfg.agentcore_execution_role_arn is None

    def test_unreadable_yaml_falls_back_to_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bad = tmp_path / "agent-config.yaml"
        bad.write_text("root_agent: [unclosed", encoding="utf-8")
        monkeypatch.setenv("AWS_REGION", "us-west-2")
        assert Config.from_env(bad).region == "us-west-2"

    def test_is_frozen(self, tmp_path: Path) -> None:
        cfg = Config.from_env(tmp_path / "missing.yaml")
        with pytest.raises(AttributeError):
            cfg.region = "x"  # type: ignore[misc]


_SECRET_ARN = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:fiddler"


def _secrets_client(secret_string: str) -> MagicMock:
    client = MagicMock()
    client.get_secret_value.return_value = {"SecretString": secret_string}
    return client


class TestFiddlerSecret:
    """In the container: FIDDLER_URL is a plain env var; the token comes from the secret."""

    def test_token_read_from_secret_url_from_env(
        self, agent_yaml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FIDDLER_SECRET_ARN", _SECRET_ARN)
        monkeypatch.setenv("FIDDLER_URL", "https://acme.fiddler")
        client = _secrets_client('{"FIDDLER_TOKEN": "t0k"}')
        with patch("src.config.config_reader.boto3.client", return_value=client) as make_client:
            cfg = Config.from_env(agent_yaml)
        assert (cfg.fiddler_url, cfg.fiddler_token) == ("https://acme.fiddler", "t0k")
        make_client.assert_called_once_with("secretsmanager", region_name="eu-west-1")

    def test_env_values_win_and_skip_the_read(
        self, agent_yaml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # the build: buildspec has already put the token in the environment
        monkeypatch.setenv("FIDDLER_SECRET_ARN", _SECRET_ARN)
        monkeypatch.setenv("FIDDLER_URL", "https://env.fiddler")
        monkeypatch.setenv("FIDDLER_TOKEN", "env-token")
        with patch("src.config.config_reader.boto3.client") as make_client:
            cfg = Config.from_env(agent_yaml)
        assert (cfg.fiddler_url, cfg.fiddler_token) == ("https://env.fiddler", "env-token")
        make_client.assert_not_called()

    def test_not_read_when_fiddler_not_selected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FIDDLER_SECRET_ARN", _SECRET_ARN)
        with patch("src.config.config_reader.boto3.client") as make_client:
            cfg = Config.from_env(tmp_path / "missing.yaml")
        assert cfg.fiddler_token is None
        make_client.assert_not_called()

    def test_unreadable_secret_turns_tracing_off(
        self, agent_yaml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FIDDLER_SECRET_ARN", _SECRET_ARN)
        client = MagicMock()
        client.get_secret_value.side_effect = RuntimeError("AccessDenied")
        with patch("src.config.config_reader.boto3.client", return_value=client):
            cfg = Config.from_env(agent_yaml)
        assert cfg.fiddler_token is None


class TestRequire:
    def test_returns_values_in_order(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AWS_REGION", "us-west-2")
        monkeypatch.setenv("AGENT_IMAGE_URI", "image")
        cfg = Config.from_env(tmp_path / "missing.yaml")
        assert cfg.require("region", "agent_image_uri") == ["us-west-2", "image"]

    def test_names_every_missing_env_var(self, tmp_path: Path) -> None:
        cfg = Config.from_env(tmp_path / "missing.yaml")
        with pytest.raises(RuntimeError, match="AWS_REGION, AGENTCORE_EXECUTION_ROLE_ARN"):
            cfg.require("region", "agentcore_execution_role_arn")


def test_get_config_is_read_once() -> None:
    get_config.cache_clear()
    assert get_config() is get_config()
    get_config.cache_clear()
