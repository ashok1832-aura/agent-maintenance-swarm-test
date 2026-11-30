"""Attach an Amazon Bedrock Knowledge Base to an agent, as Strands memory (not as a tool).

    knowledgeBase:
      BedrockKnowledgeBaseStore:
        name: hr_policies
        description: Company HR policies
        knowledge_base_id: KB123
        knowledge_base_type: VECTOR   # optional; skips a live GetKnowledgeBase call at startup

Two Strands pieces work together:
- ``BedrockKnowledgeBaseStore`` is the connection to the Knowledge Base (where the data lives).
- ``MemoryManager`` is what ``Agent(memory_manager=...)`` accepts (how the agent uses it). It
  gives the agent a ``search_memory`` tool and adds relevant results to the agent's context.
"""

from __future__ import annotations

from typing import Any

from strands.memory import MemoryManager
from strands.vended_memory_stores.bedrock_knowledge_base import BedrockKnowledgeBaseStore

from src.utils.log_helper import get_logger

logger = get_logger(__name__)


def build_memory_manager(config: dict[str, Any]) -> MemoryManager | None:
    """The agent's ``MemoryManager``, or ``None`` when its config has no ``knowledgeBase``."""
    kb_block = config.get("knowledgeBase")
    if not kb_block:
        return None
    store_config: dict[str, Any] | None = kb_block.get("BedrockKnowledgeBaseStore")
    if not store_config:
        raise ValueError("'knowledgeBase' block must contain a 'BedrockKnowledgeBaseStore' key")
    for key in ("name", "knowledge_base_id"):
        if not store_config.get(key):
            raise ValueError(f"BedrockKnowledgeBaseStore requires a '{key}'")

    backend: dict[str, Any] = {"knowledge_base_id": store_config["knowledge_base_id"]}
    # The store creates its AWS client right away, so give it the agent's own region.
    region = config.get("model", {}).get("BedrockModel", {}).get("region_name")
    if region:
        backend["region_name"] = region
    if store_config.get("knowledge_base_type"):
        backend["knowledge_base_type"] = store_config["knowledge_base_type"]

    # The ignores below: the strands type stubs mark this class abstract and `config` as a strict
    # TypedDict; neither matches the runtime API, which works as called here.
    store = BedrockKnowledgeBaseStore(  # type: ignore[abstract]
        name=store_config["name"],
        description=store_config.get("description", ""),
        config=backend,  # type: ignore[arg-type]
    )
    # Read-only: the default settings give the agent a search tool but no tool to write.
    manager = MemoryManager(stores=[store])
    logger.info(
        "✅ Built memory manager for knowledge base: %s (%s)",
        store_config["name"],
        backend["knowledge_base_id"],
    )
    return manager
