"""The agent's HTTP server, the contract Bedrock AgentCore Runtime calls ("Custom Agent").

    POST /invocations  {"input": {"prompt": "...", "session_id": "..."}}
        -> {"output": {"message": <answer>, "agent": <system name>, "tool_blocks": [...]}}
    GET  /ping         -> {"status": "healthy"}

``root_agent`` is built once at startup (``src/root_agent/agent.py``) and is either an ``Agent``
or a ``Swarm``. The orchestration helpers let this file treat both the same way.
"""

from __future__ import annotations

import os
from typing import Any

from common.observability.providers.fiddler.fiddler_session import bind_agent_to_session
from common.observability.providers.fiddler.setup_observability import (
    flush_pending_traces,
    setup_fiddler_observability,
)
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from src.config.config import get_config
from src.root_agent.orchestration.orchestration_builder import (
    agents_in,
    orchestrator_name,
    result_text,
)
from src.utils.log_helper import get_logger
from src.utils.tool_blocks import extract_tool_blocks

logger = get_logger(__name__)

# Tracing must be set up BEFORE root_agent is imported: Strands only traces agents created after.
setup_fiddler_observability(config=get_config())

from src.root_agent.agent import root_agent  # noqa: E402

app = FastAPI(title="AWS Multi-Agent Orchestrator", version="1.0.0")


class InvocationRequest(BaseModel):
    input: dict[str, Any]


class InvocationResponse(BaseModel):
    output: dict[str, Any]


@app.post("/invocations", response_model=InvocationResponse)
async def invoke_agent(
    request: InvocationRequest,
    agentcore_session_id: str | None = Header(
        default=None, alias="X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
    ),
) -> InvocationResponse:
    prompt: str = request.input.get("prompt", "")
    if not prompt:
        raise HTTPException(status_code=400, detail="No prompt in input")

    # Group this turn's traces under the caller's conversation.
    session_id = agentcore_session_id or request.input.get("session_id")
    for agent in agents_in(root_agent):
        bind_agent_to_session(agent, session_id=session_id)

    logger.info("✅ Invocation received (prompt length=%d)", len(prompt))
    try:
        result = root_agent(prompt)
    except Exception as exc:
        logger.error("❌ Agent invocation failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Failed: {exc}") from exc
    finally:
        flush_pending_traces()  # send now: the container may be paused before the next turn

    # Tool calls from every agent that took part; the offline RAG evaluators read these.
    tool_blocks = [
        block
        for agent in agents_in(root_agent)
        for block in extract_tool_blocks(getattr(agent, "messages", None))
    ]
    return InvocationResponse(
        output={
            "message": result_text(result),
            "agent": orchestrator_name(root_agent),
            "tool_blocks": tool_blocks,
        }
    )


@app.get("/ping")
async def ping() -> dict[str, str]:
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
