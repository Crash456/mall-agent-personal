from uuid import UUID

from fastapi import APIRouter, HTTPException

from mall_service.models.order import ConfirmOrder, Order
from mall_service.models.product import Product
from mall_service.repositories import product_repository
from mall_service.repositories.order_repository import OrderError, order_repository

api_router = APIRouter()


@api_router.get("/health", tags=["system"])
def health_check() -> dict[str, str | int]:
    return {
        "status": "ok",
        "service": "mall-service",
        "product_count": len(product_repository.list_all()),
    }


@api_router.get("/products", response_model=list[Product], tags=["products"])
def list_products(
    max_price: int | None = None,
    keyword: str = "",
) -> list[Product]:
    products = product_repository.list_all()
    if max_price is not None:
        products = [product for product in products if product.price <= max_price]
    keyword = keyword.strip().casefold()
    if keyword:
        products = [
            product
            for product in products
            if keyword in product.name.casefold() or keyword in product.sku.casefold()
        ]
    quantities_ordered = order_repository().quantities_ordered()
    return [with_available_stock(product, quantities_ordered) for product in products]


@api_router.get("/products/{sku}", response_model=Product, tags=["products"])
def get_product(sku: str) -> Product:
    product = product_repository.get(sku)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return with_available_stock(product, order_repository().quantities_ordered())


def with_available_stock(product: Product, quantities_ordered: dict[str, int]) -> Product:
    return product.model_copy(
        update={"stock": max(0, product.stock - quantities_ordered.get(product.sku, 0))}
    )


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
