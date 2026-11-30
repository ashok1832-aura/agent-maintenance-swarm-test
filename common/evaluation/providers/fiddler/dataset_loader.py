"""Ground-truth dataset loading for the eval runner. See common/README.md § "Layer 2"."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from common.shared.config import get_config
from common.shared.log_helper import get_logger

logger = get_logger(__name__)

_QUESTION_COLUMNS = ("question", "query", "input", "prompt")
_EXPECTED_COLUMNS = ("answer_should", "expected", "expected_output", "ground_truth", "reference", "answer")


def parse_s3_uri(uri: str) -> tuple[str, str]:
    """``(bucket, key)`` from ``s3://bucket/key``, ``https://bucket.s3[.region].amazonaws.com/key`` or
    ``https://s3[.region].amazonaws.com/bucket/key``."""
    parsed = urlparse(uri)
    host, path = parsed.hostname or "", parsed.path.lstrip("/")
    if parsed.scheme == "s3":
        bucket, key = parsed.netloc, path
    elif parsed.scheme in ("https", "http") and host.endswith(".amazonaws.com") and ".s3" in host:
        bucket, key = host.split(".s3", 1)[0], path
    elif parsed.scheme in ("https", "http") and host.startswith("s3.") and host.endswith(".amazonaws.com"):
        bucket, _, key = path.partition("/")
    else:
        raise ValueError(f"Not an S3 URI: {uri!r}")
    if not bucket or not key:
        raise ValueError(f"Missing bucket or key in S3 URI: {uri!r}")
    return bucket, key


def detect_columns(columns: list[str]) -> tuple[str, str | None]:
    """``(question_column, expected_column | None)`` — case-insensitive; the question falls back to the first column."""
    if not columns:
        raise ValueError("Dataset has no columns")
    lower = {c.lower(): c for c in columns}
    question = next((lower[c] for c in _QUESTION_COLUMNS if c in lower), columns[0])
    expected = next((lower[c] for c in _EXPECTED_COLUMNS if c in lower and lower[c] != question), None)
    return question, expected


def load_dataframe() -> tuple[Any, str]:
    """``(dataframe, name_stem)`` from the first of: CLI arg → EVAL_DATASET → EVAL_DATASET_CSV_PATH."""
    import pandas as pd

    cfg = get_config()
    source = (sys.argv[1] if len(sys.argv) > 1 else None) or cfg.eval_dataset or cfg.eval_dataset_csv_path
    if not source:
        raise SystemExit("No evaluation dataset. Pass a CSV path, or set EVAL_DATASET / EVAL_DATASET_CSV_PATH.")
    logger.info("📄 Loading dataset: %s", source)
    if "://" not in source:
        return pd.read_csv(source), Path(source).stem

    import boto3

    bucket, key = parse_s3_uri(source)
    body = boto3.client("s3", region_name=cfg.aws_region).get_object(Bucket=bucket, Key=key)["Body"].read()
    return pd.read_csv(io.BytesIO(body)), Path(key).stem
