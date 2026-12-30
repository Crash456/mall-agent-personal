import json
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from pydantic import SecretStr

from agent_service.api import router
from agent_service.main import app
from agent_service.services import spec_extractor
from agent_service.services.agent_runtime import AgentReply
from agent_service.services.mall_client import MallClient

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
            raise AssertionError(f"Unexpected business call before the checkpoint passes: {path}")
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
            if "还有货" in message:
                patch = {"action": "keep", "intent": "lookup"}
            elif "笔记本" in message:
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

    async def run_agent(_request, _settings, snapshot):
        calls.append("reply")
        repository = router.conversation_repository()
        conversation = repository.get_conversation(repository.list_conversations()[0].id)
        assert conversation.messages[-1].purchase_spec == snapshot
        return AgentReply("模拟导购回复。")

    monkeypatch.setattr(spec_extractor, "mall_session", mall_session)
    monkeypatch.setattr(spec_extractor, "model_client", model_client)
    monkeypatch.setattr(router, "run_agent", run_agent)

    no_category = client.post("/api/v1/chat", json={"message": "你好"})
    assert no_category.status_code == 200
    assert calls == ["catalog", "classify", "extract", "reply"]
    calls.clear()

    first = client.post(
        "/api/v1/chat",
        json={"message": "我想买全新手机，要土豪金，存储至少 256GB，至少一年保修，这周买"},
    )
    assert first.status_code == 200
    snapshot = first.json()["purchase_spec"]
    first_spec = snapshot["spec"]
    assert calls == ["catalog", "classify", "attributes:phone", "extract"]
    assert first_spec["category_id"] == "phone"
    attrs = first_spec["attributes"]
    assert set(attrs) == {"color", "memory_size"}
    assert attrs["color"]["preference"]["value"]["value"] == "土豪金"
    assert attrs["memory_size"]["preference"]["value"]["value"] == 256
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

    calls.clear()
    lookup = client.post(
        "/api/v1/chat", json={"conversation_id": conversation, "message": "它还有货吗？"}
    )
    assert lookup.status_code == 200
    assert lookup.json()["purchase_spec"] == updated
    assert calls == ["catalog", "classify", "reply"]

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
    previous, current = sorted(saved["recommendation_plans"], key=lambda plan: plan["status"])
    assert previous["status"] == "cancelled"
    assert current["status"] == "waiting_for_user"
    assert current["spec"]["purchase_task_id"] != previous["spec"]["purchase_task_id"]
    assert new_spec["condition"] is None
    assert new_spec["warranty"] is None


@pytest.mark.parametrize("recovers", [True, False])
def test_spec_extraction_retries_invalid_model_output(monkeypatch, tmp_path, recovers):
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

    def mall_http(request):
        if request.url.path.endswith("/categories"):
            calls.append("catalog")
            return httpx.Response(200, json=CATALOG)
        assert request.url.path.endswith("/laptop/attributes")
        calls.append("attributes")
        return httpx.Response(
            200, json={"mock": True, "category_id": "laptop", "attributes": DEFINITIONS["laptop"]}
        )

    @asynccontextmanager
    async def mall_session(_settings, transport):
        assert transport == "rest"
        async with httpx.AsyncClient(
            base_url="http://mock-mall", transport=httpx.MockTransport(mall_http)
        ) as rest:
            yield MallClient(rest=rest)

    async def model_json(_client, _config, _prompt, inputs, _max_tokens):
        if "catalog" in inputs:
            calls.append("classify")
            return '{"action":"choose","intent":"recommend","category_id":"laptop"}'
        calls.append("extract")
        if calls.count("extract") == 2 and recovers:
            return '{"budget":{"max_price":9000}}'
        return '{"budget":{"max_price":"9000"}}'

    monkeypatch.setattr(spec_extractor, "mall_session", mall_session)
    monkeypatch.setattr(spec_extractor, "model_json", model_json)
    response = client.post(
        "/api/v1/chat/stream", json={"message": "推荐 9000 元以内的笔记本"}
    )

    assert calls == ["catalog", "classify", "attributes", "extract", "extract"]
    conversations = router.conversation_repository().list_conversations()
    if recovers:
        assert response.status_code == 200
        assert [item.id for item in conversations]
        saved = router.conversation_repository().get_conversation(conversations[0].id)
        assert saved.messages[0].purchase_spec.spec.budget.max_price.value == 9000
        assert saved.recommendation_plans[0].status == "waiting_for_user"
    else:
        assert response.status_code == 502
        assert response.json()["detail"] == "暂时无法整理采购需求，请重试。"
        assert conversations == []
