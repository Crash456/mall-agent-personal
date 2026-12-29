import json
from dataclasses import dataclass, field
from math import floor
from operator import ge, gt, le, lt
from typing import Annotated
from unicodedata import normalize
from uuid import uuid4

import httpx
from agents import RunContextWrapper, function_tool
from pydantic import Field, TypeAdapter

from agent_service.models.chat import OrderPreview, ProductSnapshot, ShoppingActivity
from agent_service.models.purchase_spec import (
    AttributeCondition,
    AttributeScalar,
    PurchaseSpec,
    PurchaseSpecSnapshot,
)
from agent_service.models.recommendation import PlanTool, RecommendationPlan, ToolCall
from agent_service.services.mall_client import (
    PRODUCTS_PATH,
    MallClient,
    MallMCPToolError,
    product_search_parameters,
    user_history_path,
)

product_list = TypeAdapter(list[ProductSnapshot])


@dataclass
class ShoppingContext:
    mall: MallClient
    order_preview: OrderPreview | None = None
    activity: list[ShoppingActivity] = field(default_factory=list)
    spec: PurchaseSpec = field(default_factory=PurchaseSpec)
    plan: RecommendationPlan | None = None
    snapshot: PurchaseSpecSnapshot | None = None

    def record(self, name: PlanTool, path: str, arguments: dict, result: list[dict]) -> None:
        if self.plan:
            self.plan.context.tool_calls.append(
                ToolCall(
                    turn_id=self.plan.context.turn_id,
                    name=name,
                    path=path,
                    arguments=arguments,
                    result=result,
                )
            )


class SearchCheckpointRequired(RuntimeError):
    pass


def matches_attribute(actual: AttributeScalar | None, condition: AttributeCondition) -> bool:
    if actual is None:
        return False
    expected = condition.value
    if condition.operator in ("one_of", "exclude"):
        options = expected if isinstance(expected, list) else [expected]
        matched = any(match_value(actual, item) for item in options)
        return matched if condition.operator == "one_of" else not matched
    if condition.operator == "contains":
        return (
            isinstance(actual, str)
            and isinstance(expected, str)
            and (expected.casefold() in actual.casefold())
        )
    comparisons = {"gt": gt, "gte": ge, "lt": lt, "lte": le}
    if comparison := comparisons.get(condition.operator):
        if type(actual) not in (int, float) or type(expected) not in (int, float):
            return False
        return comparison(actual, expected)
    return match_value(actual, expected)


def match_value(actual: AttributeScalar, expected: object) -> bool:
    if isinstance(actual, str) and isinstance(expected, str):
        return actual.casefold() == expected.casefold()
    return actual == expected


@function_tool
async def get_cart(context: RunContextWrapper[ShoppingContext]) -> str:
    """Read the mock shopping cart for preference clues before searching for recommendations."""
    try:
        cart = await context.context.mall.get_cart()
    except httpx.HTTPError, json.JSONDecodeError, MallMCPToolError:
        cart = {"error": "暂时无法读取模拟购物车。"}
    return json.dumps(cart, ensure_ascii=False)


@function_tool(failure_error_function=None)
async def get_user_orders(context: RunContextWrapper[ShoppingContext]) -> str:
    """Read purchase snapshots for the current mock user."""
    shopping = context.context
    assert shopping.plan is not None
    user_id = shopping.plan.context.user_id
    orders = await shopping.mall.get_user_orders(user_id)
    shopping.record(
        "get_user_orders", user_history_path(user_id, "orders"), {"user_id": user_id}, orders
    )
    return json.dumps(orders, ensure_ascii=False)


@function_tool(failure_error_function=None)
async def get_browsing_history(context: RunContextWrapper[ShoppingContext]) -> str:
    """Read recent browsing records for the current mock user."""
    shopping = context.context
    assert shopping.plan is not None
    user_id = shopping.plan.context.user_id
    history = await shopping.mall.get_browsing_history(user_id)
    shopping.record(
        "get_browsing_history",
        user_history_path(user_id, "browsing-history"),
        {"user_id": user_id},
        history,
    )
    return json.dumps(history, ensure_ascii=False)


@function_tool(strict_mode=False, failure_error_function=None)
async def search_products(context: RunContextWrapper[ShoppingContext]) -> str:
    """Find recommendation candidates using the current approved purchase SPEC."""
    shopping = context.context
    if (
        shopping.plan is None
        or shopping.snapshot is None
        or shopping.snapshot.spec != shopping.spec
        or not shopping.plan.ready_to_search(shopping.snapshot)
    ):
        raise SearchCheckpointRequired("当前 SPEC 尚未通过推荐检查。")
    budget = shopping.spec.budget
    in_cny = budget.currency == "CNY"
    interval = budget.preferred_range.value if in_cny and budget.preferred_range else None
    max_price = floor(budget.max_price.value) if in_cny and budget.max_price else None
    ram = shopping.spec.attributes.get("ram_size")
    ram_condition = (
        ram.preference.value
        if ram and ram.preference and ram.preference.constraint == "hard"
        else None
    )
    models = shopping.spec.required_models()
    keyword = str(models[0].value.value) if models else ""
    filters = {}
    if shopping.spec.candidate_product_ids is not None:
        filters["product_ids"] = shopping.spec.candidate_product_ids
    if ram_condition and ram_condition.operator in ("gt", "gte"):
        filters[f"ram_{ram_condition.operator}"] = ram_condition.value
    products = await shopping.mall.search_products(
        max_price,
        keyword,
        shopping.spec.category_id,
        **filters,
    )
    shopping.record(
        "search_products",
        PRODUCTS_PATH,
        product_search_parameters(max_price, keyword, shopping.spec.category_id, **filters),
        products,
    )
    products = [
        item for item in products
        if item["stock"] >= (shopping.spec.quantity.value if shopping.spec.quantity else 1)
    ]
    if required_condition := shopping.spec.required_product_condition():
        products = [item for item in products if item.get("condition") == required_condition]
    for model in models:
        condition = AttributeCondition(
            operator=model.value.operator,
            value="".join(normalize("NFKC", str(model.value.value)).split()),
        )
        products = [
            item for item in products
            if any(
                matches_attribute("".join(normalize("NFKC", item[key]).split()), condition)
                for key in ("sku", "name")
            )
        ]
    if in_cny and (minimum := budget.min_price):
        products = [item for item in products if item["price"] >= minimum.value]
    preferences = {
        key: attr.preference for key, attr in shopping.spec.attributes.items() if attr.preference
    }
    if preferences:
        products = [
            item
            for item in products
            if all(
                matches_attribute(item.get("attributes", {}).get(key), preference.value)
                for key, preference in preferences.items()
                if preference.constraint == "hard"
            )
        ]
    target = budget.target_price.value if in_cny and budget.target_price else None
    if target is None and interval:
        target = (interval.min + interval.max) / 2
    products.sort(
        key=lambda item: (
            interval is not None and not interval.min <= item["price"] <= interval.max,
            -sum(
                matches_attribute(item.get("attributes", {}).get(key), preference.value)
                for key, preference in preferences.items()
                if preference.constraint == "soft"
            ),
            abs(item["price"] - target) if target is not None else 0,
        )
    )
    context.context.activity.append(
        ShoppingActivity(name="search_products", products=product_list.validate_python(products))
    )
    return json.dumps(products, ensure_ascii=False)


@function_tool(strict_mode=False)
async def get_product_inventory(context: RunContextWrapper[ShoppingContext], sku: str) -> str:
    """Look up price, configuration and stock of a product by exact name or SKU."""
    product = await context.context.mall.get_product(sku)
    context.context.activity.append(
        ShoppingActivity(
            name="get_product_inventory", products=[ProductSnapshot.model_validate(product)]
        )
    )
    return json.dumps(product, ensure_ascii=False)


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
