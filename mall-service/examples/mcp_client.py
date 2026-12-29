"""通过独立 MCP Server 演示购物车、商品查询、模拟下单和模拟支付。"""

import argparse
import asyncio
import json
from typing import Any
from uuid import uuid4

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def call_tool(client: Client, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(name, arguments)
    if result.is_error or result.structured_content is None:
        raise RuntimeError(f"{name} 调用失败：{result.content}")
    return result.structured_content


async def demo_order(client: Client, product: dict[str, Any]) -> None:
    order_id = str(uuid4())
    sku = product["sku"]
    request = {"sku": sku, "quantity": 1, "unit_price": product["price"]}
    order = await call_tool(client, "confirm_order", {"order_id": order_id, "request": request})
    print(f"确认模拟订单 {order_id} · {order['status']} · ¥{order['total']}")
    paid_order = await call_tool(client, "pay_order", {"order_id": order_id})
    print(f"模拟支付 · {paid_order['status']}")
    saved_order = await call_tool(client, "get_order", {"order_id": order_id})
    print(f"查询订单 · {saved_order['status']}")
    current_product = await call_tool(client, "get_product", {"sku": sku})
    print(f"可用库存 · {product['stock']} → {current_product['stock']} 件")


async def run_demo(url: str, full: bool) -> None:
    async with (
        httpx2.AsyncClient(trust_env=False) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        listing = await client.list_tools()
        print("模拟商城 MCP 工具", ", ".join(tool.name for tool in listing.tools))

        cart = await call_tool(client, "get_cart", {})
        print("模拟购物车", "、".join(item["name"] for item in cart["items"]) or "空")

        search = await call_tool(client, "search_products", {"max_price": 9000})
        products = search["products"]
        if not products:
            print("没有找到 9000 元以内的模拟商品。")
            return

        if full:
            products = [product for product in products if product["stock"] > 0]
            if not products:
                raise SystemExit("没有可下单的模拟商品，请确认 Demo 库存。")
        product = await call_tool(client, "get_product", {"sku": products[0]["sku"]})

        print("模拟商品和可用库存")
        print(json.dumps(product, ensure_ascii=False, indent=2))
        if full:
            await demo_order(client, product)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8003/mcp/", help="本地 MCP Server 地址")
    parser.add_argument("--full", action="store_true", help="演示模拟下单、支付和库存复查")
    args = parser.parse_args()
    asyncio.run(run_demo(args.url, args.full))
