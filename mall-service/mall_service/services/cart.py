from mall_service.models.cart import Cart, CartItem
from mall_service.repositories import product_repository

MOCK_CART_QUANTITIES = {"NB-XP14": 1}


def get_cart() -> Cart:
    return Cart(
        items=[
            CartItem(sku=product.sku, name=product.name, quantity=MOCK_CART_QUANTITIES[product.sku])
            for product in product_repository.list_all()
            if product.sku in MOCK_CART_QUANTITIES
        ]
    )
