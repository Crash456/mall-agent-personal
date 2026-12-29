from uuid import UUID

from fastapi import APIRouter, HTTPException

from mall_service.models.cart import Cart
from mall_service.models.category import Category, CategoryAttributes
from mall_service.models.order import ConfirmOrder, Order
from mall_service.models.product import Product
from mall_service.repositories import category_repository, product_repository
from mall_service.repositories.order_repository import OrderError, order_repository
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
) -> list[Product]:
    return catalog.search_products(max_price, keyword, category_id)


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
