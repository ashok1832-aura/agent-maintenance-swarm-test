"""MultiAgentBuilder: reads ``src/config/agent-config.yaml`` and builds the whole system.

Where it sits in the flow::

    buildspec STEP 2  agent_config_generator.py writes src/config/agent-config.yaml
    container start   agent.py -> MultiAgentBuilder.validate_config() + build_root_agent()
                                 -> orchestration_builder.build_orchestrator()  (Agent or Swarm)
    buildspec STEP 5  agent_deploy.py -> MultiAgentBuilder.validate_config() + .name

The YAML has one top-level key (``root_agent``) holding the root agent's block.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from src.config.config_reader import load_yaml
from src.root_agent.orchestration.orchestration_builder import (
    build_orchestrator,
    validate_orchestration,
)
from src.root_agent.tool_agents.agent_builder import ConfigError
from src.utils.log_helper import get_logger

logger = get_logger(__name__)

__all__ = ["ConfigError", "MultiAgentBuilder"]


class MultiAgentBuilder:
    def __init__(self, config_path: str | Path = "src/config/agent-config.yaml") -> None:
        self.config_path = Path(config_path)
        self._root: dict[str, Any] | None = None
        logger.info("✅ Initialized MultiAgentBuilder with config: %s", self.config_path)

    @property
    def name(self) -> str:
        """The root agent's ``name``: the AgentCore runtime name and the system's display name."""
        return str(self._root_block().get("name") or "")

    def validate_config(self) -> None:
        """Catch config mistakes before anything is built or deployed."""
        block = self._root_block()
        if not block.get("name"):
            raise ConfigError("Root agent config missing required key: 'name'")
        if block.get("agentgateway") and not os.getenv("AGENTCORE_GATEWAY_URL"):
            raise ConfigError(
                "agentgateway is enabled in config but AGENTCORE_GATEWAY_URL "
                "environment variable is not set."
            )
        mode = validate_orchestration(block)
        logger.info(
            "✅ Config validation passed for root agent: %s (orchestration=%s)", block["name"], mode
        )

    def build_root_agent(self) -> Any:
        """Build the runnable system: an ``Agent`` or a ``Swarm``, depending on the mode."""
        return build_orchestrator(self._root_block())

    def _root_block(self) -> dict[str, Any]:
        """The block under the file's first (and only) top-level key, loaded once."""
        if self._root is None:
            config = load_yaml(self.config_path)
            if not config:
                raise ConfigError("agent-config.yaml is empty")
            block = next(iter(config.values()))
            self._root = block if isinstance(block, dict) else {}
            logger.info("✅ Loaded agent config: %s", self.config_path)
        return self._root
