# Bedrock AgentCore Runtime requires linux/arm64 container images.
FROM --platform=linux/arm64 ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /app

# Unbuffered stdout/stderr: CloudWatch must receive log lines as they happen, not
# when a 4KB block fills — a crash otherwise discards whatever is still buffered.
ENV PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-cache --no-dev

COPY src/ ./src/
COPY config/ ./config/
# Vendored provider code from the templates monorepo — populated at scaffold
# time by aura-agent-builder-orchestrator-aws based on the payload's
# Observability.Platform_Name. src/main.py imports from common.* directly
# (e.g. common.observability.providers.fiddler.fiddler_strands_sdk), so this
# folder MUST land inside the image. Without this line the container crashes
# at startup with ModuleNotFoundError: No module named 'common'.
COPY common/ ./common/

EXPOSE 8080

CMD ["uv", "run", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8080"]