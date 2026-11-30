# AWS Multi-Agent Orchestrator — Phase 5 Report

Generated: 2026-08-13 (updated after switching deployment to Option B, then splitting the image build out to AWS CodeBuild)

---

## Feature

Rebuilt the orchestrator scaffolding on the **Strands Agents SDK**, using the **Agents-as-Tools** pattern only (no Sequential/Parallel/Loop). Config-driven: `config/root-agent-config.yaml` + `config/tool_agents/*.yaml` → merged `agent-config.yaml` → `MultiAgentBuilder` → a Strands `Agent` tree, with sub-agents wired into the orchestrator via Strands' native `Agent.as_tool()`. Amazon Bedrock Knowledge Bases are attached as a Strands memory store (`MemoryManager`/`BedrockKnowledgeBaseStore`), not a tool. MCP tools connect over `streamable_http`/`sse`, optionally via AWS Bedrock AgentCore Gateway.

**Deployment: Bedrock AgentCore Runtime "Custom Agent" (Option B)** — the production path from the [Strands Agents deployment guide](https://strandsagents.com/docs/user-guide/deploy/deploy_to_bedrock_agentcore/python/#choose-your-deployment-approach). The agent owns its own FastAPI HTTP server (`src/main.py`: `POST /invocations`, `GET /ping`), built into a `linux/arm64` container (`Dockerfile`). The build itself is split out into `buildspec.yml`, run by an externally-triggered AWS CodeBuild project — it builds and pushes the image to ECR, then invokes `src/agent_deploy.py` as its `post_build` step, which registers/updates the Bedrock AgentCore Runtime against that image via a direct `boto3` `bedrock-agentcore-control` call. **Python code in this repo never builds or pushes a container image** — not the `bedrock-agentcore` SDK's `BedrockAgentCoreApp` wrapper, the `bedrock-agentcore-starter-toolkit`/AgentCore CLI (Option A, which AWS's own docs flag as deprecated / not production-suitable), nor a `docker`/`subprocess` call of its own; that boundary is deliberate.

---

## Test Suite

| Metric | Result |
|---|---|
| Tests passed | 93 / 93 |
| Warnings | 1 (third-party Starlette/httpx deprecation notice, unrelated to our code) |
| Overall coverage | 93.13% (floor: 80%) |
| Unit test files | 11 |
| Integration test files | 3 |

### Coverage by module

| Module | Coverage |
|---|---|
| `src/config/config.py` | 100% |
| `src/config/config_reader.py` | 100% |
| `src/config/agent_config_generator.py` | 94% |
| `src/root_agent/multi_agent_builder.py` | 100% |
| `src/root_agent/tool_agents/agent_builder.py` | 98% |
| `src/root_agent/tool_agents/memory_store.py` | 97% |
| `src/root_agent/tools/mcp_client.py` | 100% |
| `src/root_agent/tools/tools_builder.py` | 100% |
| `src/utils/log_helper.py` | 100% |
| `src/root_agent/agent.py` | 84% (module-level build; import-time paths exercised via integration test) |
| `src/main.py` | 91% (FastAPI app; `/invocations` + `/ping` covered via `TestClient` — only the `if __name__ == "__main__":` uvicorn launch is unexercised) |
| `src/agent_deploy.py` | 66% (pure + boto3-mocked helpers unit tested; `deploy()`'s AgentCore Runtime registration call requires live AWS — no docker/ECR code exists in this module to cover) |

---

## Static Analysis

### Ruff

```
All checks passed! (src/ and tests/, including ruff format)
```

- Rule sets: E, F, I, UP, B, SIM
- Line length: 100

### Mypy

```
Success: no issues found in 17 source files
```

- Mode: `--strict`
- `explicit_package_bases = true` (src/ layout)
- 2 `# type: ignore` annotations in `memory_store.py` for a `strands-agents` stub gap (`BedrockKnowledgeBaseStore` reads as abstract to mypy; its `config` param as an over-strict TypedDict) — both verified correct at runtime before being added.
- `mypy_boto3_bedrock_agentcore_control` TypedDicts (`AgentRuntimeArtifactTypeDef`, `NetworkConfigurationTypeDef`) are imported under `TYPE_CHECKING` only in `agent_deploy.py` — that stub package ships via `boto3-stubs` as a dev-only dependency and isn't installed in the production container (`Dockerfile` runs `uv sync --no-dev`).

---

## Milestones Completed

| Milestone | Description | Status |
|---|---|---|
| M1 | Bootstrap: pyproject, logging, gitignore | Done |
| M2 | Config generator: root + tool_agents YAML merge pipeline | Done |
| M3 | Config management: env + YAML typed accessor (AWS-flavored) | Done |
| M4 | Multi-agent builder: Agents-as-Tools, MCP tools, Bedrock KB memory | Done |
| M5 | Deployment: FastAPI server + `buildspec.yml` (CodeBuild, Docker/ECR) + `boto3` AgentCore Runtime calls (Option B) | Done |
| M6 | README documentation, incl. IAM execution role JSON | Done |

---

## Spec Deviations (discovered via live API verification, not guessed)

`spec.md`, `plan.md`, `tasks.md`, `README.md`, and `CLAUDE.md` were corrected in place as each was found — noted here for visibility:

1. **`Agent.as_tool()` is native to Strands.** The original spec assumed a hand-written `@tool`-decorated wrapper function; Strands ships `Agent.as_tool(name=None, description=None)`, defaulting to the agent's own `name`/`description`. `AgentBuilder`/`MultiAgentBuilder` use this directly — no bespoke wrapping code.
2. **`context_manager` is a 2-value literal, not 3.** `Agent(context_manager=...)` only accepts `"auto" | "agentic"`, not the originally-spec'd `auto | sliding_window | summarizing`.
3. **`MemoryManager(add_tool_config=...)` defaults to `False`, and that's correct here.** A Bedrock Knowledge Base store is read-only from the agent's side; `search_tool_config` (default `True`) is what provisions the `search_memory` recall tool. The spec briefly assumed `add_tool_config=True` was needed — it isn't, and setting it raises (`no writable stores implement add`).
4. **MCP servers must be reachable at *Agent construction* time, not just first tool call.** Strands calls `MCPClient.load_tools()` synchronously while registering an `Agent`'s tools, so an unreachable MCP server fails `Agent(...)` itself (confirmed via a real failing build against the sample config's placeholder `server_url`). `AgentBuilder.build()` now catches this and retries once with MCP tools stripped, logging a `⚠️` — R-7 in `plan.md` was updated from a hypothesis to a confirmed, mitigated risk.
5. **Added `knowledge_base_type` as an optional `BedrockKnowledgeBaseStore` field.** Without it, the store calls `GetKnowledgeBase` at every agent build to auto-detect MANAGED/VECTOR/KENDRA/SQL — an extra live AWS call and IAM permission on every cold start. Setting it in YAML skips that call.
6. **`BedrockKnowledgeBaseStore` builds its `bedrock-agent`/`bedrock-agent-runtime` boto3 clients eagerly**, so `memory_store.py` forwards `region_name` from the agent's own `model.BedrockModel.region_name` rather than relying on ambient boto3 default-region resolution.
7. **Deployment path switched from Option A to Option B mid-build**, per explicit direction to the Strands deployment guide's comparison page. `bedrock-agentcore-starter-toolkit`'s `Runtime.configure()`/`.launch()` (used in an earlier pass) is exactly the path that page flags as deprecated/prototyping-only; `src/main.py` and `src/agent_deploy.py` were rewritten around a plain FastAPI server and direct `boto3` `create_agent_runtime`/`update_agent_runtime` calls, matching Option B's own `agent.py`/Dockerfile/boto3 example verbatim where the guide gave one, and the AgentCore Runtime execution role's real trust + permissions policy JSON (from AWS's own IAM permissions page, not guessed) is now documented in README.md rather than auto-created by the script.
8. **Image build/push moved out of Python entirely, into `buildspec.yml`**, per explicit direction. `agent_deploy.py` lost `_ensure_ecr_repository()`, `_docker_login()`, and `_build_and_push_image()` (and the `subprocess`/`base64`/`botocore.exceptions.ClientError` imports that backed them); `Config.ecr_repository_name` was replaced with `Config.agent_image_uri` (`AGENT_IMAGE_URI`, required). `buildspec.yml` now owns ECR repository creation, login, and the `docker buildx build --push`, and calls `agent_deploy.py` itself as its `post_build` step once the push succeeds — confirmed working by re-running the full test/lint/type-check suite after the split (93 passed, coverage rose to 93.13% since the removed code was exactly the part that couldn't be unit tested).

---

## Known Gaps (by design)

- `deploy()`'s live `boto3` `bedrock-agentcore-control` calls are not unit tested — they require a real AWS environment; the pure/boto3-mockable helpers underneath it are. `buildspec.yml`'s docker/ECR commands are likewise unverified by pytest — they run inside AWS CodeBuild, outside this repo's test harness.
- `AGENTCORE_IDENTITY_PROVIDER`/`agentcore_identity_provider` (outbound OAuth2 auth to authenticated MCP servers) is accepted in config and logged, but the actual token-exchange call (`bedrock_agentcore.identity.requires_access_token`, which needs per-provider `scopes`/`auth_flow` not yet in this schema) is not wired in. MCP tools work today against unauthenticated or IAM-signed endpoints.
- `agent_deploy.py` does not create the AgentCore Runtime execution role — it's required via `AGENTCORE_EXECUTION_ROLE_ARN` and must be created out-of-band using the JSON policies documented in README.md. This is a deliberate scope boundary, not an oversight: a deploy script silently creating/broadening IAM permissions is itself a security risk.
- No Sequential/Parallel/Loop composition primitive, by design (Agents-as-Tools only, per the current `config/` samples and project scope).