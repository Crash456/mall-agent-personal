import json
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing, contextmanager
from dataclasses import dataclass
from uuid import uuid4

from agents import AgentsException
from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from openai import APIError, APITimeoutError
from pydantic import ValidationError

from agent_service.core.config import SERVICE_DIR, get_settings
from agent_service.models.chat import (
    HISTORY_LIMIT,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    ConversationDetail,
    ConversationSummary,
)
from agent_service.models.purchase_spec import (
    PurchaseSpecPatch,
    PurchaseSpecSnapshot,
    PurchaseTaskDetail,
    PurchaseTaskSummary,
    unchanged_patch_fields,
)
from agent_service.services.agent_runtime import (
    AgentReply,
    AgentStep,
    TextDelta,
    run_agent,
    stream_agent,
)
from agent_service.services.conversation_repository import (
    ConversationConflictError,
    ConversationRepository,
    PurchaseTaskConflictError,
    SavedTurn,
    get_conversation_repository,
)
from agent_service.services.mall_client import MallCatalogUnavailable, MallMCPUnavailable
from agent_service.services.spec_extractor import extract_spec

api_router = APIRouter()
settings = get_settings()
logger = logging.getLogger(__name__)
CONVERSATION_UPDATED = "这条对话已在其他窗口更新，请重新打开后再发送。"


@api_router.get("/health", tags=["system"])
def health_check() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "service": "agent-service",
        "sdk": "openai-agents",
        "model": settings.model.name,
        "configured": bool(settings.deepseek_api_key.get_secret_value().strip()),
    }


def conversation_repository() -> ConversationRepository:
    return get_conversation_repository(SERVICE_DIR / settings.database_path)


def require_conversation(
    repository: ConversationRepository, conversation_id: str
) -> ConversationDetail:
    conversation = repository.get_conversation(conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="找不到这条对话。")
    return conversation


@api_router.get("/conversations", tags=["agent"])
def list_conversations() -> list[ConversationSummary]:
    return conversation_repository().list_conversations()


@api_router.get("/conversations/{conversation_id}", tags=["agent"])
def get_conversation(conversation_id: str) -> ConversationDetail:
    return require_conversation(conversation_repository(), conversation_id)


@api_router.get("/purchase-tasks", tags=["agent"])
def list_purchase_tasks() -> list[PurchaseTaskSummary]:
    return conversation_repository().list_purchase_tasks()


def require_task(repository: ConversationRepository, task_id: str) -> PurchaseTaskDetail:
    task = repository.get_purchase_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="找不到这项采购任务。")
    return task


@api_router.get("/purchase-tasks/{task_id}", tags=["agent"])
def get_purchase_task(task_id: str) -> PurchaseTaskDetail:
    return require_task(conversation_repository(), task_id)


def task_snapshot(task: PurchaseTaskDetail) -> PurchaseSpecSnapshot:
    return PurchaseSpecSnapshot(
        purchase_task_id=task.id, version=task.current_version, spec=task.versions[0].spec
    )


@dataclass(frozen=True)
class PreparedChat:
    repository: ConversationRepository
    turn: SavedTurn
    request: ChatRequest
    replay: ChatMessage | None = None


async def prepare_chat(request: ChatRequest) -> PreparedChat:
    if not settings.deepseek_api_key.get_secret_value().strip():
        raise HTTPException(
            status_code=503,
            detail="导购模型尚未配置，请在 Agent 服务中设置 DEEPSEEK_API_KEY。",
        )

    repository = await run_in_threadpool(conversation_repository)
    saved_turn = (
        await run_in_threadpool(repository.find_turn, request.turn_id) if request.turn_id else None
    )
    if saved_turn and (
        (request.conversation_id and request.conversation_id != saved_turn.conversation_id)
        or request.message != saved_turn.message
    ):
        raise ConversationConflictError(saved_turn.conversation_id)
    conversation_id = saved_turn.conversation_id if saved_turn else request.conversation_id
    history = [ChatMessage(role=entry.role, content=entry.content) for entry in request.history]
    if conversation_id is not None:
        saved = await run_in_threadpool(require_conversation, repository, conversation_id)
        history = saved.messages

    if saved_turn:
        next_message = next(iter(history[saved_turn.position + 1 :]), None)
        if next_message and next_message.role != "assistant":
            raise ConversationConflictError(conversation_id)
        context = request.model_copy(
            update={"history": history[: saved_turn.position][-HISTORY_LIMIT:]}
        )
        return PreparedChat(repository, saved_turn, context, next_message)

    if (
        conversation_id
        and request.expected_message_count is not None
        and request.expected_message_count != len(history)
    ):
        raise ConversationConflictError(conversation_id)

    last_spec = next(
        (item.purchase_spec for item in reversed(history) if item.purchase_spec is not None), None
    )
    task_id = request.purchase_task_id
    if "purchase_task_id" not in request.model_fields_set and last_spec:
        task_id = last_spec.purchase_task_id
    previous = PurchaseSpecSnapshot()
    task = None
    if task_id:
        task = await run_in_threadpool(require_task, repository, task_id)
        previous = task_snapshot(task)
    if request.restore_version is not None:
        restore = (
            next((item for item in task.versions if item.version == request.restore_version), None)
            if task
            else None
        )
        if restore is None:
            raise HTTPException(status_code=404, detail="找不到要恢复的采购版本。")
        extracted = restore.spec
    else:
        extracted = await extract_spec(previous.spec, request.message, history, settings)

    turn_id = request.turn_id or uuid4()
    try:
        turn = await run_in_threadpool(
            repository.save_spec_turn,
            conversation_id,
            history,
            request.message,
            turn_id,
            previous,
            extracted,
        )
    except PurchaseTaskConflictError:
        if not task or not isinstance(extracted, PurchaseSpecPatch):
            raise
        latest = task_snapshot(await run_in_threadpool(require_task, repository, task.id))
        if not unchanged_patch_fields(previous.spec, latest.spec, extracted):
            raise
        turn = await run_in_threadpool(
            repository.save_spec_turn,
            conversation_id,
            history,
            request.message,
            turn_id,
            latest,
            extracted,
        )
    context = request.model_copy(update={"history": history[-HISTORY_LIMIT:]})
    return PreparedChat(repository, turn, context)


@contextmanager
def chat_errors() -> Iterator[None]:
    try:
        yield
    except (TimeoutError, APITimeoutError) as exc:
        raise HTTPException(status_code=504, detail="导购响应超时，请重试。") from exc
    except MallMCPUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MallCatalogUnavailable as exc:
        raise HTTPException(status_code=503, detail="暂时无法读取商城类目属性，请重试。") from exc
    except (APIError, AgentsException) as exc:
        logger.warning("Shopping agent request failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="导购服务暂时无法完成请求，请重试。") from exc
    except ValidationError as exc:
        raise HTTPException(status_code=502, detail="导购返回的内容无效，请重试。") from exc
    except PurchaseTaskConflictError as exc:
        raise HTTPException(
            status_code=409, detail="这项采购需求刚在另一条对话更新，请核对后再发送。"
        ) from exc
    except ConversationConflictError as exc:
        raise HTTPException(status_code=409, detail=CONVERSATION_UPDATED) from exc


def chat_response(turn: SavedTurn, reply: ChatMessage) -> ChatResponse:
    return ChatResponse(
        output=reply.content,
        conversation_id=turn.conversation_id,
        order_preview=reply.order_preview,
        shopping_activity=reply.shopping_activity,
        purchase_spec=turn.purchase_spec,
    )


async def save_reply(chat: PreparedChat, result: AgentReply) -> ChatResponse:
    output = result.output.strip() or (
        "请核对商品和金额，再点击「确认下单」。"
        if result.order_preview
        else "采购需求已记录。你可以继续补充条件或查询商品。"
    )
    reply = ChatMessage(
        role="assistant",
        content=output,
        order_preview=result.order_preview,
        shopping_activity=result.shopping_activity,
    )
    await run_in_threadpool(
        chat.repository.save_messages, chat.turn.conversation_id, chat.turn.position + 1, [reply]
    )
    return chat_response(chat.turn, reply)


@api_router.post("/chat", response_model=ChatResponse, tags=["agent"])
async def chat(request: ChatRequest) -> ChatResponse:
    with chat_errors():
        prepared = await prepare_chat(request)
        if prepared.replay:
            return chat_response(prepared.turn, prepared.replay)
        output = await run_agent(prepared.request, settings, prepared.turn.purchase_spec)
        return await save_reply(prepared, output)


def sse_event(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def chat_events(chat: PreparedChat) -> AsyncIterator[str]:
    try:
        with chat_errors():
            yield sse_event(
                "spec",
                {
                    "conversation_id": chat.turn.conversation_id,
                    "turn_id": str(chat.turn.turn_id),
                    "purchase_spec": chat.turn.purchase_spec.model_dump(mode="json"),
                },
            )
            if chat.replay:
                yield sse_event(
                    "done", chat_response(chat.turn, chat.replay).model_dump(mode="json")
                )
                return
            async with aclosing(
                stream_agent(chat.request, settings, chat.turn.purchase_spec)
            ) as events:
                async for event in events:
                    if isinstance(event, TextDelta):
                        yield sse_event("delta", {"text": event.text, "replace": event.replace})
                    elif isinstance(event, AgentStep):
                        yield sse_event("step", {"name": event.name})
                    else:
                        reply = await save_reply(chat, event)
                        yield sse_event("done", reply.model_dump(mode="json"))
    except HTTPException as exc:
        yield sse_event("error", {"detail": exc.detail, "status": exc.status_code})
    except Exception:
        logger.exception("Shopping agent stream failed")
        yield sse_event("error", {"detail": "导购回复中断，请重试。", "status": 500})


@api_router.post(
    "/chat/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
    tags=["agent"],
)
async def chat_stream(request: ChatRequest) -> StreamingResponse:
    with chat_errors():
        prepared = await prepare_chat(request)
    return StreamingResponse(
        chat_events(prepared),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )
