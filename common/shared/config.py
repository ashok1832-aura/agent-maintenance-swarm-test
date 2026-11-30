"""Environment settings for the offline runners (Layers 2–3) — the only place in ``common`` that
reads ``os.environ``. Layer 1 runs inside the agent and is handed the skeleton's own config.
"""

from __future__ import annotations

import os


def _env(name: str) -> str | None:
    return os.getenv(name) or None


class Config:
    def __init__(self) -> None:
        self.fiddler_url = _env("FIDDLER_URL")
        self.fiddler_token = _env("FIDDLER_TOKEN")
        self.fiddler_tracing_application_id = _env("FIDDLER_TRACING_APPLICATION_ID")  # overrides the provisioned id
        self.agent_name = _env("AGENT_NAME")  # anchors the Fiddler Project/Application names
        self.agentcore_runtime_arn = _env("AGENTCORE_RUNTIME_ARN")  # invoke via boto3 (preferred)
        self.agentcore_runtime_endpoint = _env("AGENTCORE_RUNTIME_ENDPOINT")  # invoke via HTTP (local runs)
        self.aws_region = _env("AWS_REGION") or _env("AWS_DEFAULT_REGION")
        self.eval_dataset = _env("EVAL_DATASET")  # S3 URI / HTTPS S3 URL / local path of the ground-truth CSV
        self.eval_dataset_csv_path = _env("EVAL_DATASET_CSV_PATH")
        self.fiddler_evaluator_model = _env("FIDDLER_EVALUATOR_MODEL")  # provider/model
        self.fiddler_eval_credential_name = _env("FIDDLER_EVAL_CREDENTIAL_NAME")

    def evaluator_judge_ready(self) -> bool:
        """True when a judge is configured — Fiddler rejects a model name without ``provider/``."""
        return bool(self.fiddler_eval_credential_name) and "/" in (self.fiddler_evaluator_model or "")


def get_config() -> Config:
    return Config()
