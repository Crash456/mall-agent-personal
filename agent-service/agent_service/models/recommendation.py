from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field

from agent_service.models.purchase_spec import (
    DirectRecommendation,
    PurchaseSpec,
    PurchaseSpecSnapshot,
    RecommendationFollowUp,
    SpecModel,
)

PlanTool = Literal["get_user_orders", "get_browsing_history", "search_products"]
PlanAction = PlanTool | Literal["ask_user", "recommend"]


class PlanGoal(SpecModel):
    objective: str = "为用户推荐符合采购需求的在售商品"
    completion_criteria: list[str] = Field(
        default_factory=lambda: [
            "当前 SPEC 通过推荐检查",
            "从商城实际返回的候选中选出符合要求的商品并说明理由，或说明没有符合要求的商品",
        ]
    )


class ToolCall(SpecModel):
    turn_id: str
    name: PlanTool
    path: str
    arguments: dict[str, Any]
    result: list[dict[str, Any]]
    error: str | None = None
    tool_arguments_json: str | None = None
    arguments_corrected: bool = False


class PlanContext(SpecModel):
    user_id: str
    turn_id: str
    user_input: str
    # None means unqueried. A successful empty response is recorded as [].
    orders: list[dict[str, Any]] | None = None
    browsing_history: list[dict[str, Any]] | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)


class PlanChoice(SpecModel):
    turn_id: str
    target_field: str
    action: PlanAction | Literal["skip_question"]
    reason: str


class PlanStep(SpecModel):
    step_id: str = Field(default_factory=lambda: uuid4().hex)
    turn_id: str
    action: PlanAction
    target_field: str
    dependencies: list[str] = Field(default_factory=list)
    status: Literal["waiting", "completed", "superseded", "skipped", "failed"] = "waiting"
    result: Any = None


class FieldCheck(SpecModel):
    field: str
    state: Literal["confirmed", "unlimited", "pending"]
    required: bool = True
    passed: bool
    skipped: bool = False
    value: Any = None
    evidence: Any = None
    question: str | None = None


class PlanCheckpoint(SpecModel):
    checkpoint_id: str = Field(default_factory=lambda: uuid4().hex)
    name: Literal["spec_ready_for_recommendation"] = "spec_ready_for_recommendation"
    turn_id: str
    purchase_task_id: str
    spec_version: int
    checks: list[FieldCheck]
    unmet_requirements: list[str]
    passed: bool
    direct_recommendation: DirectRecommendation | None = None


class RankedProduct(SpecModel):
    sku: str = Field(min_length=1, max_length=160)
    reason: str = Field(min_length=1, max_length=600)
    tradeoff: str = Field(min_length=1, max_length=400)


class CandidateRanking(SpecModel):
    items: list[RankedProduct]


class RecommendationResult(SpecModel):
    sku: str | None
    explanation: str
    items: list[RankedProduct] = Field(default_factory=list)


class RecommendationPlan(SpecModel):
    plan_id: str = Field(default_factory=lambda: uuid4().hex)
    session_id: str = ""
    status: Literal["executing", "waiting_for_user", "waiting_for_tool", "completed", "cancelled"] = (
        "executing"
    )
    goal: PlanGoal = Field(default_factory=PlanGoal)
    spec: PurchaseSpecSnapshot = Field(default_factory=PurchaseSpecSnapshot)
    context: PlanContext
    choices: list[PlanChoice] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=list)
    checkpoints: list[PlanCheckpoint] = Field(default_factory=list)
    follow_up: RecommendationFollowUp | None = None
    corrections: list[None] = Field(default_factory=list, max_length=0)
    result: RecommendationResult | None = None

    def cancel(self, turn_id: str, message: str, reason: str) -> None:
        self.status = "cancelled"
        self.context.turn_id = turn_id
        self.context.user_input = message
        for step in self.steps:
            if step.status == "waiting":
                step.status = "superseded"
                step.result = {"turn_id": turn_id, "reason": reason}

    def ready_to_search(self, snapshot: PurchaseSpecSnapshot) -> bool:
        if not self.checkpoints or self.spec != snapshot:
            return False
        checkpoint = self.checkpoints[-1]
        return (
            self.status == "executing"
            and checkpoint.passed
            and checkpoint.turn_id == self.context.turn_id
            and checkpoint.purchase_task_id == snapshot.purchase_task_id
            and checkpoint.spec_version == snapshot.version
        )


@dataclass
class PreparedRecommendation:
    plan: RecommendationPlan
    spec: PurchaseSpec
    checks: list[FieldCheck]
    direct_recommendation: DirectRecommendation | None = None

    def bind_snapshot(self, snapshot: PurchaseSpecSnapshot) -> RecommendationPlan:
        assert snapshot.spec == self.spec
        assert snapshot.purchase_task_id is not None and snapshot.version is not None
        self.plan.spec = snapshot
        unmet = [check.field for check in self.checks if not check.passed]
        self.plan.checkpoints.append(
            PlanCheckpoint(
                turn_id=self.plan.context.turn_id,
                purchase_task_id=snapshot.purchase_task_id,
                spec_version=snapshot.version,
                checks=self.checks,
                unmet_requirements=unmet,
                passed=not unmet,
                direct_recommendation=self.direct_recommendation,
            )
        )
        failed_lookup = any(
            step.status == "failed"
            and step.turn_id == self.plan.context.turn_id
            and step.target_field in unmet
            for step in self.plan.steps
        )
        if failed_lookup:
            self.plan.status = "waiting_for_tool"
        else:
            self.plan.status = "waiting_for_user" if unmet else "executing"
        return self.plan
