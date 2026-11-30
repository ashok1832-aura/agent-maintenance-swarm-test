# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is an **AWS Multi-Agent Orchestrator** system that enables creation and deployment of multiple AI agents on AWS. The system uses the **Strands Agents SDK** to build a multi-agent system in one of two modes, chosen by `root_agent.orchestration.mode`: **agents_as_tools** (default — a root agent calls sub-agents as tools) or **swarm** (sub-agents hand the task to each other). The assembled agent is deployed to **Amazon Bedrock AgentCore Runtime**.

**Key Technology Stack:**
- Python 3.13+ (primary language)
- Strands Agents SDK (`strands-agents`) — agent framework
- FastAPI + Uvicorn — the agent's own `/invocations` + `/ping` HTTP server (Bedrock AgentCore Runtime's "Custom Agent" / Option B contract — see § Deployment)
- Amazon Bedrock AgentCore Runtime — hosted deployment target for the agent (container-based)
- Amazon Bedrock AgentCore Gateway — optional MCP tool routing/aggregation
- Amazon Bedrock AgentCore Identity — outbound auth (workload identity) for tools/MCP servers
- Amazon Bedrock Knowledge Bases — attached to an agent as a Strands memory store (`MemoryManager` / `BedrockKnowledgeBaseStore`), not the deprecated standalone `retrieve` tool
- Amazon Bedrock Guardrails — content safety, configured per-model (`guardrail_id`/`guardrail_version`)
- AWS Secrets Manager — credentials
- AWS CodeBuild (`buildspec.yml`) + `boto3` — deployment tooling (see § Deployment; the `bedrock-agentcore-starter-toolkit` / AgentCore CLI quick-start path is deprecated and intentionally not used here)

## Architecture

- Refer to spec.md for high level design and architecture.
- Runtime flow: `src/main.py` -> `src/root_agent/agent.py` -> `MultiAgentBuilder` -> `orchestration/orchestration_builder.py` -> `orchestration/<mode>.py` (`agents_as_tools.py` | `swarm.py`) -> `tool_agents/agent_builder.py` for each agent (model, `tools/<type>_tools.py`, `memory_store.py` for a Knowledge Base).
- Orchestration modes and tool types are one file each, loaded by name (`src/utils/module_loader.py`). The scaffolder deletes the files a payload doesn't use, as declared in `config/yaml_config_template/include.yaml`, so never import them at the top of another module. A new mode or tool type = a new file + an `include.yaml` entry.

## 4. Security & privacy
- Never store secrets or sensitive credentials in the code or repository.
- Use AWS Secrets Manager for any credential values; reference them by ARN, never inline.
- Use AWS Bedrock AgentCore Identity for outbound auth to tools/MCP servers (workload identity — the AWS analog of a per-agent identity/auth-provider scheme).
- Scope the AgentCore Runtime's IAM execution role to least privilege (only the `bedrock:*`, `bedrock-agent-runtime:*`, and `secretsmanager:GetSecretValue` actions the agent actually needs).
- Route MCP tool calls through AWS Bedrock AgentCore Gateway when `agentgateway: true` / `agentcore_gateway: true` is set in config.

## 5. Error handling contract
- Apply the best practices for python based error handling.
- use try/except for crtical error handling.

## 6. Observability
- Logging system with enterprise standard.
- UTC logging with LOG_LEVEL env var
- use symbols when creating the log entries. Ex: logger.error(f"❌ Configuration file not found: {self.config_path}")
-  logger.info(f"✅ Initialized MultiAgentBuilder with config: {self.config_path}")

## 7. Deployment
- **Custom Agent (Option B)** — the production-level Bedrock AgentCore deployment approach: the agent owns its own FastAPI HTTP server (`src/main.py`), built into a `linux/arm64` container (`Dockerfile`).
- **`buildspec.yml`** is the whole pipeline, as six consecutive named steps — `resolve-config`, `generate-config`, `metadata-create`, `build-image`, `deploy`, `metadata-update` — mirroring the GCP template's `cloudbuild.yaml` step-for-step. Each step is a single responsibility; keep the step boundaries and the `=== STEP n/6 <name> ===` markers when editing.
  - The CodeBuild project running it (`aura-cb-<repo>`) and its repository-scoped webhook are created by **master-pipeline-aws**, not by anything in this repo. A push to the tracked branch triggers this buildspec automatically; the build runs as the landing-zone-provisioned service role the master pipeline passes in. Never add IAM, webhook, or trigger creation here.
  - The master pipeline sets no environment variables on the generated project, so `buildspec.yml` resolves its inputs as env var → SSM Parameter Store under `SSM_PARAMETER_PREFIX` → default. Add a new input to that resolution table, not as a hard-coded value.
  - **`src/agent_deploy.py`** (STEP 5, after the image push succeeds): validates the agent config and registers/updates the Bedrock AgentCore Runtime against that image via a direct `boto3` `bedrock-agentcore-control` `create_agent_runtime`/`update_agent_runtime` call, reading the pushed image URI from `AGENT_IMAGE_URI` (set by buildspec.yml).
  - `agent_deploy.py` always exits 0 and STEP 6 (`metadata_update`) carries the real verdict — that is why the `build` phase is `on-failure: CONTINUE` and `post_build` synthesises a `failed` result when the earlier steps never wrote one. Do not "fix" either by making `agent_deploy.py` exit non-zero.
- **Never put docker build/push logic back into Python** — that boundary is deliberate, not incidental. `agent_deploy.py` only registers a runtime; it never builds or pushes images itself.
- Do not reach for `bedrock-agentcore`'s `BedrockAgentCoreApp` SDK wrapper or the `bedrock-agentcore-starter-toolkit`/AgentCore CLI (Option A) here — the deployment guide flags that path as a quick-prototyping convenience, deprecated in favor of the AgentCore CLI, and not the production path this project follows.
- The AgentCore Runtime execution role (trust policy + permissions policy) is created out-of-band, not by buildspec.yml or agent_deploy.py — see README.md for the exact IAM JSON. `agent_deploy.py` requires its ARN via `AGENTCORE_EXECUTION_ROLE_ARN`.

## 8. API & Documentation references

- https://strandsagents.com/latest/documentation/docs/
- https://strandsagents.com/docs/user-guide/deploy/deploy_to_bedrock_agentcore/python/#choose-your-deployment-approach — Option A (SDK Integration) vs. **Option B (Custom Agent, production)**, which this project follows
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-permissions.html — execution role trust policy + permissions policy
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity.html
- https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base.html