import json
from contextlib import asynccontextmanager

import httpx
from agents.tool_context import ToolContext
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from pydantic import SecretStr

from agent_service.api import router
from agent_service.main import app
from agent_service.services import spec_extractor
from agent_service.services.agent_runtime import AgentReply
from agent_service.services.mall_client import MallClient
from agent_service.tools.mall_tools import ShoppingContext, search_products

client = TestClient(app)

CATALOG = [
    {"id": "phone", "name": "手机", "aliases": ["智能手机"]},
    {"id": "laptop", "name": "笔记本电脑", "aliases": ["笔记本"]},
]
DEFINITIONS = {
    "phone": [
        {"key": "color", "label": "颜色", "type": "text", "aliases": ["配色"]},
        {
            "key": "memory_size",
            "label": "存储容量",
            "type": "number",
            "unit": "GB",
            "aliases": ["存储"],
        },
    ],
    "laptop": [
        {"key": "color", "label": "颜色", "type": "text", "aliases": ["配色"]},
        {
            "key": "ram_size",
            "label": "运行内存",
            "type": "number",
            "unit": "GB",
            "aliases": ["内存"],
        },
    ],
}


def test_resolves_category_then_saves_typed_attributes_before_shopping(monkeypatch, tmp_path):
    monkeypatch.setattr(
        router,
        "settings",
        router.settings.model_copy(
            update={
                "deepseek_api_key": SecretStr("fixture"),
                "database_path": tmp_path / "conversations.sqlite3",
            }
        ),
    )
    calls = []
    products = []

    def mall_http(request):
        path = request.url.path
        if path.endswith("/categories"):
            calls.append("catalog")
            payload = CATALOG
        elif path.endswith("/attributes"):
            key = path.split("/")[-2]
            calls.append(f"attributes:{key}")
            payload = {"mock": True, "category_id": key, "attributes": DEFINITIONS[key]}
        else:
            assert path == "/api/v1/products"
            assert request.url.params["category_id"] == "phone"
            calls.append("products")
            payload = [
                {
                    "sku": sku,
                    "name": sku,
                    "price": 4000,
                    "stock": 2,
                    "category_id": "phone",
                    "attributes": {"color": color, "memory_size": 256},
                }
                for sku, color in [("BLACK", "黑色"), ("GOLD", "土豪金")]
            ]
        return httpx.Response(200, json=payload)

    @asynccontextmanager
    async def mall_session(_settings, transport):
        assert transport == "rest"
        async with httpx.AsyncClient(
            base_url="http://mock-mall", transport=httpx.MockTransport(mall_http)
        ) as rest:
            yield MallClient(rest=rest)

    def model_http(request):
        body = json.loads(request.content)
        inputs = json.loads(body["messages"][-1]["content"])
        message = inputs["current_user_message"]
        if "catalog" in inputs:
            calls.append("classify")
            if "笔记本" in message:
                patch = {"action": "choose", "category_id": "laptop"}
            elif "手机" in message:
                patch = {"action": "choose", "category_id": "phone"}
            else:
                patch = {"action": "keep"}
        else:
            calls.append("extract")
            label = inputs["category"]
            defs = inputs["category_attributes"]
            if label == "手机":
                assert defs == [{**item, "unit": item.get("unit")} for item in DEFINITIONS["phone"]]
                if "颜色不限" in message:
                    patch = {"attributes": {"color": None}}
                else:
                    patch = {
                        "attributes": {
                            "color": {
                                "value": {"operator": "eq", "value": "土豪金"},
                                "constraint": "hard",
                            },
                            "memory_size": {
                                "value": {"operator": "gte", "value": 256},
                                "constraint": "hard",
                            },
                            "weight": {"value": {"value": 1.2}},
                        },
                        "condition": {"value": "全新", "constraint": "hard"},
                        "warranty": {"value": "至少一年保修", "constraint": "hard"},
                        "urgency": {"value": "这周买"},
                    }
            elif label == "笔记本电脑":
                assert {item["key"] for item in defs} == {"color", "ram_size"}
                assert inputs["category_changed"] is True
                assert inputs["previous_spec"]["attributes"] == {}
                patch = {"attributes": {"ram_size": {"value": {"operator": "gte", "value": 32}}}}
            else:
                assert defs == []
                patch = {}
        return httpx.Response(
            200,
            json={
                "id": "fixture",
                "object": "chat.completion",
                "created": 0,
                "model": "fixture",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": json.dumps(patch)},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    def model_client(_settings):
        return AsyncOpenAI(
            base_url="http://mock-model",
            api_key="fixture",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(model_http)),
        )

    async def run_agent(request, settings, snapshot):
        calls.append("recommend")
        repository = router.conversation_repository()
        conversation = repository.get_conversation(repository.list_conversations()[0].id)
        assert conversation.messages[-1].purchase_spec == snapshot
        if "手机" in request.message:
            async with mall_session(settings, "rest") as mall:
                shopping = ShoppingContext(mall=mall, spec=snapshot.spec)
                result = await search_products.on_invoke_tool(
                    ToolContext(
                        context=shopping,
                        tool_name="search_products",
                        tool_call_id="fixture-search",
                        tool_arguments="{}",
                    ),
                    "{}",
                )
                products.extend(json.loads(result))
        return AgentReply("模拟导购回复。")

    monkeypatch.setattr(spec_extractor, "mall_session", mall_session)
    monkeypatch.setattr(spec_extractor, "model_client", model_client)
    monkeypatch.setattr(router, "run_agent", run_agent)

    no_category = client.post("/api/v1/chat", json={"message": "你好"})
    assert no_category.status_code == 200
    assert calls == ["catalog", "classify", "extract", "recommend"]
    calls.clear()

    first = client.post(
        "/api/v1/chat",
        json={"message": "买全新手机，要土豪金，存储至少 256GB，至少一年保修，这周买"},
    )
    assert first.status_code == 200
    snapshot = first.json()["purchase_spec"]
    first_spec = snapshot["spec"]
    assert calls == ["catalog", "classify", "attributes:phone", "extract", "recommend", "products"]
    assert first_spec["category_id"] == "phone"
    attrs = first_spec["attributes"]
    assert set(attrs) == {"color", "memory_size"}
    assert attrs["color"]["preference"]["value"]["value"] == "土豪金"
    assert attrs["memory_size"]["preference"]["value"]["value"] == 256
    assert [item["sku"] for item in products] == ["GOLD"]
    assert first_spec["condition"]["value"] == "全新"
    assert first_spec["warranty"]["value"] == "至少一年保修"
    assert first_spec["urgency"]["value"] == "这周买"

    conversation = first.json()["conversation_id"]
    cleared = client.post(
        "/api/v1/chat", json={"conversation_id": conversation, "message": "颜色不限"}
    )
    assert cleared.status_code == 200
    updated = cleared.json()["purchase_spec"]
    assert updated["version"] == 2
    assert updated["spec"]["attributes"]["color"]["preference"] is None
    assert updated["spec"]["attributes"]["memory_size"] == attrs["memory_size"]

    switched = client.post(
        "/api/v1/chat",
        json={"conversation_id": conversation, "message": "改买笔记本，至少 32GB 运行内存"},
    )
    assert switched.status_code == 200
    new_spec = switched.json()["purchase_spec"]["spec"]
    assert new_spec["category_id"] == "laptop"
    assert "memory_size" not in new_spec["attributes"]
    assert new_spec["attributes"]["color"]["preference"] is None
    assert new_spec["attributes"]["ram_size"]["preference"]["value"]["value"] == 32
    saved = client.get(f"/api/v1/conversations/{conversation}").json()
    assert saved["messages"][0]["purchase_spec"] == snapshot
