"""Unit tests for src/root_agent/orchestration/swarm.py.

Pruned together with swarm.py by the scaffolder (see include.yaml).
"""

from typing import Any

import pytest
from strands.multiagent import Swarm

from src.root_agent.orchestration.orchestration_builder import ConfigError, build_orchestrator
from src.root_agent.orchestration.swarm import build

_MODEL = {
    "BedrockModel": {"model_id": "global.anthropic.claude-sonnet-4-6", "region_name": "us-west-2"}
}


def _agent(name: str, **extra: Any) -> dict[str, Any]:
    return {
        "agent_type": "Agent",
        "name": name,
        "model": _MODEL,
        "system_prompt": f"You are {name}.",
        **extra,
    }


def _config(*agents: dict[str, Any], **orchestration: Any) -> dict[str, Any]:
    return {
        "name": "maintenance_swarm",
        "model": _MODEL,
        "orchestration": {"mode": "swarm", **orchestration},
        "tool_agents": list(agents),
    }


class TestBuild:
    def test_builds_swarm_with_one_node_per_tool_agent(self) -> None:
        swarm = build(_config(_agent("diagnosis"), _agent("parts"), _agent("work_order")))
        assert isinstance(swarm, Swarm)
        assert set(swarm.nodes) == {"diagnosis", "parts", "work_order"}

    def test_entry_point_defaults_to_first_agent(self) -> None:
        swarm = build(_config(_agent("diagnosis"), _agent("parts")))
        assert swarm.entry_point.name == "diagnosis"

    def test_explicit_entry_agent(self) -> None:
        swarm = build(_config(_agent("diagnosis"), _agent("parts"), entry_agent="parts"))
        assert swarm.entry_point.name == "parts"

    def test_settings_passed_to_swarm(self) -> None:
        swarm = build(_config(_agent("a"), _agent("b"), max_handoffs="5", execution_timeout=60))
        assert swarm.max_handoffs == 5
        assert swarm.execution_timeout == 60.0

    def test_selected_through_orchestration_builder(self) -> None:
        assert isinstance(build_orchestrator(_config(_agent("a"), _agent("b"))), Swarm)


class TestValidation:
    def test_requires_tool_agents(self) -> None:
        with pytest.raises(ConfigError, match="at least one"):
            build(_config())

    def test_unknown_entry_agent(self) -> None:
        with pytest.raises(ConfigError, match="entry_agent 'ghost'"):
            build(_config(_agent("a"), _agent("b"), entry_agent="ghost"))

    def test_duplicate_names(self) -> None:
        # reported by strands' Swarm itself
        with pytest.raises(ValueError, match="not unique"):
            build(_config(_agent("a"), _agent("a")))

    def test_nested_tool_agents_rejected(self) -> None:
        with pytest.raises(ConfigError, match="nested"):
            build(_config(_agent("a", tool_agents=[_agent("sub_agent")]), _agent("b")))

    def test_non_numeric_setting(self) -> None:
        with pytest.raises(ValueError, match="invalid literal for int"):
            build(_config(_agent("a"), _agent("b"), max_handoffs="lots"))
