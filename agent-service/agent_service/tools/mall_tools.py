import json
from dataclasses import dataclass, field
from typing import Annotated
from uuid import uuid4

from agents import RunContextWrapper, function_tool
from mcp import Client
from pydantic import Field, TypeAdapter

from agent_service.models.chat import OrderPreview, ProductSnapshot, ShoppingActivity
from agent_service.services.mall_mcp import MallMCPError, call_mall_tool

product_list = TypeAdapter(list[ProductSnapshot])


@dataclass
class ShoppingContext:
    mall_client: Client | None
    order_preview: OrderPreview | None = None
    activity: list[ShoppingActivity] = field(default_factory=list)


@function_tool
async def get_cart(context: RunContextWrapper[ShoppingContext]) -> str:
    """Read the mock shopping cart for preference clues before searching for recommendations."""
    try:
        cart = await call_mall_tool(context.context.mall_client, "get_cart", {})
    except MallMCPError:
        cart = {"error": "暂时无法读取模拟购物车。"}
    return json.dumps(cart, ensure_ascii=False)


@function_tool(strict_mode=False)
async def search_products(
    context: RunContextWrapper[ShoppingContext], max_price: int | None = None, keyword: str = ""
) -> str:
    """Search mock products by name or SKU, with an optional maximum price in CNY."""
    params: dict[str, str | int] = {"keyword": keyword}
    if max_price is not None:
        params["max_price"] = max_price
    result = await call_mall_tool(context.context.mall_client, "search_products", params)
    products = product_list.validate_python(result["products"])
    context.context.activity.append(ShoppingActivity(name="search_products", products=products))
    return json.dumps([product.model_dump() for product in products], ensure_ascii=False)


@function_tool(strict_mode=False)
async def get_product_inventory(context: RunContextWrapper[ShoppingContext], sku: str) -> str:
    """Get the current mock inventory for a product SKU."""
    product = await call_mall_tool(context.context.mall_client, "get_product", {"sku": sku})
    context.context.activity.append(
        ShoppingActivity(
            name="get_product_inventory", products=[ProductSnapshot.model_validate(product)]
        )
    )
    return json.dumps(
        {
            "sku": product["sku"],
            "name": product["name"],
            "stock": product["stock"],
        },
        ensure_ascii=False,
    )


@function_tool
async def prepare_order(
    context: RunContextWrapper[ShoppingContext],
    sku: str,
    quantity: Annotated[int, Field(gt=0, strict=True)],
) -> str:
    """Prepare one confirmation card for a chosen SKU and quantity without placing an order."""
    try:
        product = ProductSnapshot.model_validate(
            await call_mall_tool(
                context.context.mall_client, "get_product", {"sku": sku.strip().upper()}
            )
        )
    except MallMCPError as exc:
        return str(exc)

    if quantity > product.stock:
        return f"模拟库存剩余 {product.stock} 件，当前数量无法生成确认卡。"
    if context.context.order_preview is not None:
        return "本轮已生成一张确认卡。每张确认卡只支持一款商品。"

    preview = OrderPreview(
        id=uuid4(),
        sku=product.sku,
        name=product.name,
        quantity=quantity,
        unit_price=product.price,
        total=product.price * quantity,
    )
    context.context.order_preview = preview
    context.context.activity.append(ShoppingActivity(name="prepare_order", products=[product]))
    return f"已生成 {preview.name} × {preview.quantity} 的确认卡，请用户点击卡片上的「确认下单」。"
