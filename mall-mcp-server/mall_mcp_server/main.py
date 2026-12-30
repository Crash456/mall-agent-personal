import logging
import os
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx2
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.applications import Starlette

from mall_mcp_server.models import Cart, ConfirmOrder, Order, Product, ProductSearchResult

logger = logging.getLogger("uvicorn.error.mall_mcp_server")


def create_app(
    mall_service_url: str | None = None,
    *,
    upstream_transport: httpx2.AsyncBaseTransport | None = None,
) -> Starlette:
    base_url = mall_service_url or os.getenv("MALL_SERVICE_URL", "http://127.0.0.1:8002")
    server = MCPServer(
        "mall-mcp-server",
        title="模拟商城 MCP Demo",
        instructions="仅供本地 Demo 使用。商品、库存、订单和支付均为模拟业务。",
        log_level=None,
    )

    async def call_mall(
        method: str,
        path: str,
        *,
        params: dict[str, str | int | float | list[str]] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        try:
            async with httpx2.AsyncClient(
                base_url=base_url,
                timeout=5.0,
                trust_env=False,
                transport=upstream_transport,
            ) as client:
                response = await client.request(method, path, params=params, json=json_body)
        except httpx2.RequestError as exc:
            logger.warning("Mall REST %s %s failed: %s", method, path, type(exc).__name__)
            raise ToolError("暂时无法连接模拟商城，请重试。") from exc

        logger.info("Mall REST %s %s -> %d", method, path, response.status_code)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ToolError(f"模拟商城返回了无效响应（HTTP {response.status_code}）。") from exc
        if not response.is_success:
            detail = payload.get("detail") if isinstance(payload, dict) else None
            message = (
                detail
                if isinstance(detail, str)
                else f"商城请求失败（HTTP {response.status_code}）。"
            )
            raise ToolError(message)
        return payload

    @server.tool()
    async def get_cart() -> Cart:
        """查询模拟购物车，获取商品推荐时可参考的内容。"""
        return Cart.model_validate(await call_mall("GET", "/api/v1/cart"))

    @server.tool()
    async def search_products(
        max_price: int | None = None,
        keyword: str = "",
        category_id: str | None = None,
        product_ids: list[str] | None = None,
        ram_gt: float | None = None,
        ram_gte: float | None = None,
        min_memory_gb: float | None = None,
        max_weight_kg: float | None = None,
        tags: list[str] | None = None,
        catalog_scope: str | None = None,
        min_screen_inches: float | None = None,
    ) -> ProductSearchResult:
        """搜索模拟商品，可按价格、内存、重量、屏幕尺寸、名称、SKU 及商品标签过滤。"""
        params = {
            key: value for key, value in {
                "keyword": keyword,
                "max_price": max_price,
                "category_id": category_id,
                "product_ids": product_ids,
                "ram_gt": ram_gt,
                "ram_gte": ram_gte,
                "min_memory_gb": min_memory_gb,
                "max_weight_kg": max_weight_kg,
                "tags": tags,
                "catalog_scope": catalog_scope,
                "min_screen_inches": min_screen_inches,
            }.items() if value is not None
        }
        products = await call_mall("GET", "/api/v1/products", params=params)
        return ProductSearchResult.model_validate({"products": products})

    @server.tool()
    async def get_user_orders(user_id: str) -> dict[str, list[dict[str, Any]]]:
        """查询当前模拟用户过去购买的商品与购买时的配置。"""
        path = f"/api/v1/users/{quote(user_id, safe='')}/orders"
        return {"records": await call_mall("GET", path)}

    @server.tool()
    async def get_browsing_history(user_id: str) -> dict[str, list[dict[str, Any]]]:
        """查询当前模拟用户最近浏览过的商品。"""
        path = f"/api/v1/users/{quote(user_id, safe='')}/browsing-history"
        return {"records": await call_mall("GET", path)}

    @server.tool()
    async def get_product(sku: str) -> Product:
        """按 SKU 查询模拟商品及当前可用库存。"""
        path = f"/api/v1/products/{quote(sku, safe='')}"
        return Product.model_validate(await call_mall("GET", path))

    @server.tool()
    async def get_order(order_id: UUID) -> Order:
        """按订单 ID 查询模拟订单及当前状态。"""
        return Order.model_validate(await call_mall("GET", f"/api/v1/orders/{order_id}"))

    @server.tool()
    async def confirm_order(order_id: UUID, request: ConfirmOrder) -> Order:
        """确认下单并占用模拟库存。同一订单 ID 和参数可安全重试。"""
        payload = await call_mall(
            "PUT", f"/api/v1/orders/{order_id}", json_body=request.model_dump(mode="json")
        )
        return Order.model_validate(payload)

    @server.tool()
    async def pay_order(order_id: UUID) -> Order:
        """将模拟订单标记为已支付。"""
        return Order.model_validate(await call_mall("POST", f"/api/v1/orders/{order_id}/pay"))

    return server.streamable_http_app(
        streamable_http_path="/mcp/", stateless_http=True, json_response=True
    )


app = create_app()
