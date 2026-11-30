# AWS Multi-Agent Orchestrator — Specification

## Overview

### What It Is

`aws-multiagent-orchestrator` is a **scaffolding template and builder library** for constructing and deploying multi-agent systems on AWS using the [Strands Agents SDK](https://strandsagents.com/), following the **Agents-as-Tools** orchestration pattern, deployed to **Amazon Bedrock AgentCore Runtime**.

It bridges the gap between raw Strands primitives and production-grade agent deployments by providing:

- A declarative **YAML-driven configuration** layer to define an orchestrator agent and its sub-agents without writing boilerplate Python.
- A **MultiAgentBuilder** that reads those YAML files, builds each agent as a Strands `Agent` object, and wires the sub-agents into the orchestrator as callable tools.
- A **deployment script** that packages the assembled agent and pushes it to Amazon Bedrock AgentCore Runtime.

### Business / Technical Goals

| # | Goal |
|---|------|
| G-1 | Let teams build multi-agent systems by editing YAML, not Python |
| G-2 | Support the **Agents-as-Tools** pattern: one orchestrator `Agent` that routes to N sub-agent `tool_agents` |
| G-3 | Plug into AWS Bedrock AgentCore (Runtime, Gateway, Identity) |
| G-4 | Provide first-class Amazon Bedrock Knowledge Base (RAG) and MCP tool support in a unified builder |
| G-5 | Enforce security best practices: IAM least privilege, AgentCore Identity, AWS Secrets Manager, no hardcoded secrets |
| G-6 | Ship enterprise-grade observability from day one (structured UTC logging, log symbols) |
| G-7 | Be deployable via a single Python deployment script that builds a container and registers it with AgentCore Runtime directly via `boto3` (the "Custom Agent" / Option B production path — see § Deployment) |

---

## High-Level Design

The system follows the **Agents-as-Tools** multi-agent pattern: a single orchestrator `Agent` holds no domain knowledge of its own beyond routing — each sub-agent is wrapped as a tool via Strands' native `Agent.as_tool()` and handed to the orchestrator's `tools` list, so the orchestrator's LLM selects the right sub-agent per turn using that tool's name/description, exactly as it would select any other tool.

```
config/yaml-config/*.yaml  (committed by the scaffolder)
         ↓                                    ↓
    ConfigReader (loads YAML)     agent_config_generator.py
         ↓                                 (merge)
  config.py (env + yaml)          agent-config.yaml (merged)
         ↓                                    ↓
              MultiAgentBuilder loads agent-config.yaml
                           ↓
        build_root_agent() → Strands Agent object
     (each tool_agent built as its own Agent, then
      wrapped via agent.as_tool() on the orchestrator)
                           ↓
      src/main.py — FastAPI app (/invocations + /ping)
                           ↓
   buildspec.yml (AWS CodeBuild, triggered externally):
   builds the linux/arm64 image, pushes to ECR, then runs
   agent_deploy.py → registers it as a Bedrock AgentCore
   Runtime via boto3 (Custom Agent / Option B)
```

### Component Breakdown

#### 1. Root Agent (`src/root_agent/agent.py`)

- Module-level entry point imported by `src/main.py`.
- Initialises the orchestrator via `MultiAgentBuilder`.
- Exposes the built `root_agent` (a Strands `Agent` instance) at module level.
- `root_agent` is built once, at import time (container cold start) — every `/invocations` request reuses it.

#### 2. MultiAgentBuilder (`src/root_agent/multi_agent_builder.py`)

- Reads the merged `agent-config.yaml`.
- Builds the orchestrator `Agent` (model, `system_prompt`, its own `tools`).
- For every entry under `tool_agents`, recursively resolves the referenced YAML, builds it as its own Strands `Agent` via `AgentBuilder`, and calls that agent's native `.as_tool()` (agents-as-tools pattern) to append it to the orchestrator's `tools` list.
- Exposes `validate_config()` to surface config errors early.
- Entry point: `builder.build_root_agent()`.

#### 3. Tool-Agent Builder (`src/root_agent/tool_agents/agent_builder.py`)

- Builds one Strands `Agent` from a YAML block: `BedrockModel` (model id, region, temperature, max tokens, guardrail, extended thinking), `system_prompt`, its own MCP tools, and an optional `memory_manager` (see Memory below) when a `knowledgeBase` block is present.
- Wraps that `Agent` as a callable tool: the tool's function name is the agent's `name`, its docstring is the agent's `description` (so the orchestrator LLM has a meaningful basis for routing), and calling it invokes the wrapped agent with the incoming text and returns its response.

#### 4. Tool System (`src/root_agent/tools/`)

- **ToolsBuilder**: Inspects the YAML `tools.mcp` entries and delegates to the MCP client factory. Tool construction here covers MCP only — Knowledge Base access is memory, not a tool (see below).
- **MCP Client** (`mcp_client.py`): Builds a Strands MCP tool client (streamable HTTP or SSE transport). When `agentcore_gateway: true`, `server_url` is treated as an AWS Bedrock AgentCore Gateway MCP endpoint; `agentcore_identity_provider` names the AgentCore Identity credential provider used for outbound auth to the server.

#### 5. Memory (`src/root_agent/tool_agents/memory_store.py`)

- Builds a `strands.vended_memory_stores.BedrockKnowledgeBaseStore` from the YAML `knowledgeBase.BedrockKnowledgeBaseStore` block (`name`, `description`, `knowledge_base_id`, optional `knowledge_base_type`), wraps it in a `strands.memory.MemoryManager`, and passes that as the `memory_manager=` argument to the `Agent` constructor.
- This replaces the older pattern of wiring a Bedrock Knowledge Base in as a `retrieve`-style tool call: Strands now treats "search_memory"-Recall, prompt Injection, and conversation Extraction against a Knowledge Base as memory-manager concerns, not a `tools=[...]` entry. `MemoryManager`'s `search_tool_config` defaults to `True`, so the agent gets a `search_memory` (recall) tool automatically — no bespoke retrieval tool is hand-written. `add_tool_config` is left at its `False` default: a Bedrock Knowledge Base store is read-only from the agent's side, not writable.

#### 6. Configuration Management (`src/config/`)

- **`agent_config_generator.py`**: Merges the committed `config/yaml-config/root_agent.yaml` with every `config_path`-referenced `config/yaml-config/tool_agents/<name>.yaml` and writes `src/config/agent-config.yaml`. It does **not** render: aura-agent-builder-orchestrator-aws renders the `config/yaml_config_template/*.yaml` templates at scaffold time and commits only the result, so the templates themselves are not in this repository.
- **`config_reader.py`**: Singleton `ConfigReader` that loads YAML/JSON once and caches in a class variable `_data`.
- **`config.py`**: Exposes typed properties that combine environment variables with values from `ConfigReader` (AWS region, default Bedrock model id, AgentCore Gateway URL, etc.).

#### 7. Deployment (`buildspec.yml`, `src/agent_deploy.py`, `src/main.py`, `Dockerfile`)

Follows the Strands Agents deployment guide's **"Custom Agent" (Option B)** approach — the production path, as opposed to "SDK Integration" (Option A), which the guide positions for quick prototyping and which backs onto the now-deprecated `bedrock-agentcore-starter-toolkit`/AgentCore CLI. The image build and the Runtime registration are two separate stages with a hard boundary — Python never builds or pushes container images:

- **`src/main.py`**: a plain FastAPI app owning its own HTTP interface — `POST /invocations` (invokes `root_agent`) and `GET /ping` (health check) — run locally via `uvicorn` or inside the container.
- **`Dockerfile`**: builds a `linux/arm64` image (required by AgentCore Runtime) running `src/main.py` under `uvicorn`.
- **`buildspec.yml`**: an AWS CodeBuild spec, triggered externally (CodePipeline, `aws codebuild start-build`, etc.) — not by any Python code in this repo. Ensures the ECR repository exists, builds the image (`docker buildx build --platform linux/arm64 --push`), and, once the push succeeds, runs `src/agent_deploy.py` as its `post_build` step.
- **`src/agent_deploy.py`**: validates config, then creates or updates the Bedrock AgentCore Runtime pointing at the already-pushed image via a direct `boto3` `bedrock-agentcore-control` call (`create_agent_runtime` / `update_agent_runtime`) — no SDK wrapper in between. Reads the image URI from `AGENT_IMAGE_URI`, set by `buildspec.yml` before invoking it.
- The AgentCore Runtime execution role is **not** auto-created by either `buildspec.yml` or `agent_deploy.py` (IAM role creation is out of scope for a deploy pipeline) — its ARN is required via `AGENTCORE_EXECUTION_ROLE_ARN`; see README.md for the exact trust policy and permissions policy JSON.

---

## Functional Requirements

### FR-1 — Config Generator

`src/config/agent_config_generator.py` merges `config/yaml-config/root_agent.yaml` with every `config_path`-referenced file under `config/yaml-config/tool_agents/*.yaml` into a single `src/config/agent-config.yaml` consumed by the builder. Those inputs are rendered by aura-agent-builder-orchestrator-aws when it creates the repository, from templates that stay in `aura-scaffolder-templates`.

### FR-2 — Configuration Management

`src/config/config_reader.py` implements a singleton loader. `src/config/config.py` reads environment variables and delegates to `ConfigReader` for YAML-backed settings.

### FR-3 — Multi-Agent Builder (Agents-as-Tools)

`src/root_agent/multi_agent_builder.py` builds the orchestrator agent and every referenced `tool_agent` from the merged config, wiring each `tool_agent` in as a callable tool on the orchestrator. Only `agent_type: Agent` is supported — there is no Sequential/Parallel/Loop agent class. MCP tool construction is delegated to `ToolsBuilder`; Bedrock Knowledge Base attachment is delegated to the memory-store builder (a `MemoryManager`, not a tool — see FR-3a).

### FR-3a — Memory (Bedrock Knowledge Base)

When an agent's YAML config has a `knowledgeBase.BedrockKnowledgeBaseStore` block, `src/root_agent/tool_agents/memory_store.py` builds a `BedrockKnowledgeBaseStore` and attaches it to that agent via `memory_manager=MemoryManager(stores=[store])`. This is the current, non-deprecated Strands pattern — the SDK's standalone `retrieve` tool for Bedrock Knowledge Bases is superseded by `MemoryManager`-attached stores.

### FR-4 — Deployment Script

`buildspec.yml` (AWS CodeBuild, triggered externally) builds and pushes a container image of `src/main.py` (the FastAPI "Custom Agent" server) to ECR, then runs `src/agent_deploy.py`, which creates or updates a Bedrock AgentCore Runtime pointing at that image via `boto3`. MCP tool calls route through an AgentCore Gateway when `agentgateway: true` is set in config.

### FR-5 — Logging

`src/utils/log_helper.py` provides a UTC-based structured logger with `LOG_LEVEL` env var support and emoji symbols on every log entry.

---

## Directory Structure

```
aws-multiagent-orchestrator/
├── pyproject.toml                     # Project metadata, ruff + mypy config
├── Dockerfile                         # linux/arm64 image running src/main.py under uvicorn
├── buildspec.yml                      # AWS CodeBuild: build+push image, then run agent_deploy.py
├── config/
│   └── yaml-config/                   # Rendered by the scaffolder, COMMITTED — edit this
│       ├── root_agent.yaml
│       └── tool_agents/
│           ├── knowledge_article_agent.yaml
│           └── product_agent.yaml     # One rendered YAML per sub-agent
├── src/
│   ├── main.py                        # FastAPI app: POST /invocations, GET /ping (Custom Agent / Option B)
│   ├── agent_deploy.py                # Create/update AgentCore Runtime via boto3 (image already pushed)
│   ├── config/
│   │   ├── config.py                  # Typed env + YAML config accessor
│   │   ├── config_reader.py           # Singleton YAML/JSON loader
│   │   └── agent_config_generator.py  # Merges root + tool-agent YAMLs
│   ├── root_agent/
│   │   ├── agent.py                   # Module-level root_agent for AgentCore discovery
│   │   ├── multi_agent_builder.py     # Core builder orchestrator
│   │   ├── tool_agents/
│   │   │   ├── agent_builder.py       # Builds one Strands Agent (as_tool() wraps it natively)
│   │   │   └── memory_store.py        # Builds BedrockKnowledgeBaseStore + MemoryManager
│   │   └── tools/
│   │       ├── tools_builder.py       # ToolsBuilder dispatcher (MCP only)
│   │       └── mcp_client.py          # Strands MCP tool client factory
│   └── utils/
│       └── log_helper.py              # Enterprise UTC logger
└── tests/
    ├── unit/
    └── integration/
```

---

## Technology Stack

| Layer | Choice |
|---|---|
| Language | Python 3.13+ |
| Agent framework | Strands Agents SDK (`strands-agents`) |
| Model provider | Amazon Bedrock (`BedrockModel`) |
| HTTP server | FastAPI + Uvicorn (`/invocations`, `/ping` — Custom Agent / Option B) |
| Agent Runtime | Amazon Bedrock AgentCore Runtime (container, `linux/arm64`) |
| Tool Gateway | Amazon Bedrock AgentCore Gateway (optional) |
| Identity / outbound auth | Amazon Bedrock AgentCore Identity |
| Memory / RAG | Amazon Bedrock Knowledge Bases, attached via Strands `MemoryManager` / `BedrockKnowledgeBaseStore` |
| Content safety | Amazon Bedrock Guardrails |
| Secrets | AWS Secrets Manager |
| Deployment tooling | AWS CodeBuild (`buildspec.yml`: Docker `linux/arm64` buildx + Amazon ECR push, triggered externally) → `src/agent_deploy.py` (`boto3` `bedrock-agentcore-control` `create_agent_runtime`/`update_agent_runtime` directly — no starter-toolkit/CLI layer) |
| Config format | YAML |
| Linting | ruff |
| Type checking | mypy --strict |
| Testing | pytest + pytest-cov |

---

## Key Concepts

### YAML Agent Config Schema

Every agent config (orchestrator or tool agent) is shaped like this:

```yaml
root_agent:                        # top-level key — must match the input JSON's top-level key
  agent_type: Agent                 # required — only "Agent" is supported (Agents-as-Tools pattern)
  multiagent: bool                  # true → build and wire in tool_agents
  agentgateway: bool                # true → route this agent's MCP tool calls through AWS Bedrock AgentCore Gateway
  name: string                      # required — unique agent name; becomes the tool name (via as_tool()) when nested under tool_agents
  description: string               # required for tool_agents — becomes the tool description the orchestrator routes on
  context_manager: auto             # Agent's built-in context_manager literal: auto | agentic
  model:
    provider: Bedrock
    BedrockModel:
      model_id: string
      region_name: string
      temperature: float
      max_tokens: int
      guardrail_id: string          # optional — Amazon Bedrock Guardrails
      guardrail_version: string
      thinking:
        budget_tokens: int          # optional — extended thinking budget

  system_prompt: |                  # orchestrator-level routing instructions; on a tool_agent this is its persona/instructions instead
    ...

  knowledgeBase:                    # optional — attached as a Strands memory store (MemoryManager), not a tool
    BedrockKnowledgeBaseStore:
      name: string
      description: string
      knowledge_base_id: string
      knowledge_base_type: string    # optional — MANAGED | VECTOR | KENDRA | SQL; skips the
                                      # live GetKnowledgeBase detection call at agent build time

  tools:
    mcp:
      - name: string
        server_url: string
        transport: streamable_http | sse
        agentcore_gateway: bool                # true → server_url is an AgentCore Gateway MCP endpoint
        agentcore_identity_provider: string     # optional — AgentCore Identity credential provider for outbound auth

  tool_agents:                      # orchestrator only — sub-agents wired in as tools
    - config_path: tool_agents/knowledge_article_agent.yaml
    - config_path: tool_agents/product_agent.yaml
```

### Agents-as-Tools Mechanism

For every entry under `tool_agents`, `MultiAgentBuilder`:

1. Resolves `config_path` and loads the referenced YAML.
2. Builds a standalone Strands `Agent` from it via `AgentBuilder.build()` (its own `BedrockModel`, `name`, `description`, `system_prompt`, MCP tools, and an optional `memory_manager` if a `knowledgeBase` block is present).
3. Calls that agent's native `Agent.as_tool()` — with no arguments it defaults to the agent's own `name`/`description`, so no bespoke wrapping function is written by hand.
4. Appends the resulting tool to the orchestrator's `tools` list.

Each `tool_agent` with a `knowledgeBase` block is built as:

```python
Agent(
    model=BedrockModel(...),        # from the tool_agent's own YAML
    system_prompt=...,              # the tool_agent's persona/instructions
    tools=[...],                    # its own MCP tools, if any
    memory_manager=MemoryManager(
        stores=[BedrockKnowledgeBaseStore(
            name=...,
            config={"knowledge_base_id": ...},
        )],
        # search_tool_config defaults to True — gives the agent a search_memory
        # (recall) tool automatically; add_tool_config stays False (read-only KB)
    ),
)
```

The orchestrator `Agent` is then built as:

```python
Agent(
    model=BedrockModel(...),        # from the rendered root_agent.yaml
    system_prompt=...,              # routing instructions
    tools=[
        knowledge_article_agent.as_tool(),  # wrapped tool_agents, native as_tool()
        product_agent.as_tool(),
    ],
)
```

There is no Sequential/Parallel/Loop composition primitive — if a specific sub-agent needs to call other sub-agents in sequence, that is plain Python inside its own tool function, not a config-level construct.

### ConfigReader (Singleton)

- Class variable `_data` holds the parsed YAML dict across all instances.
- Loaded once on first access; subsequent calls return the cached dict.
- Used by `MultiAgentBuilder` to access the merged agent config.

### Security

- Amazon Bedrock AgentCore Identity provides outbound auth (workload identity) to MCP servers/tools — the AWS analog of a per-agent auth-provider scheme; referenced via `agentcore_identity_provider`.
- The AgentCore Runtime execution role is created out-of-band (not by `agent_deploy.py`) using the exact trust policy and least-privilege permissions policy AWS publishes for it (`bedrock:InvokeModel`, ECR image pull, CloudWatch Logs, X-Ray, `bedrock-agentcore:GetWorkloadAccessToken*`, etc. — see README.md for the full JSON); its ARN is passed in via `AGENTCORE_EXECUTION_ROLE_ARN`.
- AgentCore Gateway routing is toggled via `agentgateway: true` in the root config; when set, MCP tool calls are routed through the Gateway rather than a raw external server URL.
- Amazon Bedrock Guardrails (`guardrail_id`/`guardrail_version`) provide content-safety filtering per model, configured declaratively — no custom safety-filter module is required.
- Secrets are read from AWS Secrets Manager; none are stored in code or YAML.

---

## Environment Variables

| Variable | Description | Required |
|---|---|---|
| `LOG_LEVEL` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) | No (default `INFO`) |
| `AWS_REGION` | AWS region for Bedrock / AgentCore calls | Yes |
| `BEDROCK_MODEL_ID` | Default Bedrock model id, used when a tool agent's YAML omits one | No |
| `AGENT_CONFIG_PATH` | Path to merged `agent-config.yaml` | No (default `src/config/agent-config.yaml`) |
| `AGENTCORE_GATEWAY_URL` | AWS Bedrock AgentCore Gateway MCP endpoint | If `agentgateway`/`agentcore_gateway` enabled |
| `AGENTCORE_IDENTITY_PROVIDER` | Default AgentCore Identity credential provider name | If a tool needs outbound auth and the YAML omits one |
| `AGENTCORE_EXECUTION_ROLE_ARN` | IAM role ARN the AgentCore Runtime assumes to run the agent | Yes, for `agent_deploy.py` only |
| `AGENT_IMAGE_URI` | Full ECR image URI to register, set by `buildspec.yml` after it pushes the image | Yes, for `agent_deploy.py` only |