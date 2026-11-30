"""Let Fiddler type Strands spans as Agent / Chain / LLM / Tool. See common/README.md § "Layer 1".

A workaround for Fiddler server behaviour (verified on 26.27.0): spans from the instrumentation
scope named exactly ``strands.telemetry.tracer`` — Strands' own — are re-typed server-side, and only
``chat`` (llm) and ``execute_tool`` (tool) survive; everything else, agents included, is stored as
"unknown" whatever the span says. From any other scope Fiddler applies its documented typing:
``gen_ai.operation.name`` ``invoke_agent`` → agent, ``chat`` → llm, ``execute_tool`` → tool, and an
explicit ``fiddler.span.type`` (required by Fiddler's attribute spec) is honoured.

So Strands' shared tracer is pointed at ``STRANDS_SCOPE``, and every span Fiddler has no type for
(event-loop cycles, memory, Swarm/Graph orchestration, MCP client calls) — which Fiddler's export
docs say defaults to chain, but the server stores as "unknown" — is stamped ``chain`` with the SDK's
own constant. Delete this once Fiddler types these spans itself.
"""

from __future__ import annotations

from typing import Any

from fiddler_otel.attributes import FiddlerSpanAttributes, SpanType
from opentelemetry.sdk.trace import SpanProcessor

from common.shared.log_helper import get_logger

logger = get_logger(__name__)

STRANDS_SCOPE = "strands.agents"
# The gen_ai.operation.name values Fiddler types by itself (its documented mapping).
_TYPED_BY_FIDDLER = frozenset({"invoke_agent", "chat", "execute_tool"})


def route_strands_spans(tracer_provider: Any) -> None:
    """Emit Strands' spans under ``STRANDS_SCOPE`` instead of ``strands.telemetry.tracer``."""
    from strands.telemetry import get_tracer

    get_tracer().tracer = tracer_provider.get_tracer(STRANDS_SCOPE)


class ChainSpanProcessor(SpanProcessor):
    """Stamp ``chain`` on spans Fiddler has no type for. Keyed on the span name's first word: Strands
    sets attributes after creating a span, so they are not there yet at ``on_start``."""

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        try:
            if span.name.split(" ", 1)[0] not in _TYPED_BY_FIDDLER:
                span.set_attribute(FiddlerSpanAttributes.TYPE, SpanType.CHAIN)
        except Exception as exc:  # noqa: BLE001 - telemetry must never break the agent
            logger.debug("Chain stamping skipped: %s", exc)
