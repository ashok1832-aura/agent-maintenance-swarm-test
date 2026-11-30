"""Unit tests for src/root_agent/tools/dynamodb_tools.py."""

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from src.root_agent.tools.dynamodb_tools import build


@pytest.fixture
def mock_table() -> MagicMock:
    table = MagicMock()
    resource = MagicMock()
    resource.Table.return_value = table
    with patch("src.root_agent.tools.dynamodb_tools.boto3.resource", return_value=resource):
        yield table


class TestValidation:
    def test_requires_name_and_table(self, mock_table: MagicMock) -> None:
        with pytest.raises(ValueError, match="'name' and 'table_name'"):
            build({"name": "inventory"})

    def test_unsupported_operation_rejected(self, mock_table: MagicMock) -> None:
        with pytest.raises(ValueError, match="unsupported operations"):
            build({"name": "inventory", "table_name": "Inventory", "operations": ["delete_item"]})


class TestToolCreation:
    def test_default_is_read_only(self, mock_table: MagicMock) -> None:
        tools = build({"name": "inventory", "table_name": "Inventory"})
        assert [t.tool_name for t in tools] == ["inventory_get_item"]

    def test_one_tool_per_operation(self, mock_table: MagicMock) -> None:
        tools = build(
            {"name": "orders", "table_name": "WorkOrders", "operations": ["get_item", "put_item"]}
        )
        assert [t.tool_name for t in tools] == ["orders_get_item", "orders_put_item"]

    def test_description_reaches_the_tool_spec(self, mock_table: MagicMock) -> None:
        tools = build(
            {"name": "inventory", "table_name": "Inventory", "description": "Key: part_id"}
        )
        assert "Key: part_id" in tools[0].tool_spec["description"]


class TestToolBehaviour:
    def test_get_item_returns_item_as_json(self, mock_table: MagicMock) -> None:
        mock_table.get_item.return_value = {"Item": {"part_id": "SKF-6309", "qty": Decimal("2")}}
        (get_item,) = build({"name": "inventory", "table_name": "Inventory"})
        out = json.loads(get_item(key={"part_id": "SKF-6309"}))
        mock_table.get_item.assert_called_once_with(Key={"part_id": "SKF-6309"})
        assert out == {"part_id": "SKF-6309", "qty": "2"}

    def test_get_item_not_found(self, mock_table: MagicMock) -> None:
        mock_table.get_item.return_value = {}
        (get_item,) = build({"name": "inventory", "table_name": "Inventory"})
        assert json.loads(get_item(key={"part_id": "nope"})) == {"error": "not found"}

    def test_put_item_converts_floats_to_decimal(self, mock_table: MagicMock) -> None:
        (put_item,) = build(
            {"name": "orders", "table_name": "WorkOrders", "operations": ["put_item"]}
        )
        out = json.loads(put_item(item={"wo_id": "WO-1", "hours": 2.5}))
        saved = mock_table.put_item.call_args.kwargs["Item"]
        assert saved == {"wo_id": "WO-1", "hours": Decimal("2.5")}
        assert out["status"] == "saved"
