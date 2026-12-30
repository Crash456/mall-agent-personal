import json
from dataclasses import dataclass, field
from math import floor
from operator import ge, gt, le, lt
from typing import Annotated
from unicodedata import normalize
from uuid import uuid4

import httpx
from agents import RunContextWrapper, function_tool
from agents.tool_context import ToolContext
from pydantic import Field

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
    QueryValue,
    user_history_path,
)

SearchNumber = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]
SearchText = Annotated[str, Field(min_length=1, max_length=160)]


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
    if isinstance(actual, bool) or isinstance(expected, bool):
        return actual is expected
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


def hard_numeric_condition(spec: PurchaseSpec, key: str) -> AttributeCondition | None:
    attribute = spec.attributes.get(key)
    fact = attribute.preference if attribute else None
    if fact and fact.constraint == "hard" and type(fact.value.value) in (int, float):
        return fact.value
    return None


def search_parameters_for_spec(spec: PurchaseSpec) -> dict[str, QueryValue]:
    parameters: dict[str, QueryValue] = {}
    if spec.budget.currency == "CNY" and (ceiling := spec.budget.max_price):
        parameters["max_price"] = floor(ceiling.value)
    if (ram := hard_numeric_condition(spec, "ram_size")) and ram.operator in ("gt", "gte", "eq"):
        parameters["ram_gt" if ram.operator == "gt" else "min_memory_gb"] = ram.value
    if (weight := hard_numeric_condition(spec, "weight")) and weight.operator in ("lte", "eq"):
        parameters["max_weight_kg"] = weight.value
    if (screen := hard_numeric_condition(spec, "screen_size")) and screen.operator in ("gte", "eq"):
        parameters["min_screen_inches"] = screen.value
    if models := spec.required_models():
        parameters["keyword"] = str(models[0].value.value)
    if tags := spec.required_tags():
        parameters["tags"] = list(dict.fromkeys(str(tag.value.value) for tag in tags))
    if spec.candidate_product_ids is not None:
        parameters["product_ids"] = spec.candidate_product_ids
    if spec.category_id:
        parameters["category_id"] = spec.category_id
    return parameters


def normalized_key(value: str) -> str:
    return "".join(normalize("NFKC", value).casefold().split())


def satisfies_hard_constraints(item: dict, spec: PurchaseSpec) -> bool:
    product = ProductSnapshot.model_validate(item)
    if product.stock < (spec.quantity.value if spec.quantity else 1):
        return False
    if spec.category_id and product.category_id != spec.category_id:
        return False
    if spec.candidate_product_ids is not None and product.sku not in spec.candidate_product_ids:
        return False
    if spec.budget.currency == "CNY":
        if spec.budget.max_price and product.price > spec.budget.max_price.value:
            return False
        if spec.budget.min_price and product.price < spec.budget.min_price.value:
            return False
    if spec.condition and spec.condition.constraint == "hard":
        required_condition = spec.required_product_condition()
        if required_condition is None or item.get("condition") != required_condition:
            return False
    brand = item.get("brand")
    for fact, excluded in ((spec.brands.only, False), (spec.brands.excluded, True)):
        if (
            fact and fact.constraint == "hard" and fact.value
            and (
                not brand
                or (normalized_key(brand) in {normalized_key(v) for v in fact.value}) == excluded
            )
        ):
            return False
    for model in spec.required_models():
        condition = AttributeCondition(
            operator=model.value.operator, value=normalized_key(str(model.value.value))
        )
        if not any(matches_attribute(normalized_key(value), condition) for value in (product.sku, product.name)):
            return False
    tags = {normalized_key(tag) for tag in item.get("tags", [])}
    if any(normalized_key(str(fact.value.value)) not in tags for fact in spec.required_tags()):
        return False
    return all(
        matches_attribute(item.get("attributes", {}).get(key), attribute.preference.value)
        for key, attribute in spec.attributes.items()
        if attribute.preference and attribute.preference.constraint == "hard"
    )


@function_tool(strict_mode=False, failure_error_function=None)
async def search_products(
    context: ToolContext[ShoppingContext],
    max_price: Annotated[int, Field(ge=0, strict=True)] | None = None,
    min_memory_gb: SearchNumber | None = None,
    max_weight_kg: SearchNumber | None = None,
    ram_gt: SearchNumber | None = None,
    keyword: SearchText | None = None,
    tags: list[SearchText] | None = None,
    category_id: SearchText | None = None,
    product_ids: list[SearchText] | None = None,
    min_screen_inches: SearchNumber | None = None,
) -> str:
    """根据已确认的 SPEC 组装模拟商城搜索参数。

    Args:
        max_price: 人民币整数价格上限，包含该价格。
        min_memory_gb: 运行内存下限（GB），包含该容量。
        max_weight_kg: 机身重量上限（kg），包含该重量。
        ram_gt: 运行内存必须严格大于该容量（GB）。
        keyword: 用户硬性要求的型号、名称片段或 SKU。
        tags: 用户明确要求的商品标签，商品须包含全部标签。
        category_id: SPEC 中已有的商城类目 ID。
        product_ids: SPEC 已确认的候选 SKU 范围。
        min_screen_inches: 屏幕尺寸下限（英寸），包含该尺寸。
    """
    shopping = context.context
    plan = shopping.plan
    if (
        plan is None
        or shopping.snapshot is None
        or shopping.snapshot.spec != shopping.spec
        or not plan.ready_to_search(shopping.snapshot)
    ):
        raise SearchCheckpointRequired("当前 SPEC 尚未通过推荐检查。")
    args = json.loads(context.tool_arguments)
    expected = search_parameters_for_spec(shopping.spec)
    corrected = args != expected
    # Use the validated form even when the model omitted a hard filter or promoted a preference.
    parameters = {"max_price": None, "keyword": "", **(expected if corrected else args)}
    if (
        shopping.spec.category_id == "laptop"
        and not {"product_ids", "keyword"} & expected.keys()
        and plan.context.orders is None
        and plan.context.browsing_history is None
    ):
        parameters["catalog_scope"] = "current"
    products = await shopping.mall.search_products(**parameters)
    plan.context.tool_calls.append(ToolCall(
        turn_id=plan.context.turn_id,
        name="search_products",
        path=PRODUCTS_PATH,
        arguments={key: value for key, value in parameters.items() if value is not None},
        result=products,
        tool_arguments_json=context.tool_arguments,
        arguments_corrected=corrected,
    ))
    eligible = [item for item in products if satisfies_hard_constraints(item, shopping.spec)]
    return json.dumps(eligible, ensure_ascii=False)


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
