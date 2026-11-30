"""UTC logging helper (shared across observability + evaluation + monitoring).

Cloud-agnostic. Ported verbatim from ``azure/common/shared/log_helper.py`` — no
AWS-specific behavior needed here (the AgentCore Runtime container already
routes stdout to CloudWatch Logs, so a plain StreamHandler is enough).
"""

import logging
import os
import time

_DEFAULT_FMT = "%(asctime)s UTC | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FMT = "%Y-%m-%dT%H:%M:%S"


class _UTCFormatter(logging.Formatter):
    """Force UTC timestamps on every log record."""

    converter = time.gmtime


def _setup_root_logger() -> None:
    """Configure the root logger once (idempotent)."""
    root = logging.getLogger()
    if not any(type(h) is logging.StreamHandler for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(_UTCFormatter(_DEFAULT_FMT, datefmt=_DATE_FMT))
        root.addHandler(handler)
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())


def get_logger(name: str) -> logging.Logger:
    """Return a named logger backed by the UTC root configuration."""
    _setup_root_logger()
    return logging.getLogger(name)
