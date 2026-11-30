"""Per-agent Fiddler metadata through the fiddler-strands helpers. See common/README.md § "Layer 1"."""

from __future__ import annotations

import json
from typing import Any

from common.shared.log_helper import get_logger

logger = get_logger(__name__)


def bind_agent_to_session(agent: Any, *, session_id: str | None, **attributes: str | int | float | bool) -> None:
    """Group the spans of an Agent — or of a Swarm/Graph and every node in it — under ``session_id``
    (plus optional session attributes) and report each agent's LLM context. Call at the top of each
    invocation; a silent no-op without the SDK."""
    if agent is None:
        return
    nodes = getattr(agent, "nodes", None)
    if isinstance(nodes, dict):  # Swarm / Graph: the orchestration span, then each node's executor
        _bind_orchestration(agent, session_id, attributes)
        for node in nodes.values():
            bind_agent_to_session(getattr(node, "executor", None), session_id=session_id, **attributes)
        return
    attach_retrieval_context(agent)
    if not session_id:
        return
    try:
        from fiddler_strandsagents import set_conversation_id, set_session_attributes

        set_conversation_id(agent, str(session_id))
        if attributes:
            set_session_attributes(agent, **attributes)
    except Exception as exc:  # noqa: BLE001 - telemetry must never break the agent
        logger.debug("Fiddler session binding skipped: %s", exc)


def _bind_orchestration(orchestrator: Any, session_id: str | None, attributes: dict[str, Any]) -> None:
    """A Swarm/Graph is not an Agent, so fiddler-strands can't bind it; its own ``trace_attributes``
    carry the same keys fiddler-strands writes for an agent onto the ``invoke_swarm``/``invoke_graph`` span."""
    if not session_id:
        return
    try:
        from fiddler_otel.attributes import FIDDLER_USER_SESSION_ATTRIBUTE_TEMPLATE, FiddlerSpanAttributes

        orchestrator.trace_attributes[FiddlerSpanAttributes.CONVERSATION_ID] = str(session_id)
        for key, value in attributes.items():
            orchestrator.trace_attributes[FIDDLER_USER_SESSION_ATTRIBUTE_TEMPLATE.format(key=key)] = value
    except Exception as exc:  # noqa: BLE001 - telemetry must never break the agent
        logger.debug("Fiddler session binding skipped: %s", exc)


def attach_retrieval_context(agent: Any) -> None:
    """Report, as each LLM call's context (``set_llm_context``), what the agent's tools returned this
    invocation — knowledge-base, MCP and other tools, and sub-agents used as tools — plus what its
    memory manager injected. Idempotent; call it for every agent built.

    Tool results come from ``AfterToolCallEvent``. Automatic memory injection is not a tool call, so
    ``MemoryManager.search`` is wrapped too, and the memory manager's own tools are skipped so a
    ``search_memory`` result is not counted twice. ``set_llm_context`` runs as each chat span starts
    (after the injection middleware); ``llm_context.py`` triggers it and stamps the SDK's value.
    """
    if not hasattr(agent, "add_hook") or getattr(agent, "_fiddler_context_attached", False):
        return
    try:
        from fiddler_strandsagents import get_llm_context, set_llm_context
        from strands.hooks import AfterModelCallEvent, AfterToolCallEvent, BeforeInvocationEvent, BeforeModelCallEvent

        from common.observability.providers.fiddler.llm_context import CURRENT_CONTEXT
    except ImportError:
        return
    context: list[str] = []  # this invocation's; Strands never runs one Agent concurrently
    memory_tools: set[str] = set()
    manager = getattr(agent, "memory_manager", None)
    if manager is not None:
        memory_tools = {tool.tool_name for tool in manager.tools}
        search = manager.search

        async def search_and_collect(query: str, options: Any = None) -> Any:
            entries = await search(query, options)
            context.extend(entry.content for entry in entries if entry.content)
            return entries

        manager.search = search_and_collect

    def collect_tool_result(event: Any) -> None:
        if event.tool_use.get("name") not in memory_tools and (event.result or {}).get("status") == "success":
            context.append(_result_text(event.result))

    def before_model_call(event: Any) -> None:
        model = event.agent.model

        def report() -> str | None:
            set_llm_context(model, "\n\n".join(dict.fromkeys(c for c in context if c)) or None)
            return get_llm_context(model) or None

        CURRENT_CONTEXT.set(report)

    agent.add_hook(lambda _event: context.clear(), BeforeInvocationEvent)
    agent.add_hook(collect_tool_result, AfterToolCallEvent)
    agent.add_hook(before_model_call, BeforeModelCallEvent)
    agent.add_hook(lambda _event: CURRENT_CONTEXT.set(None), AfterModelCallEvent)
    agent._fiddler_context_attached = True


def _result_text(result: dict[str, Any]) -> str:
    """The text of a tool result's ``text``/``json`` content blocks."""
    parts = []
    for block in result.get("content") or []:
        if "text" in block:
            parts.append(str(block["text"]))
        elif "json" in block:
            parts.append(json.dumps(block["json"], ensure_ascii=False))
    return "\n".join(parts)
