from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from mall_service.core.config import get_settings
from mall_service.main import app
from mall_service.repositories.order_repository import get_order_repository

client = TestClient(app)


@pytest.fixture(autouse=True)
def mock_database(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(get_settings(), "database_path", tmp_path / "orders.sqlite3")


def test_health_check() -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "mall-service"
    assert payload["product_count"] == 12


def test_mock_cart_uses_catalog_product() -> None:
    response = client.get("/api/v1/cart")
    assert response.status_code == 200
    product = client.get("/api/v1/products/NB-XP14").json()
    assert response.json() == {
        "mock": True,
        "items": [{"sku": product["sku"], "name": product["name"], "quantity": 1}],
    }


def test_list_products() -> None:
    response = client.get("/api/v1/products")

    assert response.status_code == 200
    first = response.json()[0]
    assert {key: first[key] for key in ("sku", "name", "price", "stock", "category_id")} == {
        "sku": "NB-B26",
        "name": "极光 Studio 16",
        "price": 9199,
        "stock": 12,
        "category_id": "laptop",
    }
    assert first["attributes"]["ram_size"] == 32
    assert first["condition"] == "全新"


def test_filter_products() -> None:
    response = client.get("/api/v1/products", params={"max_price": 9000, "category_id": "laptop"})

    assert response.status_code == 200
    assert [product["sku"] for product in response.json()] == ["NB-XP14", "NB-YA14", "A", "B", "C", "D"]


def test_category_attributes_are_typed_and_match_mock_products() -> None:
    assert [category["id"] for category in client.get("/api/v1/categories").json()] == [
        "phone",
        "laptop",
    ]
    phone = client.get("/api/v1/categories/phone/attributes").json()
    laptop = client.get("/api/v1/categories/laptop/attributes").json()
    assert phone["mock"] is True
    assert phone["category_id"] == "phone"
    phone_attributes = {item["key"]: item for item in phone["attributes"]}
    laptop_attributes = {item["key"]: item for item in laptop["attributes"]}
    assert phone_attributes["color"]["type"] == "text"
    assert phone_attributes["memory_size"]["unit"] == "GB"
    assert phone_attributes["esim"]["type"] == "boolean"
    assert "esim" not in laptop_attributes
    assert laptop_attributes["weight"]["unit"] == "kg"
    assert laptop_attributes["battery_life"]["unit"] == "小时"
    assert laptop_attributes["usb_c_ports"]["unit"] == "个"
    assert "appearance_style" not in phone_attributes
    assert laptop_attributes["appearance_style"]["type"] == "text"
    assert client.get("/api/v1/categories/unknown/attributes").status_code == 404

    products = client.get("/api/v1/products", params={"category_id": "phone"}).json()
    assert all(product["category_id"] == "phone" for product in products)
    assert products[0]["attributes"]["color"] == "土豪金"
    assert all(set(product["attributes"]) <= phone_attributes.keys() for product in products)
    laptops = client.get("/api/v1/products", params={
        "category_id": "laptop", "catalog_scope": "current",
    }).json()
    assert {product["attributes"]["appearance_style"] for product in laptops} == {
        "商务简约", "运动风", "简洁现代",
    }


def test_search_products_by_sku_and_name() -> None:
    for keyword in (" nb-xp14 ", "pro 14"):
        response = client.get("/api/v1/products", params={"keyword": keyword})

        assert response.status_code == 200
        assert [product["sku"] for product in response.json()] == ["NB-XP14"]


def test_get_product_not_found() -> None:
    response = client.get("/api/v1/products/UNKNOWN")

    assert response.status_code == 404


def test_named_product_lookup_requires_a_full_match() -> None:
    assert client.get("/api/v1/products/轻行14 Pro").json()["sku"] == "A"
    assert client.get("/api/v1/products/轻行14").status_code == 404


def test_confirm_and_pay_order_are_retryable() -> None:
    path = f"/api/v1/orders/{uuid4()}"
    request = {"sku": "NB-XP14", "quantity": 2, "unit_price": 8299}
    assert client.get(path).status_code == 404
    assert client.post(f"{path}/pay").status_code == 404
    assert client.put(path, json={**request, "unit_price": 1}).status_code == 409

    created = client.put(path, json=request).json()
    assert created["status"] == "pending_payment"
    assert created["total"] == 16598
    assert client.put(path, json=request).json() == created
    assert client.put(path, json={**request, "quantity": 3}).status_code == 409
    assert client.get("/api/v1/products/NB-XP14").json()["stock"] == 26

    get_order_repository.cache_clear()
    assert client.get(path).json() == created
    paid = {**created, "status": "paid"}
    assert client.post(f"{path}/pay").json() == paid
    assert client.post(f"{path}/pay").json() == paid
    assert client.put(path, json=request).json() == paid
    assert client.get(path).json() == paid


def test_concurrent_orders_cannot_exceed_stock() -> None:
    request = {"sku": "NB-FG15", "quantity": 8, "unit_price": 9699}

    def confirm(_: int) -> int:
        return client.put(f"/api/v1/orders/{uuid4()}", json=request).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, range(2))) == [200, 409]
    assert client.get("/api/v1/products/NB-FG15").json()["stock"] == 0


def test_recommendation_mock_history_and_strict_memory_filter() -> None:
    orders = client.get("/api/v1/users/demo_001/orders").json()
    assert orders[0]["configuration"]["ram_size"] == 16
    assert orders[0]["product_name"] == "轻行 14 旧款"
    browsing = client.get("/api/v1/users/demo_001/browsing-history").json()
    assert [entry["product_id"] for entry in browsing] == ["A", "B", "C"]
    for resource in ("orders", "browsing-history"):
        assert client.get(f"/api/v1/users/without_history/{resource}").json() == []

    filters = {"product_ids": ["A", "B", "C"], "max_price": 8000}
    strict = client.get("/api/v1/products", params={**filters, "ram_gt": 16})
    inclusive = client.get("/api/v1/products", params={**filters, "ram_gte": 16})
    assert [product["sku"] for product in strict.json()] == ["A"]
    assert [product["sku"] for product in inclusive.json()] == ["A", "B"]

    product = strict.json()[0]
    assert product["attributes"]["battery_life"] == 12
    assert product["attributes"]["usb_c_ports"] == 2


@pytest.mark.parametrize(("max_price", "min_memory_gb", "ids"), [
    (10000, 16, ["NB-B26", "NB-XP14", "NB-FG15", "NB-YA14", "NB-PD16"]),
    (10000, 32, ["NB-B26", "NB-XP14", "NB-FG15", "NB-PD16"]),
    (9000, 32, ["NB-XP14"]),
    (9000, 64, []),
])
def test_current_laptop_catalog_recommendation_scenarios(max_price, min_memory_gb, ids) -> None:
    response = client.get("/api/v1/products", params={
        "category_id": "laptop", "catalog_scope": "current",
        "max_price": max_price, "min_memory_gb": min_memory_gb,
    })
    assert response.status_code == 200
    assert [product["sku"] for product in response.json()] == ids


def test_search_combines_weight_keyword_and_tags() -> None:
    response = client.get("/api/v1/products", params=[
        ("max_weight_kg", "1.5"), ("keyword", "Pro 14"), ("tags", "轻便"), ("tags", "开发"),
    ])
    assert response.status_code == 200
    [product] = response.json()
    assert (product["sku"], product["brand"], product["attributes"]["weight"]) == (
        "NB-XP14", "星河", 1.38,
    )
    assert product["features"] and product["use_cases"]


@pytest.mark.parametrize(("minimum", "ids"), [
    (15.6, ["NB-B26", "NB-FG15", "NB-PD16"]),
    (16, ["NB-B26", "NB-PD16"]),
    (17, []),
])
def test_laptop_screen_minimum_filters_inclusive_within_budget(minimum, ids) -> None:
    response = client.get("/api/v1/products", params={
        "category_id": "laptop", "max_price": 10000, "min_screen_inches": minimum,
    })
    assert response.status_code == 200
    assert [product["sku"] for product in response.json()] == ids
