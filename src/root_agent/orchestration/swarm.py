"""Mode ``swarm``: the sub-agents hand the task to each other; no agent sits above them.

    entry agent ──handoff──> agent B ──handoff──> agent C  (replies without handing off = done)

Each ``tool_agents`` entry becomes one swarm node. The root block only names the system; it is
not a node. Optional settings under the root ``orchestration`` block::

    orchestration:
      mode: swarm
      entry_agent: diagnosis_agent     # default: the first sub-agent
      max_handoffs: 20                 # these six go straight to strands' Swarm(...)
      max_iterations: 20
      execution_timeout: 900.0         # seconds, whole run
      node_timeout: 300.0              # seconds, one agent
      repetitive_handoff_detection_window: 0
      repetitive_handoff_min_unique_agents: 0
"""

from __future__ import annotations

from typing import Any

from strands.multiagent import Swarm

from src.root_agent.tool_agents.agent_builder import AgentBuilder, ConfigError
from src.utils.log_helper import get_logger

logger = get_logger(__name__)

# orchestration setting -> the type Swarm(...) expects for it
_SETTINGS = {
    "max_handoffs": int,
    "max_iterations": int,
    "execution_timeout": float,
    "node_timeout": float,
    "repetitive_handoff_detection_window": int,
    "repetitive_handoff_min_unique_agents": int,
}


def build(config: dict[str, Any]) -> Swarm:
    """Build a Strands ``Swarm`` whose nodes are the sub-agents under ``tool_agents``.

    Strands itself rejects duplicate agent names; the two checks below cover what it doesn't.
    """
    sub_agent_configs: list[dict[str, Any]] = config.get("tool_agents") or []
    if not sub_agent_configs:
        raise ConfigError("Swarm mode needs at least one entry under 'tool_agents'")
    for sub_agent_config in sub_agent_configs:
        if sub_agent_config.get("tool_agents"):  # would otherwise be silently ignored
            raise ConfigError(
                f"Swarm agent '{sub_agent_config.get('name')}' has nested 'tool_agents', "
                "which swarm mode does not support"
            )

    sub_agents = [AgentBuilder.build(c) for c in sub_agent_configs]
    by_name = {agent.name: agent for agent in sub_agents}
    settings: dict[str, Any] = config.get("orchestration") or {}
    entry_name = settings.get("entry_agent") or sub_agents[0].name
    if entry_name not in by_name:
        raise ConfigError(
            f"orchestration.entry_agent '{entry_name}' is not one of the swarm agents: "
            f"{list(by_name)}"
        )

    swarm = Swarm(
        sub_agents,
        entry_point=by_name[entry_name],
        id=config.get("name") or "swarm",
        **{k: cast(settings[k]) for k, cast in _SETTINGS.items() if settings.get(k) is not None},
    )
    logger.info("✅ Built swarm: %s (agents=%d, entry=%s)", swarm.id, len(sub_agents), entry_name)
    return swarm
