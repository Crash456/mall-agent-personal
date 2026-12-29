import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import StreamableHTTPError, streamable_http_client

logger = logging.getLogger("uvicorn.error.mall_mcp")
MCP_REQUEST_ERRORS = (MCPError, StreamableHTTPError, httpx2.HTTPError, TimeoutError, ExceptionGroup)


class MallMCPError(RuntimeError):
    pass


@asynccontextmanager
async def mall_mcp_session(mall_service_url: str) -> AsyncIterator[Client | None]:
    url = f"{mall_service_url.rstrip('/')}/mcp/"
    async with httpx2.AsyncClient(timeout=5.0, trust_env=False) as http:
        stack = AsyncExitStack()
        try:
            transport = streamable_http_client(url, http_client=http)
            try:
                client = await stack.enter_async_context(
                    Client(transport, read_timeout_seconds=5.0)
                )
            except MCP_REQUEST_ERRORS as exc:
                logger.warning("Mall MCP connection failed: %s", type(exc).__name__)
                yield None
                return

            logger.info("Mall MCP connected: %s", url)
            try:
                listing = await client.list_tools()
            except MCP_REQUEST_ERRORS as exc:
                logger.warning("Mall MCP tools/list failed: %s", type(exc).__name__)
            else:
                logger.info(
                    "Mall MCP tools/list: %s", ", ".join(tool.name for tool in listing.tools)
                )
            yield client
        finally:
            # Close the transport without passing model errors into the MCP task group.
            await stack.aclose()


async def call_mall_tool(
    client: Client | None, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    if client is None:
        raise MallMCPError("暂时无法连接模拟商城。")
    logger.info("Mall MCP tools/call: %s", name)
    try:
        result = await client.call_tool(name, arguments)
    except MCP_REQUEST_ERRORS as exc:
        logger.warning("Mall MCP tools/call %s failed: %s", name, type(exc).__name__)
        raise MallMCPError("商城工具暂时无法响应，请重试。") from exc
    if result.is_error:
        message = next(
            (block.text for block in result.content if block.type == "text"), "商城工具执行失败。"
        )
        raise MallMCPError(message)
    if result.structured_content is None:
        raise MallMCPError("商城工具未返回有效数据。")
    return result.structured_content
