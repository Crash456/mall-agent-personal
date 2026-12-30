from unicodedata import normalize

from mall_service.models.product import Product
from mall_service.repositories import product_repository
from mall_service.repositories.order_repository import order_repository


def model_key(value: str) -> str:
    return "".join(normalize("NFKC", value).casefold().split())


def search_products(
    max_price: int | None = None,
    keyword: str = "",
    category_id: str | None = None,
    *,
    product_ids: list[str] | None = None,
    ram_gt: float | None = None,
    ram_gte: float | None = None,
    min_memory_gb: float | None = None,
    max_weight_kg: float | None = None,
    tags: list[str] | None = None,
    catalog_scope: str | None = None,
    min_screen_inches: float | None = None,
) -> list[Product]:
    products = product_repository.list_all(include_history_examples=catalog_scope != "current")
    if min_memory_gb is not None:
        ram_gte = min_memory_gb if ram_gte is None else max(ram_gte, min_memory_gb)
    if category_id is not None:
        products = [product for product in products if product.category_id == category_id]
    if product_ids is not None:
        ids = set(product_ids)
        products = [product for product in products if product.sku in ids]
    if ram_gt is not None or ram_gte is not None:
        products = [
            product
            for product in products
            if type(ram := product.attributes.get("ram_size")) in (int, float)
            and (ram_gt is None or ram > ram_gt)
            and (ram_gte is None or ram >= ram_gte)
        ]
    if max_price is not None:
        products = [product for product in products if product.price <= max_price]
    if max_weight_kg is not None:
        products = [
            product for product in products
            if type(weight := product.attributes.get("weight")) in (int, float)
            and weight <= max_weight_kg
        ]
    if min_screen_inches is not None:
        products = [
            product for product in products
            if type(screen := product.attributes.get("screen_size")) in (int, float)
            and screen >= min_screen_inches
        ]
    if tags:
        required_tags = {model_key(tag) for tag in tags}
        products = [
            product for product in products
            if required_tags <= {model_key(tag) for tag in product.tags}
        ]
    keyword = model_key(keyword)
    if keyword:
        products = [
            product
            for product in products
            if keyword in model_key(product.name) or keyword in model_key(product.sku)
        ]
    quantities_ordered = order_repository().quantities_ordered()
    return [_with_available_stock(product, quantities_ordered) for product in products]


def get_product(sku: str) -> Product | None:
    product = product_repository.get(sku)
    if product is None:
        key = model_key(sku)
        matching = [
            item for item in product_repository.list_all()
            if key in {model_key(item.name), model_key(item.sku)}
        ]
        product = matching[0] if len(matching) == 1 else None
    if product is None:
        return None
    return _with_available_stock(product, order_repository().quantities_ordered())


def _with_available_stock(product: Product, quantities_ordered: dict[str, int]) -> Product:
    return product.model_copy(
        update={"stock": max(0, product.stock - quantities_ordered.get(product.sku, 0))}
    )
