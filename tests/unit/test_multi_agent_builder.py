"""Unit tests for src/root_agent/multi_agent_builder.py."""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from src.root_agent.multi_agent_builder import ConfigError, MultiAgentBuilder

# These tests cover what every repository keeps, whichever orchestration mode its payload chose.
# The scaffolder ships only the selected mode's module (include.yaml), so point the sample configs
# at a mode this checkout actually has.
_AVAILABLE_MODE = next(
    mode
    for mode in ("agents_as_tools", "swarm")
    if importlib.util.find_spec(f"src.root_agent.orchestration.{mode}") is not None
)

_BEDROCK_MODEL = {
    "model_id": "global.anthropic.claude-sonnet-4-6",
    "region_name": "us-west-2",
}


def _write_config(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        yaml.dump(data, fh, allow_unicode=True)


@pytest.fixture
def minimal_agent_yaml(tmp_path: Path) -> Path:
    cfg = tmp_path / "agent-config.yaml"
    _write_config(
        cfg,
        {
            "root_agent": {
                "agent_type": "Agent",
                "name": "orchestrator",
                "description": "test orchestrator",
                "model": {"BedrockModel": _BEDROCK_MODEL},
                "system_prompt": "You are a test orchestrator.",
                "orchestration": {"mode": _AVAILABLE_MODE},
            }
        },
    )
    return cfg


class TestName:
    def test_name_read_without_building(self, minimal_agent_yaml: Path) -> None:
        # agent_deploy.py reads the runtime name this way, without building any agent
        assert MultiAgentBuilder(minimal_agent_yaml).name == "orchestrator"


class TestValidateConfig:
    def test_valid_config_passes(self, minimal_agent_yaml: Path) -> None:
        builder = MultiAgentBuilder(minimal_agent_yaml)
        builder.validate_config()  # should not raise

    def test_missing_name_raises_config_error(self, tmp_path: Path) -> None:
        cfg = tmp_path / "bad.yaml"
        _write_config(cfg, {"root_agent": {"agent_type": "Agent"}})
        builder = MultiAgentBuilder(cfg)
        with pytest.raises(ConfigError, match="name"):
            builder.validate_config()

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        builder = MultiAgentBuilder(tmp_path / "nonexistent.yaml")
        with pytest.raises(FileNotFoundError):
            builder.validate_config()

    def test_empty_config_raises(self, tmp_path: Path) -> None:
        cfg = tmp_path / "empty.yaml"
        cfg.write_text("", encoding="utf-8")
        builder = MultiAgentBuilder(cfg)
        with pytest.raises(ConfigError, match="empty"):
            builder.validate_config()

    def test_agent_gateway_without_env_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("AGENTCORE_GATEWAY_URL", raising=False)
        cfg = tmp_path / "gw.yaml"
        _write_config(
            cfg,
            {
                "root_agent": {
                    "agent_type": "Agent",
                    "name": "orchestrator",
                    "agentgateway": True,
                    "orchestration": {"mode": _AVAILABLE_MODE},
                }
            },
        )
        builder = MultiAgentBuilder(cfg)
        with pytest.raises(ConfigError, match="AGENTCORE_GATEWAY_URL"):
            builder.validate_config()

    def test_agent_gateway_with_env_passes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AGENTCORE_GATEWAY_URL", "https://gateway.example.com/mcp")
        cfg = tmp_path / "gw.yaml"
        _write_config(
            cfg,
            {
                "root_agent": {
                    "agent_type": "Agent",
                    "name": "orchestrator",
                    "agentgateway": True,
                    "orchestration": {"mode": _AVAILABLE_MODE},
                }
            },
        )
        builder = MultiAgentBuilder(cfg)
        builder.validate_config()  # should not raise

    def test_unknown_orchestration_mode_raises(self, tmp_path: Path) -> None:
        cfg = tmp_path / "mode.yaml"
        _write_config(
            cfg, {"root_agent": {"name": "orchestrator", "orchestration": {"mode": "graph"}}}
        )
        builder = MultiAgentBuilder(cfg)
        with pytest.raises(ConfigError, match="not supported or not included"):
            builder.validate_config()

    def test_invalid_orchestration_block_raises(self, tmp_path: Path) -> None:
        cfg = tmp_path / "mode.yaml"
        _write_config(cfg, {"root_agent": {"name": "orchestrator", "orchestration": "swarm"}})
        builder = MultiAgentBuilder(cfg)
        with pytest.raises(ConfigError, match="must be a mapping"):
            builder.validate_config()


class TestBuildRootAgent:
    def test_delegates_to_orchestration_builder(self, minimal_agent_yaml: Path) -> None:
        built = MagicMock()
        with patch(
            "src.root_agent.multi_agent_builder.build_orchestrator", return_value=built
        ) as mock_build:
            result = MultiAgentBuilder(minimal_agent_yaml).build_root_agent()
        assert result is built
        assert mock_build.call_args.args[0]["name"] == "orchestrator"
