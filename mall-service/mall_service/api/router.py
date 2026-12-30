from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from mall_service.models.cart import Cart
from mall_service.models.category import Category, CategoryAttributes
from mall_service.models.order import ConfirmOrder, Order
from mall_service.models.product import Product
from mall_service.models.user_history import BrowsingEntry, OrderHistoryEntry
from mall_service.repositories import category_repository, product_repository
from mall_service.repositories.order_repository import OrderError, order_repository
from mall_service.seed.recommendation import BROWSING_HISTORY, ORDERS
from mall_service.services import cart, catalog

api_router = APIRouter()


@api_router.get("/health", tags=["system"])
def health_check() -> dict[str, str | int]:
    return {
        "status": "ok",
        "service": "mall-service",
        "product_count": len(product_repository.list_all()),
    }


@api_router.get("/cart", response_model=Cart, tags=["cart"])
def get_cart() -> Cart:
    """读取教学用模拟购物车。"""
    return cart.get_cart()


@api_router.get("/products", response_model=list[Product], tags=["products"])
def list_products(
    max_price: int | None = None,
    keyword: str = "",
    category_id: str | None = None,
    product_ids: Annotated[list[str] | None, Query()] = None,
    ram_gt: Annotated[float | None, Query(ge=0)] = None,
    ram_gte: Annotated[float | None, Query(ge=0)] = None,
    min_memory_gb: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
    max_weight_kg: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
    min_screen_inches: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
    tags: Annotated[list[str] | None, Query()] = None,
    catalog_scope: Literal["current"] | None = None,
) -> list[Product]:
    return catalog.search_products(
        max_price, keyword, category_id, product_ids=product_ids, ram_gt=ram_gt, ram_gte=ram_gte,
        min_memory_gb=min_memory_gb, max_weight_kg=max_weight_kg, tags=tags,
        catalog_scope=catalog_scope, min_screen_inches=min_screen_inches,
    )


@api_router.get("/users/{user_id}/orders", tags=["mock user history"])
def get_user_orders(user_id: str) -> list[OrderHistoryEntry]:
    """读取指定用户的模拟历史订单与购买时的配置。"""
    return sorted(ORDERS.get(user_id, []), key=lambda order: order.purchased_at, reverse=True)


@api_router.get("/users/{user_id}/browsing-history", tags=["mock user history"])
def get_browsing_history(user_id: str) -> list[BrowsingEntry]:
    """按时间倒序读取指定用户的模拟浏览记录。"""
    return sorted(
        BROWSING_HISTORY.get(user_id, []), key=lambda entry: entry.browsed_at, reverse=True
    )


@api_router.get("/categories", response_model=list[Category], tags=["catalog"])
def list_categories() -> list[Category]:
    """列出模拟商城支持的商品类目。"""
    return category_repository.list_all()


@api_router.get(
    "/categories/{category_id}/attributes", response_model=CategoryAttributes, tags=["catalog"]
)
def list_category_attributes(category_id: str) -> CategoryAttributes:
    """查询模拟类目支持的商品属性定义。"""
    result = category_repository.get_attributes(category_id)
    if result is None:
        raise HTTPException(status_code=404, detail="找不到该模拟商品类目。")
    return result


@api_router.get("/products/{sku}", response_model=Product, tags=["products"])
def get_product(sku: str) -> Product:
    product = catalog.get_product(sku)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@api_router.put("/orders/{order_id}", response_model=Order, tags=["orders"])
def confirm_order(order_id: UUID, request: ConfirmOrder) -> Order:
    try:
        return order_repository().confirm(order_id, request)
    except OrderError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@api_router.get("/orders/{order_id}", response_model=Order, tags=["orders"])
def get_order(order_id: UUID) -> Order:
    order = order_repository().get(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="找不到这笔模拟订单。")
    return order


@api_router.post("/orders/{order_id}/pay", response_model=Order, tags=["orders"])
def pay_order(order_id: UUID) -> Order:
    order = order_repository().pay(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="找不到这笔模拟订单。")
    return order
