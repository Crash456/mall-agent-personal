import json
from uuid import uuid4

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
from agent_service.services.agent_runtime import AgentReply, AgentStep, TextDelta
from agent_service.services.conversation_repository import get_conversation_repository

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
        name="search_products",
        products=[ProductSnapshot(sku="NB-XP14", name="星河 Pro 14", price=8699, stock=28)],
    )

    async def stream_agent(request: ChatRequest, _settings: Settings, _snapshot):
        assert request.message == "想买笔记本"
        assert request.mall_transport == "mcp"
        yield TextDelta(text="我先查一下。", replace=True)
        yield AgentStep(name="search_products")
        repository = router.conversation_repository()
        conversation_id = repository.list_conversations()[0].id
        persisted = repository.get_conversation(conversation_id).messages
        assert len(persisted) == 1
        assert persisted[0].purchase_spec == _snapshot
        yield AgentStep(name="recommend")
        yield TextDelta(text="星河 Pro 14。\n", replace=True)
        yield TextDelta(text="模拟价格 8699 元。", replace=False)
        yield AgentReply("星河 Pro 14。\n模拟价格 8699 元。", shopping_activity=[activity])

    monkeypatch.setattr(router, "stream_agent", stream_agent)
    response = client.post(
        "/api/v1/chat/stream", json={"message": "想买笔记本", "mall_transport": "mcp"}
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = read_events(response.text)
    assert events[0][0] == "spec"
    assert events[1:-1] == [
        ("delta", {"text": "我先查一下。", "replace": True}),
        ("step", {"name": "search_products"}),
        ("step", {"name": "recommend"}),
        ("delta", {"text": "星河 Pro 14。\n", "replace": True}),
        ("delta", {"text": "模拟价格 8699 元。", "replace": False}),
    ]
    event, reply = events[-1]
    assert event == "done"
    assert reply["output"] == "星河 Pro 14。\n模拟价格 8699 元。"
    assert reply["shopping_activity"] == [activity.model_dump()]
    get_conversation_repository.cache_clear()
    detail = client.get(f"/api/v1/conversations/{reply['conversation_id']}").json()
    assert detail["messages"][0]["content"] == "想买笔记本"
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
    response = client.post("/api/v1/chat/stream", json={"message": "想买笔记本"})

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
    retry = {"message": "想买笔记本", "turn_id": accepted["turn_id"]}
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
