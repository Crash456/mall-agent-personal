import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import StreamableHTTPError, streamable_http_client
from pydantic import TypeAdapter

from agent_service.core.config import Settings
from agent_service.models.catalog import CatalogCategory, CategoryAttributes
from agent_service.models.chat import MallTransport

logger = logging.getLogger("uvicorn.error.mall_tools")
MCP_REQUEST_ERRORS = (MCPError, StreamableHTTPError, httpx2.HTTPError, TimeoutError, ExceptionGroup)


class MallMCPUnavailable(RuntimeError):
    pass


class MallMCPToolError(RuntimeError):
    pass


class MallCatalogUnavailable(RuntimeError):
    pass


type QueryValue = str | int | float | list[str]
PRODUCTS_PATH = "/api/v1/products"


def user_history_path(user_id: str, resource: str) -> str:
    return f"/api/v1/users/{quote(user_id, safe='')}/{resource}"


def product_search_parameters(
    max_price: int | None,
    keyword: str,
    category_id: str | None,
    product_ids: list[str] | None = None,
    ram_gt: float | None = None,
    ram_gte: float | None = None,
    min_memory_gb: float | None = None,
    max_weight_kg: float | None = None,
    tags: list[str] | None = None,
    catalog_scope: str | None = None,
    min_screen_inches: float | None = None,
) -> dict[str, QueryValue]:
    return {
        name: value
        for name, value in (
            ("keyword", keyword),
            ("max_price", max_price),
            ("category_id", category_id),
            ("product_ids", product_ids),
            ("ram_gt", ram_gt),
            ("ram_gte", ram_gte),
            ("min_memory_gb", min_memory_gb),
            ("max_weight_kg", max_weight_kg),
            ("tags", tags),
            ("catalog_scope", catalog_scope),
            ("min_screen_inches", min_screen_inches),
        )
        if value is not None
    }


@dataclass(frozen=True)
class MallClient:
    rest: httpx.AsyncClient | None = None
    mcp: Client | None = None

    async def _request(self, name: str, path: str, arguments: dict[str, QueryValue]) -> Any:
        if self.mcp is not None:
            logger.info("Mall MCP tools/call: %s", name)
            try:
                result = await self.mcp.call_tool(name, arguments)
            except MCP_REQUEST_ERRORS as exc:
                raise MallMCPToolError("商城 MCP 工具暂时无法响应，请重试。") from exc
            if result.is_error:
                message = next(
                    (block.text for block in result.content if block.type == "text"),
                    "商城 MCP 工具执行失败。",
                )
                raise MallMCPToolError(message)
            if result.structured_content is None:
                raise MallMCPToolError("商城 MCP 工具未返回有效数据。")
            return result.structured_content

        assert self.rest is not None
        logger.info("Mall REST GET %s", path)
        response = await self.rest.get(path, params=arguments or None)
        response.raise_for_status()
        return response.json()

    async def get_cart(self) -> dict[str, Any]:
        return await self._request("get_cart", "/api/v1/cart", {})

    async def list_categories(self) -> list[CatalogCategory]:
        data = await self._request("list_categories", "/api/v1/categories", {})
        return TypeAdapter(list[CatalogCategory]).validate_python(data)

    async def get_category_attributes(self, category_id: str) -> CategoryAttributes:
        path = f"/api/v1/categories/{quote(category_id, safe='')}/attributes"
        return CategoryAttributes.model_validate(
            await self._request("get_category_attributes", path, {})
        )

    async def search_products(
        self,
        max_price: int | None,
        keyword: str,
        category_id: str | None = None,
        *,
        product_ids: list[str] | None = None,
        ram_gt: float | None = None,
        ram_gte: float | None = None,
        min_memory_gb: float | None = None,
        max_weight_kg: float | None = None,
        tags: list[str] | None = None,
        catalog_scope: str | None = None,
        min_screen_inches: float | None = None,
    ) -> list[dict[str, Any]]:
        params = product_search_parameters(
            max_price, keyword, category_id, product_ids, ram_gt, ram_gte,
            min_memory_gb, max_weight_kg, tags, catalog_scope,
            min_screen_inches=min_screen_inches,
        )
        result = await self._request("search_products", PRODUCTS_PATH, params)
        return result["products"] if self.mcp is not None else result

    async def get_user_orders(self, user_id: str) -> list[dict[str, Any]]:
        result = await self._request(
            "get_user_orders",
            user_history_path(user_id, "orders"),
            {"user_id": user_id} if self.mcp else {},
        )
        return result["records"] if self.mcp is not None else result

    async def get_browsing_history(self, user_id: str) -> list[dict[str, Any]]:
        result = await self._request(
            "get_browsing_history",
            user_history_path(user_id, "browsing-history"),
            {"user_id": user_id} if self.mcp else {},
        )
        return result["records"] if self.mcp is not None else result

    async def get_product(self, sku: str) -> dict[str, Any]:
        path = f"/api/v1/products/{quote(sku, safe='')}"
        if self.mcp is not None:
            return await self._request("get_product", path, {"sku": sku})
        return await self._request("get_product", path, {})


@asynccontextmanager
async def mall_session(settings: Settings, transport: MallTransport) -> AsyncIterator[MallClient]:
    if transport == "rest":
        async with httpx.AsyncClient(
            base_url=settings.mall_service_url, timeout=5.0, trust_env=False
        ) as rest:
            yield MallClient(rest=rest)
        return

    async with httpx2.AsyncClient(timeout=5.0, trust_env=False) as http:
        url = str(settings.mall_mcp_url)
        stack = AsyncExitStack()
        try:
            try:
                client = await stack.enter_async_context(
                    Client(streamable_http_client(url, http_client=http), read_timeout_seconds=5.0)
                )
            except MCP_REQUEST_ERRORS as exc:
                logger.warning("Mall MCP connection failed: %s", type(exc).__name__)
                raise MallMCPUnavailable(
                    "无法连接商城 MCP Server，请启动服务后重试，或切回 REST。"
                ) from exc
            logger.info("Mall MCP connected: %s", url)
            yield MallClient(mcp=client)
        finally:
            # Keep Agent run errors out of the MCP transport task group on exit.
            await stack.aclose()
