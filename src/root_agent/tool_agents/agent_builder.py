"""AgentBuilder: builds ONE Strands ``Agent`` from one YAML agent block.

Used for every agent in the system: the root agent and each sub-agent (agents_as_tools), or
each swarm node (swarm). An agent block looks like::

    name: billing_agent
    description: Handles billing questions
    system_prompt: You are ...
    context_manager: auto                     # optional: auto | agentic
    model:
      BedrockModel: {model_id: ..., region_name: ..., temperature: ..., guardrail_id: ...}
    tools: {mcp: [...], dynamodb: [...]}      # optional -> tools/tools_builder.py
    knowledgeBase: {...}                      # optional -> memory_store.py
"""

from __future__ import annotations

from typing import Any, Literal, cast

from strands import Agent
from strands.models import BedrockModel
from strands.tools.mcp import MCPClient

from src.root_agent.tool_agents.memory_store import build_memory_manager
from src.root_agent.tools.tools_builder import ToolsBuilder
from src.utils.log_helper import get_logger

logger = get_logger(__name__)

_CONTEXT_MANAGERS = ("auto", "agentic")
# BedrockModel settings passed straight through from YAML (`thinking` is handled separately).
_BEDROCK_KEYS = (
    "model_id",
    "temperature",
    "max_tokens",
    "guardrail_id",
    "guardrail_version",
    "top_p",
    "stop_sequences",
)


class ConfigError(ValueError):
    """The agent config is invalid. Shared by every builder in ``src/root_agent``."""


class AgentBuilder:
    @classmethod
    def build(cls, config: dict[str, Any], extra_tools: list[Any] | None = None) -> Agent:
        """Build the agent described by *config*.

        *extra_tools* are tools built elsewhere and added to the agent's own, e.g. the
        sub-agents that agents_as_tools attaches to its root agent.
        """
        name: str | None = config.get("name")
        if not name:
            raise ConfigError("Agent config requires a 'name'")

        tools: list[Any] = list(extra_tools or [])
        if config.get("tools"):
            tools.extend(ToolsBuilder.build(config["tools"]))
        agent_kwargs: dict[str, Any] = {
            "model": cls._build_model(config, name),
            "name": name,
            "description": config.get("description"),
            "system_prompt": config.get("system_prompt"),
            "memory_manager": build_memory_manager(config),
            "context_manager": cls._context_manager(config),
        }

        # Strands connects to every MCP server while building the Agent, so one unreachable
        # server fails the whole build. Retry once without MCP tools rather than not start at all.
        try:
            agent = Agent(tools=tools, **agent_kwargs)
        except Exception as exc:
            mcp_tools = [t for t in tools if isinstance(t, MCPClient)]
            if not mcp_tools:
                raise
            logger.warning(
                "⚠️ Agent '%s' failed to build with %d MCP tool(s) unreachable (%s) — "
                "retrying without them",
                name,
                len(mcp_tools),
                exc,
            )
            tools = [t for t in tools if t not in mcp_tools]
            agent = Agent(tools=tools, **agent_kwargs)

        logger.info("✅ Built agent: %s (tools=%d)", name, len(tools))
        return agent

    @staticmethod
    def _build_model(config: dict[str, Any], agent_name: str) -> BedrockModel:
        settings: dict[str, Any] = config.get("model", {}).get("BedrockModel", {})
        if not settings.get("model_id"):
            raise ConfigError(f"Agent '{agent_name}' is missing 'model.BedrockModel.model_id'")
        kwargs = {key: settings[key] for key in _BEDROCK_KEYS if key in settings}
        if settings.get("thinking"):  # extended thinking, e.g. {budget_tokens: 1024}
            kwargs["additional_request_fields"] = {
                "thinking": {"type": "enabled", **settings["thinking"]}
            }
        return BedrockModel(region_name=settings.get("region_name"), **kwargs)

    @staticmethod
    def _context_manager(config: dict[str, Any]) -> Literal["auto", "agentic"] | None:
        raw = config.get("context_manager")
        if raw is None:
            return None
        if raw not in _CONTEXT_MANAGERS:
            logger.warning(
                "⚠️ Unknown context_manager %r for agent '%s' — ignoring (valid: %s)",
                raw,
                config.get("name"),
                _CONTEXT_MANAGERS,
            )
            return None
        return cast(Literal["auto", "agentic"], raw)
