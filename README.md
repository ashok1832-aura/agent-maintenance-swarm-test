# AWS Multi-Agent Orchestrator

A YAML-driven scaffolding template for building and deploying multi-agent systems on AWS using the [Strands Agents SDK](https://strandsagents.com/) and **Amazon Bedrock AgentCore**.

---

## Overview

Define an orchestrator agent and its sub-agents in YAML — the builder assembles the Strands `Agent` objects and wires the sub-agents into the orchestrator as callable tools (the **Agents-as-Tools** pattern). The agent serves itself over HTTP via a small FastAPI app and deploys to Bedrock AgentCore Runtime as a container — the ["Custom Agent" (Option B)](https://strandsagents.com/docs/user-guide/deploy/deploy_to_bedrock_agentcore/python/#choose-your-deployment-approach) production deployment path, not the quick-prototyping SDK wrapper.

**Supported agent composition:** Agents-as-Tools only — one orchestrator `Agent` routes to N sub-agents exposed to it as tools. There is no Sequential/Parallel/Loop agent class.

**Supported tools/memory:** MCP (streamable HTTP / SSE, optionally via AWS Bedrock AgentCore Gateway); Amazon Bedrock Knowledge Bases attached as a Strands memory store (`MemoryManager` / `BedrockKnowledgeBaseStore`), not a tool

---

## Prerequisites

| Requirement | Version |
|---|---|
| Python | 3.13+ |
| [uv](https://github.com/astral-sh/uv) | latest |
| AWS CLI, configured credentials | latest |
| AWS account with Bedrock model access enabled for the chosen `model_id` | — |
| An AgentCore Runtime execution role (see [IAM Execution Role](#iam-execution-role) below) | — |
| An AWS CodeBuild project running `buildspec.yml` (see [Deploy to Amazon Bedrock AgentCore Runtime](#5-deploy-to-amazon-bedrock-agentcore-runtime) below) | — |

Docker isn't required on your own machine — the container is only ever built inside CodeBuild. Install it locally only if you want to test the `Dockerfile` build yourself.

---

## Quickstart

### 1. Install dependencies

```bash
uv sync --extra dev
```

### 2. Configure environment

Copy `.env.example` to `src/.env` and fill in your values:

```bash
cp src/.env.example src/.env
```

Minimum required variables:

```dotenv
AWS_REGION=us-west-2
```

### 3. Configure your agents

Edit the YAML under `config/yaml-config/` — `root_agent.yaml` for the orchestrator, and one
`tool_agents/<name>.yaml` per sub-agent. It arrives already filled in: the scaffolder
(`aura-agent-builder-orchestrator-aws`) rendered it against the payload your repository was created
from, and committed the result. The templates it rendered from stay in `aura-scaffolder-templates`
and are not part of this repository. Then merge it:

```bash
uv run python -m src.config.agent_config_generator
```

That writes `src/config/agent-config.yaml`, the single merged file every later step reads. Only that
merged file is generated output — `config/yaml-config/` is yours to edit, and the build re-merges it
on every push. See [YAML Schema Reference](#yaml-schema-reference) below.

### 4. Run locally

```bash
uv run python -m src.main
```

This starts the FastAPI app (the same `/invocations` + `/ping` contract used by AgentCore Runtime) on port 8080. Try it:

```bash
curl -X POST http://localhost:8080/invocations \
  -H "Content-Type: application/json" \
  -d '{"input": {"prompt": "Hello!"}}'
```

### 5. Deploy to Amazon Bedrock AgentCore Runtime

Deployment runs entirely inside CodeBuild, as six consecutive steps in `buildspec.yml` — this project's Python code never builds or pushes container images itself:

| Step | What it does |
|---|---|
| 1 `resolve-config` | Resolves every input (env var → SSM Parameter Store → default), derives `REPO_NAME`/`AGENT_IMAGE_URI`, ensures the ECR repository exists, logs in |
| 2 `generate-config` | `python -m src.config.agent_config_generator` → merges the committed `config/yaml-config/` into `src/config/agent-config.yaml` (rendering happens at scaffold time, not here) |
| 3 `metadata-create` | `python -m src.utils.metadata_create` → registers an `in_progress` version record |
| 4 `build-image` | `docker buildx build --platform linux/arm64 --push` (the platform Bedrock AgentCore Runtime requires) |
| 5 `deploy` | `python src/agent_deploy.py` → creates/updates the AgentCore Runtime via `boto3`, pointing it at `AGENT_IMAGE_URI` |
| 6 `metadata-update` | `python -m src.utils.metadata_update` → PATCHes the real outcome; this step's exit code is the build's verdict |

#### Triggering: master-pipeline-aws

You do not create the CodeBuild project or the webhook yourself. The Backstage scaffolder creates the repository from this template and invokes **`master-pipeline-aws`** once. That pipeline terraforms, for this repository only, a CodeBuild project `aura-cb-<repo>` running this `buildspec.yml`, a repository-scoped GitHub webhook, and a log group — then starts the first build. Every later push to the tracked branch triggers the same buildspec through that webhook. The build runs as the landing-zone-provisioned `SERVICE_ROLE_ARN` the master pipeline passes in, so there is no per-repo IAM, role or trigger work left here.

The project must be created with **privileged mode ON** (`docker buildx` needs a Docker daemon) — i.e. the `TEMPLATE_KIND` used for this repo must map to a privileged compute entry in master-pipeline's `local.compute` catalogue.

#### Configuration

The master pipeline deliberately sets no environment variables on the generated project, so `buildspec.yml` resolves each value as **environment variable → SSM Parameter Store → default**.

Two prefixes, because the values have two different lifetimes. `SSM_PARAMETER_PREFIX` (default `/aura/multiagent-orchestrator`) holds this template's own deploy-time config. `AGENTCORE_SSM_PREFIX` (default `/aura/agentcore`) holds account-wide AgentCore config shared by every agent template — the runtime execution role is one role for all of them, so filing its ARN under a template-specific prefix would mean re-seeding the same value per template.

| Value | SSM parameter | Required |
|---|---|---|
| `AGENTCORE_EXECUTION_ROLE_ARN` | `<agentcore-prefix>/AGENTCORE_EXECUTION_ROLE_ARN` | yes — see [IAM Execution Role](#iam-execution-role) |
| `METADATA_SERVICE_FUNCTION` | `<agentcore-prefix>/metadata-service-function` | yes — unset fails the build at STEP 1 |
| `AGENTCORE_GATEWAY_URL` | `<prefix>/agentcore-gateway-url` | no — but required at deploy time if the generated config sets `agentgateway: true` |
| `IMAGE_REPO_NAME` | — (env var only) | no — defaults to the repository name |

The build's service role needs `ssm:GetParameter` on **both** prefixes; a grant covering only one of them surfaces as an apparently-unset value, not as an access error.

Only build-time values are resolved here. Purely *runtime* settings (`BEDROCK_MODEL_ID`, `AGENTCORE_IDENTITY_PROVIDER`, ...) are **not** — `agent_deploy.py` registers the image without an `environmentVariables` block, so a build-time variable could never reach the container. Those are read from the generated `src/config/agent-config.yaml` at runtime; see [Environment variables](#environment-variables) below.

The service role additionally needs `ssm:GetParameter` on `<prefix>/*`, ECR push permissions, the CodeBuild IAM policy from [AWS's runtime-permissions guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-permissions.html), `bedrock-agentcore:CreateAgentRuntime`/`UpdateAgentRuntime`/`ListAgentRuntimes`, and `iam:PassRole` for the execution role.

To run a build manually instead of waiting for a push:

```bash
aws codebuild start-build --project-name <your-codebuild-project-name>
```

`agent_deploy.py` can also be run standalone (e.g. against an image you pushed by hand) — it just needs both required env vars set:

```bash
export AGENTCORE_EXECUTION_ROLE_ARN=arn:aws:iam::<account-id>:role/AgentRuntimeRole
export AGENT_IMAGE_URI=<account-id>.dkr.ecr.us-west-2.amazonaws.com/aws-multiagent-orchestrator:latest
uv run python src/agent_deploy.py
```

---

## YAML Schema Reference

### Orchestrator config (rendered to `config/yaml-config/root_agent.yaml`)

```yaml
root_agent:
  agent_type: Agent               # Required. Only "Agent" is supported.
  multiagent: true                # true → build and wire in tool_agents
  agentgateway: false             # true → route MCP tool calls through AWS Bedrock AgentCore Gateway
  name: orchestrator               # Required. Valid Python identifier.
  description: "..."
  context_manager: auto            # Agent's built-in context_manager literal: auto | agentic

  model:
    provider: Bedrock
    BedrockModel:
      model_id: global.anthropic.claude-sonnet-4-6
      region_name: us-west-2
      temperature: 0.3
      max_tokens: 3000
      guardrail_id: your-guardrail-id       # optional — Amazon Bedrock Guardrails
      guardrail_version: version
      thinking:
        budget_tokens: 1024

  system_prompt: |
    You are an assistant that routes queries to specialized agents:
    - For research questions → Use the research_assistant tool
    - For simple questions not requiring specialized knowledge → Answer directly

  tool_agents:
    - config_path: tool_agents/knowledge_article_agent.yaml
    - config_path: tool_agents/product_agent.yaml

  orchestration:                  # optional — how the agents collaborate (default: agents_as_tools)
    mode: agents_as_tools         # agents_as_tools | swarm
```

### Orchestration modes

| `orchestration.mode` | What is built | Root agent's role |
|---|---|---|
| `agents_as_tools` (default) | One root `Agent`; each `tool_agents` entry is wired in via `Agent.as_tool()` | Routes every request |
| `swarm` | A Strands `Swarm`; each `tool_agents` entry is a node that can hand off to the others | Names the system (runtime, metadata, observability) — not a node |

Swarm settings, all optional, sit next to `mode`:

```yaml
orchestration:
  mode: swarm
  entry_agent: diagnosis_agent        # default: the first tool agent
  max_handoffs: 20
  max_iterations: 20
  execution_timeout: 900.0            # seconds, whole run
  node_timeout: 300.0                 # seconds, one agent
  repetitive_handoff_detection_window: 0
  repetitive_handoff_min_unique_agents: 0
```

Each mode is one module in `src/root_agent/orchestration/<mode>.py` exposing `build(config)`,
loaded by name by `orchestration_builder.py`. `/invocations` returns the final answer of either
mode: the root agent's reply, or the reply of the swarm node that ran last.

### Sub-agent file (`config/yaml-config/tool_agents/my_agent.yaml`)

```yaml
agent_type: Agent
name: my_agent                    # becomes the tool name (via as_tool()) on the orchestrator
description: "..."                # becomes the tool description the orchestrator routes on
model:
  BedrockModel:
    model_id: global.anthropic.claude-sonnet-4-6
system_prompt: |
  You are a sub-agent. ...

knowledgeBase:                    # optional — attached as a Strands memory store (MemoryManager), not a tool
  BedrockKnowledgeBaseStore:
    name: kb_name
    description: kb_description
    knowledge_base_id: KB123
    knowledge_base_type: VECTOR   # optional — MANAGED | VECTOR | KENDRA | SQL; skips a live
                                  # GetKnowledgeBase call at agent build time when set

tools:
  mcp:
    - name: mcpserver1
      server_url: https://examplemcpserver
      transport: streamable_http           # streamable_http | sse
      agentcore_gateway: false             # true if server_url is an AgentCore Gateway MCP endpoint
      agentcore_identity_provider: null    # optional — AgentCore Identity credential provider for outbound auth
  dynamodb:                                # an existing table, attached as tools
    - name: inventory                      # tool names: inventory_get_item, inventory_put_item
      table_name: Inventory
      region_name: us-east-1               # optional
      description: "Spare parts stock. Key: part_id (string)."   # name the key — the agent reads this
      operations: [get_item]               # get_item | put_item (default: get_item)
```

Every block (`knowledgeBase`, `tools.mcp`, `tools.dynamodb`) is optional and any mix works per
agent. Resources are created beforehand; the config only references them, and the runtime's
execution role must already allow the matching calls (for DynamoDB: `dynamodb:GetItem` /
`dynamodb:PutItem` on those tables).

### Adding a tool type or orchestration mode

Each tool type is one module, `src/root_agent/tools/<type>_tools.py`, exposing
`build(entry) -> list` of Strands tools; `ToolsBuilder` loads it by name when a config uses
`tools.<type>`. Each mode is `src/root_agent/orchestration/<mode>.py` exposing `build(config)`.
Nothing imports them eagerly, so to add one: write the module and its tests, then declare both in
`config/yaml_config_template/include.yaml` so the scaffolder can leave them out of repositories
that don't use them.

### Scaffold-time pruning (`include.yaml`)

`config/yaml_config_template/include.yaml` tells the scaffolder which files belong to which
feature. A feature's files are left out of the generated repository when the payload doesn't use
it — e.g. a swarm whose agents only use Knowledge Bases ships without the MCP, DynamoDB and
agents-as-tools modules or their tests. Files not listed there are always kept. Tests that cover
shared code stay mode- and tool-agnostic, so every pruned combination still passes its own suite.

---

## IAM Execution Role

Neither `buildspec.yml` nor `agent_deploy.py` create IAM roles or policies — that's out of scope for a deploy pipeline and easy to get overly-broad by accident. Create the role once, out-of-band (console, Terraform, CDK, CloudFormation — your choice), and point `AGENTCORE_EXECUTION_ROLE_ARN` at it.

This is the exact role AWS publishes for AgentCore Runtime ([source](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-permissions.html)) — replace `us-east-1` / `123456789012` with your region/account, and `{{agentName}}` with your orchestrator's `name`:

**Trust policy** (who can assume the role):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AssumeRolePolicy",
      "Effect": "Allow",
      "Principal": { "Service": "bedrock-agentcore.amazonaws.com" },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": { "aws:SourceAccount": "123456789012" },
        "ArnLike": { "aws:SourceArn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:*" }
      }
    }
  ]
}
```

**Permissions policy** (what the running agent can do):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ECRImageAccess",
      "Effect": "Allow",
      "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
      "Resource": ["arn:aws:ecr:us-east-1:123456789012:repository/*"]
    },
    {
      "Effect": "Allow",
      "Action": ["logs:DescribeLogStreams", "logs:CreateLogGroup"],
      "Resource": ["arn:aws:logs:us-east-1:123456789012:log-group:/aws/bedrock-agentcore/runtimes/*"]
    },
    {
      "Effect": "Allow",
      "Action": ["logs:PutResourcePolicy"],
      "Resource": ["arn:aws:logs:us-east-1:123456789012:log-group:/aws/bedrock-agentcore/runtimes/{{agentName}}-*"]
    },
    {
      "Effect": "Allow",
      "Action": ["logs:DescribeLogGroups"],
      "Resource": ["arn:aws:logs:us-east-1:123456789012:log-group:*"]
    },
    {
      "Effect": "Allow",
      "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": ["arn:aws:logs:us-east-1:123456789012:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*"]
    },
    {
      "Sid": "ECRTokenAccess",
      "Effect": "Allow",
      "Action": ["ecr:GetAuthorizationToken"],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "xray:PutTraceSegments",
        "xray:PutTelemetryRecords",
        "xray:GetSamplingRules",
        "xray:GetSamplingTargets"
      ],
      "Resource": ["*"]
    },
    {
      "Effect": "Allow",
      "Resource": "*",
      "Action": "cloudwatch:PutMetricData",
      "Condition": { "StringEquals": { "cloudwatch:namespace": "bedrock-agentcore" } }
    },
    {
      "Sid": "GetAgentAccessToken",
      "Effect": "Allow",
      "Action": [
        "bedrock-agentcore:GetWorkloadAccessToken",
        "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
        "bedrock-agentcore:GetWorkloadAccessTokenForUserId"
      ],
      "Resource": [
        "arn:aws:bedrock-agentcore:us-east-1:123456789012:workload-identity-directory/default",
        "arn:aws:bedrock-agentcore:us-east-1:123456789012:workload-identity-directory/default/workload-identity/{{agentName}}-*"
      ]
    },
    {
      "Sid": "BedrockModelInvocation",
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      "Resource": ["arn:aws:bedrock:*::foundation-model/*", "arn:aws:bedrock:us-east-1:123456789012:*"]
    }
  ]
}
```

For production, further scope the wildcard `Resource` entries (ECR repository ARN, foundation-model ARN) to only what this agent needs, and add `bedrock-agent-runtime:Retrieve` scoped to your Knowledge Base ARN if `knowledgeBase` is used, and `secretsmanager:GetSecretValue` scoped to specific secret ARNs if any tool reads one. See [Security best practices for AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-security-best-practices.html).

**If Fiddler is used** (`Observability.Platform_Name: fiddler`): the Fiddler URL is a plain SSM parameter, `<agentcore-prefix>/fiddler-url`, and is passed to the runtime as `FIDDLER_URL`. The token lives only in a Secrets Manager secret, as JSON `{"FIDDLER_TOKEN": "<token>"}`, whose ARN is the SSM parameter `<agentcore-prefix>/fiddler-secret-arn`. The runtime container receives only that ARN (`FIDDLER_SECRET_ARN`) and reads the token at startup, so this execution role needs `secretsmanager:GetSecretValue` on that secret's ARN. The CodeBuild role needs the same permission, because the build's evaluation steps read the token too. The token is never put in a runtime environment variable.

> **Note:** if you instead use the AgentCore CLI / `bedrock-agentcore-starter-toolkit` for local experimentation, AWS's own docs flag its auto-generated IAM policies as "designed for development and testing purposes... not suitable for production environments." This project's `agent_deploy.py` intentionally avoids that path.

---

## Environment Variable Reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `AWS_REGION` | Yes | — | AWS region for Bedrock / AgentCore calls |
| `BEDROCK_MODEL_ID` | No | — | Default Bedrock model id, used when a tool agent's YAML omits one |
| `AGENT_CONFIG_PATH` | No | `src/config/agent-config.yaml` | Path to merged config |
| `AGENTCORE_EXECUTION_ROLE_ARN` | Yes, for `agent_deploy.py` | — | IAM role ARN the AgentCore Runtime assumes to run the agent — see [IAM Execution Role](#iam-execution-role) |
| `AGENT_IMAGE_URI` | Yes, for `agent_deploy.py` | — | Full ECR image URI to register; set by `buildspec.yml` after it pushes the image |
| `AGENTCORE_GATEWAY_URL` | If `agentgateway` enabled | — | AWS Bedrock AgentCore Gateway MCP endpoint |
| `AGENTCORE_IDENTITY_PROVIDER` | No | — | Default AgentCore Identity credential provider name |
| `LOG_LEVEL` | No | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `METADATA_SERVICE_FUNCTION` | Yes | — | AURA Agent Metadata Service **Lambda function name or ARN** (not a URL — STEPs 3 and 6 invoke it directly). **Unset, or set to a URL, fails the build** |
| `REPO_NAME` | Yes, for `metadata_create` | — | GitHub repo name. Required by the metadata service; not agent config, so it is not in the YAML |
| `SCAFFOLD_TYPE` | No | `multiagent_orchestrator` | Scaffold type recorded on the metadata record |
| `METADATA_IDS_PATH` | No | `metadata_ids.json` | Handoff file: `agent_id`/`version_id` from `metadata_create` → `metadata_update` |
| `DEPLOY_RESULT_PATH` | No | `deploy_result.json` | Handoff file: deploy outcome from `agent_deploy` → `metadata_update` |

---

## Metadata Service Reporting

Three steps report a scaffold run to the [AURA Agent Metadata Service](https://github.com/tachyontech/aura-agent-metadata-service-aws). They are separate processes on purpose, communicating through two small JSON handoff files:

```
metadata_create.py   POST /agents                    → writes metadata_ids.json
agent_deploy.py      registers AgentCore Runtime     → writes deploy_result.json
metadata_update.py   PATCH .../versions/{id}         ← reads both
```

Why handoff files: `metadata_create` learns `agent_id`/`version_id` from the service, and only
`metadata_update` needs them — but they run as different processes, so the values cannot be passed
in memory.

`agent_deploy.py` **always exits 0**, even when the deploy fails, so `metadata_update` always runs
and can record `failed` with the real error. `metadata_update` then exits non-zero to surface the
true outcome. Exiting non-zero from the deploy itself would skip reporting and leave the record
stuck at `in_progress`.

**Metadata reporting is mandatory, not best-effort.** `METADATA_SERVICE_FUNCTION` is a required
input: unset (or set to a URL) fails the build at STEP 1, before an image is built. Both metadata
steps also fail the build if the service cannot be reached after its retries — STEP 3 because a
deploy with no version record is untrackable, STEP 6 because a deploy the platform was never told
about must not be reported as green. If STEP 6 fails this way the agent **is** deployed and only
the record is stale, so reconcile the record rather than re-running the deploy.

**No authentication.** The metadata service leaves its endpoints unguarded and sits behind an
internal gateway, so no `Authorization` header is sent. (The Azure/GCP siblings do attach a cloud
IAM bearer token — that was deliberately not ported.)

### Where each field comes from

| Metadata field | Source |
|---|---|
| `display_name`, `description`, `multiagent`, `metadata_fields` | merged `agent-config.yaml` → `root_agent` |
| `project_id`, `workspace_id` | merged `agent-config.yaml` → `root_agent` |
| `spec` | the whole merged `agent-config.yaml` |
| `repo_name`, `scaffold_type` | environment — not agent configuration |

> **No region is sent.** The config carried a `region`, mapped to the service's `aws_region`,
> until it was removed: the metadata service writes to the DynamoDB tables of the region *it* is
> deployed in — its stack, tables and IAM policy all come from one value — so a scaffold run had
> nothing to choose, and a wrong value only failed this step. The Bedrock model's region is
> `model.BedrockModel.region_name`; the region this agent is deployed into is the CodeBuild
> project's own, via `AWS_DEFAULT_REGION` → `AWS_REGION` in STEP 1.

### Running it locally

Everything after the generator consumes YAML only — the input JSON is never read downstream.

```bash
# 0. generate the merged config (metadata_create reads it)
uv run python -m src.config.agent_config_generator

# 1. register — creates an in_progress version record
export METADATA_SERVICE_FUNCTION=aura-agent-metadata-service   # function name/ARN, not a URL
export REPO_NAME=test-repo-sn
uv run python -m src.utils.metadata_create      # -> metadata_ids.json

# 2. deploy. Needs real AWS (Bedrock AgentCore), so to test reporting alone,
#    hand-write the result file instead:
echo '{"status":"deployed","resource_name":"orchestrator","endpoint":"arn:test"}' > deploy_result.json

# 3. report the outcome
uv run python -m src.utils.metadata_update      # exit 0 = deployed, 1 = failed
```

Swap step 2's file for `{"status":"failed","error":"E","detail":"d"}` to exercise the failure path.

---

## Project Structure

`config/yaml_config_template/` is not part of this repository: it lives in
`aura-scaffolder-templates`, where the scaffolder renders it into `config/yaml-config/` below and
commits only the result.

```
aws-multiagent-orchestrator/
├── Dockerfile                         # linux/arm64 image running src/main.py under uvicorn
├── buildspec.yml                      # AWS CodeBuild: build+push image, then run agent_deploy.py
├── config/
│   └── yaml-config/                   # Rendered by the scaffolder, COMMITTED — edit this
│       ├── root_agent.yaml
│       └── tool_agents/               # One YAML per sub-agent
├── src/
│   ├── main.py                        # FastAPI app: POST /invocations, GET /ping (port 8080)
│   ├── agent_deploy.py                # Create/update AgentCore Runtime (image already pushed)
│   ├── config/
│   │   ├── config.py                  # Typed env + YAML config accessor
│   │   ├── config_reader.py           # Singleton YAML/JSON loader
│   │   └── agent_config_generator.py  # Renders JSON -> YAML, then merges
│   ├── utils/
│   │   ├── log_helper.py              # UTC logging
│   │   ├── metadata_client.py         # Metadata service HTTP + retry (no auth)
│   │   ├── metadata_create.py         # POST /agents  -> metadata_ids.json
│   │   └── metadata_update.py         # PATCH version status (reads handoff files)
│   ├── root_agent/
│   │   ├── agent.py                   # Module-level root_agent for AgentCore discovery
│   │   ├── multi_agent_builder.py     # Core builder orchestrator
│   │   ├── tool_agents/               # Agents-as-Tools builder + memory-store builder
│   │   └── tools/                     # MCP tool factory (ToolsBuilder)
│   └── utils/
│       └── log_helper.py              # Enterprise UTC logger
└── tests/
    ├── unit/
    └── integration/
```

---

## Development

```bash
# Run tests with coverage
uv run pytest

# Lint + format
uv run ruff check src/ tests/
uv run ruff format src/ tests/

# Type check
uv run mypy --strict src/
```