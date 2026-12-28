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
    assert payload["product_count"] == 3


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
    assert response.json()[0] == {
        "sku": "NB-B26",
        "name": "极光 Studio 16",
        "price": 9199,
        "stock": 12,
    }


def test_filter_products() -> None:
    response = client.get("/api/v1/products", params={"max_price": 9000})

    assert response.status_code == 200
    assert [product["sku"] for product in response.json()] == ["NB-XP14"]


def test_search_products_by_sku_and_name() -> None:
    for keyword in (" nb-xp14 ", "pro 14"):
        response = client.get("/api/v1/products", params={"keyword": keyword})

        assert response.status_code == 200
        assert [product["sku"] for product in response.json()] == ["NB-XP14"]


def test_get_product_not_found() -> None:
    response = client.get("/api/v1/products/UNKNOWN")

    assert response.status_code == 404


def test_confirm_and_pay_order_are_retryable() -> None:
    path = f"/api/v1/orders/{uuid4()}"
    request = {"sku": "NB-XP14", "quantity": 2, "unit_price": 8699}
    assert client.get(path).status_code == 404
    assert client.post(f"{path}/pay").status_code == 404
    assert client.put(path, json={**request, "unit_price": 1}).status_code == 409

    created = client.put(path, json=request).json()
    assert created["status"] == "pending_payment"
    assert created["total"] == 17398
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
    request = {"sku": "NB-FG15", "quantity": 8, "unit_price": 9999}

    def confirm(_: int) -> int:
        return client.put(f"/api/v1/orders/{uuid4()}", json=request).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, range(2))) == [200, 409]
    assert client.get("/api/v1/products/NB-FG15").json()["stock"] == 0
