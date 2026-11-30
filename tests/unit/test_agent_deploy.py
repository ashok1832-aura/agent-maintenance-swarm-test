"""Unit tests for src/agent_deploy.py.

``deploy()`` itself (live AgentCore calls) is not unit tested — it requires a
real AWS environment. Image build/push lives entirely in buildspec.yml, not in
this module, so there's nothing docker/ECR-related to test here. The pure and
boto3-mocked helpers are covered below.
"""

from unittest.mock import MagicMock, patch

from src.agent_deploy import (
    _build_observability_env,
    _create_or_update_agent_runtime,
    _find_agent_runtime_id,
)


class TestFindAgentRuntimeId:
    def test_returns_id_on_name_match(self) -> None:
        mock_client = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [
            {
                "agentRuntimes": [
                    {"agentRuntimeName": "other", "agentRuntimeId": "id-1"},
                    {"agentRuntimeName": "orchestrator", "agentRuntimeId": "id-2"},
                ]
            }
        ]
        mock_client.get_paginator.return_value = mock_paginator
        assert _find_agent_runtime_id(mock_client, "orchestrator") == "id-2"

    def test_returns_none_when_no_match(self) -> None:
        mock_client = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [{"agentRuntimes": []}]
        mock_client.get_paginator.return_value = mock_paginator
        assert _find_agent_runtime_id(mock_client, "orchestrator") is None


class TestCreateOrUpdateAgentRuntime:
    def test_creates_when_no_existing_runtime(self) -> None:
        mock_client = MagicMock()
        mock_client.create_agent_runtime.return_value = {"agentRuntimeArn": "arn:new"}
        with (
            patch("src.agent_deploy.boto3.client", return_value=mock_client),
            patch("src.agent_deploy._find_agent_runtime_id", return_value=None),
        ):
            arn = _create_or_update_agent_runtime(
                "orchestrator",
                "123.dkr.ecr.us-west-2.amazonaws.com/repo:latest",
                "role-arn",
                "us-west-2",
            )
        assert arn == "arn:new"
        mock_client.create_agent_runtime.assert_called_once()
        mock_client.update_agent_runtime.assert_not_called()

    def test_updates_when_existing_runtime_found(self) -> None:
        mock_client = MagicMock()
        mock_client.update_agent_runtime.return_value = {"agentRuntimeArn": "arn:updated"}
        with (
            patch("src.agent_deploy.boto3.client", return_value=mock_client),
            patch("src.agent_deploy._find_agent_runtime_id", return_value="existing-id"),
        ):
            arn = _create_or_update_agent_runtime(
                "orchestrator",
                "123.dkr.ecr.us-west-2.amazonaws.com/repo:latest",
                "role-arn",
                "us-west-2",
            )
        assert arn == "arn:updated"
        mock_client.update_agent_runtime.assert_called_once()
        args, kwargs = mock_client.update_agent_runtime.call_args
        assert kwargs["agentRuntimeId"] == "existing-id"
        mock_client.create_agent_runtime.assert_not_called()


class TestBuildObservabilityEnv:
    def test_passes_url_and_secret_arn_never_the_token(self) -> None:
        cfg = MagicMock(
            observability_platform="fiddler",
            fiddler_secret_arn="arn:aws:secretsmanager:us-east-1:1:secret:fiddler",
            fiddler_url="https://acme.fiddler",
            fiddler_token="t0k",
            fiddler_tracing_application_id=None,
            agent_name="orchestrator",
            fiddler_capture_content=False,
        )
        env = _build_observability_env(cfg)
        assert env == {
            "FIDDLER_URL": "https://acme.fiddler",
            "FIDDLER_SECRET_ARN": "arn:aws:secretsmanager:us-east-1:1:secret:fiddler",
            "AGENT_NAME": "orchestrator",
        }

    def test_empty_when_fiddler_not_selected(self) -> None:
        assert _build_observability_env(MagicMock(observability_platform=None)) == {}
