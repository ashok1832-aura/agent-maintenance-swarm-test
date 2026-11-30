"""Put each LLM call's retrieval context on its own ``chat`` span. See common/README.md § "Layer 1".

A shim for strands-agents newer than fiddler-strands supports (0.8.0: 1.19–1.33). From Strands
1.34 on, ``AfterModelCallEvent`` fires after the chat span has ended, so fiddler-strands' hook
writes ``gen_ai.llm.context`` onto the event-loop-cycle span, and Fiddler's faithfulness rules
(which read ``retrieval_context`` from the span itself) never see it on the LLM span.

The value is still the SDK's own: ``fiddler_session`` registers, for the call about to start, a
callable that runs ``set_llm_context`` and returns ``get_llm_context``. This processor calls it as
the chat span starts — after the memory manager's injection middleware, so the documents injected
for this very call are included. On a supported Strands version the SDK's hook then writes the
same value to the same span. Delete this once fiddler-strands supports the Strands version in use.
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from fiddler_otel.attributes import FiddlerSpanAttributes
from opentelemetry.sdk.trace import SpanProcessor

from common.shared.log_helper import get_logger

logger = get_logger(__name__)

# Reports the context of the model call about to start; set in BeforeModelCallEvent, cleared in
# AfterModelCallEvent. Hooks run in the model call's own task; each agent-as-tool runs in its own.
CURRENT_CONTEXT: ContextVar[Callable[[], str | None] | None] = ContextVar("fiddler_llm_context", default=None)


class LLMContextProcessor(SpanProcessor):
    def on_start(self, span: Any, parent_context: Any = None) -> None:
        try:
            report = CURRENT_CONTEXT.get()
            if report is None or span.name != "chat":  # Strands' name for its model-call span
                return
            context = report()
            if context:
                span.set_attribute(FiddlerSpanAttributes.LLM_CONTEXT, context)
        except Exception as exc:  # noqa: BLE001 - telemetry must never break the agent
            logger.debug("LLM context stamping skipped: %s", exc)
