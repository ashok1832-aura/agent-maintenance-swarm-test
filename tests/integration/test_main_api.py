"""Integration test for the FastAPI agent server (src/main.py, Option B contract).

Imports the real ``src.main`` module (which builds ``root_agent`` from the real
sample config at import time — boto3/MCP mocked as in test_agent_entrypoint.py),
then exercises the actual `/invocations` and `/ping` endpoints via FastAPI's
TestClient, with ``root_agent`` itself mocked so no live Bedrock model call is made.
"""

import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

# src.main builds the real system at import, from the config buildspec STEP 2 generates.
pytestmark = pytest.mark.skipif(
    not Path("src/config/agent-config.yaml").exists(), reason="agent-config.yaml not generated"
)


class TestMainApi:
    def test_invocations_and_ping(self) -> None:
        sys.modules.pop("src.main", None)
        sys.modules.pop("src.root_agent.agent", None)

        mock_kb_client = MagicMock()
        mock_kb_client.get_knowledge_base.return_value = {
            "knowledgeBase": {"knowledgeBaseConfiguration": {"type": "VECTOR"}}
        }
        with (
            patch("boto3.client", return_value=mock_kb_client),
            patch("boto3.resource", return_value=MagicMock()),
            patch("strands.tools.mcp.MCPClient.load_tools", return_value=[]),
        ):
            main = importlib.import_module("src.main")

        with patch.object(main, "root_agent") as mock_agent:
            mock_agent.name = "orchestrator"
            mock_agent.return_value = "Hello from the orchestrator"
            client = TestClient(main.app)

            ping_response = client.get("/ping")
            assert ping_response.status_code == 200
            assert ping_response.json() == {"status": "healthy"}

            invoke_response = client.post("/invocations", json={"input": {"prompt": "hi"}})
            assert invoke_response.status_code == 200
            body = invoke_response.json()
            assert body["output"]["message"] == "Hello from the orchestrator"
            assert body["output"]["agent"] == "orchestrator"
            mock_agent.assert_called_once_with("hi")

            missing_prompt_response = client.post("/invocations", json={"input": {}})
            assert missing_prompt_response.status_code == 400

    def test_invocation_failure_returns_500(self) -> None:
        sys.modules.pop("src.main", None)
        sys.modules.pop("src.root_agent.agent", None)

        mock_kb_client = MagicMock()
        mock_kb_client.get_knowledge_base.return_value = {
            "knowledgeBase": {"knowledgeBaseConfiguration": {"type": "VECTOR"}}
        }
        with (
            patch("boto3.client", return_value=mock_kb_client),
            patch("boto3.resource", return_value=MagicMock()),
            patch("strands.tools.mcp.MCPClient.load_tools", return_value=[]),
        ):
            main = importlib.import_module("src.main")

        with patch.object(main, "root_agent") as mock_agent:
            mock_agent.side_effect = RuntimeError("model unavailable")
            client = TestClient(main.app)

            response = client.post("/invocations", json={"input": {"prompt": "hi"}})
            assert response.status_code == 500
