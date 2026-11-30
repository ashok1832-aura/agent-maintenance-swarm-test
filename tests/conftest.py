"""Shared pytest fixtures."""

import pytest


@pytest.fixture
def minimal_agent_config() -> dict:  # type: ignore[type-arg]
    """Smallest valid orchestrator YAML dict."""
    return {
        "agent_type": "Agent",
        "name": "orchestrator",
        "description": "Test orchestrator.",
        "model": {"BedrockModel": {"model_id": "global.anthropic.claude-sonnet-4-6"}},
        "system_prompt": "You are a test orchestrator.",
    }


@pytest.fixture
def minimal_tool_agent_config() -> dict:  # type: ignore[type-arg]
    """Smallest valid tool-agent YAML dict."""
    return {
        "agent_type": "Agent",
        "name": "test_tool_agent",
        "description": "A minimal tool agent for testing.",
        "model": {"BedrockModel": {"model_id": "global.anthropic.claude-sonnet-4-6"}},
        "system_prompt": "You are a test sub-agent.",
    }
