"""Integration tests exercising the full config-merge + agent-build pipeline."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from src.config.agent_config_generator import merge_agent_config
from src.root_agent.multi_agent_builder import MultiAgentBuilder

_MODEL = {"provider": "bedrock", "BedrockModel": {"model_id": "anthropic.claude", "temperature": 0}}

# Stands in for what the scaffolder renders and commits when it creates the repository: a root
# config pointing at one file per sub-agent. Written here rather than read from the tree so the
# test states the shape it depends on, and still runs in a skeleton checkout no scaffold filled in.
_ROOT_AGENT = {
    "root_agent": {
        "agent_type": "Agent",
        "name": "orchestrator",
        "description": "routes to sub-agents",
        "model": _MODEL,
        "system_prompt": "You route queries.",
        "tool_agents": [
            {"config_path": "tool_agents/knowledge_article_agent.yaml"},
            {"config_path": "tool_agents/product_agent.yaml"},
        ],
    }
}

_TOOL_AGENTS = {
    "knowledge_article_agent": {
        "agent_type": "Agent",
        "name": "knowledge_article_agent",
        "description": "answers from the knowledge base",
        "model": _MODEL,
        "system_prompt": "Answer from the KB.",
        "knowledgeBase": {
            "BedrockKnowledgeBaseStore": {
                "name": "kb_name",
                "description": "kb_description",
                "knowledge_base_id": "KB123",
            }
        },
        "tools": None,
    },
    "product_agent": {
        "agent_type": "Agent",
        "name": "product_agent",
        "description": "answers product questions",
        "model": _MODEL,
        "system_prompt": "Answer product questions.",
        "knowledgeBase": None,
        "tools": {"mcp": [{"name": "products", "server_url": "http://localhost"}]},
    },
}


@pytest.fixture
def rendered_config(tmp_path: Path) -> tuple[Path, Path]:
    """The scaffolder's output: root_agent.yaml plus one tool_agents/<name>.yaml per sub-agent.

    Rendering itself is not exercised here — it moved to aura-agent-builder-orchestrator-aws and
    is tested there. What this repository owns, and what these tests cover, is merging that YAML
    and building agents from the result.
    """
    yaml_config = tmp_path / "yaml-config"
    tool_agents_dir = yaml_config / "tool_agents"
    tool_agents_dir.mkdir(parents=True, exist_ok=True)

    root_config = yaml_config / "root_agent.yaml"
    root_config.write_text(yaml.dump(_ROOT_AGENT, sort_keys=False), encoding="utf-8")
    for name, agent in _TOOL_AGENTS.items():
        (tool_agents_dir / f"{name}.yaml").write_text(
            yaml.dump(agent, sort_keys=False), encoding="utf-8"
        )
    return root_config, tool_agents_dir


class TestFullConfigMerge:
    def test_full_config_merge(self, rendered_config: tuple[Path, Path], tmp_path: Path) -> None:
        root_config, tool_agents_dir = rendered_config
        out_path = tmp_path / "agent-config.yaml"
        result_path = merge_agent_config(
            root_config_path=root_config,
            tool_agents_dir=tool_agents_dir,
            output_path=out_path,
        )

        assert result_path == out_path
        merged = yaml.safe_load(out_path.read_text(encoding="utf-8"))

        agent = merged["root_agent"]
        assert agent["name"] == "orchestrator"
        assert "tool_agents" in agent

        tool_agent_names = {ta["name"] for ta in agent["tool_agents"]}
        assert tool_agent_names == {"knowledge_article_agent", "product_agent"}


class TestBuildRootAgentNoDeploy:
    def test_build_root_agent_no_deploy(
        self, rendered_config: tuple[Path, Path], tmp_path: Path
    ) -> None:
        # The sample uses agents_as_tools and an MCP tool; a repo scaffolded without either
        # doesn't ship that code (include.yaml), so the test doesn't apply there.
        pytest.importorskip("src.root_agent.orchestration.agents_as_tools")
        pytest.importorskip("src.root_agent.tools.mcp_tools")
        root_config, tool_agents_dir = rendered_config
        merged_path = tmp_path / "agent-config.yaml"
        merge_agent_config(
            root_config_path=root_config,
            tool_agents_dir=tool_agents_dir,
            output_path=merged_path,
        )

        # The KB id and MCP server are placeholders, so the AWS client and the MCP connection
        # are mocked: this checks our wiring, not live AWS.
        mock_client = MagicMock()
        mock_client.get_knowledge_base.return_value = {
            "knowledgeBase": {"knowledgeBaseConfiguration": {"type": "VECTOR"}}
        }
        with (
            patch("boto3.client", return_value=mock_client),
            patch("strands.tools.mcp.MCPClient.load_tools", return_value=[]),
        ):
            builder = MultiAgentBuilder(merged_path)
            builder.validate_config()
            agent = builder.build_root_agent()

        assert agent is not None
        assert agent.name == "orchestrator"
        # Strands may add tools of its own, so check ours are present rather than the exact set.
        assert {"knowledge_article_agent", "product_agent"} <= set(agent.tool_names)
