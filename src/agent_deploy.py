"""buildspec STEP 5: point the Bedrock AgentCore Runtime at the container image just pushed.

    STEP 4 (buildspec) builds the image and pushes it to ECR -> sets AGENT_IMAGE_URI
    STEP 5 (this file) validates the config, then creates the runtime (first deploy) or
                       updates it (later deploys), and writes deploy_result.json
    STEP 6 metadata_update.py reads deploy_result.json and reports the real outcome

This file never builds or pushes images; that stays in buildspec.yml. It always exits 0, even
when the deploy fails, so STEP 6 still runs and records the failure. Exiting non-zero here would
leave the metadata record stuck at ``in_progress``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import boto3
from dotenv import load_dotenv

if TYPE_CHECKING:  # type stubs exist only in the dev install
    from mypy_boto3_bedrock_agentcore_control.type_defs import (
        AgentRuntimeArtifactTypeDef,
        NetworkConfigurationTypeDef,
    )

from src.config.config import get_config
from src.config.config_reader import agent_config_path
from src.root_agent.multi_agent_builder import MultiAgentBuilder
from src.utils.log_helper import get_logger

load_dotenv()
logger = get_logger(__name__)


def _find_agent_runtime_id(client: Any, agent_name: str) -> str | None:
    """The id of the existing runtime called *agent_name*, or ``None`` on a first deploy."""
    for page in client.get_paginator("list_agent_runtimes").paginate():
        for runtime in page.get("agentRuntimes", []):
            if runtime["agentRuntimeName"] == agent_name:
                return str(runtime["agentRuntimeId"])
    return None


def _build_observability_env(cfg: Any) -> dict[str, str]:
    """Fiddler env vars for the runtime container, or ``{}`` when Fiddler isn't selected.

    The URL is passed as is (it isn't a secret). The token never is: only the Secrets Manager
    ARN goes in, and the container reads the token from it at startup (``Config.from_env``), so
    its execution role needs ``secretsmanager:GetSecretValue`` on that secret.
    ``OBSERVABILITY_PLATFORM`` isn't passed, because the container reads it from
    agent-config.yaml.
    """
    if (cfg.observability_platform or "").strip().lower() != "fiddler":
        return {}
    if not cfg.fiddler_secret_arn:
        logger.warning(
            "⚠️ Fiddler is selected but FIDDLER_SECRET_ARN is not set; tracing will be off"
        )
    values = {
        "FIDDLER_URL": cfg.fiddler_url,
        "FIDDLER_SECRET_ARN": cfg.fiddler_secret_arn,
        "FIDDLER_TRACING_APPLICATION_ID": cfg.fiddler_tracing_application_id,
        "AGENT_NAME": cfg.agent_name,
        "FIDDLER_CAPTURE_CONTENT": "true" if cfg.fiddler_capture_content else None,
    }
    return {key: str(value) for key, value in values.items() if value}


def _create_or_update_agent_runtime(
    agent_name: str,
    image_uri: str,
    role_arn: str,
    region: str,
    environment_variables: dict[str, str] | None = None,
) -> str:
    """Create the runtime, or update it if one with this name exists. Returns its ARN."""
    client = boto3.client("bedrock-agentcore-control", region_name=region)
    artifact: AgentRuntimeArtifactTypeDef = {"containerConfiguration": {"containerUri": image_uri}}
    network: NetworkConfigurationTypeDef = {"networkMode": "PUBLIC"}
    common: dict[str, Any] = {
        "agentRuntimeArtifact": artifact,
        "roleArn": role_arn,
        "networkConfiguration": network,
    }
    if environment_variables:  # some SDK versions reject an empty dict
        common["environmentVariables"] = environment_variables
        logger.info(
            "🔍 Injecting env vars into AgentCore Runtime: %s", sorted(environment_variables)
        )

    existing_id = _find_agent_runtime_id(client, agent_name)
    if existing_id:
        logger.info("🔍 Updating existing AgentCore Runtime: %s", existing_id)
        updated = client.update_agent_runtime(agentRuntimeId=existing_id, **common)
        return str(updated["agentRuntimeArn"])
    logger.info("🔍 Creating new AgentCore Runtime: %s", agent_name)
    created = client.create_agent_runtime(agentRuntimeName=agent_name, **common)
    return str(created["agentRuntimeArn"])


def _failed(exc: Exception) -> dict[str, str]:
    """A failed result, in the shape the metadata service expects."""
    return {"status": "failed", "error": type(exc).__name__, "detail": str(exc)}


def deploy() -> dict[str, str]:
    """Run the deploy and return its outcome. Never raises.

    ``{"status": "deployed", "resource_name": <agent name>, "endpoint": <runtime ARN>}``, or
    ``{"status": "failed", "error": <exception type>, "detail": <message>}``.
    """
    stage = "Configuration unavailable"
    try:
        cfg = get_config()
        region, image_uri, role_arn = cfg.require(
            "region", "agent_image_uri", "agentcore_execution_role_arn"
        )
        logger.info("✅ Starting deployment: region=%s", region)

        stage = "Config validation failed"
        builder = MultiAgentBuilder(agent_config_path())
        builder.validate_config()
        agent_name = builder.name
        logger.info("✅ Config validated for agent: %s", agent_name)
        if cfg.agentcore_gateway_url:
            logger.info("✅ Agent Gateway routing enabled: %s", cfg.agentcore_gateway_url)

        stage = "Deployment to Bedrock AgentCore Runtime failed"
        arn = _create_or_update_agent_runtime(
            agent_name,
            image_uri,
            role_arn,
            region,
            environment_variables=_build_observability_env(cfg),
        )
    except Exception as exc:
        logger.error("❌ %s: %s", stage, exc)
        return _failed(exc)

    logger.info("✅ Deployment complete. Agent Runtime ARN: %s", arn)
    return {"status": "deployed", "resource_name": agent_name, "endpoint": arn}


if __name__ == "__main__":
    result = deploy()
    result_path = Path(os.getenv("DEPLOY_RESULT_PATH", "deploy_result.json"))
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(result), encoding="utf-8")
    logger.info("✅ Wrote deploy result to %s (status=%s)", result_path, result["status"])
    sys.exit(0)  # always 0 — see the module docstring
