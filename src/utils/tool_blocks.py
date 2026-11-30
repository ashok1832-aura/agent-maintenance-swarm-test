"""Collect the tool calls an agent made in a turn, for the ``tool_blocks`` field of /invocations.

The offline RAG evaluators run in a separate process and only see the HTTP response, so this is
how they learn what the agent's tools returned. Live tracing doesn't need it.
"""

from __future__ import annotations

from typing import Any

from src.utils.log_helper import get_logger

logger = get_logger(__name__)


def extract_tool_blocks(messages: Any) -> list[dict[str, Any]]:
    """Every ``toolUse`` / ``toolResult`` block in ``Agent.messages``, tagged with its role.

    Returns ``[]`` if anything goes wrong, so this can never fail an otherwise good answer.
    """
    try:
        return [
            {"role": msg.get("role"), **block}
            for msg in messages or []
            if isinstance(msg, dict)
            for block in msg.get("content") or []
            if isinstance(block, dict) and ("toolUse" in block or "toolResult" in block)
        ]
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.warning("⚠️ Tool-block extraction failed: %s", exc)
        return []
