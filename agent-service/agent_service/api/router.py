import json
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing, contextmanager
from dataclasses import dataclass
from uuid import uuid4

import httpx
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
    ProductSnapshot,
    ShoppingActivity,
)
from agent_service.models.purchase_spec import (
    PurchaseSpecPatch,
    PurchaseSpecSnapshot,
    PurchaseTaskDetail,
    PurchaseTaskSummary,
    unchanged_patch_fields,
)
from agent_service.models.recommendation import (
    PlanChoice,
    PlanStep,
    PreparedRecommendation,
    RecommendationPlan,
)
from agent_service.services.agent_runtime import (
    AgentReply,
    AgentStep,
    run_agent,
    stream_agent,
)
from agent_service.services.conversation_repository import (
    DEFAULT_USER_ID,
    ConversationConflictError,
    ConversationRepository,
    PurchaseTaskConflictError,
    SavedTurn,
    get_conversation_repository,
)
from agent_service.services.mall_client import (
    MallCatalogUnavailable,
    MallMCPToolError,
    MallMCPUnavailable,
    mall_session,
)
from agent_service.services.security import ChatGuard
from agent_service.services.spec_extractor import InvalidSpecExtraction, extract_spec
from agent_service.tools.mall_tools import (
    SearchCheckpointRequired,
    ShoppingContext,
)
from agent_service.workflows.recommendation import (
    compare_candidates,
    finalize_recommendation,
    is_cancellation,
    parse_budget_update,
    prepare_recommendation,
    requests_recommendation,
    search_candidates,
)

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
        "show_learning_panel": settings.show_learning_panel,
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


@api_router.get(
    "/conversations/{conversation_id}",
    response_model_exclude={"recommendation_plans": {"__all__": {"follow_up"}}},
    tags=["agent"],
)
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
    guard: ChatGuard
    replay: ChatMessage | None = None
    plan: RecommendationPlan | None = None
    reviewed_question: str | None = None


async def review_plan_question(
    guard: ChatGuard, recommendation: PreparedRecommendation
) -> str | None:
    question = next((check for check in recommendation.checks if check.question), None)
    if question is None:
        return None
    assert question.question is not None
    plan = recommendation.plan
    choice = next(
        (item for item in reversed(plan.choices)
         if item.turn_id == plan.context.turn_id and item.action == "ask_user"
         and item.target_field == question.field),
        None,
    )
    text = f"{question.question}\n{choice.reason}" if choice else question.question
    if safe := await guard.check("output", text):
        # The question is duplicated as a checkpoint field and a waiting Plan step.
        question.question = safe
        for step in plan.steps:
            if (
                step.action == "ask_user" and step.status == "waiting"
                and step.target_field == question.field
            ):
                step.result = {"question": safe}
        if choice:
            choice.reason = "等待用户补充采购需求"
    return question.question


async def prepare_chat(request: ChatRequest) -> PreparedChat | ChatResponse:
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
    saved = None
    user_id = request.user_id or DEFAULT_USER_ID
    if conversation_id is not None:
        saved = await run_in_threadpool(require_conversation, repository, conversation_id)
        history = saved.messages
        if request.user_id is not None and request.user_id != saved.user_id:
            raise ConversationConflictError(conversation_id)
        user_id = saved.user_id

    new_id = uuid4().hex if conversation_id is None else None
    session_id = conversation_id or new_id
    assert session_id is not None
    guard = ChatGuard(settings, uuid4(), session_id)
    prior_messages = history[:saved_turn.position] if saved_turn else history
    if reply := await guard.check("input", request.message, prior_messages):
        return ChatResponse(output=reply)

    if not settings.deepseek_api_key.get_secret_value().strip():
        raise HTTPException(
            status_code=503,
            detail="导购模型尚未配置，请在 Agent 服务中设置 DEEPSEEK_API_KEY。",
        )

    if saved_turn:
        next_message = next(iter(history[saved_turn.position + 1 :]), None)
        if next_message and next_message.role != "assistant":
            raise ConversationConflictError(conversation_id)
        context = request.model_copy(
            update={"history": history[: saved_turn.position][-HISTORY_LIMIT:]}
        )
        plan = next(
            (
                item
                for item in saved.recommendation_plans
                if item.context.turn_id == str(saved_turn.turn_id)
            ),
            None,
        )
        return PreparedChat(repository, saved_turn, context, guard, next_message, plan)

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
    plan = (
        next(
            (item for item in saved.recommendation_plans if item.spec.purchase_task_id == task_id),
            None,
        )
        if saved and task_id
        else None
    )
    checkpoint = plan.checkpoints[-1] if plan and plan.checkpoints else None
    asked_fields = (
        {check.field for check in checkpoint.checks if check.question} if checkpoint else set()
    )
    awaiting_other_number = any(
        name == "quantity"
        or ((attribute := previous.spec.attributes.get(name)) and attribute.type == "number")
        for name in asked_fields
    )
    retrying_lookup = (
        request.restore_version is None and plan is not None and plan.status == "waiting_for_tool"
        and request.message.rstrip("。！!") in ("重试", "继续", "继续推荐", "重试查询")
    )
    if request.restore_version is not None:
        restore = (
            next((item for item in task.versions if item.version == request.restore_version), None)
            if task
            else None
        )
        if restore is None:
            raise HTTPException(status_code=404, detail="找不到要恢复的采购版本。")
        extracted = restore.spec
    elif plan and is_cancellation(request.message):
        extracted = PurchaseSpecPatch(shopping_intent="cancel")
    elif retrying_lookup:
        extracted = PurchaseSpecPatch()
    elif plan and plan.status != "cancelled" and (
        budget_update := parse_budget_update(
            request.message,
            awaiting_budget="budget" in asked_fields and not awaiting_other_number,
            awaiting_other_number=awaiting_other_number,
        )
    ):
        extracted = budget_update
    else:
        extracted = await extract_spec(previous.spec, request.message, history, settings)

    turn_id = request.turn_id or uuid4()
    recommendation = None
    closed_plan = None
    reviewed_question = None
    direct = checkpoint.direct_recommendation if retrying_lookup and checkpoint else None
    # Once in a plan, follow-up requirements and restored versions use the same gated path.
    if isinstance(extracted, PurchaseSpecPatch):
        spec_patch = extracted
        plan_spec = previous.spec
        intent = extracted.shopping_intent
        if extracted.direct_recommendation and extracted.direct_recommendation.evidence in request.message:
            direct = extracted.direct_recommendation
        plan_requested = intent == "recommend" or (
            intent == "other"
            and (
                extracted.recommendation_requested
                or direct is not None
                or bool(extracted.recommendation_requirements)
                or requests_recommendation(request.message)
            )
        )
        plan_update = bool(
            extracted.model_fields_set - {
                "category_schema", "recommendation_requested", "direct_recommendation",
                "shopping_intent", "recommendation_follow_up",
            }
        )
        switching_category = bool(
            previous.spec.category
            and extracted.category
            and extracted.category.value != previous.spec.category.value
        )
    else:
        spec_patch = PurchaseSpecPatch(recommendation_follow_up=None)
        plan_spec = extracted
        intent = "other"
        plan_requested = bool(plan or extracted.recommendation_requirements)
        plan_update = True
        switching_category = False

    if intent == "cancel":
        if plan:
            plan.cancel(str(turn_id), request.message, "用户取消了这次推荐")
            closed_plan = plan
        extracted = previous.spec
    elif intent == "lookup":
        extracted = previous.spec
    elif plan_requested or (
        plan and plan.status != "cancelled" and (plan.status != "completed" or plan_update)
    ):
        if switching_category or (plan and plan.status == "cancelled"):
            if plan and plan.status not in ("cancelled", "completed"):
                plan.cancel(str(turn_id), request.message, "用户改为选购另一类商品")
                closed_plan = plan
            previous = PurchaseSpecSnapshot()
            if request.restore_version is None:
                plan_spec = previous.spec
            plan = None
        recommendation = await prepare_recommendation(
            plan,
            plan_spec,
            spec_patch,
            request.message,
            turn_id,
            user_id,
            session_id,
            len(history),
            settings,
            request.mall_transport,
            direct=direct,
        )
        reviewed_question = await review_plan_question(guard, recommendation)
        extracted = recommendation.spec

    try:
        turn = await run_in_threadpool(
            repository.save_spec_turn,
            conversation_id,
            history,
            request.message,
            turn_id,
            previous,
            extracted,
            recommendation,
            new_id,
            user_id,
            closed_plan,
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
            recommendation,
            new_id,
            user_id,
            closed_plan,
        )
    context = request.model_copy(update={"history": history[-HISTORY_LIMIT:]})
    return PreparedChat(
        repository, turn, context, guard, plan=recommendation.plan if recommendation else closed_plan,
        reviewed_question=reviewed_question,
    )


@contextmanager
def chat_errors() -> Iterator[None]:
    try:
        yield
    except (TimeoutError, APITimeoutError) as exc:
        raise HTTPException(status_code=504, detail="导购响应超时，请重试。") from exc
    except MallMCPUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (httpx.HTTPError, MallMCPToolError) as exc:
        raise HTTPException(status_code=502, detail="模拟商城查询失败，请重试。") from exc
    except SearchCheckpointRequired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MallCatalogUnavailable as exc:
        raise HTTPException(status_code=503, detail="暂时无法读取商城类目属性，请重试。") from exc
    except InvalidSpecExtraction as exc:
        raise HTTPException(status_code=502, detail="暂时无法整理采购需求，请重试。") from exc
    except (APIError, AgentsException) as exc:
        logger.warning("Shopping agent request failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="导购服务暂时无法完成请求，请重试。") from exc
    except ValidationError as exc:
        errors = sorted({error["type"] for error in exc.errors(include_input=False)})
        logger.warning("Shopping agent validation failed: %s", errors)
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


async def save_reply(chat: PreparedChat, result: AgentReply) -> tuple[ChatResponse, bool]:
    output = result.output.strip() or (
        "请核对商品和金额，再点击「确认下单」。"
        if result.order_preview
        else "采购需求已记录。你可以继续补充条件或查询商品。"
    )
    safe_reply = None if output == chat.reviewed_question else await chat.guard.check("output", output)
    reply = (
        ChatMessage(role="assistant", content=safe_reply)
        if safe_reply
        else ChatMessage(
            role="assistant",
            content=output,
            order_preview=result.order_preview,
            shopping_activity=result.shopping_activity,
        )
    )
    await run_in_threadpool(
        chat.repository.save_messages,
        chat.turn.conversation_id,
        chat.turn.position + 1,
        [reply],
        # A recommendation's free text also lives in Plan.result and the recommend step.
        chat.plan if safe_reply is None else None,
    )
    return chat_response(chat.turn, reply), safe_reply is None


async def replay_reply(chat: PreparedChat) -> ChatResponse:
    assert chat.replay is not None
    if reply := await chat.guard.check("output", chat.replay.content):
        return ChatResponse(output=reply)
    return chat_response(chat.turn, chat.replay)


@api_router.post("/chat", tags=["agent"])
async def chat(request: ChatRequest) -> ChatResponse:
    with chat_errors():
        prepared = await prepare_chat(request)
        if isinstance(prepared, ChatResponse):
            return prepared
        if prepared.replay:
            return await replay_reply(prepared)
        if prepared.plan:
            async with aclosing(recommendation_events(prepared)) as events:
                async for event in events:
                    if isinstance(event, AgentReply):
                        return (await save_reply(prepared, event))[0]
            raise RuntimeError("Recommendation did not produce a reply")
        output = await run_agent(prepared.request, settings, prepared.turn.purchase_spec)
        return (await save_reply(prepared, output))[0]


def sse_event(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def plan_event(plan: RecommendationPlan) -> str:
    return sse_event("plan", {"plan": plan.model_dump(mode="json", exclude={"follow_up"})})


async def recommendation_events(chat: PreparedChat) -> AsyncIterator[AgentStep | AgentReply]:
    plan = chat.plan
    assert plan is not None
    if plan.status == "cancelled":
        yield AgentReply("已取消这次推荐。重新选购时，可以告诉我想买什么。")
        return
    turn_id = plan.context.turn_id
    for call in plan.context.tool_calls:
        if call.turn_id == turn_id and call.name != "search_products":
            yield AgentStep(name=call.name)
    if plan.status == "waiting_for_tool":
        yield AgentReply("暂时无法读取部分商城记录，已保存查询进度。回复「重试」可以继续。")
        return
    checkpoint = plan.checkpoints[-1]
    if not checkpoint.passed:
        if checkpoint.direct_recommendation:
            yield AgentReply("按现有信息还无法核实你指定的条件，暂时无法给出符合这些条件的推荐。")
            return
        questions = dict.fromkeys(check.question for check in checkpoint.checks if check.question)
        yield AgentReply("\n".join(questions))
        return

    snapshot = chat.turn.purchase_spec
    if not plan.ready_to_search(snapshot):
        raise SearchCheckpointRequired("当前 SPEC 尚未通过推荐检查。")
    task = await run_in_threadpool(require_task, chat.repository, checkpoint.purchase_task_id)
    if task.current_version != snapshot.version:
        raise PurchaseTaskConflictError(task.id)
    search = next(
        (
            step
            for step in plan.steps
            if step.turn_id == turn_id and step.action == "search_products"
        ),
        None,
    )
    if search is None:
        yield AgentStep(name="search_products")
        async with mall_session(settings, chat.request.mall_transport) as mall:
            try:
                products = await search_candidates(
                    settings,
                    ShoppingContext(mall=mall, spec=snapshot.spec, plan=plan, snapshot=snapshot),
                )
            except ValueError as exc:
                raise HTTPException(status_code=502, detail="商品搜索参数无效，请重试。") from exc
        search = PlanStep(
            turn_id=turn_id,
            action="search_products",
            target_field="candidates",
            dependencies=[
                step.step_id
                for step in plan.steps
                if step.status == "completed"
                and step.action in ("get_user_orders", "get_browsing_history", "ask_user")
            ],
            status="completed",
            result={"checkpoint_id": checkpoint.checkpoint_id, "products": products},
        )
        plan.choices.append(
            PlanChoice(
                turn_id=turn_id,
                action="search_products",
                target_field="candidates",
                reason="当前 SPEC 已通过推荐检查，执行模型生成并经校验的搜索参数",
            )
        )
        plan.steps.append(search)
        await run_in_threadpool(chat.repository.save_search_progress, chat.turn, plan)

    products = search.result["products"]
    if products:
        yield AgentStep(name="recommend")
    try:
        ranking = await compare_candidates(settings, plan, products)
        result = finalize_recommendation(snapshot.spec, ranking, products)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="推荐结果无效，请重试。") from exc
    plan.result = result
    plan.steps.append(
        PlanStep(
            turn_id=turn_id,
            action="recommend",
            target_field="result",
            dependencies=[search.step_id],
            status="completed",
            result=result.model_dump(),
        )
    )
    plan.status = "completed"
    yield AgentReply(
        result.explanation,
        shopping_activity=[
            ShoppingActivity(
                name="search_products",
                products=[ProductSnapshot.model_validate(item) for item in products],
            )
        ],
    )


async def chat_events(chat: PreparedChat | ChatResponse) -> AsyncIterator[str]:
    if isinstance(chat, ChatResponse):
        yield sse_event("notice", chat.model_dump())
        return
    try:
        with chat_errors():
            replay = await replay_reply(chat) if chat.replay else None
            if replay is not None and replay.conversation_id is None:
                yield sse_event("notice", replay.model_dump())
                return
            yield sse_event(
                "spec",
                {
                    "conversation_id": chat.turn.conversation_id,
                    "turn_id": str(chat.turn.turn_id),
                    "purchase_spec": chat.turn.purchase_spec.model_dump(mode="json"),
                },
            )
            plan_waits_for_user = chat.plan is not None and chat.plan.status == "waiting_for_user"
            if chat.plan and (not plan_waits_for_user or chat.reviewed_question or replay):
                yield plan_event(chat.plan)
            if replay is not None:
                yield sse_event("done", replay.model_dump(mode="json"))
                return
            events = (
                recommendation_events(chat)
                if chat.plan
                else stream_agent(chat.request, settings, chat.turn.purchase_spec)
            )
            async with aclosing(events):
                async for event in events:
                    if isinstance(event, AgentStep):
                        if chat.plan and event.name == "recommend":
                            yield plan_event(chat.plan)
                        yield sse_event("step", {"name": event.name})
                    else:
                        reply, passed = await save_reply(chat, event)
                        if passed and chat.plan and (
                            chat.plan.status == "completed"
                            or (plan_waits_for_user and not chat.reviewed_question)
                        ):
                            yield plan_event(chat.plan)
                        yield sse_event("done", reply.model_dump(mode="json"))
    except HTTPException as exc:
        yield sse_event("error", {"detail": exc.detail, "status": exc.status_code})
    except Exception as exc:  # noqa: BLE001
        logger.error("Shopping agent stream failed: %s", type(exc).__name__)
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
