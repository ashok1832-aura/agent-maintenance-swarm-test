"""Reads configuration from where it lives. ``config.py`` decides which source wins; the reading
itself happens only here.

- ``load_yaml(path)``          any YAML file -> dict (per-agent files, the merged config, ...)
- ``load_root_agent(path)``    the ``root_agent`` block of the merged config, or ``{}``
- ``agent_config_path()``      the merged config: ``src/config/agent-config.yaml`` (written by
                               buildspec STEP 2), or ``AGENT_CONFIG_PATH`` if set
- ``read_secret(arn)``         a Secrets Manager secret's JSON -> dict, or ``{}``

SSM Parameter Store is not read here: buildspec STEP 1 resolves SSM values into environment
variables before any Python runs, and the runtime container gets what it needs from
``agent_deploy.py`` the same way.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import boto3
import yaml

from src.utils.log_helper import get_logger

logger = get_logger(__name__)

DEFAULT_AGENT_CONFIG_PATH = "src/config/agent-config.yaml"


def agent_config_path() -> Path:
    return Path(os.getenv("AGENT_CONFIG_PATH") or DEFAULT_AGENT_CONFIG_PATH)


def load_yaml(path: str | Path) -> dict[str, Any]:
    """The file's content as a dict (``{}`` if it is empty).

    Raises ``FileNotFoundError`` if it doesn't exist, ``ValueError`` if it isn't a YAML mapping.
    """
    path = Path(path)
    if not path.exists():
        logger.error("❌ Configuration file not found: %s", path)
        raise FileNotFoundError(f"Configuration file not found: {path}")
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping, not {type(data).__name__}")
    return data


def load_root_agent(path: Path) -> dict[str, Any]:
    """``root_agent`` from the merged config, or ``{}`` when the file doesn't exist yet (unit
    tests, local scripts). An unreadable file is logged, not fatal: env values still apply.
    """
    if not path.exists():
        return {}
    try:
        root = load_yaml(path).get("root_agent")
    except (OSError, ValueError):
        logger.warning("⚠️ Could not read %s; using environment variables only", path, exc_info=True)
        return {}
    return root if isinstance(root, dict) else {}


def read_secret(secret_arn: str) -> dict[str, str]:
    """The secret's JSON object as a dict, or ``{}`` if it can't be read (logged, never raised).

    The region is taken from the ARN, so this works without ``AWS_REGION``.
    """
    try:
        region = secret_arn.split(":")[3] if secret_arn.startswith("arn:") else None
        client = boto3.client("secretsmanager", region_name=region or None)
        secret = json.loads(client.get_secret_value(SecretId=secret_arn)["SecretString"])
    except Exception:
        logger.warning("⚠️ Could not read secret %s", secret_arn, exc_info=True)
        return {}
    if not isinstance(secret, dict):
        logger.warning("⚠️ Secret %s is not a JSON object", secret_arn)
        return {}
    return {key: str(value) for key, value in secret.items() if value}
