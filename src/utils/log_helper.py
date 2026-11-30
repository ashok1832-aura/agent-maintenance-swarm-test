"""``get_logger(__name__)``: one log format for the whole app, with UTC timestamps.

Level comes from the ``LOG_LEVEL`` env var (default INFO). Log lines start with a symbol:
✅ success, ❌ failure, ⚠️ warning, 🔍 progress.
"""

import logging
import os
import time


class _UTCFormatter(logging.Formatter):
    converter = time.gmtime  # type: ignore[assignment]


def get_logger(name: str) -> logging.Logger:
    root = logging.getLogger()
    # `type(h) is`, not isinstance: test runners add their own handler subclasses, which must not
    # stop ours from being added.
    if not any(type(h) is logging.StreamHandler for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(
            _UTCFormatter(
                "%(asctime)s UTC | %(levelname)-8s | %(name)s | %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S",
            )
        )
        root.addHandler(handler)
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    return logging.getLogger(name)
