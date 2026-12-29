from mall_service.models.product import Product
from mall_service.seed.recommendation import PRODUCTS

_PRODUCTS = [
    Product(
        sku="NB-B26",
        name="极光 Studio 16",
        price=9199,
        stock=12,
        category_id="laptop",
        condition="全新",
        attributes={
            "color": "银色",
            "memory_size": 1024,
            "ram_size": 32,
            "screen_size": 16,
            "weight": 1.85,
            "processor": "Core Ultra 7",
            "graphics": "集成显卡",
            "battery_life": 10,
            "usb_c_ports": 2,
        },
    ),
    Product(
        sku="NB-XP14",
        name="星河 Pro 14",
        price=8699,
        stock=28,
        category_id="laptop",
        condition="全新",
        attributes={
            "color": "深空灰",
            "memory_size": 512,
            "ram_size": 16,
            "screen_size": 14,
            "weight": 1.35,
            "processor": "Core Ultra 5",
            "graphics": "集成显卡",
            "battery_life": 11,
            "usb_c_ports": 2,
        },
    ),
    Product(
        sku="NB-FG15",
        name="峰岚 Gaming 15",
        price=9999,
        stock=8,
        category_id="laptop",
        condition="全新",
        attributes={
            "color": "黑色",
            "memory_size": 1024,
            "ram_size": 32,
            "screen_size": 15.6,
            "weight": 2.3,
            "processor": "Ryzen 7",
            "graphics": "RTX 4060",
            "battery_life": 7,
            "usb_c_ports": 1,
        },
    ),
    Product(
        sku="PH-X12-G256",
        name="星河 X12 土豪金 256GB",
        price=3999,
        stock=15,
        category_id="phone",
        condition="全新",
        attributes={
            "color": "土豪金",
            "memory_size": 256,
            "ram_size": 12,
            "screen_size": 6.5,
            "network": "5G",
            "esim": False,
        },
    ),
    Product(
        sku="PH-X12-B512",
        name="星河 X12 黑色 512GB",
        price=4499,
        stock=9,
        category_id="phone",
        condition="全新",
        attributes={
            "color": "黑色",
            "memory_size": 512,
            "ram_size": 12,
            "screen_size": 6.5,
            "network": "5G",
            "esim": False,
        },
    ),
]


def list_all() -> list[Product]:
    return [*_PRODUCTS, *PRODUCTS]


def get(sku: str) -> Product | None:
    return next((product for product in list_all() if product.sku == sku), None)
