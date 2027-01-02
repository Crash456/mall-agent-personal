import asyncio
import json

import httpx
import pytest
from openai import AsyncOpenAI

from agent_service.core.config import get_settings
from agent_service.models.purchase_spec import PurchaseSpec, PurchaseSpecPatch, PurchaseSpecSnapshot
from agent_service.models.recommendation import (
    CandidateRanking,
    PlanCheckpoint,
    PlanContext,
    RankedProduct,
    RecommendationPlan,
)
from agent_service.services.mall_client import MallClient
from agent_service.tools.mall_tools import (
    SearchCheckpointRequired,
    ShoppingContext,
    search_products,
)
from agent_service.workflows import recommendation
from agent_service.workflows.recommendation import (
    apply_requirements,
    call_tool,
    check_spec,
    finalize_recommendation,
    parse_budget_update,
)


@pytest.mark.parametrize("message", [
    "我的预算 8k", "预算改成 0.8 万元", "预算降到 8000 元以内，其他要求不变。",
])
def test_direct_budget_revision_replaces_previous_cap(message: str) -> None:
    previous = apply_requirements(
        PurchaseSpec(),
        PurchaseSpecPatch.model_validate({
            "budget": {"max_price": 10000, "target_price": {"amount": 9800, "approximate": True}}
        }),
        "最多 10000 元",
        "session:0",
    )
    patch = parse_budget_update(message, awaiting_budget=False)
    assert patch is not None
    spec = apply_requirements(previous, patch, message, "session:2")
    budget = next(check for check in check_spec(spec, {}) if check.field == "budget")
    assert budget.passed
    assert budget.value == 8000
    assert spec.budget.target_price is None
    assert spec.budget.preferred_range is None
    assert spec.recommendation_requirements["budget"].evidence == message


def test_switching_to_an_approximate_budget_removes_previous_bounds() -> None:
    initial = PurchaseSpecPatch.model_validate({"budget": {"min_price": 6000, "max_price": 8000}})
    previous = apply_requirements(PurchaseSpec(), initial, "6000 到 8000 元", "session:0")
    message = "预算改成 1w 左右"
    patch = parse_budget_update(message, awaiting_budget=False)
    assert patch
    spec = apply_requirements(previous, patch, message, "session:2")
    assert spec.budget.min_price is None
    assert spec.budget.max_price is None
    assert spec.budget.preferred_range.value.model_dump() == {"min": 8000, "max": 10500}


def test_invalid_hard_attribute_remains_a_checkpoint_gap_until_corrected() -> None:
    category = PurchaseSpecPatch.model_validate({
        "category": {"value": "笔记本电脑"},
        "category_schema": {"mock": True, "category_id": "laptop", "attributes": [
            {"key": "ram_size", "label": "运行内存", "type": "number", "unit": "GB", "aliases": []},
        ]},
        "budget": {"max_price": 8000},
        "use_cases": [{"value": {"scenario": "写代码"}}],
    })
    bad = PurchaseSpecPatch.model_validate({
        "attributes": {"ram_size": {"value": {"operator": "gte", "value": "32GB"}, "constraint": "hard"}},
    })
    good = PurchaseSpecPatch.model_validate({
        "category_schema": category.category_schema,
        "attributes": {"ram_size": {"value": {"operator": "gte", "value": 32}, "constraint": "hard"}},
    })
    before = apply_requirements(PurchaseSpec(), category, "买台笔记本写代码，最多8000元", "session:0")
    pending = apply_requirements(before, bad, "至少 32 GB 内存", "session:2")
    assert [item.field for item in check_spec(pending, {}) if not item.passed] == ["ram_size"]
    assert [item.field for item in check_spec(pending, {}, direct=True) if not item.passed] == ["ram_size"]
    assert pending.recommendation_requirements["ram_size"].evidence == "至少 32 GB 内存"
    confirmed = apply_requirements(pending, good, "内存至少 32 GB", "session:4")
    assert all(item.passed for item in check_spec(confirmed, {}))
    assert confirmed.attributes["ram_size"].preference.value.value == 32


def test_direct_checkpoint_leaves_unknown_values_pending_and_keeps_explicit_scope() -> None:
    message = "只从我看过的商品里选，不用再问了"
    patch = PurchaseSpecPatch.model_validate({
        "recommendation_requirements": {
            "candidate_scope": {"kind": "recently_viewed", "evidence": "只从我看过的商品里选"},
        },
    })
    spec = apply_requirements(PurchaseSpec(), patch, message, "session:0")
    checks = check_spec(spec, {}, direct=True)

    assert [check.field for check in checks if not check.passed] == ["candidate_scope"]
    skipped = [check for check in checks if check.skipped]
    assert [check.field for check in skipped] == ["category", "budget"]
    assert all(check.state == "pending" and check.value is None and check.question is None for check in skipped)
    assert spec.category is None and spec.budget.max_price is None


@pytest.mark.parametrize("message", ["10000", "10K", "1 万元", "10,000 元"])
def test_standalone_budget_amount_uses_pending_budget_context(message: str) -> None:
    accepted = parse_budget_update(message, awaiting_budget=True)
    assert accepted is not None and accepted.budget is not None
    assert accepted.budget.max_price == 10000
    assert parse_budget_update(message, awaiting_budget=False) is None


def test_number_reply_to_an_attribute_question_is_not_a_budget() -> None:
    assert parse_budget_update("最多 3", awaiting_budget=False, awaiting_other_number=True) is None
    assert parse_budget_update("最多 9000 元", awaiting_budget=False, awaiting_other_number=True)


@pytest.mark.parametrize(
    ("message", "target", "lower", "upper"),
    [("9500左右", 9500, 7600, 9975), ("9000左右", 9000, 7200, 9450), ("预算约8k", 8000, 6400, 8400)],
)
def test_approximate_budget_passes_as_a_preference(message, target, lower, upper) -> None:
    patch = parse_budget_update(message, awaiting_budget=False)
    assert patch is not None
    spec = apply_requirements(PurchaseSpec(), patch, message, "session:2")
    budget = next(check for check in check_spec(spec, {}) if check.field == "budget")
    assert budget.passed
    assert budget.model_dump()["value"] == {
        "target_price": target,
        "preferred_range": {"min": lower, "max": upper},
        "max_price": None,
    }
    assert spec.budget.max_price is None


@pytest.mark.parametrize("message", ["最多 8k 左右", "预算 7k 到 8k", "预算再加一点"])
def test_budget_normalization_leaves_non_exact_amounts_to_extractor(message: str) -> None:
    assert parse_budget_update(message, awaiting_budget=True) is None


def test_explicit_unlimited_weight_survives_an_extraction_omission() -> None:
    spec = apply_requirements(
        PurchaseSpec(), PurchaseSpecPatch(), "主要用来写代码，机身重量无所谓。", "session:0"
    )
    resumed = apply_requirements(spec, PurchaseSpecPatch(), "最多 8000 元。", "session:2")
    weight = next(check for check in check_spec(resumed, {}) if check.field == "weight")
    assert weight.state == "unlimited"
    assert weight.passed
    assert resumed.recommendation_requirements["weight"].evidence == "机身重量无所谓"

    unknown = apply_requirements(
        PurchaseSpec(), PurchaseSpecPatch(), "主要用来写代码，重量不能太重。", "session:0"
    )
    assert "weight" not in unknown.recommendation_requirements


def test_laptop_checkpoint_needs_confirmed_primary_use_or_explicit_unlimited() -> None:
    laptop = PurchaseSpec(category_id="laptop")
    patch = PurchaseSpecPatch.model_validate({
        "use_cases": [
            {"value": {"scenario": "办公"}, "origin": "inferred"},
            {"value": {"scenario": "游戏", "priority": "secondary"}},
        ],
    })
    spec = apply_requirements(laptop, patch, "偶尔玩游戏", "session:0")
    check = next(item for item in check_spec(spec, {}) if item.field == "use_cases")
    assert not check.passed
    assert check.state == "pending"

    unlimited = PurchaseSpecPatch.model_validate({
        "recommendation_requirements": {"use_cases": {"kind": "unlimited", "evidence": "用途不限"}},
    })
    spec = apply_requirements(spec, unlimited, "用途不限", "session:2")
    check = next(item for item in check_spec(spec, {}) if item.field == "use_cases")
    assert check.passed
    assert check.state == "unlimited"
    assert spec.use_cases == []

    explicit = PurchaseSpecPatch.model_validate({"use_cases": [{"value": {"scenario": "写代码"}}]})
    spec = apply_requirements(spec, explicit, "主要写代码", "session:4")
    check = next(item for item in check_spec(spec, {}) if item.field == "use_cases")
    assert check.passed
    assert check.state == "confirmed"
    assert "use_cases" not in spec.recommendation_requirements


def test_search_rejects_missing_failed_and_stale_checkpoints_before_http() -> None:
    requests: list[httpx.Request] = []

    def mall(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    async def run() -> None:
        snapshot = PurchaseSpecSnapshot(purchase_task_id="task", version=2)
        plan = RecommendationPlan(
            session_id="session",
            spec=snapshot,
            context=PlanContext(user_id="user", turn_id="turn", user_input="最多 8000 元"),
        )
        async with httpx.AsyncClient(
            base_url="http://mall", transport=httpx.MockTransport(mall)
        ) as client:
            with pytest.raises(SearchCheckpointRequired):
                await call_tool(search_products, ShoppingContext(mall=MallClient(rest=client)))
            shopping = ShoppingContext(
                mall=MallClient(rest=client),
                plan=plan,
                snapshot=snapshot,
                spec=snapshot.spec,
            )
            with pytest.raises(SearchCheckpointRequired):
                await call_tool(search_products, shopping)
            plan.checkpoints.append(
                PlanCheckpoint(
                    turn_id="turn",
                    purchase_task_id="task",
                    spec_version=2,
                    checks=[],
                    unmet_requirements=["budget"],
                    passed=False,
                )
            )
            with pytest.raises(SearchCheckpointRequired):
                await call_tool(search_products, shopping)
            plan.checkpoints[-1] = plan.checkpoints[-1].model_copy(
                update={"spec_version": 1, "passed": True, "unmet_requirements": []}
            )
            with pytest.raises(SearchCheckpointRequired):
                await call_tool(search_products, shopping)
            assert requests == []
            plan.checkpoints[-1].spec_version = 2
            assert await call_tool(search_products, shopping) == []
            assert [request.url.path for request in requests] == ["/api/v1/products"]

    asyncio.run(run())


@pytest.mark.parametrize("screen_constraint", ["hard", "soft"])
def test_model_tool_arguments_are_recorded_and_corrected_before_mall_http(
    monkeypatch, screen_constraint,
) -> None:
    spec = apply_requirements(
        PurchaseSpec(),
        PurchaseSpecPatch.model_validate({
            "category": {"value": "笔记本电脑", "constraint": "hard"},
            "category_schema": {"mock": True, "category_id": "laptop", "attributes": [
                {"key": key, "label": label, "type": "number", "unit": unit, "aliases": []}
                for key, label, unit in (
                    ("ram_size", "内存", "GB"), ("weight", "重量", "kg"),
                    ("screen_size", "屏幕尺寸", "英寸"),
                )
            ]},
            "budget": {"max_price": 10000},
            "use_cases": [{"value": {"scenario": "写代码"}}],
            "attributes": {
                "ram_size": {"value": {"operator": "gte", "value": 16}, "constraint": "hard"},
                "weight": {"value": {"operator": "lte", "value": 1.5}, "constraint": "soft"},
                "screen_size": {
                    "value": {"operator": "gte", "value": 16}, "constraint": screen_constraint,
                },
            },
        }),
        "买一台一万元以内写代码的笔记本，至少 16GB，最好不超过 1.5kg，要关注屏幕尺寸",
        "session:0",
    )
    snapshot = PurchaseSpecSnapshot(purchase_task_id="task", version=2, spec=spec)
    plan = RecommendationPlan(
        spec=snapshot,
        context=PlanContext(user_id="user", turn_id="turn", user_input="选笔记本"),
        checkpoints=[PlanCheckpoint(
            turn_id="turn", purchase_task_id="task", spec_version=2, checks=[],
            unmet_requirements=[], passed=True,
        )],
    )
    raw_arguments = json.dumps({
        "max_price": 12000, "max_weight_kg": 1.5, "min_screen_inches": 17, "tags": ["游戏"],
    })
    calls = []
    raw_products = [
        {"sku": sku, "name": sku, "stock": 1, "price": price, "category_id": "laptop",
         "attributes": attributes}
        for sku, price, attributes in (
            ("valid", 9500, {"ram_size": 32, "weight": 2, "screen_size": 16}),
            ("small-screen", 8000, {"ram_size": 32, "screen_size": 14}),
            ("missing-screen", 8000, {"ram_size": 32}),
            ("over-budget", 12000, {"ram_size": 32}),
            ("missing-memory", 7000, {}),
            ("low-memory", 7000, {"ram_size": 8}),
        )
    ]

    def model(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["tool_choice"] == "required"
        assert body["tools"][0]["function"]["name"] == "search_products"
        tool_schema = body["tools"][0]["function"]["parameters"]["properties"]
        assert {"min_memory_gb", "min_screen_inches"} <= tool_schema.keys()
        payload = body["messages"][-1]["content"]
        assert json.loads(payload) == spec.model_input()
        assert "source_turn" not in payload and "session:0" not in payload
        calls.append("model")
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "model": "mock", "created": 0,
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [{
                    "id": "model-call", "type": "function",
                    "function": {"name": "search_products", "arguments": raw_arguments},
                }],
            }}],
        })

    def mall(request: httpx.Request) -> httpx.Response:
        assert calls == ["model"]
        expected = {
            "category_id": "laptop", "catalog_scope": "current", "keyword": "",
            "max_price": "10000", "min_memory_gb": "16",
        }
        if screen_constraint == "hard":
            expected["min_screen_inches"] = "16"
        assert dict(request.url.params) == expected
        calls.append("mall")
        return httpx.Response(200, json=raw_products)

    async def run():
        monkeypatch.setattr(
            recommendation, "model_client",
            lambda _: AsyncOpenAI(
                base_url="http://model/v1", api_key="test",
                http_client=httpx.AsyncClient(transport=httpx.MockTransport(model)),
            ),
        )
        async with httpx.AsyncClient(
            base_url="http://mall", transport=httpx.MockTransport(mall)
        ) as client:
            products = await recommendation.search_candidates(
                get_settings(),
                ShoppingContext(mall=MallClient(rest=client), plan=plan, snapshot=snapshot, spec=spec),
            )
        expected_products = raw_products[:1] if screen_constraint == "hard" else raw_products[:3]
        assert products == expected_products
        [record] = plan.context.tool_calls
        assert record.tool_arguments_json == raw_arguments
        assert record.arguments_corrected
        assert record.arguments["min_memory_gb"] == 16
        assert record.arguments["max_price"] == 10000
        assert record.arguments.get("min_screen_inches") == (
            16 if screen_constraint == "hard" else None
        )
        assert not ({"max_weight_kg", "tags"} & record.arguments.keys())
        assert record.result == raw_products

    asyncio.run(run())


@pytest.mark.parametrize("sku", ["invented", "bad-price", "bad-weight", "missing-memory"])
def test_final_recommendations_fail_closed_on_invalid_products(sku) -> None:
    spec = apply_requirements(
        PurchaseSpec(),
        PurchaseSpecPatch.model_validate({
            "budget": {"max_price": 9000},
            "category_schema": {"mock": True, "category_id": "laptop", "attributes": [
                {"key": key, "label": key, "type": "number", "aliases": []}
                for key in ("ram_size", "weight")
            ]},
            "attributes": {
                "ram_size": {"value": {"operator": "gte", "value": 32}, "constraint": "hard"},
                "weight": {"value": {"operator": "lte", "value": 1.5}, "constraint": "hard"},
            },
        }),
        "预算 9000 元，内存至少 32 GB，重量不超过 1.5 kg",
        "session:0",
    )
    products = [
        {"sku": sku, "name": sku, "category_id": "laptop", "stock": 1,
         "price": price, "attributes": attributes}
        for sku, price, attributes in (
            ("bad-price", 9001, {"ram_size": 32, "weight": 1.5}),
            ("bad-weight", 9000, {"ram_size": 32, "weight": 1.51}),
            ("missing-memory", 9000, {"weight": 1.5}),
        )
    ]
    ranking = CandidateRanking(items=[RankedProduct(sku=sku, reason="理由", tradeoff="取舍")])
    with pytest.raises(ValueError, match="ineligible"):
        finalize_recommendation(spec, ranking, products)


def test_confirmed_workload_can_reach_ranking_without_a_hardware_threshold() -> None:
    spec = apply_requirements(
        PurchaseSpec(),
        PurchaseSpecPatch.model_validate({
            "recommendation_requirements": {
                "容器场景": {"kind": "confirmed", "evidence": "经常同时运行很多容器"},
                "显卡": {"kind": "unclear", "evidence": "必须有合适的显卡"},
            },
        }),
        "经常同时运行很多容器，必须有合适的显卡",
        "session:0",
    )
    checks = {check.field: check for check in check_spec(spec, {})}
    assert "容器场景" in spec.recommendation_requirements
    assert "容器场景" not in checks
    assert not checks["显卡"].passed


def test_additional_travel_use_preserves_existing_uses_when_user_says_keep_them() -> None:
    previous = apply_requirements(
        PurchaseSpec(),
        PurchaseSpecPatch.model_validate({"use_cases": [
            {"value": {"scenario": "写代码", "priority": "primary"}},
            {"value": {"scenario": "偶尔玩游戏", "priority": "secondary"}},
        ]}),
        "主要写代码，偶尔玩游戏",
        "session:0",
    )
    updated = apply_requirements(
        previous,
        PurchaseSpecPatch.model_validate({
            "use_cases": [{"value": {"scenario": "出差", "priority": "secondary"}}],
        }),
        "我经常出差，还是轻便优先，其他要求不变。",
        "session:2",
    )
    assert updated.use_cases[:2] == previous.use_cases
    assert updated.use_cases[-1].value.scenario == "出差"


def test_requested_count_and_table_keep_model_ranking_order() -> None:
    spec = apply_requirements(
        PurchaseSpec(),
        PurchaseSpecPatch.model_validate({
            "recommendation_count": {"value": 2}, "recommendation_format": {"value": "table"},
        }),
        "用表格推荐两款",
        "session:0",
    )
    products = [{"sku": sku, "name": sku, "price": 100, "stock": 1} for sku in ("A", "B")]
    items = [RankedProduct(sku=sku, reason="推荐依据", tradeoff="主要取舍") for sku in ("B", "A")]
    result = finalize_recommendation(spec, CandidateRanking(items=items), products)
    assert result.items == items and result.sku == "B"
    assert result.explanation.splitlines()[2:] == [
        "| B | ¥100 | 推荐依据 | 主要取舍 |", "| A | ¥100 | 推荐依据 | 主要取舍 |",
    ]
