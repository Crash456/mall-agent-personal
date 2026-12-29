import json
from dataclasses import dataclass, field
from math import floor
from typing import Annotated
from uuid import uuid4

import httpx
from agents import RunContextWrapper, function_tool
from pydantic import Field, TypeAdapter

from agent_service.models.chat import OrderPreview, ProductSnapshot, ShoppingActivity
from agent_service.models.purchase_spec import Budget
from agent_service.services.mall_client import MallClient, MallMCPToolError

product_list = TypeAdapter(list[ProductSnapshot])


@dataclass
class ShoppingContext:
    mall: MallClient
    order_preview: OrderPreview | None = None
    activity: list[ShoppingActivity] = field(default_factory=list)
    budget: Budget = field(default_factory=Budget)


@function_tool
async def get_cart(context: RunContextWrapper[ShoppingContext]) -> str:
    """Read the mock shopping cart for preference clues before searching for recommendations."""
    try:
        cart = await context.context.mall.get_cart()
    except httpx.HTTPError, json.JSONDecodeError, MallMCPToolError:
        cart = {"error": "暂时无法读取模拟购物车。"}
    return json.dumps(cart, ensure_ascii=False)


@function_tool(strict_mode=False)
async def search_products(
    context: RunContextWrapper[ShoppingContext], max_price: int | None = None, keyword: str = ""
) -> str:
    """Search mock products by name or SKU, with an optional maximum price in CNY."""
    shopping = context.context
    budget = shopping.budget
    interval = budget.preferred_range.value if budget.preferred_range else None
    if budget.currency == "CNY" and (
        budget.max_price or budget.min_price or budget.target_price or interval
    ):
        max_price = floor(budget.max_price.value) if budget.max_price else None
    products = await shopping.mall.search_products(max_price, keyword)
    if budget.currency == "CNY":
        if minimum := budget.min_price:
            products = [item for item in products if item["price"] >= minimum.value]
        if interval or budget.target_price:
            target = (
                budget.target_price.value
                if budget.target_price
                else (interval.min + interval.max) / 2
            )
            products.sort(
                key=lambda item: (
                    interval is not None and not interval.min <= item["price"] <= interval.max,
                    abs(item["price"] - target),
                )
            )
    context.context.activity.append(
        ShoppingActivity(name="search_products", products=product_list.validate_python(products))
    )
    return json.dumps(products, ensure_ascii=False)


@function_tool(strict_mode=False)
async def get_product_inventory(context: RunContextWrapper[ShoppingContext], sku: str) -> str:
    """Get the current mock inventory for a product SKU."""
    product = await context.context.mall.get_product(sku)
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
            await context.context.mall.get_product(sku.strip().upper())
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        return "找不到该 SKU，请先查询商城商品。"
    except MallMCPToolError as exc:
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
