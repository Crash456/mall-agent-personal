import json
from dataclasses import dataclass, field
from typing import Annotated, Any
from urllib.parse import quote
from uuid import uuid4

import httpx
from agents import RunContextWrapper, function_tool
from pydantic import Field, TypeAdapter

from agent_service.core.config import get_settings
from agent_service.models.chat import OrderPreview, ProductSnapshot, ShoppingActivity

product_list = TypeAdapter(list[ProductSnapshot])


@dataclass
class ShoppingContext:
    order_preview: OrderPreview | None = None
    activity: list[ShoppingActivity] = field(default_factory=list)


async def _get(path: str, params: dict[str, Any] | None = None) -> Any:
    settings = get_settings()
    async with httpx.AsyncClient(
        base_url=settings.mall_service_url,
        timeout=5.0,
        trust_env=False,
    ) as client:
        response = await client.get(path, params=params)
        response.raise_for_status()
        return response.json()


@function_tool
async def get_cart() -> str:
    """Read the mock shopping cart for preference clues before searching for recommendations."""
    try:
        cart = await _get("/api/v1/cart")
    except (httpx.HTTPError, json.JSONDecodeError):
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
    products = await _get("/api/v1/products", params)
    context.context.activity.append(
        ShoppingActivity(name="search_products", products=product_list.validate_python(products))
    )
    return json.dumps(products, ensure_ascii=False)


@function_tool(strict_mode=False)
async def get_product_inventory(context: RunContextWrapper[ShoppingContext], sku: str) -> str:
    """Get the current mock inventory for a product SKU."""
    product = await _get(f"/api/v1/products/{sku}")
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
            await _get(f"/api/v1/products/{quote(sku.strip().upper(), safe='')}")
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        return "找不到该 SKU，请先查询商城商品。"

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
