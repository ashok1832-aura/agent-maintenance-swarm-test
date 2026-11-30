"""Tool type ``dynamodb``: give the agent read/write tools on an existing DynamoDB table.

The table, and the runtime role's access to it, must already exist. Each allowed operation
becomes one tool, locked to that table::

    tools:
      dynamodb:
        - name: inventory                     # tool names: inventory_get_item, ...
          table_name: Inventory
          region_name: us-east-1              # optional, defaults to the runtime's region
          description: "Spare parts stock. Key: part_id (string)."
          operations: [get_item]              # get_item | put_item (default: get_item)

Name the key attribute(s) in ``description``: that is how the agent knows what to pass as ``key``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import boto3
from strands import tool

from src.utils.log_helper import get_logger

logger = get_logger(__name__)

_SUPPORTED_OPERATIONS = ("get_item", "put_item")


def build(entry: dict[str, Any]) -> list[Any]:
    """Build one Strands tool per allowed operation on an existing table."""
    name = entry.get("name")
    table_name = entry.get("table_name")
    if not name or not table_name:
        raise ValueError("DynamoDB tool requires 'name' and 'table_name'")

    operations = entry.get("operations") or ["get_item"]
    unknown = sorted(set(operations) - set(_SUPPORTED_OPERATIONS))
    if unknown:
        raise ValueError(
            f"DynamoDB tool '{name}': unsupported operations {unknown}. "
            f"Supported: {list(_SUPPORTED_OPERATIONS)}"
        )

    table = boto3.resource("dynamodb", region_name=entry.get("region_name")).Table(table_name)
    about = entry.get("description") or f"DynamoDB table {table_name}."
    tools: list[Any] = []

    if "get_item" in operations:

        @tool(name=f"{name}_get_item", description=f"Read one item by its key. {about}")
        def get_item(key: dict[str, Any]) -> str:
            item = table.get_item(Key=key).get("Item")
            return json.dumps(item or {"error": "not found"}, default=str)

        tools.append(get_item)

    if "put_item" in operations:

        @tool(name=f"{name}_put_item", description=f"Create or replace one item. {about}")
        def put_item(item: dict[str, Any]) -> str:
            # DynamoDB rejects Python floats; numbers must arrive as Decimal.
            table.put_item(Item=json.loads(json.dumps(item), parse_float=Decimal))
            return json.dumps({"status": "saved", "item": item}, default=str)

        tools.append(put_item)

    logger.info("✅ Built %d DynamoDB tool(s) for table: %s", len(tools), table_name)
    return tools
