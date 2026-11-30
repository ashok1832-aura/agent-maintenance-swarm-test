"""Ask the deployed AgentCore Runtime agent one question. See common/README.md § "Layer 2"."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from typing import Any

_READ_TIMEOUT_SECONDS = 300  # multi-agent turns exceed boto3's 60 s default


def make_agent_client(
    runtime_endpoint: str | None, runtime_arn: str | None, region: str | None = None,
) -> Callable[[bytes], Any]:
    """``send(payload) -> raw response body``: boto3 ``InvokeAgentRuntime`` when an ARN is given,
    else a direct POST to ``<endpoint>/invocations`` (local runs)."""
    if runtime_arn:
        import boto3
        from botocore.config import Config

        client = boto3.client("bedrock-agentcore", region_name=region, config=Config(
            read_timeout=_READ_TIMEOUT_SECONDS, connect_timeout=10, retries={"max_attempts": 3, "mode": "adaptive"},
        ))
        return lambda payload: client.invoke_agent_runtime(
            agentRuntimeArn=runtime_arn, payload=payload, contentType="application/json", accept="application/json",
        )["response"]
    if not runtime_endpoint:
        raise SystemExit("Set AGENTCORE_RUNTIME_ARN or AGENTCORE_RUNTIME_ENDPOINT to evaluate the deployed agent.")

    def post(payload: bytes) -> Any:
        request = urllib.request.Request(
            f"{runtime_endpoint.rstrip('/')}/invocations", data=payload, method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=_READ_TIMEOUT_SECONDS) as response:
            return response.read()

    return post


def extract_text(response: Any) -> str:
    """The answer: ``output.message``."""
    output = response.get("output") if isinstance(response, dict) else None
    return str(output.get("message", output)) if isinstance(output, dict) else str(response)


def extract_retrieved_documents(response: Any) -> list[str]:
    """The knowledge-base content the RAG judges score against.

    ``output.retrieved_documents`` when the template returns it — trusted even when empty, because
    ``output.tool_blocks`` (the fallback) can also hold a tool agent's reply, which must never be
    scored as the answer's own context.
    """
    output = response.get("output") if isinstance(response, dict) else None
    if not isinstance(output, dict):
        return []
    retrieved = output.get("retrieved_documents")
    if isinstance(retrieved, list):
        return [str(document) for document in retrieved if document]
    documents = []
    for block in output.get("tool_blocks") or []:
        result = block.get("toolResult") if isinstance(block, dict) else None
        content = result.get("content") if isinstance(result, dict) else None
        text = "\n".join(str(c["text"]) for c in content or [] if isinstance(c, dict) and c.get("text"))
        if text:
            documents.append(text)
    return documents


def invoke_agent_with_context(question: str, client: Callable[[bytes], Any]) -> tuple[str, list[str]]:
    """``(answer, retrieved_documents)`` for one question."""
    body = client(json.dumps({"input": {"prompt": question}}).encode())
    body = body.read() if hasattr(body, "read") else body
    body = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
    try:
        response = json.loads(body)
    except ValueError:
        response = {"output": {"message": body}}
    return extract_text(response), extract_retrieved_documents(response)
