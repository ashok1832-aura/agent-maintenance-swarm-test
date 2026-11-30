"""ToolsBuilder: turns an agent's YAML ``tools`` section into Strands tools.

Each key under ``tools`` is a tool type, served by ``<type>_tools.py`` in this folder::

    tools:
      mcp:       [{name: crm, server_url: https://...}]          -> mcp_tools.build(entry)
      dynamodb:  [{name: inventory, table_name: Inventory}]      -> dynamodb_tools.build(entry)

A type's file is loaded only when its list has entries, because the scaffolder deletes the files
of unused types. To add a tool type, add a ``<type>_tools.py`` with ``build(entry) -> list``.
A Knowledge Base is memory, not a tool: see ``tool_agents/memory_store.py``.
"""

from __future__ import annotations

from typing import Any

from src.utils.log_helper import get_logger
from src.utils.module_loader import load_feature_module

logger = get_logger(__name__)


class ToolsBuilder:
    @classmethod
    def build(cls, tools_config: dict[str, Any]) -> list[Any]:
        """Build every tool listed in *tools_config*, as one flat list."""
        tools: list[Any] = []
        for tool_type, entries in tools_config.items():
            if not isinstance(entries, list):
                logger.warning("⚠️ tools.%s is not a list — skipping", tool_type)
                continue
            for entry in entries:
                module = load_feature_module(
                    "src.root_agent.tools.{}_tools", tool_type, "tool type"
                )
                tools.extend(module.build(entry))
        logger.info("✅ Built %d tool(s)", len(tools))
        return tools
