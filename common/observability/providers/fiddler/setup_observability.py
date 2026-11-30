"""Fiddler tracing for Strands agents (Layer 1 — live traces). See common/README.md § "Layer 1".

    setup_fiddler_observability(config=...)   # once at startup, before any Agent is built
    flush_pending_traces()                    # once per invocation

Both are best-effort and never raise.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from common.shared.log_helper import get_logger

logger = get_logger(__name__)

# fiddler-evals' HTTP logger can emit the outbound Authorization header at INFO.
logging.getLogger("fiddler_evals.libs.http_client").setLevel(logging.WARNING)

_enabled: bool | None = None  # None until setup has been attempted
_telemetry: Any = None  # the StrandsTelemetry instance, once enabled


def fiddler_name(name: str) -> str:
    """Fiddler names: letters, digits and underscores, starting with a letter."""
    name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return name if name[:1].isalpha() else f"app_{name}"


def scrub_secret(text: object, secret: str | None) -> str:
    """``text`` with the token and any Bearer/Authorization value redacted — SDK errors can carry the header."""
    text = str(text).replace(secret, "***") if secret else str(text)
    return re.sub(r"(?i)(bearer\s+|authorization['\"]?\s*[:=]\s*['\"]?(?:bearer\s+)?)[^'\",\s}]+", r"\1***", text)[:400]


def provision_fiddler_entities(
    *, fiddler_url: str, fiddler_token: str, agent_name: str, override_id: str | None = None,
) -> str:
    """Get or create the agent's Fiddler Project + Application; returns ``override_id`` or the application id."""
    import fiddler_evals as fev  # not fiddler-client: its projects are ML_MODEL-scoped

    fev.init(url=fiddler_url, token=fiddler_token)
    project = fev.Project.get_or_create(name=fiddler_name(f"{agent_name}-project"))
    application = fev.Application.get_or_create(name=fiddler_name(f"{agent_name}-application"), project_id=project.id)
    return override_id or str(application.id)


def setup_fiddler_observability(*, config: Any) -> bool:
    """Send the agent's Strands spans to Fiddler. Idempotent; returns True when enabled.

    ``config`` exposes observability_platform, fiddler_url, fiddler_token, agent_name and
    (optionally) fiddler_tracing_application_id.
    """
    global _enabled
    if _enabled is None:
        _enabled = _setup(config)
    return _enabled


def _setup(config: Any) -> bool:
    token = None
    try:
        if (config.observability_platform or "").strip().lower() != "fiddler":
            logger.info("🔭 Fiddler observability disabled (Platform_Name=%s).", config.observability_platform)
            return False
        url, token = config.fiddler_url, config.fiddler_token
        if not url or not token:
            logger.warning("⚠️ Platform_Name=fiddler but FIDDLER_URL/FIDDLER_TOKEN are missing — tracing disabled.")
            return False
        _configure(url, token, config.agent_name or "strands-agent",
                   getattr(config, "fiddler_tracing_application_id", None))
        return True
    except Exception as exc:
        # Never log the traceback — some SDK errors carry the Authorization header.
        logger.error("❌ Fiddler observability setup failed (%s); continuing without it. %s",
                     type(exc).__name__, scrub_secret(exc, token))
        return False


def _configure(url: str, token: str, agent_name: str, override_id: str | None) -> None:
    """Fiddler's documented Strands wiring: StrandsTelemetry → its OTLP exporter → StrandsAgentInstrumentor."""
    from fiddler_otel.attributes import FiddlerResourceAttributes
    from fiddler_strandsagents import StrandsAgentInstrumentor
    from strands.telemetry import StrandsTelemetry

    from common.observability.providers.fiddler.llm_context import LLMContextProcessor
    from common.observability.providers.fiddler.span_routing import ChainSpanProcessor, route_strands_spans

    global _telemetry
    app_id = provision_fiddler_entities(
        fiddler_url=url, fiddler_token=token, agent_name=agent_name, override_id=override_id,
    )
    # Resource attributes through the standard variables StrandsTelemetry reads (Fiddler's
    # documented configuration); neither value is a secret.
    os.environ["OTEL_SERVICE_NAME"] = fiddler_name(agent_name)
    os.environ["OTEL_RESOURCE_ATTRIBUTES"] = ",".join(
        filter(None, (os.environ.get("OTEL_RESOURCE_ATTRIBUTES"), f"{FiddlerResourceAttributes.APPLICATION_ID}={app_id}")),
    )
    # Strands' own switch to the current GenAI conventions with content kept as span attributes:
    # LLM, tool and agent spans then carry gen_ai.input/output.messages, system_instructions and
    # tool.call.arguments/result — what Fiddler shows as Input/Output (as for MAF).
    os.environ.setdefault("OTEL_SEMCONV_STABILITY_OPT_IN", "gen_ai_latest_experimental,gen_ai_span_attributes_only")
    _telemetry = StrandsTelemetry()  # installs the global tracer provider Strands traces to
    _telemetry.tracer_provider.add_span_processor(LLMContextProcessor())  # context on chat spans (llm_context.py)
    _telemetry.tracer_provider.add_span_processor(ChainSpanProcessor())  # span types Fiddler can see (span_routing.py)
    route_strands_spans(_telemetry.tracer_provider)
    # Headers as kwargs, not OTEL_EXPORTER_OTLP_HEADERS: that parser truncates "Bearer <token>" at
    # the space, and kwargs keep the token out of os.environ.
    _telemetry.setup_otlp_exporter(
        endpoint=f"{url.rstrip('/')}/v1/traces",
        headers={"authorization": f"Bearer {token}", "fiddler-application-id": app_id},
    )
    StrandsAgentInstrumentor(_telemetry).instrument()
    logger.info("✅ Fiddler observability enabled (application_id=%s)", app_id)


def flush_pending_traces() -> None:
    """Export queued spans now, so a turn ships before AgentCore freezes the idle container."""
    if _telemetry is None:
        return
    try:
        _telemetry.tracer_provider.force_flush()
    except Exception as exc:  # noqa: BLE001 - telemetry must never break the agent
        logger.debug("flush_pending_traces skipped: %s", exc)
