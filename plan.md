# AWS Multi-Agent Orchestrator — Implementation Plan

## 1. Folder Layout

> Full directory tree is defined in `spec.md § Directory Structure`. Reproduced here for completeness.

```
aws-multiagent-orchestrator/
├── pyproject.toml                         # ruff, mypy, pytest config
├── Dockerfile                             # linux/arm64 image running src/main.py under uvicorn
├── buildspec.yml                          # AWS CodeBuild: build+push image, then run agent_deploy.py
├── config/
│   └── yaml-config/                       # Rendered by the scaffolder, COMMITTED
│       ├── root_agent.yaml
│       └── tool_agents/
│           ├── knowledge_article_agent.yaml   # sample sub-agent
│           └── product_agent.yaml             # sample sub-agent
├── src/
│   ├── main.py                            # FastAPI app: POST /invocations, GET /ping
│   ├── agent_deploy.py                    # create/update AgentCore Runtime (image already pushed)
│   ├── .env                               # local env overrides (gitignored)
│   ├── config/
│   │   ├── __init__.py
│   │   ├── config.py                      # env + YAML typed accessor
│   │   ├── config_reader.py               # singleton YAML/JSON loader
│   │   └── agent_config_generator.py      # merges root + tool-agent YAMLs
│   ├── root_agent/
│   │   ├── __init__.py
│   │   ├── agent.py                       # module-level root agent object
│   │   ├── multi_agent_builder.py         # core builder orchestrator
│   │   ├── tool_agents/
│   │   │   ├── __init__.py
│   │   │   ├── agent_builder.py           # builds a Strands Agent (as_tool() wraps it natively)
│   │   │   └── memory_store.py            # builds BedrockKnowledgeBaseStore + MemoryManager
│   │   └── tools/
│   │       ├── __init__.py
│   │       ├── tools_builder.py           # ToolsBuilder dispatcher (MCP only)
│   │       └── mcp_client.py              # Strands MCP tool client factory
│   └── utils/
│       ├── __init__.py
│       └── log_helper.py                  # enterprise UTC logger
└── tests/
    ├── conftest.py                         # shared fixtures
    ├── unit/
    │   ├── test_log_helper.py
    │   ├── test_config_reader.py
    │   ├── test_config.py
    │   ├── test_agent_config_generator.py
    │   ├── test_multi_agent_builder.py
    │   ├── test_agent_builder.py
    │   ├── test_memory_store.py
    │   ├── test_tools_builder.py
    │   ├── test_mcp_client.py
    │   └── test_agent_deploy.py            # pure + boto3-mocked deploy helpers
    └── integration/
        ├── test_build_pipeline.py
        ├── test_agent_entrypoint.py         # imports src.root_agent.agent for real
        └── test_main_api.py                 # FastAPI TestClient against src.main
```

---

## 2. Test Strategy

### 2.1 Unit Tests (`tests/unit/`)

Unit tests run with no external network or AWS calls. All Strands, `boto3`, and AgentCore SDK calls are mocked via `unittest.mock` (or `moto` for `boto3` clients where useful).

| Test file | What it covers | Mock targets |
|---|---|---|
| `test_log_helper.py` | UTC timestamp, `LOG_LEVEL` env var, emoji symbols present | stdlib `logging` |
| `test_config_reader.py` | Singleton caching, YAML load, JSON load, file-not-found raises | `builtins.open` |
| `test_config.py` | Env var override wins over YAML value, defaults applied | `os.environ`, `ConfigReader` |
| `test_agent_config_generator.py` | Merge logic, output YAML shape, missing tool-agent file handling | `pathlib.Path`, `yaml` |
| `test_multi_agent_builder.py` | `validate_config()`, orchestrator build, `tool_agents` wired in as tools, circular-reference guard | `agent_builder`, `strands.Agent` |
| `test_agent_builder.py` | `BedrockModel` construction from YAML, native `Agent.as_tool()` naming, `memory_manager` wired in only when `knowledgeBase` is present, retry-without-MCP-tools on an unreachable server | `strands.Agent`, `strands.models.BedrockModel`, `memory_store` |
| `test_memory_store.py` | `MemoryManager`/`BedrockKnowledgeBaseStore` built from a `knowledgeBase.BedrockKnowledgeBaseStore` config, `knowledge_base_id`/`region_name` passed through, `search_memory` tool provisioned via the `search_tool_config` default | `strands.memory.MemoryManager`, `strands.vended_memory_stores.BedrockKnowledgeBaseStore` |
| `test_tools_builder.py` | MCP dispatch, unknown type raises | `mcp_client` |
| `test_mcp_client.py` | Transport selection (`streamable_http` vs `sse`), AgentCore Gateway URL handling | Strands MCP client |
| `test_agent_deploy.py` | `_read_agent_name`, AgentCore Runtime create-vs-update branch (no docker/ECR logic lives here — see `buildspec.yml`) | `boto3.client` (`bedrock-agentcore-control`) |

**Fixtures** (`tests/conftest.py`):

- `minimal_agent_config` — smallest valid orchestrator YAML dict (`agent_type: Agent`, `name`, `model.BedrockModel`)
- `minimal_tool_agent_config` — smallest valid tool-agent YAML dict
- `tmp_config_dir` — `tmp_path` directory with sample YAML files

### 2.2 Integration Tests (`tests/integration/`)

Integration tests exercise the full build pipeline (config generation → agent construction → HTTP layer) against the real `config/` sample YAML, without any live AWS calls or a running Docker daemon.

| Test | What it validates |
|---|---|
| `test_build_pipeline.py::test_full_config_merge` | `agent_config_generator` reads the real `config/` YAML files and writes a correctly merged output |
| `test_build_pipeline.py::test_build_root_agent_no_deploy` | `MultiAgentBuilder.build_root_agent()` returns a non-None `Agent` with both sample `tool_agents` wired in as tools, using the merged config |
| `test_agent_entrypoint.py` | Importing `src.root_agent.agent` (exactly what the container does on cold start) succeeds and yields a valid `root_agent` |
| `test_main_api.py` | `src.main`'s FastAPI app: `POST /invocations` (happy path, missing prompt → 400, agent exception → 500) and `GET /ping`, via `fastapi.testclient.TestClient` |

The sample `config/yaml-config/tool_agents/*.yaml` reference placeholder infrastructure (a fake `knowledge_base_id`, a fake MCP `server_url`) that isn't dialable anywhere — rather than requiring live AWS credentials and skipping otherwise, these tests mock `boto3.client` (for the Bedrock Knowledge Base type-detection call) and `strands.tools.mcp.MCPClient.load_tools` (for the MCP connection Strands makes at `Agent()` construction time — see R-7) so the pipeline runs fully offline in CI.

### 2.3 Coverage Target

- **Minimum**: 80% overall line coverage enforced via `pytest --cov=src --cov-fail-under=80`.
- Unit tests must cover the builder classes and the config subsystem.
- Integration tests are excluded from the coverage floor (additional assurance, not the baseline).

### 2.4 Running Tests

```bash
# unit only (fast, no AWS required)
pytest tests/unit/ -v

# integration (requires local YAML fixtures, no live AWS calls)
pytest tests/integration/ -v

# full suite with coverage report
pytest --cov=src --cov-report=term-missing --cov-fail-under=80
```

---

## 3. Observability

### 3.1 Logging Standard

- **Logger factory**: `src/utils/log_helper.py` exposes `get_logger(name: str) -> logging.Logger`.
- **Timestamp**: All records use UTC (`logging.Formatter` with `converter = time.gmtime`).
- **Level**: Controlled by `LOG_LEVEL` env var; defaults to `INFO`.
- **Format**: `%(asctime)s UTC | %(levelname)-8s | %(name)s | %(message)s`
- **Symbols**: Every log call must include a leading emoji symbol:

| Level | Symbol | Example |
|---|---|---|
| DEBUG | 🔍 | `logger.debug("🔍 Resolving tool_agent config_path: %s", path)` |
| INFO | ✅ | `logger.info("✅ MultiAgentBuilder initialised with config: %s", path)` |
| WARNING | ⚠️ | `logger.warning("⚠️ Optional key 'guardrail_id' not set for agent: %s", name)` |
| ERROR | ❌ | `logger.error("❌ Configuration file not found: %s", path)` |
| CRITICAL | 🔥 | `logger.critical("🔥 Unrecoverable error during agent build: %s", err)` |

### 3.2 Where Logging Is Applied

| Component | Key log points |
|---|---|
| `agent_config_generator.py` | Start merge, each file read, output written, errors |
| `config_reader.py` | Cache hit vs miss, file path loaded, parse errors |
| `multi_agent_builder.py` | Init, `validate_config`, orchestrator built, each `tool_agent` wired in |
| `agent_builder.py` | Agent created with name and model id |
| `tools_builder.py` | Each tool created with type and name |
| `agent_deploy.py` | Deploy start, AgentCore Runtime create/update response, errors (image build/push logs live in the CodeBuild job running `buildspec.yml`, not here) |
| `main.py` | Invocation received (prompt length), invocation failure |

---

## 4. Risk Register

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R-1 | **strands-agents API churn** — the SDK is young and evolving; class names or constructor signatures may change between minor versions | Medium | High | Pin a tested version range in `pyproject.toml`; wrap Strands constructors in typed builder classes so only one file needs updating per change |
| R-2 | **Circular `tool_agents` references in YAML** — a misconfigured `config_path` chain causes infinite recursion | Low | High | Keep a `visited_paths: set[str]` guard in `MultiAgentBuilder`; raise `ConfigError` if a path is seen twice |
| R-3 | **Missing or malformed YAML keys** — silent `None` values passed to `BedrockModel`/`Agent` constructors cause runtime errors far from the source | Medium | Medium | Implement `validate_config()` with explicit key presence and type checks; raise early with the offending key name and agent name |
| R-4 | **Secret leakage** — env files or YAML committed with credentials | Low | Critical | `.gitignore` covers `src/.env`; `config_reader.py` and `config.py` never log raw secret values; deployment reads credentials via AWS Secrets Manager, not env files |
| R-5 | **AgentCore Gateway misconfiguration** — `agentgateway: true` but no `AGENTCORE_GATEWAY_URL` set causes opaque deployment/runtime failures | Medium | Medium | `validate_config()` cross-checks the flag with the env var; raises `ConfigError` with a clear message before any deployment call |
| R-6 | **Bedrock model access not enabled in region** — `model_id`/`region_name` pair not granted in the account causes `AccessDeniedException` at first invoke, not at build time | Medium | Medium | Document required model access grants in README; `agent_deploy.py` surfaces the raw AWS error with a `❌` log and a pointer to enable model access |
| R-7 | **MCP server unreachable at build time** — Strands connects each MCP `ToolProvider` (`MCPClient.load_tools()`) while registering it on the `Agent`, so an unreachable server fails `Agent()` construction itself, not just first tool call | Medium | Medium | Confirmed via testing, not just anticipated. `AgentBuilder.build()` catches the failure and retries once with MCP tools stripped from that agent, logging `⚠️`; document that MCP servers/Gateway targets must be reachable when the agent tree is built (cold start), not just at invoke time |
| R-8 | **mypy strict failures on Strands / boto3 stubs** — third-party stubs may be incomplete or overly strict | Medium | Low | `[tool.mypy] ignore_missing_imports = true` in `pyproject.toml` for untyped imports; scoped `# type: ignore[abstract]`/`[arg-type]` comments (with a comment explaining why) where `strands-agents`' `BedrockKnowledgeBaseStore` reads as abstract / has an over-strict `config` TypedDict to mypy, verified correct at runtime first; `mypy_boto3_bedrock_agentcore_control` TypedDicts imported only under `TYPE_CHECKING` since the stub package isn't installed in production |
| R-9 | **Config generator overwrites a hand-edited `agent-config.yaml`** — running the generator twice silently replaces custom edits | Low | Medium | Generator logs a `⚠️ WARNING` if the output file already exists and adds a `# generated — do not edit` header comment |
| R-10 | **`agent_deploy.py` requires a pre-existing IAM execution role and a pre-pushed image** — unlike the old starter-toolkit's `auto_create_execution_role`, nothing in this repo creates IAM roles/policies (kept out of the deploy pipeline deliberately — see README.md for the exact JSON), and `agent_deploy.py` itself never builds/pushes images (that's `buildspec.yml`'s job, run by an externally-triggered CodeBuild project) | Medium | Medium | Fail fast and clearly: `AGENTCORE_EXECUTION_ROLE_ARN` and `AGENT_IMAGE_URI` are both required via `Config._require`, raising before any AWS call if unset; `buildspec.yml` always sets `AGENT_IMAGE_URI` itself right before invoking `agent_deploy.py`, so this only bites someone running the script standalone |
| R-11 | **`buildspec.yml` and `agent_deploy.py` drift apart** — the image-tag/URI convention is duplicated: `buildspec.yml` constructs `AGENT_IMAGE_URI`, `agent_deploy.py` only reads it via `Config.agent_image_uri` | Low | Low | Keep the contract to a single env var (`AGENT_IMAGE_URI`) with no independent tag/repo-name logic on the Python side, so there's nothing left to drift — `agent_deploy.py` cannot construct an image URI of its own even if someone tried |

---

## 5. pyproject.toml Configuration

```toml
[tool.ruff]
line-length = 100
target-version = "py313"

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B", "SIM"]

[tool.mypy]
python_version = "3.13"
strict = true
ignore_missing_imports = true   # covers strands-agents + boto3/bedrock-agentcore stubs

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "--cov=src --cov-report=term-missing"
```

---

## 6. Dependency Versions (pyproject.toml)

See `pyproject.toml` for the authoritative, up-to-date dependency list (`strands-agents`, `boto3`, `fastapi`, `uvicorn`, `python-dotenv`, `PyYAML`). Deliberately excluded: `bedrock-agentcore` (the `BedrockAgentCoreApp` SDK wrapper is Option A only) and `bedrock-agentcore-starter-toolkit` (deprecated in favor of the AgentCore CLI, and not the production path this project follows regardless). Pin every runtime dependency to a tested minimum with an open upper bound (`>=x.y.z`) unless a breaking major version is known.