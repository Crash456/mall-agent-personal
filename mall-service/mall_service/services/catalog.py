from mall_service.models.product import Product
from mall_service.repositories import product_repository
from mall_service.repositories.order_repository import order_repository


def search_products(
    max_price: int | None = None, keyword: str = "", category_id: str | None = None
) -> list[Product]:
    products = product_repository.list_all()
    if category_id is not None:
        products = [product for product in products if product.category_id == category_id]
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
    return [_with_available_stock(product, quantities_ordered) for product in products]


def get_product(sku: str) -> Product | None:
    product = product_repository.get(sku)
    if product is None:
        return None
    return _with_available_stock(product, order_repository().quantities_ordered())


def _with_available_stock(product: Product, quantities_ordered: dict[str, int]) -> Product:
    return product.model_copy(
        update={"stock": max(0, product.stock - quantities_ordered.get(product.sku, 0))}
    )
