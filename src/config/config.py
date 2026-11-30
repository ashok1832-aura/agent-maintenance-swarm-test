"""Runtime settings, read once. ``config_reader.py`` reads the sources; this file decides
which one wins. Highest priority first:

    1. an environment variable
    2. the merged src/config/agent-config.yaml (only for values the agent's YAML describes)
    3. Secrets Manager (only the Fiddler token, see below)
    4. a default (None, unless noted)

Environment values are set by the platform: buildspec STEP 1 reads them from SSM Parameter
Store / Secrets Manager for the build, and AgentCore sets ``AWS_REGION`` in the container.

Fiddler: the URL is plain config (SSM -> ``FIDDLER_URL``). The token lives only in Secrets
Manager, as JSON ``{"FIDDLER_TOKEN": "..."}``: the runtime container gets just the secret's ARN
(``FIDDLER_SECRET_ARN``) and reads the token from it once, at startup, when Fiddler is the
selected platform. In the build, buildspec has already put the token in ``FIDDLER_TOKEN``.

Nothing is required up front, because each process needs different values: the container never
has the deploy-only ones. ``agent_deploy.py`` calls ``require(...)`` for what it needs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from src.config.config_reader import agent_config_path, load_root_agent, read_secret

# field -> the environment variable it is read from (also used in "missing" errors)
_ENV_VARS = {
    "region": "AWS_REGION",
    "agent_name": "AGENT_NAME",
    "observability_platform": "OBSERVABILITY_PLATFORM",
    "agentcore_gateway_url": "AGENTCORE_GATEWAY_URL",
    "agentcore_execution_role_arn": "AGENTCORE_EXECUTION_ROLE_ARN",
    "agent_image_uri": "AGENT_IMAGE_URI",
    "fiddler_secret_arn": "FIDDLER_SECRET_ARN",
    "fiddler_url": "FIDDLER_URL",
    "fiddler_token": "FIDDLER_TOKEN",
    "fiddler_tracing_application_id": "FIDDLER_TRACING_APPLICATION_ID",
    "fiddler_capture_content": "FIDDLER_CAPTURE_CONTENT",
}


@dataclass(frozen=True)
class Config:
    region: str | None  # env, else the root agent's model.BedrockModel.region_name
    agent_name: str  # env, else root_agent.name, else "strands-agent"
    observability_platform: str | None  # env, else Observability.Platform_Name, e.g. "fiddler"
    agentcore_gateway_url: str | None  # required when agentgateway: true
    agentcore_execution_role_arn: str | None  # deploy only: the role AgentCore runs as
    agent_image_uri: str | None  # deploy only: the image buildspec just pushed
    fiddler_secret_arn: str | None  # Secrets Manager secret holding the Fiddler token
    fiddler_url: str | None  # env FIDDLER_URL (from SSM), else Observability.Fiddler.url
    fiddler_token: str | None  # env (build), else read from the secret (container)
    fiddler_tracing_application_id: str | None  # optional fixed Fiddler application id
    fiddler_capture_content: bool  # include prompts/responses in traces (1/true/yes/on)

    @classmethod
    def from_env(cls, config_path: Path | None = None) -> Config:
        root = load_root_agent(config_path or agent_config_path())
        observability = root.get("Observability") or {}
        fiddler = observability.get("Fiddler") or {}
        bedrock = (root.get("model") or {}).get("BedrockModel") or {}
        yaml_values: dict[str, Any] = {
            "region": bedrock.get("region_name"),
            "agent_name": root.get("name"),
            "observability_platform": observability.get("Platform_Name"),
            "fiddler_url": fiddler.get("url"),
            "fiddler_capture_content": fiddler.get("capture_content"),
        }

        def get(field: str) -> str | None:
            value = os.getenv(_ENV_VARS[field]) or yaml_values.get(field)
            return None if value is None or value == "" else str(value).strip()

        platform = get("observability_platform")
        fiddler_secret_arn = get("fiddler_secret_arn")
        fiddler_token = get("fiddler_token")
        if (platform or "").lower() == "fiddler" and fiddler_secret_arn and not fiddler_token:
            fiddler_token = read_secret(fiddler_secret_arn).get("FIDDLER_TOKEN")

        return cls(
            region=get("region"),
            agent_name=get("agent_name") or "strands-agent",
            observability_platform=platform,
            agentcore_gateway_url=get("agentcore_gateway_url"),
            agentcore_execution_role_arn=get("agentcore_execution_role_arn"),
            agent_image_uri=get("agent_image_uri"),
            fiddler_secret_arn=fiddler_secret_arn,
            fiddler_url=get("fiddler_url"),
            fiddler_token=fiddler_token,
            fiddler_tracing_application_id=get("fiddler_tracing_application_id"),
            fiddler_capture_content=(get("fiddler_capture_content") or "").lower()
            in ("1", "true", "yes", "on"),
        )

    def require(self, *fields: str) -> list[str]:
        """The values of *fields*, in order; raises if any is unset."""
        missing = [_ENV_VARS[f] for f in fields if not getattr(self, f)]
        if missing:
            raise RuntimeError(
                f"Required setting(s) not set: {', '.join(missing)}. "
                "Set them as environment variables (buildspec resolves them from SSM)."
            )
        return [str(getattr(self, f)) for f in fields]


@lru_cache(maxsize=1)
def get_config() -> Config:
    """The process-wide settings, read on first use."""
    return Config.from_env()
