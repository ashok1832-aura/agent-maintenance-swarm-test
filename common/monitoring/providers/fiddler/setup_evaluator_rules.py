"""Attach Fiddler Evaluator Rules to the agent's Application (Layer 3). Fiddler then scores every
matching live span server-side. See common/README.md § "Layer 3 — Monitoring".

    python -m common.monitoring.providers.fiddler.setup_evaluator_rules
"""

from __future__ import annotations

import json
import random
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from typing import Any

from dotenv import load_dotenv

from common.observability.providers.fiddler.setup_observability import provision_fiddler_entities, scrub_secret
from common.shared.config import get_config
from common.shared.log_helper import get_logger

logger = get_logger(__name__)

# Evaluator type → its inputs mapped onto Fiddler's semantic concepts (input, output,
# retrieval_context, system_instructions, tool_input, tool_output — anything else is a 400).
RULES: dict[str, dict[str, str]] = {
    "ftl_prompt_safety": {"text": "input"},
    "sentiment_analysis": {"text": "output"},
    "pii_detection": {"text": "output"},
    "ftl_response_faithfulness": {"context": "retrieval_context", "response": "output"},
    "coherence": {"prompt": "input", "response": "output"},
    "conciseness": {"response": "output"},
    "rag_faithfulness": {"user_query": "input", "retrieved_documents": "retrieval_context", "rag_response": "output"},
}
JUDGE_RULES = frozenset({"coherence", "conciseness", "rag_faithfulness"})  # need an LLM judge

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
_MAX_ATTEMPTS, _BASE_DELAY, _MAX_DELAY = 6, 4.0, 60.0


def fiddler_request(method: str, url: str, token: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """One JSON call to the Fiddler REST API; 429/5xx and network errors are retried with backoff."""
    request = urllib.request.Request(
        url, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"},
    )
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read() or b"{}")  # type: ignore[no-any-return]
        except (urllib.error.URLError, TimeoutError) as exc:
            status = getattr(exc, "code", None)  # None for a network error
            if attempt == _MAX_ATTEMPTS or (status is not None and status not in _RETRYABLE_STATUS):
                raise
            retry_after = str((getattr(exc, "headers", None) or {}).get("Retry-After") or "")
            delay = float(retry_after) if retry_after.isdigit() else min(_BASE_DELAY * 2 ** (attempt - 1), _MAX_DELAY)
            logger.warning("Fiddler API %s %s failed (%s, attempt %d/%d); retrying in %.0fs",
                           method, url.split("/v3/")[-1], status or exc, attempt, _MAX_ATTEMPTS, delay)
            time.sleep(delay * random.uniform(1, 1.25))
    raise RuntimeError("unreachable")


def provision_evaluator_rules(
    *, fiddler_url: str, fiddler_token: str, application_id: str, agent_name: str, judge_ready: bool = False,
) -> dict[str, str]:
    """Create each rule once. Returns ``{evaluator_type: status}`` — created · auto_created (the
    tenant had no evaluator of that type, so one was created too) · skipped (already attached) ·
    no_judge · error."""
    base_url = fiddler_url.rstrip("/")
    evaluators = fiddler_request("GET", f"{base_url}/v3/evaluators?limit=200", fiddler_token)["data"]["items"]
    evaluator_ids: dict[str, str] = {}
    for evaluator in evaluators:
        evaluator_ids.setdefault(evaluator["enrichment_name"], evaluator["id"])
    # A judge evaluator we create needs the tenant's model/credential ids: borrow an existing judge's.
    judge_configs = (e.get("enrichment_config") or {} for e in evaluators)
    judge_config = next(({"model_id": c["model_id"], "credential_id": c["credential_id"]}
                         for c in judge_configs if c.get("model_id") and c.get("credential_id")), None)

    results: dict[str, str] = {}
    for evaluator_type, mapping in RULES.items():
        is_judge = evaluator_type in JUDGE_RULES
        missing = evaluator_type not in evaluator_ids
        if is_judge and (not judge_ready or (missing and not judge_config)):
            results[evaluator_type] = "no_judge"
            continue
        posting_rule = False
        try:
            if missing:
                evaluator_ids[evaluator_type] = fiddler_request("POST", f"{base_url}/v3/evaluators", fiddler_token, {
                    "name": f"{agent_name}_{evaluator_type}_auto", "enrichment_name": evaluator_type,
                    "enrichment_config": judge_config if is_judge else {},
                })["data"]["id"]
            posting_rule = True
            fiddler_request("POST", f"{base_url}/v3/evaluator-rules", fiddler_token, {
                "name": f"{agent_name}-{evaluator_type}", "application_id": application_id,
                "evaluator_id": evaluator_ids[evaluator_type], "mapped_semantic_names": mapping,
            })
            results[evaluator_type] = "auto_created" if missing else "created"
        except Exception as exc:  # noqa: BLE001 - one failed rule must not stop the others
            exists = posting_rule and getattr(exc, "code", None) == 409  # already attached: left as it is
            if not exists:
                detail = exc.read()[:400] if isinstance(exc, urllib.error.HTTPError) else ""
                logger.error("❌ %s rule failed: %s %s", evaluator_type, exc, detail)
            results[evaluator_type] = "skipped" if exists else "error"
    return results


def main() -> int:
    load_dotenv()
    cfg = get_config()
    if not (cfg.fiddler_url and cfg.fiddler_token and cfg.agent_name):
        logger.error("FIDDLER_URL, FIDDLER_TOKEN and AGENT_NAME are required to provision evaluator rules.")
        return 1
    try:
        application_id = provision_fiddler_entities(
            fiddler_url=cfg.fiddler_url, fiddler_token=cfg.fiddler_token, agent_name=cfg.agent_name,
            override_id=cfg.fiddler_tracing_application_id,
        )
        results = provision_evaluator_rules(
            fiddler_url=cfg.fiddler_url, fiddler_token=cfg.fiddler_token, application_id=application_id,
            agent_name=cfg.agent_name, judge_ready=cfg.evaluator_judge_ready(),
        )
    except Exception as exc:
        logger.error("❌ Evaluator-rule provisioning failed: %s", scrub_secret(exc, cfg.fiddler_token))
        return 1
    logger.info("📊 Evaluator rules: %s", dict(Counter(results.values())))
    return 1 if "error" in results.values() else 0


if __name__ == "__main__":
    sys.exit(main())
