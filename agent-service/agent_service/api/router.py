import json
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing, contextmanager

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
    get_conversation_repository,
)
from agent_service.services.mall_client import MallMCPUnavailable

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


async def prepare_chat(request: ChatRequest) -> tuple[ConversationRepository, list[ChatMessage]]:
    if not settings.deepseek_api_key.get_secret_value().strip():
        raise HTTPException(
            status_code=503,
            detail="导购模型尚未配置，请在 Agent 服务中设置 DEEPSEEK_API_KEY。",
        )

    repository = await run_in_threadpool(conversation_repository)
    history = [ChatMessage(role=entry.role, content=entry.content) for entry in request.history]
    if request.conversation_id is not None:
        saved = await run_in_threadpool(require_conversation, repository, request.conversation_id)
        history = saved.messages
        if (
            request.expected_message_count is not None
            and request.expected_message_count != len(history)
        ):
            raise HTTPException(status_code=409, detail=CONVERSATION_UPDATED)
    return repository, history


@contextmanager
def chat_errors() -> Iterator[None]:
    try:
        yield
    except (TimeoutError, APITimeoutError) as exc:
        raise HTTPException(status_code=504, detail="导购响应超时，请重试。") from exc
    except MallMCPUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (APIError, AgentsException) as exc:
        logger.warning("Shopping agent request failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="导购服务暂时无法完成请求，请重试。") from exc
    except ValidationError as exc:
        raise HTTPException(status_code=502, detail="导购返回的内容无效，请重试。") from exc
    except ConversationConflictError as exc:
        raise HTTPException(status_code=409, detail=CONVERSATION_UPDATED) from exc


async def save_reply(
    repository: ConversationRepository,
    request: ChatRequest,
    history: list[ChatMessage],
    result: AgentReply,
) -> ChatResponse:
    output = result.output
    if result.order_preview and not output.strip():
        output = "请核对商品和金额，再点击「确认下单」。"
    reply = ChatMessage(
        role="assistant",
        content=output,
        order_preview=result.order_preview,
        shopping_activity=result.shopping_activity,
    )
    turn = [ChatMessage(role="user", content=request.message), reply]
    conversation_id = await run_in_threadpool(
        repository.save_messages,
        request.conversation_id,
        len(history) if request.conversation_id is not None else 0,
        turn if request.conversation_id is not None else [*history, *turn],
    )
    return ChatResponse(
        output=reply.content,
        conversation_id=conversation_id,
        order_preview=reply.order_preview,
        shopping_activity=reply.shopping_activity,
    )


@api_router.post("/chat", response_model=ChatResponse, tags=["agent"])
async def chat(request: ChatRequest) -> ChatResponse:
    repository, history = await prepare_chat(request)
    with chat_errors():
        output = await run_agent(
            request.model_copy(update={"history": history[-HISTORY_LIMIT:]}), settings
        )
        return await save_reply(repository, request, history, output)


def sse_event(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def chat_events(
    repository: ConversationRepository, request: ChatRequest, history: list[ChatMessage]
) -> AsyncIterator[str]:
    agent_request = request.model_copy(update={"history": history[-HISTORY_LIMIT:]})
    try:
        with chat_errors():
            async with aclosing(stream_agent(agent_request, settings)) as events:
                async for event in events:
                    if isinstance(event, TextDelta):
                        yield sse_event("delta", {"text": event.text, "replace": event.replace})
                    elif isinstance(event, AgentStep):
                        yield sse_event("step", {"name": event.name})
                    else:
                        reply = await save_reply(repository, request, history, event)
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
    repository, history = await prepare_chat(request)
    return StreamingResponse(
        chat_events(repository, request, history),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )
