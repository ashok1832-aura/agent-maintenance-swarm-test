"""buildspec STEP 3: register this deploy with the metadata service, as ``in_progress``.

Sends ``POST /agents`` and saves the returned ``agent_id`` / ``version_id`` to
``metadata_ids.json``, so STEP 6 (``metadata_update.py``) can update that same record. Agent
details come from the merged ``src/config/agent-config.yaml``; ``REPO_NAME`` and
``SCAFFOLD_TYPE`` come from env vars. Exits 1 if registration fails, which stops the build:
an agent the platform has no record of must not be deployed.

Local run::

    METADATA_SERVICE_FUNCTION=aura-agent-metadata-service REPO_NAME=test-repo \\
        uv run python -m src.utils.metadata_create
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from src.config.config_reader import agent_config_path, load_yaml
from src.utils.log_helper import get_logger
from src.utils.metadata_client import metadata_service_function, post_with_retry

logger = get_logger(__name__)

_DEFAULT_IDS_PATH = "metadata_ids.json"
_ROOT_AGENT_KEY = "root_agent"


def register_component(
    *,
    repo_name: str,
    display_name: str,
    description: str = "",
    scaffold_type: str = "",
    multiagent: bool = True,
    project_id: str,
    workspace_id: str,
    spec: dict[str, Any] | None = None,
    metadata_fields: dict[str, Any] | None = None,
) -> tuple[str, str] | tuple[None, None]:
    """Create an ``in_progress`` record. Returns ``(agent_id, version_id)`` or ``(None, None)``.

    Required values are checked first, so a request the service would reject isn't retried.
    """
    if not metadata_service_function():
        logger.error(
            "❌ METADATA_SERVICE_FUNCTION is not set (or is a URL) — cannot register metadata. "
            "Set the Lambda function name or ARN on the project, or at "
            "<agentcore-prefix>/metadata-service-function."
        )
        return None, None

    required = {
        "repo_name": repo_name,
        "display_name": display_name,
        "project_id": project_id,
        "workspace_id": workspace_id,
    }
    missing = [name for name, value in required.items() if not value.strip()]
    if missing:
        logger.error(
            "❌ Cannot register metadata — missing required value(s): %s. "
            "repo_name/scaffold_type come from env (REPO_NAME/SCAFFOLD_TYPE); "
            "project_id/workspace_id come from root_agent in the merged agent config.",
            ", ".join(missing),
        )
        return None, None

    payload: dict[str, Any] = {
        "repo_name": repo_name,
        "display_name": display_name,
        "description": description,
        "scaffold_type": scaffold_type,
        "multiagent": multiagent,
        "spec": spec or {},
        "metadata_fields": metadata_fields or {},
        "project_id": project_id,
        "workspace_id": workspace_id,
    }

    data = post_with_retry("/agents", payload)
    if data is None:
        return None, None

    try:
        agent_id = str(data["agent_id"])
        version_id = str(data["version_id"])
    except KeyError as exc:
        logger.error("❌ Metadata service response missing %s: %s", exc, data)
        return None, None

    logger.info(
        "✅ Metadata component registered: agent_id=%s version_id=%s (action=%s version_number=%s)",
        agent_id,
        version_id,
        data.get("action"),
        data.get("version_number"),
    )
    return agent_id, version_id


def _load_merged_config(config_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(whole config, its root_agent block)``. The whole config is registered as ``spec``."""
    config = load_yaml(config_path)
    root = config.get(_ROOT_AGENT_KEY)
    if not isinstance(root, dict):
        raise ValueError(f"{config_path} has no '{_ROOT_AGENT_KEY}' object")
    return config, root


def main() -> int:
    """Register, write ``metadata_ids.json``, and return the exit code (0 only on success).

    Env: METADATA_SERVICE_FUNCTION (required), REPO_NAME (required), SCAFFOLD_TYPE,
    AGENT_CONFIG_PATH, METADATA_IDS_PATH.
    """
    repo_name = os.getenv("REPO_NAME", "")
    scaffold_type = os.getenv("SCAFFOLD_TYPE", "multiagent_orchestrator")
    config_path = agent_config_path()

    spec: dict[str, Any] = {}
    root: dict[str, Any] = {}
    try:
        spec, root = _load_merged_config(config_path)
    except (OSError, ValueError) as exc:
        logger.error(
            "❌ Could not read merged agent config %s: %s — registration cannot proceed. "
            "Run `python -m src.config.agent_config_generator` first.",
            config_path,
            exc,
        )

    metadata_fields = root.get("metadata_fields")

    agent_id, version_id = register_component(
        repo_name=repo_name,
        display_name=str(root.get("name") or repo_name),
        description=str(root.get("description") or ""),
        scaffold_type=scaffold_type,
        multiagent=bool(root.get("multiagent", True)),
        project_id=str(root.get("project_id") or ""),
        workspace_id=str(root.get("workspace_id") or ""),
        spec=spec,
        metadata_fields=metadata_fields if isinstance(metadata_fields, dict) else {},
    )

    ids_path = Path(os.getenv("METADATA_IDS_PATH", _DEFAULT_IDS_PATH))
    ids_path.parent.mkdir(parents=True, exist_ok=True)
    ids_path.write_text(
        json.dumps({"agent_id": agent_id or "", "version_id": version_id or ""}),
        encoding="utf-8",
    )
    if not (agent_id and version_id):
        logger.error(
            "❌ Metadata registration failed — no version record was created. "
            "See the errors above; the build stops here rather than deploying an agent "
            "the platform has no record of."
        )
        return 1

    logger.info(
        "✅ Wrote metadata IDs to %s (agent_id=%s version_id=%s)", ids_path, agent_id, version_id
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
