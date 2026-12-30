import json
from itertools import count
from uuid import uuid4

import httpx2
from starlette.testclient import TestClient

from mall_mcp_server.main import create_app


def mcp_client(handler) -> TestClient:
    app = create_app("http://mall-service:8002", upstream_transport=httpx2.MockTransport(handler))
    return TestClient(app, base_url="http://127.0.0.1:8003")


def test_mcp_tools_forward_to_mall_rest() -> None:
    product = {
        "sku": "NB-XP14",
        "name": "星河 Pro 14",
        "price": 8699,
        "stock": 28,
        "category_id": "laptop",
        "condition": "全新",
        "attributes": {"ram_size": 32, "screen_size": 14, "appearance_style": "商务简约"},
        "brand": "星河",
        "tags": ["轻便", "开发"],
        "features": ["便携机身"],
        "use_cases": ["日常软件开发"],
    }
    cart = {
        "mock": True,
        "items": [{"sku": product["sku"], "name": product["name"], "quantity": 1}],
    }
    order_id = str(uuid4())
    order_path = f"/api/v1/orders/{order_id}"
    order_request = {"sku": product["sku"], "quantity": 2, "unit_price": 8699}
    order = {
        **order_request,
        "id": order_id,
        "name": product["name"],
        "total": 17398,
        "status": "pending_payment",
    }
    paid = {**order, "status": "paid"}
    current_product = {**product, "stock": 26}
    requests = iter(
        [
            ("GET", "/api/v1/cart", {}, None, cart),
            (
                "GET",
                "/api/v1/products",
                {"max_price": "9000", "keyword": "星河", "category_id": "laptop",
                 "min_memory_gb": "32.0", "max_weight_kg": "1.5", "tags": "轻便",
                 "catalog_scope": "current", "min_screen_inches": "14.0"},
                None,
                [product],
            ),
            ("PUT", order_path, {}, order_request, order),
            ("GET", "/api/v1/products/NB-XP14", {}, None, current_product),
            ("POST", f"{order_path}/pay", {}, None, paid),
            ("GET", order_path, {}, None, paid),
        ]
    )

    def upstream(request: httpx2.Request) -> httpx2.Response:
        method, path, params, body, result = next(requests)
        assert request.url.host == "mall-service"
        assert request.method == method
        assert request.url.path == path
        assert dict(request.url.params) == params
        assert (json.loads(request.content) if request.content else None) == body
        return httpx2.Response(200, json=result)

    with mcp_client(upstream) as client:
        rpc = initialize(client)
        assert {tool["name"] for tool in rpc("tools/list")["tools"]} == {
            "get_cart",
            "get_user_orders",
            "get_browsing_history",
            "search_products",
            "get_product",
            "get_order",
            "confirm_order",
            "pay_order",
        }
        calls = [
            ("get_cart", {}, cart),
            (
                "search_products",
                {"max_price": 9000, "keyword": "星河", "category_id": "laptop",
                 "min_memory_gb": 32, "max_weight_kg": 1.5, "tags": ["轻便"],
                 "catalog_scope": "current", "min_screen_inches": 14},
                {"products": [product]},
            ),
            ("confirm_order", {"order_id": order_id, "request": order_request}, order),
            ("get_product", {"sku": product["sku"]}, current_product),
            ("pay_order", {"order_id": order_id}, paid),
            ("get_order", {"order_id": order_id}, paid),
        ]
        for name, arguments, expected in calls:
            assert (
                rpc("tools/call", {"name": name, "arguments": arguments})["structuredContent"]
                == expected
            )
    assert next(requests, None) is None


def test_mcp_tools_report_upstream_errors() -> None:
    def upstream(request: httpx2.Request) -> httpx2.Response:
        if request.method == "PUT":
            return httpx2.Response(409, json={"detail": "模拟库存不足。"})
        raise httpx2.ConnectError("connection refused", request=request)

    with mcp_client(upstream) as client:
        rpc = initialize(client)
        conflict = rpc(
            "tools/call",
            {
                "name": "confirm_order",
                "arguments": {
                    "order_id": str(uuid4()),
                    "request": {"sku": "NB-XP14", "quantity": 2, "unit_price": 8699},
                },
            },
        )
        assert conflict["isError"] is True
        assert "模拟库存不足。" in conflict["content"][0]["text"]
        offline = rpc("tools/call", {"name": "get_cart", "arguments": {}})
        assert offline["isError"] is True
        assert "暂时无法连接模拟商城" in offline["content"][0]["text"]


def initialize(client: TestClient):
    headers = {"Accept": "application/json, text/event-stream"}
    request_ids = count(1)

    def rpc(method: str, params: dict | None = None) -> dict:
        request = {"jsonrpc": "2.0", "id": next(request_ids), "method": method}
        if params is not None:
            request["params"] = params
        response = client.post("/mcp/", headers=headers, json=request)
        assert response.status_code == 200, response.text
        return response.json()["result"]

    initialized = rpc(
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "mall-mcp-test", "version": "1"},
        },
    )
    assert "仅供本地 Demo 使用" in initialized["instructions"]
    headers["MCP-Protocol-Version"] = initialized["protocolVersion"]
    notification = client.post(
        "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert notification.status_code == 202
    return rpc
