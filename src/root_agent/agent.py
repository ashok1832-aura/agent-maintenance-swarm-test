"""Builds ``root_agent`` once, when the container starts; ``src/main.py`` imports it.

``root_agent`` is an ``Agent`` (agents_as_tools) or a ``Swarm`` (swarm). It is built from
``src/config/agent-config.yaml``, which buildspec STEP 2 must have generated already.
"""

from __future__ import annotations

from dotenv import load_dotenv

from src.root_agent.multi_agent_builder import MultiAgentBuilder
from src.root_agent.orchestration.orchestration_builder import orchestrator_name
from src.utils.log_helper import get_logger

load_dotenv()
logger = get_logger(__name__)

try:
    builder = MultiAgentBuilder("src/config/agent-config.yaml")
    builder.validate_config()
    root_agent = builder.build_root_agent()
    logger.info("✅ root_agent ready: %s", orchestrator_name(root_agent))
except Exception as _exc:
    logger.error("❌ Failed to build root_agent: %s", _exc)
    raise
