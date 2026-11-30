"""Picks HOW the agents work together, and builds that.

Flow:  agent.py -> MultiAgentBuilder -> build_orchestrator(config) -> <mode>.build(config)

The mode comes from the optional ``orchestration`` block of the root agent config::

    orchestration:
      mode: swarm          # agents_as_tools (default when the block is missing) | swarm

Each mode is one file in this folder (``agents_as_tools.py``, ``swarm.py``) with a
``build(config)`` function. The file is loaded by name, because the scaffolder deletes the modes
a payload doesn't use.

The two helpers at the bottom let ``main.py`` handle every mode the same way, whether the
result is a single ``Agent`` or a ``Swarm``.
"""

from __future__ import annotations

import importlib.util
import re
from typing import Any

from strands import Agent

from src.root_agent.tool_agents.agent_builder import ConfigError
from src.utils.log_helper import get_logger
from src.utils.module_loader import load_feature_module

logger = get_logger(__name__)

DEFAULT_MODE = "agents_as_tools"
_MODE_MODULE = "src.root_agent.orchestration.{}"
_SAFE_MODE = re.compile(r"^[a-z][a-z0-9_]*$")


def selected_mode(config: dict[str, Any]) -> str:
    """The mode named in ``config["orchestration"]["mode"]``, or ``agents_as_tools``."""
    block = config.get("orchestration")
    if block is None:
        return DEFAULT_MODE
    if not isinstance(block, dict):
        raise ConfigError("'orchestration' must be a mapping, e.g. {mode: swarm}")
    mode = block.get("mode") or DEFAULT_MODE
    if not isinstance(mode, str) or not _SAFE_MODE.fullmatch(mode):
        raise ConfigError(
            f"Invalid orchestration mode {mode!r}: use lowercase letters, digits, '_'"
        )
    return mode


def validate_orchestration(config: dict[str, Any]) -> str:
    """Check the selected mode's file exists in this repository, without building anything."""
    mode = selected_mode(config)
    if importlib.util.find_spec(_MODE_MODULE.format(mode)) is None:
        raise ConfigError(
            f"Orchestration mode '{mode}' is not supported or not included in this repository"
        )
    return mode


def build_orchestrator(config: dict[str, Any]) -> Any:
    """Build the runnable system: an ``Agent`` (agents_as_tools) or a ``Swarm`` (swarm)."""
    mode = selected_mode(config)
    module = load_feature_module(_MODE_MODULE, mode, "orchestration mode", ConfigError)
    logger.info("🔍 Building orchestration mode: %s", mode)
    return module.build(config)


def orchestrator_name(orchestrator: Any) -> str:
    """The system's name. An ``Agent`` has ``.name``; a ``Swarm`` only has ``.id``."""
    return str(getattr(orchestrator, "name", None) or getattr(orchestrator, "id", ""))


def agents_in(orchestrator: Any) -> list[Agent]:
    """Every Strands ``Agent`` that takes part in a run: the agent itself, or each swarm node."""
    if isinstance(orchestrator, Agent):
        return [orchestrator]
    nodes = getattr(orchestrator, "nodes", None)
    if not isinstance(nodes, dict):
        return []
    return [n.executor for n in nodes.values() if isinstance(getattr(n, "executor", None), Agent)]


def result_text(result: Any) -> str:
    """The answer to send back to the caller.

    A single agent's result is already the answer. A swarm result holds one result per node, and
    the answer is the one from the node that ran last, because it replied without handing off.
    """
    history = getattr(result, "node_history", None)
    results = getattr(result, "results", None)
    if history and isinstance(results, dict):
        last_node = getattr(history[-1], "node_id", None)
        if last_node in results:
            return str(results[last_node]).removesuffix("\n")
    return str(result)
