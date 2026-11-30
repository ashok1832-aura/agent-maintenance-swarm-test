"""Unit tests for src/root_agent/tool_agents/memory_store.py."""

import pytest
from strands.memory import MemoryManager
from strands.vended_memory_stores.bedrock_knowledge_base import BedrockKnowledgeBaseStore

from src.root_agent.tool_agents.memory_store import build_memory_manager


def _config_with_kb() -> dict:  # type: ignore[type-arg]
    return {
        "name": "knowledge_article_agent",
        "model": {
            "BedrockModel": {
                "model_id": "global.anthropic.claude-sonnet-4-6",
                "region_name": "us-west-2",
            }
        },
        "knowledgeBase": {
            "BedrockKnowledgeBaseStore": {
                "name": "kb_name",
                "description": "kb_description",
                "knowledge_base_id": "KB123",
            }
        },
    }


class TestBuildMemoryManager:
    def test_returns_none_when_no_knowledge_base_block(self) -> None:
        assert build_memory_manager({"name": "agent_without_kb"}) is None

    def test_builds_memory_manager_from_config(self) -> None:
        manager = build_memory_manager(_config_with_kb())
        assert isinstance(manager, MemoryManager)
        stores = manager._stores  # type: ignore[attr-defined]
        assert len(stores) == 1
        assert isinstance(stores[0], BedrockKnowledgeBaseStore)
        assert stores[0].name == "kb_name"

    def test_search_memory_tool_provisioned(self) -> None:
        manager = build_memory_manager(_config_with_kb())
        assert manager is not None
        assert len(manager.tools) == 1

    def test_missing_bedrock_knowledge_base_store_key_raises(self) -> None:
        with pytest.raises(ValueError, match="BedrockKnowledgeBaseStore"):
            build_memory_manager({"knowledgeBase": {"SomeOtherStore": {}}})

    def test_missing_name_raises(self) -> None:
        with pytest.raises(ValueError, match="requires a 'name'"):
            build_memory_manager(
                {"knowledgeBase": {"BedrockKnowledgeBaseStore": {"knowledge_base_id": "KB123"}}}
            )

    def test_missing_knowledge_base_id_raises(self) -> None:
        with pytest.raises(ValueError, match="requires a 'knowledge_base_id'"):
            build_memory_manager(
                {"knowledgeBase": {"BedrockKnowledgeBaseStore": {"name": "kb_name"}}}
            )
