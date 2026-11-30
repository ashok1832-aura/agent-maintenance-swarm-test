"""buildspec STEP 6: report how the deploy went to the metadata service.

Reads ``metadata_ids.json`` (STEP 3: which record) and ``deploy_result.json`` (STEP 5: what
happened), then sends ``PATCH /agents/{agent_id}/versions/{version_id}`` with ``deployed`` or
``failed``. Its exit code is the build's real result: 0 only if the deploy succeeded AND was
recorded.

Local run::

    METADATA_SERVICE_FUNCTION=aura-agent-metadata-service uv run python -m src.utils.metadata_update
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from src.utils.log_helper import get_logger
from src.utils.metadata_client import metadata_service_function, patch_with_retry

logger = get_logger(__name__)

_DEFAULT_IDS_PATH = "metadata_ids.json"
_DEFAULT_RESULT_PATH = "deploy_result.json"

DEPLOYED = "deployed"
FAILED = "failed"


def update_status(
    status: str,
    *,
    agent_id: str,
    version_id: str,
    resource_name: str = "",
    endpoint: str = "",
    error: str = "",
    detail: str = "",
) -> bool:
    """Send the outcome to the service. True if it was recorded. Never raises."""
    function = metadata_service_function()

    if not (function and agent_id and version_id):
        logger.error(
            "❌ Metadata notification impossible — METADATA_SERVICE_FUNCTION, agent_id or "
            "version_id not available (function=%s agent_id=%s version_id=%s).",
            function or "(unset)",
            agent_id or "(empty)",
            version_id or "(empty)",
        )
        return False

    # The service accepts only these two statuses, each with its own fields.
    if status == DEPLOYED:
        payload: dict[str, Any] = {
            "status": DEPLOYED,
            "resource_name": resource_name,
            "endpoint": endpoint,
        }
    else:
        payload = {"status": FAILED, "error": error, "detail": detail}

    path = f"/agents/{agent_id}/versions/{version_id}"
    logger.info("▶️ Notifying metadata service: %s (status=%s)", path, payload["status"])

    if patch_with_retry(path, payload):
        logger.info("✅ Metadata service notified — status=%s", payload["status"])
        return True
    logger.error("❌ Metadata service notification failed — status=%s", payload["status"])
    return False


def _read_json(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def main() -> int:
    """Report the outcome and return the build's exit code.

    Env: METADATA_SERVICE_FUNCTION (required), METADATA_IDS_PATH, DEPLOY_RESULT_PATH.
    """
    ids_path = Path(os.getenv("METADATA_IDS_PATH", _DEFAULT_IDS_PATH))
    result_path = Path(os.getenv("DEPLOY_RESULT_PATH", _DEFAULT_RESULT_PATH))

    ids: dict[str, Any] = {}
    try:
        ids = _read_json(ids_path)
    except (OSError, ValueError) as exc:
        logger.error(
            "❌ Could not read metadata IDs file %s: %s — there is no record to update. "
            "Did `python -m src.utils.metadata_create` run first?",
            ids_path,
            exc,
        )

    try:
        result = _read_json(result_path)
    except (OSError, ValueError) as exc:
        logger.error(
            "❌ Could not read deploy result file %s: %s — cannot report status.",
            result_path,
            exc,
        )
        return 1

    status = str(result.get("status", FAILED))
    recorded = update_status(
        status,
        agent_id=str(ids.get("agent_id", "")),
        version_id=str(ids.get("version_id", "")),
        resource_name=str(result.get("resource_name", "")),
        endpoint=str(result.get("endpoint", "")),
        error=str(result.get("error", "")),
        detail=str(result.get("detail", "")),
    )

    # A green build must mean both: the deploy worked, and the platform knows it did.
    if status != DEPLOYED:
        return 1
    if not recorded:
        logger.error(
            "❌ Deploy succeeded but its status could not be recorded — failing the build. "
            "The agent IS deployed; the metadata record is stale and needs reconciling."
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
