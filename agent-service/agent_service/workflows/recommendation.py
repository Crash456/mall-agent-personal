import asyncio
import json
import re
from decimal import Decimal
from unicodedata import normalize
from uuid import UUID, uuid4

import httpx
from agents import Agent, FunctionTool, ModelSettings, OpenAIChatCompletionsModel, RunConfig, Runner
from agents.tool_context import ToolContext

from agent_service.core.config import SERVICE_DIR, Settings
from agent_service.core.prompts import business_prompt
from agent_service.models.chat import MallTransport
from agent_service.models.purchase_spec import (
    MODEL_REQUIREMENT_NAMES,
    AttributeCondition,
    Budget,
    BudgetPatch,
    BudgetTarget,
    DirectRecommendation,
    PurchaseSpec,
    PurchaseSpecPatch,
    RecommendationBasis,
    RecommendationFollowUp,
    RecommendationInput,
    accepts_attribute,
    apply_spec_patch,
    make_fact,
)
from agent_service.models.recommendation import (
    CandidateRanking,
    FieldCheck,
    PlanChoice,
    PlanContext,
    PlanStep,
    PreparedRecommendation,
    RecommendationPlan,
    RecommendationResult,
    ToolCall,
)
from agent_service.services.agent_runtime import model_client
from agent_service.services.mall_client import (
    MallMCPToolError,
    MallMCPUnavailable,
    mall_session,
    user_history_path,
)
from agent_service.services.spec_extractor import model_json
from agent_service.tools.mall_tools import (
    ShoppingContext,
    get_browsing_history,
    get_user_orders,
    satisfies_hard_constraints,
    search_products,
)

RECOMMENDATION_PROMPT = SERVICE_DIR / "prompts" / "recommendation-result.md"
SEARCH_PROMPT = SERVICE_DIR / "prompts" / "recommendation-search.md"
UNLIMITED_WEIGHT_CLAUSE = re.compile(
    r"(?:^|[，,。；;！？!?\n])\s*"
    r"((?:对\s*)?(?:机身\s*)?重量\s*(?:无所谓|不限|没有?要求)|不限制\s*(?:机身\s*)?重量)"
    r"(?=\s*(?:[，,。；;！？!?\n]|$))"
)
BUDGET_AMOUNT = re.compile(
    r"(?P<budget>(?:我的\s*)?预算\s*(?:(?P<replace>改成|改为|改到|调整到|降到|提高到)|是|为|:)?\s*)?"
    r"(?P<upper>最多|至多|不超过|最高|上限[是为]?)?\s*"
    r"(?P<approx_prefix>大概|大约|约)?\s*(?P<currency>人民币\s*)?"
    r"(?P<amount>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)"
    r"\s*(?P<scale>[kKwW千万])?\s*(?P<unit>元|块钱|块)?"
    r"\s*(?P<within>以内|以下)?\s*(?P<approx_suffix>左右|上下)?\s*吧?\s*[。!]?"
)
AMOUNT_SCALE = {"k": 1000, "千": 1000, "w": 10000, "万": 10000}
KEEP_OTHER_REQUIREMENTS = re.compile(r"[,，]\s*其他(?:要求|条件)不变[。！!]?\s*$")
USE_CASE_REVISION = re.compile(r"不再|不用|不玩|不考虑|取消|改用|只用|仅用|用途不限")
CANCEL_RECOMMENDATION = re.compile(
    r"(?:我\s*)?(?:先不买了|不买了|取消(?:这次|本次)?(?:推荐|选购|采购)|停止推荐)"
    r"(?:[，,、\s]+取消(?:这次|本次)?(?:推荐|选购|采购))?[。！!\s]*"
)
RECOMMEND_REQUEST = re.compile(
    r"推荐|帮我(?:挑|选|找)|给我选|(?:^|[，。])\s*(?:我)?(?:想|要|准备|打算)买|"
    r"(?:^|[，。])\s*(?:我)?(?:想|要|准备|打算)?(?:换台|换个|换一台|改买)"
)
HISTORY_REFERENCE = re.compile(r"参考|参照|借鉴|结合|优先考虑")
HISTORY_SCOPE_LIMIT = re.compile(
    r"(?:只|仅)(?:能|限)?[从在]|仅限|限于|(?:限制|限定)在|只考虑(?:这|我)|"
    r"[从在][^，。；！？,;!?]{0,45}(?:里|中|范围内)\s*(?:来)?(?:选|挑)|"
    r"(?:别|不)(?:考虑|推荐)(?:其他|别的)"
)
QUESTIONS = {
    "category": "你想选购哪类商品？",
    "budget": "你的预算上限是多少元？也可以给一个大致预算。",
    "candidate_scope": "可以提供你想选的商品 ID，或放开候选范围吗？",
    "ram_size": "你希望运行内存至少是多少 GB？",
    "weight": "你对机身重量有什么要求？",
    "battery_life": "标称续航至少需要多少小时？",
    "usb_c_ports": "至少需要几个 USB-C 接口？",
    "use_cases": "这件商品主要用来做什么？",
    "product_model": "你必须选哪个商品型号？可以提供商品全名或 SKU。",
    "condition": "你接受全新、二手还是翻新的商品？",
}
PREFERENCE_FIELD = "shopping_preference"
HARD_REQUIREMENT_WORDS = re.compile(r"必须|至少|不得|不能|只要|不超过|上限|下限|硬性")
LAPTOP_FOLLOW_UPS = {
    "写代码": RecommendationFollowUp(
        question="写代码时，你更看重轻便好带，还是经常跑容器、虚拟机等比较吃配置的任务？",
        reason="区分便携需求和开发负载，便于权衡机身重量、续航和配置",
    ),
    "剪辑": RecommendationFollowUp(
        question="你主要剪普通短视频，还是 4K 多轨素材？",
        reason="素材类型和规模会影响处理器、内存及显卡的选择",
    ),
    "打游戏": RecommendationFollowUp(
        question="你平时主要玩哪些游戏？",
        reason="游戏类型会影响对显卡和性能的判断",
    ),
}


def is_cancellation(message: str) -> bool:
    return CANCEL_RECOMMENDATION.fullmatch(message.strip()) is not None


def requests_recommendation(message: str) -> bool:
    return RECOMMEND_REQUEST.search(message) is not None and not is_cancellation(message)


def laptop_follow_up(
    spec: PurchaseSpec, suggested: RecommendationFollowUp | None = None
) -> RecommendationFollowUp | None:
    confirmed = [fact.value.scenario for fact in spec.use_cases if fact.origin == "confirmed"]
    if len(confirmed) > 1 and any(
        attr.preference and attr.preference.constraint == "hard"
        for attr in spec.attributes.values()
    ):
        return None
    if suggested:
        return suggested
    if (
        spec.requirements or spec.priorities or spec.recommendation_requirements.keys() - {"budget"}
        or any(attribute.preference for attribute in spec.attributes.values())
    ):
        return None
    if len(confirmed) == 1:
        return LAPTOP_FOLLOW_UPS.get(confirmed[0])
    return None


def parse_budget_update(
    message: str, *, awaiting_budget: bool, awaiting_other_number: bool = False
) -> PurchaseSpecPatch | None:
    evidence = message.strip()
    if len(evidence) > 160:
        return None
    amount_text = KEEP_OTHER_REQUIREMENTS.sub("", evidence)
    match = BUDGET_AMOUNT.fullmatch(" ".join(normalize("NFKC", amount_text).split()))
    if not match:
        return None
    if awaiting_other_number and not (match["budget"] or match["currency"] or match["unit"]):
        return None
    approximate = bool(match["approx_prefix"] or match["approx_suffix"])
    upper_bound = bool(match["upper"] or match["within"])
    if (approximate and upper_bound) or not (
        awaiting_budget or match["budget"] or upper_bound or approximate
    ):
        return None

    scale = AMOUNT_SCALE.get((match["scale"] or "").lower(), 1)
    amount = Decimal(match["amount"].replace(",", "")) * scale
    if amount > 1_000_000_000_000:
        return None

    if approximate:
        budget = BudgetPatch(target_price=BudgetTarget(amount=float(amount), approximate=True))
        if match["replace"]:
            budget.max_price = None
    else:
        budget = BudgetPatch(max_price=float(amount))
        if match["budget"]:
            budget.target_price = None
            budget.preferred_range = None
    if match["replace"]:
        budget.min_price = None
    if match["currency"] or match["unit"]:
        budget.currency = "CNY"
    return PurchaseSpecPatch(
        budget=budget,
        recommendation_requirements={
            "budget": RecommendationInput(kind="confirmed", evidence=evidence),
        },
    )


def apply_requirements(
    previous: PurchaseSpec, patch: PurchaseSpecPatch, message: str, source: str
) -> PurchaseSpec:
    requirements = {
        "product_model" if key.casefold() in MODEL_REQUIREMENT_NAMES else key: value
        for key, value in previous.recommendation_requirements.items()
    }
    changes = {
        "product_model" if key.casefold() in MODEL_REQUIREMENT_NAMES else key: value
        for key, value in patch.recommendation_requirements.items()
        if value.evidence in message
    }
    scope = changes.get("candidate_scope")
    if (
        scope and scope.kind == "recently_viewed" and HISTORY_REFERENCE.search(scope.evidence)
        and not HISTORY_SCOPE_LIMIT.search(message)
    ):
        changes.pop("candidate_scope")
    weight = patch.attributes.get("weight")
    if (
        "weight" not in changes
        and (weight is None or weight.origin != "confirmed")
        and (unlimited := UNLIMITED_WEIGHT_CLAUSE.search(message))
    ):
        changes["weight"] = RecommendationInput(kind="unlimited", evidence=unlimited[1])
    if patch.budget and patch.budget.model_fields_set & {
        "min_price", "max_price", "currency", "target_price", "preferred_range"
    }:
        requirements.pop("budget", None)
    if "use_cases" in patch.model_fields_set:
        requirements.pop("use_cases", None)
    if "condition" in patch.model_fields_set:
        requirements.pop("condition", None)
    if patch.category:
        requirements.pop("category", None)
    definitions = previous.attributes
    if "category_schema" in patch.model_fields_set:
        definitions = (
            {item.key: item for item in patch.category_schema.attributes}
            if patch.category_schema else {}
        )
    for name, change in patch.attributes.items():
        definition = definitions.get(name)
        if change is None or (
            definition is not None and change.origin == "confirmed"
            and accepts_attribute(definition, change.value)
        ):
            requirements.pop(name, None)
        elif change.constraint == "hard":
            changes[name] = RecommendationInput(kind="unclear", evidence=message[:160])
    if "requirements" in patch.model_fields_set:
        for name in MODEL_REQUIREMENT_NAMES:
            requirements.pop(name, None)

    # Retain the last usable budget if this turn introduced conflicting bounds.
    if patch.budget:
        budget = patch.budget
        same_currency = not budget.currency or budget.currency == previous.budget.currency
        for field in ("min_price", "max_price"):
            old = getattr(previous.budget, field)
            if field not in budget.model_fields_set and same_currency and old:
                budget = budget.model_copy(update={field: old.value})
        if (
            budget.min_price is not None
            and budget.max_price is not None
            and budget.min_price > budget.max_price
        ):
            changes["budget"] = RecommendationInput(kind="unclear", evidence=message[:160])
            patch = PurchaseSpecPatch.model_validate(
                patch.model_dump(exclude={"budget"}, exclude_unset=True)
            )

    for name, change in changes.items():
        requirements[name] = RecommendationBasis(**change.model_dump(), source_turn=source)

    spec = apply_spec_patch(previous, patch, source)
    if (
        KEEP_OTHER_REQUIREMENTS.search(message)
        and not USE_CASE_REVISION.search(message)
        and spec.category_id == previous.category_id
        and all(fact.value.priority == "secondary" for fact in spec.use_cases)
    ):
        current_scenarios = {fact.value.scenario for fact in spec.use_cases}
        spec.use_cases = [
            *(fact for fact in previous.use_cases if fact.value.scenario not in current_scenarios),
            *spec.use_cases,
        ]
    if spec.category_id != previous.category_id and previous.category_id:
        requirements = {
            key: value
            for key, value in requirements.items()
            if key in ("budget", "category", "candidate_scope") or key in changes
        }
    for name, basis in requirements.items():
        if basis.kind not in ("unlimited", "previous_purchase", "unclear"):
            continue
        if name in spec.attributes:
            spec.attributes[name] = spec.attributes[name].model_copy(update={"preference": None})
        if basis.kind == "unlimited":
            if name == "budget":
                spec.budget = Budget()
            if name == "use_cases":
                spec.use_cases = []
            if name == "condition":
                spec.condition = None
            spec.requirements = [
                fact for fact in spec.requirements
                if fact.value.attribute != name
                and not (
                    name == "product_model"
                    and fact.value.attribute.casefold() in MODEL_REQUIREMENT_NAMES
                )
            ]
    spec.recommendation_requirements = requirements
    spec.candidate_product_ids = None
    return spec


def resolve_business_requirements(spec: PurchaseSpec, context: PlanContext) -> dict[str, object]:
    evidence: dict[str, object] = {}
    if (
        (basis := spec.recommendation_requirements.get("ram_size"))
        and basis.kind == "previous_purchase"
        and spec.category_id
        and context.orders is not None
    ):
        last_order = next(
            (order for order in context.orders if order["category_id"] == spec.category_id), None
        )
        ram = last_order["configuration"].get("ram_size") if last_order else None
        if type(ram) in (float, int) and ram > 0 and "ram_size" in spec.attributes:
            attribute = spec.attributes["ram_size"]
            preference = make_fact(
                AttributeCondition(operator="gt", value=ram),
                basis.source_turn,
                "hard",
                attribute.preference,
                origin="derived",
            )
            spec.attributes["ram_size"] = attribute.model_copy(update={"preference": preference})
            evidence["ram_size"] = {
                "user": basis,
                "order_id": last_order["order_id"],
                "purchased_ram_gb": ram,
            }
    if basis := spec.recommendation_requirements.get("candidate_scope"):
        if basis.kind == "recently_viewed" and context.browsing_history is not None:
            spec.candidate_product_ids = list(
                dict.fromkeys(entry["product_id"] for entry in context.browsing_history)
            )
            evidence["candidate_scope"] = {"user": basis, "source": "browsing_history"}
        elif (
            basis.kind == "confirmed"
            and basis.product_ids
            and all(product_id in basis.evidence for product_id in basis.product_ids)
        ):
            spec.candidate_product_ids = list(dict.fromkeys(basis.product_ids))
    return evidence


def check_spec(
    spec: PurchaseSpec, business_evidence: dict[str, object], *, direct: bool = False
) -> list[FieldCheck]:
    requirements = spec.recommendation_requirements
    checks: dict[str, FieldCheck] = {}

    def evaluate(
        field: str,
        value: object = None,
        evidence: object = None,
        *,
        required: bool = True,
        question: str | None = None,
        skippable: bool = False,
    ) -> None:
        basis = requirements.get(field)
        if basis and basis.kind == "unlimited":
            checks[field] = FieldCheck(
                field=field,
                state="unlimited",
                required=required,
                passed=True,
                evidence=basis,
            )
            return
        if basis and basis.kind == "unclear":
            value = None
        known = value is not None
        skipped = direct and skippable and required and not known and basis is None
        checks[field] = FieldCheck(
            field=field,
            state="confirmed" if known else "pending",
            required=required and not skipped,
            passed=known or not required or skipped,
            skipped=skipped,
            value=value,
            evidence=business_evidence.get(field, basis or evidence),
            question=None
            if known or not required or skipped
            else question or QUESTIONS.get(field, f"能具体说明「{field}」需要满足什么条件吗？"),
        )

    category_required = spec.category is None or spec.category.origin != "confirmed"
    evaluate(
        "category", spec.category_id if not category_required else None, spec.category,
        skippable=spec.category is None,
    )
    budget = spec.budget
    max_price = budget.max_price if budget.max_price and budget.max_price.origin == "confirmed" else None
    target = budget.target_price if budget.target_price and budget.target_price.origin == "confirmed" else None
    interval = budget.preferred_range
    if interval and interval.origin == "inferred":
        interval = None
    min_price = budget.min_price
    if budget.currency != "CNY":
        evaluate("budget", question="你的人民币预算大概多少？")
    elif interval and (
        (max_price and interval.value.min > max_price.value)
        or (min_price and interval.value.max < min_price.value)
    ):
        evaluate("budget", question="首选价位与原预算限制没有重叠，哪个预算条件需要调整？")
    elif target or interval:
        evaluate(
            "budget",
            {
                "target_price": target.value if target else None,
                "preferred_range": interval.value if interval else None,
                "max_price": max_price.value if max_price else None,
            },
            target or interval,
        )
    else:
        evaluate(
            "budget", max_price.value if max_price else None, max_price,
            skippable=budget.max_price is None,
        )
    evaluate(
        "candidate_scope",
        spec.candidate_product_ids or None,
        required="candidate_scope" in requirements,
        question=(
            "商城没有查到最近的浏览记录。你愿意放开范围，还是直接提供想选的商品？"
            if spec.candidate_product_ids == [] else None
        ),
    )
    use_cases = [fact for fact in spec.use_cases if fact.origin == "confirmed"]
    laptop = spec.category_id == "laptop"
    has_use_case = any(not laptop or fact.value.priority == "primary" for fact in use_cases)
    evaluate(
        "use_cases",
        [fact.value for fact in use_cases] if has_use_case else None,
        use_cases or None,
        required=laptop or "use_cases" in requirements,
        skippable=True,
        question=(
            "这台笔记本主要用来做什么？比如办公、写代码、打游戏或剪辑。"
            "如果有偏好的品牌、系列或型号，也可以一起说。"
            if laptop
            else None
        ),
    )
    for name, attribute in spec.attributes.items():
        fact = attribute.preference
        if not (fact or name in requirements or name in ("ram_size", "weight")):
            continue
        hard = fact is not None and fact.constraint == "hard"
        trusted = fact is not None and fact.origin in ("confirmed", "derived")
        evaluate(
            name, fact.value if trusted else None, fact,
            required=hard or name in requirements,
        )
    if spec.condition:
        hard_condition = spec.condition.constraint == "hard"
        evaluate(
            "condition",
            (spec.required_product_condition() if hard_condition else spec.condition.value)
            if spec.condition.origin == "confirmed" else None,
            spec.condition,
            required=hard_condition or "condition" in requirements,
        )
    models = spec.required_models()
    if models or "product_model" in requirements:
        model_names = (
            [fact.value.value for fact in models]
            if models and all(
                fact.origin == "confirmed"
                and isinstance(fact.value.value, str)
                and fact.value.operator in ("eq", "contains")
                for fact in models
            ) else None
        )
        evaluate("product_model", model_names, models or None)
    if tags := spec.required_tags():
        valid_tags = all(
            fact.origin == "confirmed" and fact.value.operator == "eq"
            and isinstance(fact.value.value, str)
            for fact in tags
        )
        evaluate("product_tag", [fact.value.value for fact in tags] if valid_tags else None, tags)
    for name in sorted(requirements.keys() - checks.keys()):
        basis = requirements[name]
        if basis.kind == "confirmed" and not HARD_REQUIREMENT_WORDS.search(basis.evidence):
            # A confirmed workload can inform ranking without being an unresolved constraint.
            continue
        evaluate(name)

    ram_basis = requirements.get("ram_size")
    if (
        ram_basis
        and ram_basis.kind == "previous_purchase"
        and "ram_size" in checks
        and not checks["category"].passed
    ):
        checks["ram_size"].question = None

    if spec.quantity:
        evaluate(
            "quantity",
            spec.quantity.value if spec.quantity.origin == "confirmed" else None,
            spec.quantity,
            required=spec.quantity.constraint == "hard",
        )

    # The mock catalog has no way to verify these hard constraints.
    unsupported = {
        name: fact
        for name, fact in (
            ("保修", spec.warranty),
            ("送达时间", spec.delivery),
        )
        if fact and fact.constraint == "hard" and fact.value
    }
    unsupported.update(
        {
            fact.value.attribute: fact for fact in spec.requirements
            if fact.constraint == "hard"
            and fact.value.attribute.casefold() not in MODEL_REQUIREMENT_NAMES | {"product_tag"}
        }
    )
    for name, fact in unsupported.items():
        if name in checks and checks[name].passed and not checks[name].skipped:
            continue
        evaluate(
            name, evidence=fact, question=f"模拟商城目前无法核验「{name}」，可以放宽这项要求吗？"
        )
    return list(checks.values())


async def call_tool(
    tool: FunctionTool, shopping: ShoppingContext, arguments: str = "{}"
) -> list[dict]:
    context = ToolContext(
        context=shopping,
        tool_name=tool.name,
        tool_call_id=uuid4().hex,
        tool_arguments=arguments,
    )
    payload = await tool.on_invoke_tool(context, arguments)
    return json.loads(payload)


async def search_candidates(settings: Settings, shopping: ShoppingContext) -> list[dict]:
    config = settings.model
    async with model_client(settings) as client, asyncio.timeout(config.timeout_seconds):
        agent = Agent(
            name="SPEC 商品搜索",
            instructions=business_prompt(SEARCH_PROMPT),
            model=OpenAIChatCompletionsModel(model=config.name, openai_client=client),
            model_settings=ModelSettings(
                tool_choice="required",
                parallel_tool_calls=False,
                extra_body={**config.extra_body, "max_tokens": config.max_tokens},
            ),
            tools=[search_products],
            tool_use_behavior="stop_on_first_tool",
        )
        result = await Runner.run(
            agent,
            input=json.dumps(shopping.spec.model_input(), ensure_ascii=False),
            context=shopping,
            max_turns=config.max_turns,
            run_config=RunConfig(tracing_disabled=True),
        )
    plan = shopping.plan
    if not plan or not isinstance(result.final_output, str) or not any(
        call.name == "search_products" and call.turn_id == plan.context.turn_id
        for call in plan.context.tool_calls
    ):
        raise ValueError("Model did not execute the search tool")
    return json.loads(result.final_output)


async def prepare_recommendation(
    previous_plan: RecommendationPlan | None,
    previous: PurchaseSpec,
    patch: PurchaseSpecPatch,
    message: str,
    turn_id: UUID,
    user_id: str,
    session_id: str,
    position: int,
    settings: Settings,
    transport: MallTransport,
    *,
    direct: DirectRecommendation | None = None,
) -> PreparedRecommendation:
    context = PlanContext(user_id=user_id, turn_id=str(turn_id), user_input=message)
    plan = previous_plan or RecommendationPlan(session_id=session_id, context=context)
    plan.status = "executing"
    plan.result = None
    plan.context.turn_id = context.turn_id
    plan.context.user_input = message
    spec = apply_requirements(previous, patch, message, f"{session_id}:{position}")

    lookups = (
        ("ram_size", "previous_purchase", "orders", "orders", get_user_orders, "查找上次购买的同类商品配置"),
        (
            "candidate_scope",
            "recently_viewed",
            "browsing_history",
            "browsing-history",
            get_browsing_history,
            "用户把候选范围限定为最近看过的商品",
        ),
    )
    lookup_failed = False
    for name, kind, context_key, resource, tool, reason in lookups:
        basis = spec.recommendation_requirements.get(name)
        required = basis is not None and basis.kind == kind
        reference = direct is not None and direct.history == context_key
        if not (required or reference) or getattr(plan.context, context_key) is not None:
            continue
        if context_key == "orders" and not spec.category_id and not reference:
            continue
        target_field = name if required else context_key
        plan.choices.append(
            PlanChoice(
                turn_id=context.turn_id,
                target_field=target_field,
                action=tool.name,
                reason=reason if required else "用户要求参考业务历史来推荐",
            )
        )
        try:
            async with mall_session(settings, transport) as mall:
                records = await call_tool(tool, ShoppingContext(mall=mall, plan=plan))
        except (httpx.HTTPError, MallMCPToolError, MallMCPUnavailable, TimeoutError, ValueError):
            lookup_failed |= required
            error = "查询失败，可重试" if required else "参考记录查询失败"
            plan.context.tool_calls.append(
                ToolCall(
                    turn_id=context.turn_id,
                    name=tool.name,
                    path=user_history_path(user_id, resource),
                    arguments={"user_id": user_id},
                    result=[],
                    error=error,
                )
            )
            plan.steps.append(
                PlanStep(
                    turn_id=context.turn_id, action=tool.name, target_field=target_field,
                    status="failed", result={"error": error},
                )
            )
            continue
        setattr(plan.context, context_key, records)
        plan.steps.append(
            PlanStep(
                turn_id=context.turn_id,
                action=tool.name,
                target_field=target_field,
                status="completed",
                result=records,
            )
        )

    checks = check_spec(
        spec, resolve_business_requirements(spec, plan.context), direct=direct is not None
    )
    if "recommendation_follow_up" in patch.model_fields_set:
        plan.follow_up = patch.recommendation_follow_up
    ready = all(check.passed for check in checks)
    follow_up = None
    preference_step = next(
        (step for step in plan.steps if step.target_field == PREFERENCE_FIELD), None
    )
    if preference_step and preference_step.status == "waiting":
        if direct:
            checks.append(FieldCheck(
                field=PREFERENCE_FIELD, state="pending", required=False, passed=True, skipped=True,
            ))
        elif any(
            getattr(previous, name) != getattr(spec, name)
            for name in ("use_cases", "requirements", "priorities", "brands", "attributes", "condition")
        ):
            checks.append(FieldCheck(
                field=PREFERENCE_FIELD, state="confirmed", required=False, passed=True,
                value=message, evidence={"evidence": message},
            ))
    elif (
        not preference_step and not direct and not lookup_failed and ready
        and spec.category_id == "laptop" and any(
            fact.origin == "confirmed" and fact.value.priority == "primary" for fact in spec.use_cases
        )
    ):
        follow_up = laptop_follow_up(spec, plan.follow_up)
        if follow_up:
            checks.append(FieldCheck(
                field=PREFERENCE_FIELD, state="pending", passed=False, question=follow_up.question,
            ))
    if direct or preference_step or ready:
        plan.follow_up = None
    next_question = None if lookup_failed or direct else next(
        (check for check in checks if check.question), None
    )
    for check in checks:
        if check is not next_question:
            check.question = None
    by_field = {check.field: check for check in checks}
    pending = {
        step.target_field: step
        for step in plan.steps
        if step.action == "ask_user" and step.status == "waiting"
    }
    for name, step in pending.items():
        check = by_field.get(name)
        if check and check.skipped:
            step.status = "skipped"
            step.result = {"turn_id": context.turn_id, "reason": "用户要求按已有信息直接推荐"}
        elif check and check.passed and check.state != "pending":
            step.status = "completed"
            step.result = {
                "answer": message,
                "turn_id": context.turn_id,
                "check": check.model_dump(),
            }
        elif not check or check.passed:
            step.status = "superseded"
            step.result = {"turn_id": context.turn_id, "reason": "当前 SPEC 不再要求此字段"}
    for check in checks:
        if check.skipped:
            plan.choices.append(
                PlanChoice(
                    turn_id=context.turn_id,
                    target_field=check.field,
                    action="skip_question",
                    reason="用户要求按已有信息直接推荐",
                )
            )
        if not check.question or check.field in pending:
            continue
        plan.choices.append(
            PlanChoice(
                turn_id=context.turn_id,
                target_field=check.field,
                action="ask_user",
                reason=(
                    follow_up.reason if check.field == PREFERENCE_FIELD and follow_up
                    else "当前 SPEC 缺少足以执行的用户条件"
                ),
            )
        )
        plan.steps.append(
            PlanStep(
                turn_id=context.turn_id,
                action="ask_user",
                target_field=check.field,
                dependencies=[
                    step.step_id
                    for step in plan.steps
                    if step.target_field == check.field
                    and step.action
                    in (
                        "get_user_orders",
                        "get_browsing_history",
                    )
                ],
                result={"question": check.question},
            )
        )
    return PreparedRecommendation(plan, spec, checks, direct)


async def compare_candidates(
    settings: Settings,
    plan: RecommendationPlan,
    candidates: list[dict],
) -> CandidateRanking:
    if not candidates:
        return CandidateRanking(items=[])
    spec = plan.spec.spec
    count = spec.recommendation_count.value if spec.recommendation_count else 1
    search_call = next(
        (call for call in reversed(plan.context.tool_calls)
         if call.name == "search_products" and call.turn_id == plan.context.turn_id),
        None,
    )
    inputs: dict[str, object] = {
        "spec": spec.model_input(),
        "candidates": search_call.result if search_call else candidates,
        "eligible_skus": [item["sku"] for item in candidates],
        "max_recommendations": count,
    }
    checkpoint = plan.checkpoints[-1]
    if checkpoint.direct_recommendation:
        inputs["skipped_fields"] = [check.field for check in checkpoint.checks if check.skipped]
        inputs["history_clues"] = {
            "recently_viewed": [
                entry.get("product_name") for entry in (plan.context.browsing_history or [])[:5]
            ],
            "past_purchases": [
                {"product_name": entry.get("product_name"), "configuration": entry.get("configuration")}
                for entry in (plan.context.orders or [])[:5]
            ],
        }
    config = settings.model
    async with model_client(settings) as client, asyncio.timeout(config.timeout_seconds):
        return CandidateRanking.model_validate_json(
            await model_json(
                client,
                config,
                business_prompt(RECOMMENDATION_PROMPT),
                inputs,
                max(config.max_tokens, min(len(candidates), count) * 350),
            )
        )


def finalize_recommendation(
    spec: PurchaseSpec, ranking: CandidateRanking, candidates: list[dict]
) -> RecommendationResult:
    items = ranking.items
    if not items:
        explanation = "模拟商城里没有找到能确认满足全部硬性条件的商品。"
        if spec.budget.max_price and spec.attributes.get("ram_size"):
            explanation += "你愿意调整预算或内存要求吗？"
        return RecommendationResult(sku=None, explanation=explanation)
    products = {item["sku"]: item for item in candidates}
    ids = [item.sku for item in items]
    count = spec.recommendation_count.value if spec.recommendation_count else 1
    if len(ids) > count or len(ids) != len(set(ids)) or any(
        sku not in products or not satisfies_hard_constraints(products[sku], spec) for sku in ids
    ):
        raise ValueError("Recommendation contains invalid, duplicate or ineligible entries")
    rows = [
        (products[item.sku]["name"], f"¥{products[item.sku]['price']:,}", item.reason, item.tradeoff)
        for item in items
    ]
    output_format = spec.recommendation_format.value if spec.recommendation_format else "paragraphs"
    if output_format == "table":
        table = ["| 商品 | 价格 | 推荐理由 | 主要取舍 |", "| --- | --- | --- | --- |"]
        for row in rows:
            cells = [" ".join(cell.splitlines()).replace("|", r"\|") for cell in row]
            table.append("| " + " | ".join(cells) + " |")
        output = "\n".join(table)
    elif output_format == "list":
        output = "\n".join(
            f"{index}. **{name}**（{price}）{reason} 主要取舍：{tradeoff}"
            for index, (name, price, reason, tradeoff) in enumerate(rows, start=1)
        )
    else:
        output = "\n\n".join(
            f"推荐 **{name}**。售价 {price}。{reason}\n\n主要取舍：{tradeoff}"
            for name, price, reason, tradeoff in rows
        )
    if len(items) < count:
        output += f"\n\n本轮找到 {len(items)} 款可推荐商品。"
    return RecommendationResult(sku=ids[0], explanation=output, items=items)
