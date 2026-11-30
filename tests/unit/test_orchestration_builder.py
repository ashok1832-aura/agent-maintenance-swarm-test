"""Unit tests for src/root_agent/orchestration/orchestration_builder.py."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from strands import Agent

from src.root_agent.orchestration.orchestration_builder import (
    ConfigError,
    agents_in,
    build_orchestrator,
    orchestrator_name,
    result_text,
    selected_mode,
    validate_orchestration,
)

_MODEL = {
    "BedrockModel": {"model_id": "global.anthropic.claude-sonnet-4-6", "region_name": "us-west-2"}
}


class TestSelectedMode:
    def test_defaults_to_agents_as_tools(self) -> None:
        assert selected_mode({"name": "x"}) == "agents_as_tools"
        assert selected_mode({"name": "x", "orchestration": None}) == "agents_as_tools"
        assert selected_mode({"name": "x", "orchestration": {}}) == "agents_as_tools"

    def test_reads_mode(self) -> None:
        assert selected_mode({"orchestration": {"mode": "swarm"}}) == "swarm"

    def test_rejects_non_mapping(self) -> None:
        with pytest.raises(ConfigError, match="must be a mapping"):
            selected_mode({"orchestration": ["swarm"]})

    def test_rejects_unsafe_mode_name(self) -> None:
        with pytest.raises(ConfigError, match="Invalid orchestration mode"):
            selected_mode({"orchestration": {"mode": "../swarm"}})


class TestBuildOrchestrator:
    def test_loads_mode_module_and_calls_build(self) -> None:
        module = MagicMock()
        with patch("importlib.import_module", return_value=module) as mock_import:
            result = build_orchestrator({"orchestration": {"mode": "swarm"}})
        mock_import.assert_called_once_with("src.root_agent.orchestration.swarm")
        assert result is module.build.return_value

    def test_missing_mode_module_raises_config_error(self) -> None:
        # what a repository looks like after the scaffolder pruned the mode
        err = ModuleNotFoundError("gone", name="src.root_agent.orchestration.swarm")
        with (
            patch("importlib.import_module", side_effect=err),
            pytest.raises(ConfigError, match="not supported or not included"),
        ):
            build_orchestrator({"orchestration": {"mode": "swarm"}})

    def test_missing_dependency_inside_mode_is_not_masked(self) -> None:
        err = ModuleNotFoundError("No module named 'yaml'", name="yaml")
        with patch("importlib.import_module", side_effect=err), pytest.raises(ModuleNotFoundError):
            build_orchestrator({"orchestration": {"mode": "swarm"}})

    def test_validate_reports_absent_mode(self) -> None:
        with (
            patch("importlib.util.find_spec", return_value=None),
            pytest.raises(ConfigError, match="not supported or not included"),
        ):
            validate_orchestration({"orchestration": {"mode": "swarm"}})


class TestAgentsIn:
    def test_single_agent(self) -> None:
        agent = Agent(name="solo", model="global.anthropic.claude-sonnet-4-6")
        assert agents_in(agent) == [agent]

    def test_multi_agent_nodes(self) -> None:
        a = Agent(name="a", model="global.anthropic.claude-sonnet-4-6")
        b = Agent(name="b", model="global.anthropic.claude-sonnet-4-6")
        swarm_like = SimpleNamespace(
            nodes={"a": SimpleNamespace(executor=a), "b": SimpleNamespace(executor=b)}
        )
        assert agents_in(swarm_like) == [a, b]

    def test_unknown_object(self) -> None:
        assert agents_in(object()) == []


class TestResultText:
    def test_plain_result(self) -> None:
        assert result_text("hello") == "hello"

    def test_multi_agent_result_uses_last_node(self) -> None:
        result = SimpleNamespace(
            node_history=[SimpleNamespace(node_id="a"), SimpleNamespace(node_id="b")],
            results={"a": "first answer\n", "b": "final answer\n"},
        )
        assert result_text(result) == "final answer"

    def test_multi_agent_result_without_history_falls_back(self) -> None:
        result = SimpleNamespace(node_history=[], results={}, __str__=None)
        assert isinstance(result_text(result), str)


class TestOrchestratorName:
    def test_agent_uses_name(self) -> None:
        assert orchestrator_name(SimpleNamespace(name="orchestrator")) == "orchestrator"

    def test_swarm_falls_back_to_id(self) -> None:
        # a Strands Swarm has no `.name`; agent.py and main.py must not crash on it
        assert orchestrator_name(SimpleNamespace(id="maintenance_system")) == "maintenance_system"
