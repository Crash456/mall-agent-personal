"""Fixed teaching data loaded automatically when the mock service starts."""

from mall_service.models.product import Product
from mall_service.models.user_history import BrowsingEntry, OrderHistoryEntry

PRODUCTS = [
    Product(
        sku=sku,
        name=name,
        price=price,
        stock=10,
        category_id="laptop",
        condition="全新",
        brand=name.split()[0],
        tags=["开发"],
        use_cases=["日常软件开发"],
        attributes={"ram_size": ram, "battery_life": battery_life, "usb_c_ports": usb_c_ports},
    )
    for sku, name, ram, price, battery_life, usb_c_ports in (
        ("A", "轻行 14 Pro", 32, 7499, 12, 2),
        ("B", "远山 14", 16, 6499, 9, 1),
        ("C", "星海 16 Pro", 32, 8999, 14, 1),
        ("D", "云帆 14", 32, 6999, 8, 2),
    )
]

ORDERS = {
    "demo_001": [
        OrderHistoryEntry(
            order_id="MOCK-OLD-LAPTOP-001",
            purchased_at="2024-09-01T09:00:00+08:00",
            product_id="OLD-LAPTOP-14",
            product_name="轻行 14 旧款",
            category_id="laptop",
            configuration={"ram_size": 16},
        )
    ]
}

BROWSING_HISTORY = {
    "demo_001": [
        BrowsingEntry(
            browsed_at=f"2026-12-28T{hour}:00:00+08:00",
            product_id=product.sku,
            product_name=product.name,
        )
        for hour, product in zip(("21", "20", "19"), PRODUCTS[:3], strict=True)
    ]
}
