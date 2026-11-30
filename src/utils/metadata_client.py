"""How the build talks to the AURA Agent Metadata Service (used by metadata_create/update).

The service is a FastAPI app on Lambda, so requests go as a direct Lambda invoke with an
HTTP-shaped event; the build role only needs ``lambda:InvokeFunction``. Each request is tried up
to 3 times. Nothing here raises: failures come back as ``None`` / ``False`` and the caller
decides how the build ends.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

from src.utils.log_helper import get_logger

logger = get_logger(__name__)

_MAX_ATTEMPTS = 3
_TIMEOUT_SECONDS = 30

# Our own loop below owns retrying, so botocore must not add a second, invisible one.
_BOTO_CONFIG = BotoConfig(
    read_timeout=_TIMEOUT_SECONDS,
    connect_timeout=10,
    retries={"max_attempts": 0, "mode": "standard"},
)


def metadata_service_function() -> str:
    """The service's Lambda function name/ARN (``METADATA_SERVICE_FUNCTION``), or ``""``.

    A URL is rejected with a clear log, since this module invokes the function directly.
    """
    raw = os.getenv("METADATA_SERVICE_FUNCTION", "").strip()
    if raw.startswith(("http://", "https://")):
        logger.error(
            "❌ METADATA_SERVICE_FUNCTION is a URL: %r — expected the Lambda function name or "
            "ARN, since this transport invokes Lambda directly. Metadata cannot be recorded, "
            "so the build will fail.",
            raw,
        )
        return ""
    return raw


def _http_event(method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """An API Gateway v2 event; the service's Lambda Web Adapter turns it into a request."""
    return {
        "version": "2.0",
        "routeKey": f"{method} {path}",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"content-type": "application/json"},
        "requestContext": {
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
                "userAgent": "aura-agent-pipeline",
            }
        },
        "body": json.dumps(payload),
        "isBase64Encoded": False,
    }


def _invoke_once(method: str, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """One invoke: the decoded response, or ``None`` on a function error or non-2xx status."""
    function = metadata_service_function()
    client = boto3.client("lambda", config=_BOTO_CONFIG)
    response = client.invoke(
        FunctionName=function,
        InvocationType="RequestResponse",
        Payload=json.dumps(_http_event(method, path, payload)).encode("utf-8"),
    )

    # A crash inside the function still returns invoke 200; only this field reports it.
    if response.get("FunctionError"):
        raw = response["Payload"].read().decode("utf-8", "replace")
        logger.error(
            "❌ %s %s: function error %s: %s", method, path, response["FunctionError"], raw[:400]
        )
        return None

    result: dict[str, Any] = json.loads(response["Payload"].read())
    status = int(result.get("statusCode", 0))
    if not 200 <= status < 300:
        logger.error(
            "❌ %s %s returned HTTP %d: %s", method, path, status, str(result.get("body"))[:400]
        )
        return None
    return result


def _with_retry(method: str, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Up to 3 attempts, waiting 2s then 4s. Safe to repeat: POST is an upsert, PATCH too."""
    if not metadata_service_function():
        return None

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            result = _invoke_once(method, path, payload)
            if result is not None:
                return result
            raise RuntimeError("non-2xx or function error")
        except Exception as exc:
            if attempt < _MAX_ATTEMPTS:
                wait = 2**attempt
                logger.warning(
                    "⚠️ %s %s attempt %d/%d failed: %s — retrying in %ds",
                    method,
                    path,
                    attempt,
                    _MAX_ATTEMPTS,
                    exc,
                    wait,
                )
                time.sleep(wait)
            else:
                logger.error(
                    "❌ %s %s failed after %d attempts: %s", method, path, _MAX_ATTEMPTS, exc
                )
    return None


def post_with_retry(path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """POST *payload* to *path*; return the decoded JSON body, or None on failure."""
    result = _with_retry("POST", path, payload)
    if result is None:
        return None
    try:
        body: dict[str, Any] = json.loads(result.get("body") or "{}")
    except ValueError as exc:
        logger.error("❌ POST %s returned a non-JSON body: %s", path, exc)
        return None
    return body


def patch_with_retry(path: str, payload: dict[str, Any]) -> bool:
    """PATCH *payload* to *path*; return True on success, False once all attempts fail."""
    return _with_retry("PATCH", path, payload) is not None
