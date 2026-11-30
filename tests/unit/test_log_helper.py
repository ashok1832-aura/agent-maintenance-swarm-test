"""Unit tests for src/utils/log_helper.py."""

import logging
import time

import pytest

from src.utils.log_helper import get_logger


class TestGetLogger:
    def test_returns_logger_with_given_name(self) -> None:
        logger = get_logger("my.module")
        assert logger.name == "my.module"

    def test_root_logger_has_utc_stream_handler(self) -> None:
        get_logger("test")
        root = logging.getLogger()
        assert any(isinstance(h, logging.StreamHandler) for h in root.handlers)

    def test_log_level_env_var_sets_root_level(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        get_logger("test")
        assert logging.getLogger().level == logging.DEBUG

    def test_default_log_level_is_info(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LOG_LEVEL", raising=False)
        get_logger("test")
        assert logging.getLogger().level == logging.INFO

    def test_formatter_uses_utc_converter(self) -> None:
        get_logger("test")
        root = logging.getLogger()
        stream_handlers = [h for h in root.handlers if type(h) is logging.StreamHandler]
        assert stream_handlers
        formatter = stream_handlers[0].formatter
        assert formatter is not None
        assert formatter.converter is time.gmtime
