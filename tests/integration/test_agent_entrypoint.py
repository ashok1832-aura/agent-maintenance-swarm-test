"""``src/root_agent/agent.py`` builds the real system from the repo's own config at import time,
exactly as the container does on startup. AWS and MCP calls are mocked.

Needs ``src/config/agent-config.yaml``, which buildspec STEP 2 generates in a scaffolded repo
(``uv run python -m src.config.agent_config_generator``). Skipped when it doesn't exist.
"""

import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.root_agent.multi_agent_builder import MultiAgentBuilder
from src.root_agent.orchestration.orchestration_builder import agents_in, orchestrator_name

_CONFIG = Path("src/config/agent-config.yaml")
pytestmark = pytest.mark.skipif(not _CONFIG.exists(), reason="agent-config.yaml not generated")


def test_root_agent_builds_from_repo_config() -> None:
    sys.modules.pop("src.root_agent.agent", None)
    kb_client = MagicMock()
    kb_client.get_knowledge_base.return_value = {
        "knowledgeBase": {"knowledgeBaseConfiguration": {"type": "VECTOR"}}
    }
    with (
        patch("boto3.client", return_value=kb_client),
        patch("boto3.resource", return_value=MagicMock()),
        patch("strands.tools.mcp.MCPClient.load_tools", return_value=[]),
    ):
        module = importlib.import_module("src.root_agent.agent")

    # An Agent (agents_as_tools) or a Swarm (swarm), named after the config's root agent.
    assert orchestrator_name(module.root_agent) == MultiAgentBuilder(_CONFIG).name
    assert agents_in(module.root_agent)
