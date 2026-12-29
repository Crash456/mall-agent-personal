import asyncio
import json
from unittest.mock import AsyncMock, call

from agents import FunctionTool
from agents.tool_context import ToolContext
from mcp.types import CallToolResult, TextContent

from agent_service.tools.mall_tools import (
    ShoppingContext,
    get_cart,
    get_product_inventory,
    prepare_order,
    search_products,
)


async def invoke(tool: FunctionTool, context: ShoppingContext, arguments: dict) -> str:
    raw = json.dumps(arguments)
    tool_context = ToolContext(
        context=context, tool_name=tool.name, tool_call_id=f"call_{tool.name}", tool_arguments=raw
    )
    return await tool.on_invoke_tool(tool_context, raw)


def test_mcp_queries_preserve_tool_output_and_prepare_order() -> None:
    product = {"sku": "NB-XP14", "name": "星河 Pro 14", "price": 8699, "stock": 28}
    cart = {"mock": True, "items": [{"sku": "NB-XP14", "name": "星河 Pro 14", "quantity": 1}]}
    client = AsyncMock()
    client.call_tool.side_effect = [
        CallToolResult(content=[], structured_content=cart),
        CallToolResult(content=[], structured_content={"products": [product]}),
        CallToolResult(content=[], structured_content=product),
        CallToolResult(content=[], structured_content=product),
    ]
    context = ShoppingContext(mall_client=client)

    async def invoke_tools() -> None:
        assert json.loads(await invoke(get_cart, context, {})) == cart
        search = await invoke(search_products, context, {"max_price": 9500})
        assert json.loads(search) == [product]
        inventory = await invoke(get_product_inventory, context, {"sku": "NB-XP14"})
        assert json.loads(inventory) == {"sku": "NB-XP14", "name": "星河 Pro 14", "stock": 28}
        await invoke(prepare_order, context, {"sku": " nb-xp14 ", "quantity": 2})

    asyncio.run(invoke_tools())
    assert client.call_tool.await_args_list == [
        call("get_cart", {}),
        call("search_products", {"keyword": "", "max_price": 9500}),
        call("get_product", {"sku": "NB-XP14"}),
        call("get_product", {"sku": "NB-XP14"}),
    ]
    assert [entry.name for entry in context.activity] == [
        "search_products",
        "get_product_inventory",
        "prepare_order",
    ]
    assert context.order_preview is not None
    assert context.order_preview.total == 17398


def test_mcp_cart_failure_and_unknown_product_do_not_create_an_order() -> None:
    client = AsyncMock()
    client.call_tool.side_effect = [
        CallToolResult(
            content=[TextContent(type="text", text="购物车暂时不可用。")], is_error=True
        ),
        CallToolResult(
            content=[TextContent(type="text", text="找不到该模拟商品。")], is_error=True
        ),
    ]
    context = ShoppingContext(mall_client=client)

    async def invoke_tools() -> None:
        assert json.loads(await invoke(get_cart, context, {})) == {
            "error": "暂时无法读取模拟购物车。"
        }
        result = await invoke(prepare_order, context, {"sku": "UNKNOWN", "quantity": 1})
        assert result == "找不到该模拟商品。"

    asyncio.run(invoke_tools())
    assert context.order_preview is None
