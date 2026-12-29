from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from mall_service.models.cart import Cart
from mall_service.models.order import ConfirmOrder, Order
from mall_service.models.product import Product
from mall_service.repositories.order_repository import OrderError, order_repository
from mall_service.services import cart, catalog

demo_mcp = MCPServer(
    "mall-service",
    title="模拟商城 MCP Demo",
    instructions="仅供本地 Demo 使用。商品、库存、订单和支付均为模拟业务。",
    log_level=None,
)


class ProductSearchResult(BaseModel):
    products: list[Product]


@demo_mcp.tool()
def get_cart() -> Cart:
    """读取教学用模拟购物车，供导购参考。"""
    return cart.get_cart()


@demo_mcp.tool()
def search_products(max_price: int | None = None, keyword: str = "") -> ProductSearchResult:
    """按商品名称或 SKU 搜索模拟商品，可指定人民币最高价格。"""
    return ProductSearchResult(products=catalog.search_products(max_price, keyword))


@demo_mcp.tool()
def get_product(sku: str) -> Product:
    """按 SKU 查询模拟商品及当前可用库存。"""
    product = catalog.get_product(sku)
    if product is None:
        raise ToolError("找不到该模拟商品。")
    return product


@demo_mcp.tool()
def get_order(order_id: UUID) -> Order:
    """按订单 ID 查询模拟订单及当前状态。"""
    order = order_repository().get(order_id)
    if order is None:
        raise ToolError("找不到这笔模拟订单。")
    return order


@demo_mcp.tool()
def confirm_order(order_id: UUID, request: ConfirmOrder) -> Order:
    """确认下单并占用模拟库存。同一订单 ID 和参数可安全重试。"""
    try:
        return order_repository().confirm(order_id, request)
    except OrderError as exc:
        raise ToolError(str(exc)) from exc


@demo_mcp.tool()
def pay_order(order_id: UUID) -> Order:
    """将模拟订单标记为已支付。"""
    order = order_repository().pay(order_id)
    if order is None:
        raise ToolError("找不到这笔模拟订单。")
    return order
