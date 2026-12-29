from itertools import count
from uuid import uuid4

from fastapi.testclient import TestClient

from mall_service.core.config import get_settings
from mall_service.main import create_app


def test_demo_mcp_shares_inventory_and_orders_with_http(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(get_settings(), "database_path", tmp_path / "orders.sqlite3")
    headers = {"Accept": "application/json, text/event-stream"}
    request_ids = count(1)

    with TestClient(create_app(), base_url="http://127.0.0.1:8002") as client:

        def rpc(method: str, params: dict | None = None) -> dict:
            request = {"jsonrpc": "2.0", "id": next(request_ids), "method": method}
            if params is not None:
                request["params"] = params
            response = client.post("/mcp/", headers=headers, json=request)
            assert response.status_code == 200, response.text
            return response.json()["result"]

        def call_tool(name: str, arguments: dict) -> dict:
            return rpc("tools/call", {"name": name, "arguments": arguments})

        initialized = rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "mall-service-test", "version": "1"},
            },
        )
        assert "仅供本地 Demo 使用" in initialized["instructions"]
        headers["MCP-Protocol-Version"] = initialized["protocolVersion"]
        notification = client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        assert notification.status_code == 202
        assert {tool["name"] for tool in rpc("tools/list")["tools"]} == {
            "get_cart",
            "search_products",
            "get_product",
            "get_order",
            "confirm_order",
            "pay_order",
        }
        assert call_tool("get_cart", {})["structuredContent"] == client.get("/api/v1/cart").json()

        filters = {"max_price": 9000, "keyword": " nb-xp14 "}
        products = call_tool("search_products", filters)["structuredContent"]["products"]
        assert products == client.get("/api/v1/products", params=filters).json()
        assert [product["sku"] for product in products] == ["NB-XP14"]
        product = products[0]

        order_id = str(uuid4())
        order_path = f"/api/v1/orders/{order_id}"
        request = {"sku": product["sku"], "quantity": 2, "unit_price": product["price"]}
        response = client.put(order_path, json=request)
        assert response.status_code == 200
        order = response.json()
        assert order["status"] == "pending_payment"
        current_product = call_tool("get_product", {"sku": product["sku"]})["structuredContent"]
        assert current_product["stock"] == product["stock"] - 2
        retry = call_tool("confirm_order", {"order_id": order_id, "request": request})
        assert retry["structuredContent"] == order
        conflict = call_tool(
            "confirm_order", {"order_id": order_id, "request": {**request, "quantity": 3}}
        )
        assert conflict["isError"] is True

        paid = call_tool("pay_order", {"order_id": order_id})["structuredContent"]
        assert paid["status"] == "paid"
        assert call_tool("get_order", {"order_id": order_id})["structuredContent"] == paid
        assert client.get(order_path).json() == paid
