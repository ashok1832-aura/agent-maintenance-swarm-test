"""Unit tests for src/root_agent/tool_agents/agent_builder.py."""

from unittest.mock import MagicMock, patch

import pytest
from strands import Agent
from strands.memory import MemoryManager
from strands.models import BedrockModel

from src.root_agent.tool_agents.agent_builder import AgentBuilder, ConfigError


def _base_config(**overrides: object) -> dict:  # type: ignore[type-arg]
    config = {
        "agent_type": "Agent",
        "name": "test_agent",
        "description": "A test agent.",
        "model": {
            "BedrockModel": {
                "model_id": "global.anthropic.claude-sonnet-4-6",
                "region_name": "us-west-2",
            }
        },
        "system_prompt": "You are a test agent.",
    }
    config.update(overrides)
    return config


class TestBuild:
    def test_missing_name_raises(self) -> None:
        with pytest.raises(ConfigError, match="requires a 'name'"):
            AgentBuilder.build({"model": {"BedrockModel": {"model_id": "x"}}})

    def test_missing_model_id_raises(self) -> None:
        with pytest.raises(ConfigError, match="model.BedrockModel.model_id"):
            AgentBuilder.build({"name": "agent", "model": {"BedrockModel": {}}})

    def test_returns_agent_with_correct_name(self) -> None:
        agent = AgentBuilder.build(_base_config())
        assert isinstance(agent, Agent)
        assert agent.name == "test_agent"
        assert agent.description == "A test agent."

    def test_uses_bedrock_model(self) -> None:
        agent = AgentBuilder.build(_base_config())
        assert isinstance(agent.model, BedrockModel)

    def test_bedrock_config_fields_mapped(self) -> None:
        config = _base_config(
            model={
                "BedrockModel": {
                    "model_id": "global.anthropic.claude-sonnet-4-6",
                    "region_name": "us-west-2",
                    "temperature": 0.3,
                    "max_tokens": 3000,
                    "guardrail_id": "gr-123",
                    "guardrail_version": "1",
                }
            }
        )
        agent = AgentBuilder.build(config)
        model_config = agent.model.get_config()  # type: ignore[attr-defined]
        assert model_config["model_id"] == "global.anthropic.claude-sonnet-4-6"
        assert model_config["temperature"] == 0.3
        assert model_config["max_tokens"] == 3000
        assert model_config["guardrail_id"] == "gr-123"
        assert model_config["guardrail_version"] == "1"

    def test_thinking_budget_mapped_to_additional_request_fields(self) -> None:
        config = _base_config(
            model={
                "BedrockModel": {
                    "model_id": "global.anthropic.claude-sonnet-4-6",
                    "region_name": "us-west-2",
                    "thinking": {"budget_tokens": 1024},
                }
            }
        )
        agent = AgentBuilder.build(config)
        model_config = agent.model.get_config()  # type: ignore[attr-defined]
        assert model_config["additional_request_fields"]["thinking"] == {
            "type": "enabled",
            "budget_tokens": 1024,
        }

    def test_no_tools_block_yields_empty_tools(self) -> None:
        agent = AgentBuilder.build(_base_config())
        assert agent.tool_names == []

    def test_no_knowledge_base_yields_no_memory_manager(self) -> None:
        agent = AgentBuilder.build(_base_config())
        assert agent.memory_manager is None

    def test_knowledge_base_wires_memory_manager(self) -> None:
        # build_memory_manager itself (and the live Bedrock Knowledge Base type
        # detection it triggers) is covered by test_memory_store.py; here we
        # only verify AgentBuilder forwards its result into Agent(memory_manager=...).
        config = _base_config(
            knowledgeBase={
                "BedrockKnowledgeBaseStore": {
                    "name": "kb_name",
                    "description": "kb_description",
                    "knowledge_base_id": "KB123",
                }
            }
        )
        mock_manager = MagicMock(spec=MemoryManager)
        with patch(
            "src.root_agent.tool_agents.agent_builder.build_memory_manager",
            return_value=mock_manager,
        ):
            agent = AgentBuilder.build(config)
        assert agent.memory_manager is mock_manager

    def test_valid_context_manager_passed_through(self) -> None:
        config = _base_config(context_manager="agentic")
        agent = AgentBuilder.build(config)
        assert agent is not None  # construction succeeds without error

    def test_invalid_context_manager_ignored_with_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = _base_config(context_manager="sliding_window")
        with caplog.at_level("WARNING"):
            agent = AgentBuilder.build(config)
        assert agent is not None
        assert any("Unknown context_manager" in message for message in caplog.messages)

    def test_agent_as_tool_uses_agent_name_and_description(self) -> None:
        agent = AgentBuilder.build(_base_config())
        tool = agent.as_tool()
        assert tool.tool_name == "test_agent"

    def test_extra_tools_are_wired_in(self) -> None:
        sub_agent = AgentBuilder.build(_base_config(name="sub"))
        orchestrator = AgentBuilder.build(
            _base_config(name="orchestrator"), extra_tools=[sub_agent.as_tool()]
        )
        assert orchestrator.tool_names == ["sub"]

    def test_unreachable_mcp_server_retries_without_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # MCP support ships only in repositories whose payload uses it (include.yaml).
        pytest.importorskip("src.root_agent.tools.mcp_tools")
        config = _base_config(
            tools={"mcp": [{"name": "srv", "server_url": "https://unreachable.example.com"}]}
        )
        with (
            patch(
                "strands.tools.mcp.MCPClient.load_tools",
                side_effect=RuntimeError("connection refused"),
            ),
            caplog.at_level("WARNING"),
        ):
            agent = AgentBuilder.build(config)

        assert isinstance(agent, Agent)
        assert agent.tool_names == []
        assert any("retrying without them" in message for message in caplog.messages)
