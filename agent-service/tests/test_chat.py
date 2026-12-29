import json
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from agent_service.api import router
from agent_service.core.config import Settings
from agent_service.main import app
from agent_service.models.chat import (
    ChatMessage,
    ChatRequest,
    OrderPreview,
    ProductSnapshot,
    ShoppingActivity,
)
from agent_service.models.purchase_spec import PurchaseSpec, PurchaseSpecPatch, PurchaseSpecSnapshot
from agent_service.models.recommendation import RecommendationResult
from agent_service.services.agent_runtime import AgentReply, AgentStep, TextDelta
from agent_service.services.conversation_repository import get_conversation_repository
from agent_service.services.mall_client import MallClient
from agent_service.workflows import recommendation

client = TestClient(app)


def read_events(body: str) -> list[tuple[str, dict]]:
    events = []
    for frame in body.strip().split("\n\n"):
        event, data = frame.split("\n", 1)
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def configure_chat(monkeypatch, tmp_path) -> None:
    async def extract_spec(_previous, _message, _history, _settings):
        return PurchaseSpecPatch()

    monkeypatch.setattr(router, "extract_spec", extract_spec)
    monkeypatch.setattr(
        router,
        "settings",
        router.settings.model_copy(
            update={
                "deepseek_api_key": SecretStr("test"),
                "database_path": tmp_path / "conversations.sqlite3",
            }
        ),
    )


def test_chat_passes_follow_up_and_history_to_agent(monkeypatch, tmp_path) -> None:
    async def run_agent(request: ChatRequest, _settings: Settings, snapshot) -> AgentReply:
        assert [item.model_dump() for item in request.history] == [
            {"role": "user", "content": "9000 元以内的笔记本"},
            {"role": "assistant", "content": "星河 Pro 14（NB-XP14）售价 8699 元。"},
        ]
        assert request.message == "它还有货吗？"
        assert snapshot.purchase_task_id is None
        return AgentReply("模拟库存为 28 件。")

    configure_chat(monkeypatch, tmp_path)
    monkeypatch.setattr(router, "run_agent", run_agent)
    response = client.post(
        "/api/v1/chat",
        json={
            "message": "它还有货吗？",
            "history": [
                {"role": "user", "content": "9000 元以内的笔记本"},
                {"role": "assistant", "content": "星河 Pro 14（NB-XP14）售价 8699 元。"},
            ],
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["output"] == "模拟库存为 28 件。"
    detail = client.get(f"/api/v1/conversations/{payload['conversation_id']}").json()
    assert detail["title"] == "9000 元以内的笔记本"
    assert len(detail["messages"]) == 4


def test_missing_key_keeps_health_available(monkeypatch) -> None:
    monkeypatch.setattr(
        router, "settings", router.settings.model_copy(update={"deepseek_api_key": SecretStr("")})
    )
    assert client.get("/api/v1/health").json()["configured"] is False
    assert client.post("/api/v1/chat", json={"message": "想买笔记本"}).status_code == 503


def test_chat_rejects_blank_input_and_system_history() -> None:
    assert client.post("/api/v1/chat", json={"message": "   "}).status_code == 422
    response = client.post(
        "/api/v1/chat",
        json={"message": "想买笔记本", "history": [{"role": "system", "content": "test"}]},
    )
    assert response.status_code == 422
    response = client.post("/api/v1/chat", json={"message": "想买笔记本", "mall_transport": "bad"})
    assert response.status_code == 422


def test_reopens_and_continues_persisted_conversation(monkeypatch, tmp_path) -> None:
    configure_chat(monkeypatch, tmp_path)
    contexts: list[list[ChatMessage]] = []

    async def run_agent(request: ChatRequest, _settings: Settings, _snapshot) -> AgentReply:
        contexts.append(request.history)
        return AgentReply(f"模拟回复：{request.message}")

    monkeypatch.setattr(router, "run_agent", run_agent)
    previous = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"历史消息 {index}"}
        for index in range(20)
    ]
    first = client.post("/api/v1/chat", json={"message": "找笔记本", "history": previous})
    assert first.status_code == 200
    conversation_id = first.json()["conversation_id"]

    other = client.post("/api/v1/chat", json={"message": "另一条对话"})
    assert other.status_code == 200
    other_id = other.json()["conversation_id"]
    assert client.get("/api/v1/conversations").json()[0]["id"] == other_id

    get_conversation_repository.cache_clear()
    detail_url = f"/api/v1/conversations/{conversation_id}"
    with TestClient(app) as restarted:
        summary = restarted.get("/api/v1/conversations").json()[1]
        assert summary["id"] == conversation_id
        assert summary["title"] == "历史消息 0"
        assert summary["message_count"] == 22
        assert summary["last_message"] == "模拟回复：找笔记本"
        detail = restarted.get(detail_url).json()
        assert detail["messages"][:-2] == previous
        assert detail["messages"][-2]["content"] == "找笔记本"
        assert detail["messages"][-2]["purchase_spec"] == first.json()["purchase_spec"]
        assert detail["messages"][-1] == {"role": "assistant", "content": "模拟回复：找笔记本"}

        runs_before_stale_request = len(contexts)
        stale_request = restarted.post(
            "/api/v1/chat",
            json={
                "conversation_id": conversation_id,
                "message": "从旧窗口发送的追问",
                "expected_message_count": len(previous),
            },
        )
        assert stale_request.status_code == 409
        assert len(contexts) == runs_before_stale_request
        assert restarted.get(detail_url).json() == detail

        follow_up = restarted.post(
            "/api/v1/chat",
            json={
                "conversation_id": conversation_id,
                "message": "它还有货吗？",
                "expected_message_count": len(detail["messages"]),
                "history": [{"role": "user", "content": "浏览器提供的另一段历史"}],
            },
        )
        assert follow_up.status_code == 200
        assert follow_up.json()["conversation_id"] == conversation_id
        assert [message.model_dump(mode="json") for message in contexts[-1]] == detail["messages"][
            -20:
        ]
        messages = restarted.get(detail_url).json()["messages"]
        assert messages[:-2] == detail["messages"]
        assert messages[-2]["content"] == "它还有货吗？"
        assert messages[-2]["purchase_spec"] == follow_up.json()["purchase_spec"]
        assert messages[-1] == {"role": "assistant", "content": "模拟回复：它还有货吗？"}
        assert restarted.get("/api/v1/conversations").json()[0]["id"] == conversation_id

    monkeypatch.setattr(
        router, "settings", router.settings.model_copy(update={"deepseek_api_key": SecretStr("")})
    )
    assert client.get(detail_url).status_code == 200


def test_failed_or_concurrent_turn_does_not_replace_history(monkeypatch, tmp_path) -> None:
    configure_chat(monkeypatch, tmp_path)

    async def fail(_request: ChatRequest, _settings: Settings, _snapshot) -> AgentReply:
        raise TimeoutError

    monkeypatch.setattr(router, "run_agent", fail)
    assert client.post("/api/v1/chat", json={"message": "第一问"}).status_code == 504
    incomplete = client.get("/api/v1/conversations").json()[0]
    assert incomplete["message_count"] == 1
    assert client.get("/api/v1/conversations/missing").status_code == 404
    assert (
        client.post(
            "/api/v1/chat", json={"conversation_id": "missing", "message": "第一问"}
        ).status_code
        == 404
    )

    repository = router.conversation_repository()
    conversation_id = repository.save_messages(
        None,
        0,
        [
            ChatMessage(role="user", content="第一问"),
            ChatMessage(role="assistant", content="第一答"),
        ],
    )

    async def append_in_other_request(
        _request: ChatRequest, _settings: Settings, _snapshot
    ) -> AgentReply:
        repository.save_messages(
            conversation_id,
            3,
            [
                ChatMessage(role="user", content="另一窗口"),
                ChatMessage(role="assistant", content="已写入"),
            ],
        )
        return AgentReply("过时的回复")

    monkeypatch.setattr(router, "run_agent", append_in_other_request)
    response = client.post(
        "/api/v1/chat", json={"conversation_id": conversation_id, "message": "当前窗口"}
    )
    assert response.status_code == 409
    detail = client.get(f"/api/v1/conversations/{conversation_id}").json()
    assert [message["content"] for message in detail["messages"]] == [
        "第一问",
        "第一答",
        "当前窗口",
        "另一窗口",
        "已写入",
    ]


def test_stream_sends_deltas_then_persists_the_completed_reply(monkeypatch, tmp_path) -> None:
    configure_chat(monkeypatch, tmp_path)
    activity = ShoppingActivity(
        name="get_product_inventory",
        products=[ProductSnapshot(sku="NB-XP14", name="星河 Pro 14", price=8699, stock=28)],
    )

    async def stream_agent(request: ChatRequest, _settings: Settings, _snapshot):
        assert request.message == "星河 Pro 14 多少钱？"
        assert request.mall_transport == "mcp"
        yield TextDelta(text="我先查一下。", replace=True)
        yield AgentStep(name="get_product_inventory")
        repository = router.conversation_repository()
        conversation_id = repository.list_conversations()[0].id
        persisted = repository.get_conversation(conversation_id).messages
        assert len(persisted) == 1
        assert persisted[0].purchase_spec == _snapshot
        yield AgentStep(name="prepare_reply")
        yield TextDelta(text="星河 Pro 14。\n", replace=True)
        yield TextDelta(text="模拟价格 8699 元。", replace=False)
        yield AgentReply("星河 Pro 14。\n模拟价格 8699 元。", shopping_activity=[activity])

    monkeypatch.setattr(router, "stream_agent", stream_agent)
    response = client.post(
        "/api/v1/chat/stream", json={"message": "星河 Pro 14 多少钱？", "mall_transport": "mcp"}
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = read_events(response.text)
    assert events[0][0] == "spec"
    assert events[1:-1] == [
        ("delta", {"text": "我先查一下。", "replace": True}),
        ("step", {"name": "get_product_inventory"}),
        ("step", {"name": "prepare_reply"}),
        ("delta", {"text": "星河 Pro 14。\n", "replace": True}),
        ("delta", {"text": "模拟价格 8699 元。", "replace": False}),
    ]
    event, reply = events[-1]
    assert event == "done"
    assert reply["output"] == "星河 Pro 14。\n模拟价格 8699 元。"
    assert reply["shopping_activity"] == [activity.model_dump()]
    get_conversation_repository.cache_clear()
    detail = client.get(f"/api/v1/conversations/{reply['conversation_id']}").json()
    assert detail["messages"][0]["content"] == "星河 Pro 14 多少钱？"
    assert detail["messages"][0]["purchase_spec"] == events[0][1]["purchase_spec"]
    assert detail["messages"][1] == {
        "role": "assistant",
        "content": reply["output"],
        "shopping_activity": reply["shopping_activity"],
    }


def test_stream_error_keeps_snapshot_and_can_resume_without_extracting_twice(
    monkeypatch, tmp_path
) -> None:
    configure_chat(monkeypatch, tmp_path)

    async def stream_agent(_request: ChatRequest, _settings: Settings, _snapshot):
        yield TextDelta(text="还在查询", replace=True)
        raise TimeoutError

    monkeypatch.setattr(router, "stream_agent", stream_agent)
    response = client.post("/api/v1/chat/stream", json={"message": "星河 Pro 14 多少钱？"})

    assert response.status_code == 200
    events = read_events(response.text)
    assert events[0][0] == "spec"
    assert events[1:] == [
        ("delta", {"text": "还在查询", "replace": True}),
        ("error", {"detail": "导购响应超时，请重试。", "status": 504}),
    ]
    accepted = events[0][1]
    detail_url = f"/api/v1/conversations/{accepted['conversation_id']}"
    messages = client.get(detail_url).json()["messages"]
    assert len(messages) == 1
    assert messages[0]["purchase_spec"] == accepted["purchase_spec"]

    async def extract_again(*_):
        raise AssertionError("A retry must reuse the committed snapshot")

    async def finish(_request, _settings, snapshot):
        assert snapshot.model_dump() == accepted["purchase_spec"]
        return AgentReply("已继续查询。")

    monkeypatch.setattr(router, "extract_spec", extract_again)
    monkeypatch.setattr(router, "run_agent", finish)
    retry = {"message": "星河 Pro 14 多少钱？", "turn_id": accepted["turn_id"]}
    result = client.post("/api/v1/chat", json=retry)
    assert result.status_code == 200
    assert client.post("/api/v1/chat", json=retry).json() == result.json()
    assert len(client.get(detail_url).json()["messages"]) == 2


def test_order_card_is_persisted_with_streamed_reply(monkeypatch, tmp_path) -> None:
    configure_chat(monkeypatch, tmp_path)
    preview = OrderPreview(
        id=uuid4(), sku="NB-XP14", name="星河 Pro 14", quantity=2, unit_price=8699, total=17398
    )

    async def stream_agent(_request: ChatRequest, _settings: Settings, _snapshot):
        yield AgentStep(name="prepare_order")
        yield AgentReply("请核对确认卡。", preview)

    monkeypatch.setattr(router, "stream_agent", stream_agent)
    response = client.post("/api/v1/chat/stream", json={"message": "买两台星河 Pro 14"})
    event, reply = read_events(response.text)[-1]
    assert event == "done"
    assert reply["order_preview"] == preview.model_dump(mode="json")

    get_conversation_repository.cache_clear()
    detail = client.get(f"/api/v1/conversations/{reply['conversation_id']}").json()
    assert detail["messages"][-1]["order_preview"] == reply["order_preview"]


def test_spec_versions_follow_task_across_conversations_and_restore(monkeypatch, tmp_path):
    configure_chat(monkeypatch, tmp_path)
    patches = {
        "笔记本 100 元左右，主要通勤，优先联想": {
            "category": {"value": "笔记本", "constraint": "hard"},
            "budget": {"target_price": {"amount": 100, "approximate": True}},
            "use_cases": [{"value": {"scenario": "通勤"}}],
            "brands": {"preferred": ["联想"]},
        },
        "改成 120 左右，最多 122 元": {
            "budget": {"target_price": {"amount": 120, "approximate": True}, "max_price": 122},
        },
    }

    async def extract(previous: PurchaseSpec, message: str, _history, _settings):
        if message.startswith("改成"):
            assert previous.budget.target_price.value == 100
        return PurchaseSpecPatch.model_validate(patches.get(message, {}))

    async def run(_request, _settings, snapshot: PurchaseSpecSnapshot):
        task = router.conversation_repository().get_purchase_task(snapshot.purchase_task_id)
        assert task.current_version == snapshot.version
        assert task.versions[0].spec == snapshot.spec
        return AgentReply("模拟导购回复")

    monkeypatch.setattr(router, "extract_spec", extract)
    monkeypatch.setattr(router, "run_agent", run)
    first = client.post("/api/v1/chat", json={"message": next(iter(patches))}).json()
    task_id = first["purchase_spec"]["purchase_task_id"]
    first_spec = first["purchase_spec"]["spec"]
    assert first["purchase_spec"]["version"] == 1
    assert first_spec["budget"]["preferred_range"]["value"] == {"min": 80, "max": 105}
    assert first_spec["budget"]["preferred_range"]["origin"] == "derived"

    second = client.post(
        "/api/v1/chat", json={"message": "改成 120 左右，最多 122 元", "purchase_task_id": task_id}
    ).json()
    assert second["conversation_id"] != first["conversation_id"]
    assert second["purchase_spec"]["version"] == 2
    spec = second["purchase_spec"]["spec"]
    assert spec["budget"]["preferred_range"]["value"] == {"min": 96, "max": 126}
    assert spec["budget"]["max_price"]["value"] == 122
    assert spec["brands"] == first_spec["brands"]
    assert spec["use_cases"] == first_spec["use_cases"]

    follow_up = client.post(
        "/api/v1/chat",
        json={"message": "这款还有货吗？", "conversation_id": first["conversation_id"]},
    ).json()
    assert follow_up["purchase_spec"] == second["purchase_spec"]
    detail = client.get("/api/v1/conversations/" + first["conversation_id"]).json()
    assert detail["messages"][0]["purchase_spec"] == first["purchase_spec"]
    assert detail["messages"][2]["purchase_spec"] == second["purchase_spec"]

    restored = client.post(
        "/api/v1/chat",
        json={"message": "恢复第一版", "purchase_task_id": task_id, "restore_version": 1},
    ).json()
    assert restored["purchase_spec"]["version"] == 3
    assert restored["purchase_spec"]["spec"] == first_spec
    task = client.get("/api/v1/purchase-tasks/" + task_id).json()
    assert [item["version"] for item in task["versions"]] == [3, 2, 1]
    assert task["versions"][1]["source_conversation_id"] == second["conversation_id"]


def test_invalid_extraction_stops_before_saving_or_recommending(monkeypatch, tmp_path):
    configure_chat(monkeypatch, tmp_path)

    async def extract(*_):
        return PurchaseSpecPatch.model_validate_json('{"budget":{"max_price":"unknown"}}')

    monkeypatch.setattr(router, "extract_spec", extract)
    response = client.post("/api/v1/chat/stream", json={"message": "预算再加一点"})
    assert response.status_code == 502
    assert client.get("/api/v1/conversations").json() == []


@pytest.mark.parametrize(
    ("answers", "expected_caps", "needs_use_case"),
    [
        (("10000", "我的预算 8k"), [10000, 8000], False),
        (("9500左右", "9000左右"), [None, None], False),
        (("1w左右吧", "主要写代码"), [None], True),
    ],
)
def test_laptop_plan_searches_after_budget_and_use_case_are_confirmed(
    monkeypatch, tmp_path, answers, expected_caps, needs_use_case
):
    configure_chat(monkeypatch, tmp_path)
    price_caps = []

    async def extract(_previous, message, _history, _settings):
        if message == "主要写代码":
            return PurchaseSpecPatch.model_validate({
                "use_cases": [{"value": {"scenario": "写代码"}}],
            })
        assert message == "我想换台笔记本"
        return PurchaseSpecPatch.model_validate({
            "recommendation_requested": True,
            "category": {"value": "笔记本电脑", "constraint": "hard"},
            "category_schema": {"mock": True, "category_id": "laptop", "attributes": []},
            "use_cases": [] if needs_use_case else [{"value": {"scenario": "写代码"}}],
        })

    def products(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/products"
        cap = request.url.params.get("max_price")
        price_caps.append(float(cap) if cap is not None else None)
        return httpx.Response(200, json=[])

    @asynccontextmanager
    async def mall_session(_settings, _transport):
        async with httpx.AsyncClient(
            base_url="http://mall", transport=httpx.MockTransport(products)
        ) as mall:
            yield MallClient(rest=mall)

    monkeypatch.setattr(router, "extract_spec", extract)
    monkeypatch.setattr(router, "mall_session", mall_session)
    first = client.post("/api/v1/chat", json={"message": "我想换台笔记本"})
    assert first.status_code == 200
    conversation_id = first.json()["conversation_id"]
    url = f"/api/v1/conversations/{conversation_id}"
    original = client.get(url).json()["recommendation_plans"][0]
    assert original["status"] == "waiting_for_user"
    assert original["checkpoints"][-1]["unmet_requirements"] == (
        ["budget", "use_cases"] if needs_use_case else ["budget"]
    )
    assert price_caps == []

    for message in answers:
        response = client.post(
            "/api/v1/chat", json={"message": message, "conversation_id": conversation_id}
        )
        assert response.status_code == 200
        if needs_use_case and message == answers[0]:
            waiting = client.get(url).json()["recommendation_plans"][0]
            assert waiting["plan_id"] == original["plan_id"]
            assert waiting["status"] == "waiting_for_user"
            assert waiting["checkpoints"][-1]["unmet_requirements"] == ["use_cases"]
            assert waiting["spec"]["spec"]["budget"]["target_price"]["value"] == 10000
            assert price_caps == []

    plan = client.get(url).json()["recommendation_plans"][0]
    assert price_caps == expected_caps
    assert plan["plan_id"] == original["plan_id"]
    assert plan["status"] == "completed"
    questions = {step["target_field"]: step for step in plan["steps"] if step["action"] == "ask_user"}
    budget_question = questions["budget"]
    assert budget_question["status"] == "completed"
    assert budget_question["result"]["answer"] == answers[0]
    if needs_use_case:
        assert questions["use_cases"]["status"] == "completed"
        assert questions["use_cases"]["result"]["answer"] == answers[1]
    assert [(item["spec_version"], item["passed"]) for item in plan["checkpoints"]] == [
        (1, False), (2, not needs_use_case), (3, True),
    ]


def test_cancelling_a_waiting_plan_allows_a_fresh_task_in_the_same_chat(monkeypatch, tmp_path):
    configure_chat(monkeypatch, tmp_path)

    async def extract(_previous, message, _history, _settings):
        assert message != "先不买了，取消这次推荐。"
        fields = {
            "category": {"value": "笔记本电脑"},
            "category_schema": {"mock": True, "category_id": "laptop", "attributes": []},
        }
        if "8000" in message:
            fields["budget"] = {"max_price": 8000}
        return PurchaseSpecPatch.model_validate(fields)

    monkeypatch.setattr(router, "extract_spec", extract)
    opening = client.post("/api/v1/chat", json={"message": "我想买台笔记本，最多 8000 元。"}).json()
    session_id = opening["conversation_id"]
    url = f"/api/v1/conversations/{session_id}"
    old = client.get(url).json()["recommendation_plans"][0]
    assert old["status"] == "waiting_for_user"
    assert old["checkpoints"][-1]["unmet_requirements"] == ["use_cases"]

    stopped = client.post(
        "/api/v1/chat", json={"conversation_id": session_id, "message": "先不买了，取消这次推荐。"}
    )
    assert stopped.status_code == 200
    assert "已取消" in stopped.json()["output"]
    cancelled = client.get(url).json()["recommendation_plans"][0]
    assert cancelled["plan_id"] == old["plan_id"]
    assert cancelled["status"] == "cancelled"
    assert cancelled["steps"][0]["status"] == "superseded"

    client.post("/api/v1/chat", json={"conversation_id": session_id, "message": "我想买台笔记本。"})
    fresh = next(
        plan for plan in client.get(url).json()["recommendation_plans"]
        if plan["plan_id"] != old["plan_id"]
    )
    assert fresh["spec"]["purchase_task_id"] != old["spec"]["purchase_task_id"]
    assert fresh["checkpoints"][-1]["unmet_requirements"] == ["budget", "use_cases"]


def test_lookup_failure_keeps_completed_history_and_resumes_before_model_search(monkeypatch, tmp_path):
    configure_chat(monkeypatch, tmp_path)
    message = "我想买台笔记本写代码，最多 8000 元，只要轻行 14 Pro，只从看过的选，内存比上一台大"
    paths = []

    async def extract(_previous, text, _history, _settings):
        assert text == message
        return PurchaseSpecPatch.model_validate({
            "category": {"value": "笔记本电脑"},
            "category_schema": {"mock": True, "category_id": "laptop", "attributes": [
                {"key": "ram_size", "label": "运行内存", "type": "number", "unit": "GB", "aliases": []},
            ]},
            "budget": {"max_price": 8000},
            "use_cases": [{"value": {"scenario": "写代码"}}],
            "requirements": [{
                "value": {"attribute": "product_model", "value": "轻行 14 Pro"},
                "constraint": "hard",
            }],
            "recommendation_requirements": {
                "candidate_scope": {"kind": "recently_viewed", "evidence": "只从看过的选"},
                "ram_size": {"kind": "previous_purchase", "evidence": "内存比上一台大"},
            },
        })

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        paths.append(path)
        if path.endswith("/orders"):
            return httpx.Response(200, json=[{
                "order_id": "last", "category_id": "laptop", "configuration": {"ram_size": 16},
            }])
        if path.endswith("/browsing-history"):
            if paths.count(path) == 1:
                return httpx.Response(503)
            return httpx.Response(200, json=[{"product_id": "A"}, {"product_id": "B"}])
        assert request.url.params.get_list("product_ids") == ["A", "B"]
        assert request.url.params["ram_gt"] == "16"
        assert request.url.params["max_price"] == "8000"
        assert request.url.params["keyword"] == "轻行 14 Pro"
        return httpx.Response(200, json=[
            {"sku": sku, "name": name, "stock": 1, "price": 7499, "attributes": {"ram_size": 32}}
            for sku, name in (("A", "轻行 14 Pro"), ("B", "轻行 14 Pro Max"))
        ])

    @asynccontextmanager
    async def mall_session(_settings, _transport):
        async with httpx.AsyncClient(
            base_url="http://mall", transport=httpx.MockTransport(handle)
        ) as mall:
            yield MallClient(rest=mall)

    async def compare(_settings, _snapshot, candidates):
        assert [item["sku"] for item in candidates] == ["A"]
        return RecommendationResult(sku="A", explanation="内存 32 GB，售价 7499 元。")

    monkeypatch.setattr(router, "extract_spec", extract)
    monkeypatch.setattr(router, "mall_session", mall_session)
    monkeypatch.setattr(recommendation, "mall_session", mall_session)
    monkeypatch.setattr(router, "compare_candidates", compare)
    first = client.post("/api/v1/chat", json={"user_id": "demo_001", "message": message})
    assert first.status_code == 200
    assert "重试" in first.json()["output"]
    session_id = first.json()["conversation_id"]
    url = f"/api/v1/conversations/{session_id}"
    awaiting = client.get(url).json()["recommendation_plans"][0]
    assert awaiting["status"] == "waiting_for_tool"
    assert awaiting["checkpoints"][-1]["passed"] is False
    assert awaiting["context"]["orders"][0]["order_id"] == "last"
    assert awaiting["context"]["browsing_history"] is None
    assert awaiting["context"]["tool_calls"][-1]["error"]
    assert [call.rsplit("/", 1)[-1] for call in paths] == ["orders", "browsing-history"]

    get_conversation_repository.cache_clear()
    continued = client.post("/api/v1/chat", json={"conversation_id": session_id, "message": "重试"})
    assert continued.status_code == 200
    completed = client.get(url).json()["recommendation_plans"][0]
    assert completed["plan_id"] == awaiting["plan_id"]
    assert completed["status"] == "completed"
    assert completed["checkpoints"][-1]["passed"] is True
    assert completed["result"]["sku"] == "A"
    assert [call.rsplit("/", 1)[-1] for call in paths] == [
        "orders", "browsing-history", "browsing-history", "products",
    ]
