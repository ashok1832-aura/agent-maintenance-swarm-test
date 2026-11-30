# AWS Multi-Agent Orchestrator — Task Checklist

> One task = one atomic implementation step.
> Mark `[x]` when done. FR-ids reference `spec.md`.

---

## M1 — Bootstrap (project, deps, settings, logging)

- [x] M1-1: Write `pyproject.toml` with project metadata, `[project.dependencies]` (`strands-agents`, `boto3`, `fastapi`, `uvicorn`, `python-dotenv`, `PyYAML`), `[project.optional-dependencies].dev`, `ruff`, `mypy`, and `pytest` config sections
- [x] M1-2: Add `.gitignore` entries for `src/.env`, `*.pyc`, `__pycache__/`, `.mypy_cache/`, `.ruff_cache/`, `htmlcov/`, `dist/`
- [x] M1-3: Implement `src/utils/log_helper.py` — `get_logger(name: str) -> logging.Logger` with UTC formatter, `LOG_LEVEL` env var, and per-level emoji symbols (FR-5)
- [x] M1-4: Write `src/utils/__init__.py` exporting `get_logger`
- [x] M1-5: Write `tests/unit/test_log_helper.py` — test UTC timestamp, `LOG_LEVEL` override, and emoji symbol presence
- [x] M1-6: Run `pytest tests/unit/test_log_helper.py -v` and confirm all tests pass
- [x] M1-7: Run `ruff check src/utils/ tests/unit/test_log_helper.py` and fix any issues
- [x] M1-8: Run `mypy --strict src/utils/` and fix any type errors

---

## M2 — Config Generator (FR-1)

- [x] M2-1: Implement `src/config/config_reader.py` — `ConfigReader` singleton with class-level `_data`, `load(path)`, `get(key, default)`, supports YAML and JSON (FR-2)
- [x] M2-2: Write `src/config/__init__.py` exporting `ConfigReader`
- [x] M2-3: Implement `src/config/agent_config_generator.py` — reads `config/root-agent-config.yaml`, resolves every `config_path` under `tool_agents` from `config/tool_agents/*.yaml`, merges into `src/config/agent-config.yaml`; logs `⚠️ WARNING` if output already exists; writes `# generated — do not edit` header (FR-1)
- [x] M2-4: Write `tests/unit/test_config_reader.py` — test singleton caching (same instance returned), YAML load, JSON load, file-not-found raises `FileNotFoundError`
- [x] M2-5: Write `tests/unit/test_agent_config_generator.py` — test merge output shape, `tool_agents` keys present, missing tool-agent file raises, output file written to correct path
- [x] M2-6: Write `tests/integration/test_build_pipeline.py::test_full_config_merge` — use real YAML fixtures from `config/`, assert merged output is valid YAML with `root-agent` and `tool_agents` keys
- [x] M2-7: Run `pytest tests/unit/test_config_reader.py tests/unit/test_agent_config_generator.py -v` and confirm all pass
- [x] M2-8: Run `ruff check src/config/ tests/unit/test_config_reader.py tests/unit/test_agent_config_generator.py` and fix issues
- [x] M2-9: Run `mypy --strict src/config/config_reader.py src/config/agent_config_generator.py` and fix type errors

---

## M3 — Agent Builder Configuration Management (FR-2)

- [x] M3-1: Implement `src/config/config.py` — typed properties class that reads `AWS_REGION`, `BEDROCK_MODEL_ID`, `LOG_LEVEL`, `AGENT_CONFIG_PATH`, `AGENTCORE_GATEWAY_URL`, `AGENTCORE_IDENTITY_PROVIDER` from env, falling back to `ConfigReader` values
- [x] M3-2: Update `src/config/__init__.py` to also export `Config` / `get_config()`
- [x] M3-3: Write `tests/unit/test_config.py` — test env var override wins over YAML value, default values applied when env var absent, `AGENT_CONFIG_PATH` defaults to `src/config/agent-config.yaml`
- [x] M3-4: Run `pytest tests/unit/test_config.py -v` and confirm all pass
- [x] M3-5: Run `ruff check src/config/config.py` and `mypy --strict src/config/config.py`; fix issues

---

## M4 — Multi-Agent Builder Components (FR-3)

### M4-A — Tool Builders (MCP only)

- [x] M4-A1: Implement `src/root_agent/tools/mcp_client.py` — `build_mcp_toolset(tool_config: dict) -> MCPClient`; select transport (`streamable_http` | `sse`); honor `agentcore_gateway`; `agentcore_identity_provider` accepted and logged as a documented no-op pending OAuth scope/flow config. Building the `MCPClient` itself doesn't connect, but wiring it into `Agent(tools=[...])` does (Strands calls `MCPClient.load_tools()` synchronously at Agent construction) — see M4-C1's retry-without-MCP-tools handling (R-7)
- [x] M4-A2: Implement `src/root_agent/tools/tools_builder.py` — `ToolsBuilder.build(config: dict) -> list[MCPClient]`; dispatches on `tools.mcp` entries only; raises `ValueError` for unknown types
- [x] M4-A3: Write `src/root_agent/tools/__init__.py` exporting `ToolsBuilder`
- [x] M4-A4: Write `tests/unit/test_tools_builder.py` — MCP dispatch, unknown type raises `ValueError`
- [x] M4-A5: Write `tests/unit/test_mcp_client.py`

### M4-B — Memory (Bedrock Knowledge Base)

- [x] M4-B1: Implement `src/root_agent/tool_agents/memory_store.py` — `build_memory_manager(config: dict) -> MemoryManager | None` builds a `strands.vended_memory_stores.bedrock_knowledge_base.BedrockKnowledgeBaseStore` from a `knowledgeBase.BedrockKnowledgeBaseStore` block (`knowledge_base_id`, `name`, `description`, plus `region_name` sourced from the agent's own `model.BedrockModel.region_name` since the store builds its boto3 client eagerly) and wraps it in `strands.memory.MemoryManager(stores=[store])` — `search_tool_config` defaults to `True` (auto `search_memory` tool), `add_tool_config` stays `False` (read-only KB); returns `None` when no `knowledgeBase` block is present. This is the current, non-deprecated Strands pattern — do **not** use the SDK's standalone `retrieve` tool (FR-3a)
- [x] M4-B2: Write `tests/unit/test_memory_store.py` — `MemoryManager`/`BedrockKnowledgeBaseStore` built correctly, `knowledge_base_id`/`region_name` passed through, `search_memory` tool provisioned, returns `None` when `knowledgeBase` is absent

### M4-C — Agent Builder (Agents-as-Tools)

- [x] M4-C1: Implement `src/root_agent/tool_agents/agent_builder.py` — `AgentBuilder.build(config: dict) -> Agent` constructs a `BedrockModel` from the `model.BedrockModel` block (model id, region, temperature, max tokens, guardrail id/version, thinking budget) and a Strands `Agent` with `name`, `description`, `system_prompt`, its MCP tools, `context_manager` (`auto`/`agentic`), and `memory_manager=build_memory_manager(config)` when non-`None` (FR-3). If `Agent(...)` construction fails with MCP tools present (unreachable server — R-7), retries once with those MCP tools stripped and logs a `⚠️` warning, so one flaky sub-agent dependency doesn't take the whole agent tree down
- [x] M4-C2: ~~Implement `AgentBuilder.as_tool(...)`~~ — not needed: Strands ships a native `Agent.as_tool(name=None, description=None)` that defaults to the agent's own `name`/`description`, already set at construction time in M4-C1. `MultiAgentBuilder` calls `tool_agent.as_tool()` directly (see M4-D)
- [x] M4-C3: Write `src/root_agent/tool_agents/__init__.py` exporting `AgentBuilder`, `ConfigError`
- [x] M4-C4: Write `tests/unit/test_agent_builder.py` — `BedrockModel` field mapping, guardrail passthrough, thinking-budget mapping, `context_manager` validation, `memory_manager` wired in only when `knowledgeBase` is present, `agent.as_tool()` uses the agent's own name

### M4-D — MultiAgentBuilder

- [x] M4-D1: Implement `src/root_agent/multi_agent_builder.py` — `MultiAgentBuilder(config_path: str)`; `validate_config()` checks required keys and the `agentgateway` / `AGENTCORE_GATEWAY_URL` cross-check; `build_root_agent() -> Agent` recursively builds every `tool_agents` entry via `AgentBuilder`, wraps each with its native `.as_tool()`, and passes them as `extra_tools` to the `AgentBuilder.build()` of the agent above them; circular-reference guard by agent `name` (FR-3)
- [x] M4-D2: Write `src/root_agent/__init__.py` exporting `MultiAgentBuilder`, `ConfigError`
- [x] M4-D3: Write `tests/unit/test_multi_agent_builder.py` — `validate_config()` happy path, missing required key raises, empty config raises, `agentgateway`/env cross-check both directions, unknown `agent_type` raises, circular reference raises, orchestrator built with both sample `tool_agents` wired in as tools
- [x] M4-D4: Write `tests/integration/test_build_pipeline.py::test_build_root_agent_no_deploy` — calls `MultiAgentBuilder.build_root_agent()` against the real `config/` sample YAML (boto3 + `MCPClient.load_tools` mocked so the placeholder KB/MCP infra doesn't require live AWS), asserts a non-None `Agent` with the expected tool_agent names present

### M4-E — Root Agent Entry Point

- [x] M4-E1: Implement `src/root_agent/agent.py` — calls `MultiAgentBuilder` and exposes `root_agent` at module level; loads dotenv; logs init (FR-3)
- [x] M4-E2: Implement `src/main.py` — a plain FastAPI app (`POST /invocations`, `GET /ping`) that invokes `root_agent`, run locally via `uvicorn.run()` — the "Custom Agent" (Option B) contract, not the `bedrock-agentcore` SDK's `BedrockAgentCoreApp` wrapper (Option A, prototyping only)
- [x] M4-E3: Write `tests/integration/test_agent_entrypoint.py` — imports `src.root_agent.agent` against the real sample config (boto3 + `MCPClient.load_tools` mocked), asserts `root_agent` is a valid `Agent` named `orchestrator`
- [x] M4-E4: Write `tests/integration/test_main_api.py` — `fastapi.testclient.TestClient` against the real `src.main.app` (same boto3/MCP mocks at import time, `root_agent` itself mocked to avoid a live model call), covering `/invocations` happy path, missing-prompt → 400, agent exception → 500, and `/ping`

### M4-F — Run All M4 Tests

- [x] M4-F1: Run `pytest tests/unit/ -v` and confirm all unit tests pass
- [x] M4-F2: Run `ruff check src/root_agent/ src/config/ tests/` and fix all issues
- [x] M4-F3: Run `mypy --strict src/` and fix all type errors

---

## M5 — Deployment: buildspec.yml + Deployment Script (FR-4) — Bedrock AgentCore "Custom Agent" (Option B)

Per the Strands Agents deployment guide's [deployment-approach comparison](https://strandsagents.com/docs/user-guide/deploy/deploy_to_bedrock_agentcore/python/#choose-your-deployment-approach): Option B ("Custom Agent") is the production path — FastAPI + Docker + direct `boto3` control-plane calls — vs. Option A ("SDK Integration", `BedrockAgentCoreApp`), which the guide positions for prototyping and which backs onto the now-deprecated `bedrock-agentcore-starter-toolkit`/AgentCore CLI. This project uses Option B exclusively, with a hard boundary: **image build/push lives only in `buildspec.yml` (AWS CodeBuild); `agent_deploy.py` never shells out to `docker` or touches ECR** — it only registers a Runtime against an image someone else already pushed.

- [x] M5-1: Write `Dockerfile` — `linux/arm64` (required by AgentCore Runtime) image based on `ghcr.io/astral-sh/uv:python3.13-bookworm-slim`, `uv sync --frozen --no-dev`, runs `uv run uvicorn src.main:app --host 0.0.0.0 --port 8080`
- [x] M5-2: Write `buildspec.yml` (AWS CodeBuild spec, triggered externally — CodePipeline / manual `aws codebuild start-build` / your own CI, never by Python code in this repo):
  - `install`: install `uv`
  - `pre_build`: resolve `AWS_ACCOUNT_ID` via `aws sts get-caller-identity`, compute `IMAGE_TAG` (`$CODEBUILD_RESOLVED_SOURCE_VERSION` unless overridden) and `AGENT_IMAGE_URI`; `aws ecr describe-repositories || aws ecr create-repository`; `aws ecr get-login-password | docker login`; `docker buildx create --use`
  - `build`: `docker buildx build --platform linux/arm64 -t "$AGENT_IMAGE_URI" --push .`
  - `post_build`: `uv sync --frozen --no-cache` then `uv run python src/agent_deploy.py` — runs *after* the push succeeds, with `AGENT_IMAGE_URI` already exported
  - Documented CodeBuild project requirements as comments: privileged mode ON, `AGENTCORE_EXECUTION_ROLE_ARN` env var, service-role permissions (ECR, the AWS-published CodeBuild IAM policy, `bedrock-agentcore:CreateAgentRuntime`/`UpdateAgentRuntime`/`ListAgentRuntimes`, `iam:PassRole`)
- [x] M5-3: Implement `src/agent_deploy.py` — no docker/ECR code at all:
  - `_read_agent_name()` — pure helper, reads the orchestrator's `name` from the merged config
  - `_find_agent_runtime_id()` / `_create_or_update_agent_runtime()` — `boto3` `bedrock-agentcore-control` client; `list_agent_runtimes` (paginated) to detect an existing runtime by name, then `create_agent_runtime` or `update_agent_runtime` with `agentRuntimeArtifact.containerConfiguration.containerUri`, `roleArn`, `networkConfiguration={"networkMode": "PUBLIC"}`
  - `deploy()` — merges + validates config, then registers the Runtime against `Config.agent_image_uri` (read from `AGENT_IMAGE_URI`, set by buildspec.yml) and `Config.agentcore_execution_role_arn`; full try/except with `❌` error logging per stage (FR-4)
- [x] M5-4: Replace `Config.ecr_repository_name` with `Config.agent_image_uri` (required, raises if unset — `AGENT_IMAGE_URI`)
- [x] M5-5: Write `tests/unit/test_agent_deploy.py` — `_read_agent_name()`, `_find_agent_runtime_id()` (match / no match), `_create_or_update_agent_runtime()` (create vs. update branch, `boto3` mocked) — `deploy()` itself is not unit tested (needs a live AWS environment); nothing docker/ECR-related to test since that logic no longer exists in Python
- [x] M5-6: Run `ruff check src/agent_deploy.py` and `mypy --strict src/agent_deploy.py`; fix issues (note: `mypy_boto3_bedrock_agentcore_control` TypedDicts are dev-only stubs — import them under `TYPE_CHECKING` only, never at runtime)

---

## M6 — Documentation

- [x] M6-1: Write `README.md` with: project overview, prerequisites, quickstart (install → configure YAML → run locally → deploy), YAML schema reference, environment variable table
- [x] M6-2: `REPORT.md` generated in Phase 5 after the full test suite run

---

## Cross-Cutting (apply in every milestone)

- [x] CC-1: Every new Python file has type hints on all functions; `mypy --strict` must pass
- [x] CC-2: Every new Python file passes `ruff check` and `ruff format`
- [x] CC-3: Every log call uses the correct emoji symbol per the plan.md observability table
- [x] CC-4: No secrets or credentials in any source file or YAML