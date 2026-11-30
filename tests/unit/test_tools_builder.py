"""Unit tests for src/root_agent/tools/tools_builder.py."""

from unittest.mock import MagicMock, patch

import pytest

from src.root_agent.tools.tools_builder import ToolsBuilder


def _fake_module(*results: list[object]) -> MagicMock:
    """Stands in for a `<type>_tools.py` module — the real ones may be pruned from a repository."""
    module = MagicMock()
    module.build.side_effect = list(results)
    return module


class TestToolsBuilder:
    def test_dispatch_loads_module_named_after_type(self) -> None:
        tool = MagicMock()
        module = _fake_module([tool])
        with patch("importlib.import_module", return_value=module) as mock_import:
            result = ToolsBuilder.build({"mcp": [{"name": "srv", "server_url": "http://x"}]})
        mock_import.assert_called_once_with("src.root_agent.tools.mcp_tools")
        module.build.assert_called_once_with({"name": "srv", "server_url": "http://x"})
        assert result == [tool]

    def test_unknown_type_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Unknown tool type"):
            ToolsBuilder.build({"knowledgeBase": [{"name": "kb"}]})

    def test_empty_config_returns_empty_list(self) -> None:
        assert ToolsBuilder.build({}) == []

    def test_non_list_entry_is_skipped_with_warning(self) -> None:
        result = ToolsBuilder.build({"mcp": {"name": "bad"}})  # type: ignore[arg-type]
        assert result == []

    def test_entries_and_types_combined_in_order(self) -> None:
        a, b, c, d = MagicMock(), MagicMock(), MagicMock(), MagicMock()
        modules = {
            "src.root_agent.tools.mcp_tools": _fake_module([a], [b]),
            "src.root_agent.tools.dynamodb_tools": _fake_module([c, d]),
        }
        with patch("importlib.import_module", side_effect=modules.__getitem__):
            result = ToolsBuilder.build(
                {
                    "mcp": [{"name": "m1"}, {"name": "m2"}],
                    "dynamodb": [{"name": "inv", "table_name": "Inventory"}],
                }
            )
        assert result == [a, b, c, d]

    def test_type_without_module_raises_value_error(self) -> None:
        # e.g. a tool type this skeleton doesn't ship, or one the scaffolder pruned
        with pytest.raises(ValueError, match="not supported or not included"):
            ToolsBuilder.build({"redis": [{"name": "cache"}]})

    def test_unsafe_type_name_rejected_before_import(self) -> None:
        with (
            patch("importlib.import_module") as mock_import,
            pytest.raises(ValueError, match="Unknown tool type"),
        ):
            ToolsBuilder.build({"../evil": [{}]})
        mock_import.assert_not_called()

    def test_missing_dependency_inside_module_is_not_masked(self) -> None:
        err = ModuleNotFoundError("No module named 'mcp'", name="mcp")
        with (
            patch("importlib.import_module", side_effect=err),
            pytest.raises(ModuleNotFoundError, match="mcp"),
        ):
            ToolsBuilder.build({"mcp": [{"name": "srv"}]})
