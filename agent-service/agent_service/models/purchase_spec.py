from decimal import ROUND_HALF_UP, Decimal
from math import isfinite
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_service.models.catalog import AttributeDefinition, CategoryAttributes


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


ShortText = Annotated[str, Field(min_length=1, max_length=160)]
MODEL_REQUIREMENT_NAMES = frozenset({"product_model", "model", "型号", "商品型号", "产品型号"})
PRODUCT_CONDITIONS = {
    "全新": "全新", "新的": "全新", "新机": "全新",
    "二手": "二手", "二手机": "二手", "翻新": "翻新", "翻新机": "翻新",
}
Money = Annotated[float, Field(ge=0, le=1_000_000_000_000, allow_inf_nan=False, strict=True)]
type SpecList[T] = Annotated[list[T], Field(max_length=12)]
Origin = Literal["confirmed", "inferred", "derived"]
Constraint = Literal["hard", "soft", "unknown"]
RecommendationCount = Annotated[int, Field(gt=0, strict=True)]
RecommendationFormat = Literal["paragraphs", "list", "table"]


class FactInput[T](SpecModel):
    value: T
    origin: Literal["confirmed", "inferred"] = "confirmed"
    constraint: Constraint = "soft"


class Fact[T](SpecModel):
    value: T
    origin: Origin
    constraint: Constraint
    source_turn: str


class PriceRange(SpecModel):
    min: Money
    max: Money

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError("Price range minimum exceeds maximum")
        return self


class BudgetTarget(SpecModel):
    amount: Money
    approximate: bool


class BudgetPatch(SpecModel):
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    target_price: BudgetTarget | None = None
    preferred_range: PriceRange | None = None
    min_price: Money | None = None
    max_price: Money | None = None


class Budget(SpecModel):
    currency: str = "CNY"
    target_price: Fact[Money] | None = None
    preferred_range: Fact[PriceRange] | None = None
    min_price: Fact[Money] | None = None
    max_price: Fact[Money] | None = None

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.min_price and self.max_price and self.min_price.value > self.max_price.value:
            raise ValueError("Minimum budget exceeds maximum budget")
        return self


class UseCase(SpecModel):
    scenario: ShortText
    priority: Literal["primary", "secondary"] = "primary"


class Requirement(SpecModel):
    attribute: ShortText
    operator: Literal["eq", "gte", "lte", "contains"] = "eq"
    value: ShortText | int | float | bool
    unit: ShortText | None = None


AttributeScalar = ShortText | int | float | bool


class AttributeCondition(SpecModel):
    operator: Literal["eq", "gt", "gte", "lt", "lte", "contains", "one_of", "exclude"] = "eq"
    value: AttributeScalar | SpecList[AttributeScalar]


class SpecAttribute(SpecModel):
    label: str
    type: Literal["text", "number", "boolean"]
    unit: str | None = None
    preference: Fact[AttributeCondition] | None = None


class BrandsPatch(SpecModel):
    only: list[ShortText] | None = None
    preferred: list[ShortText] | None = None
    excluded: list[ShortText] | None = None


class Brands(SpecModel):
    only: Fact[list[ShortText]] | None = None
    preferred: Fact[list[ShortText]] | None = None
    excluded: Fact[list[ShortText]] | None = None


class RecommendationInput(SpecModel):
    kind: Literal["unlimited", "previous_purchase", "recently_viewed", "unclear", "confirmed"]
    evidence: ShortText
    product_ids: list[ShortText] | None = None


class RecommendationBasis(RecommendationInput):
    source_turn: str


class DirectRecommendation(SpecModel):
    evidence: ShortText
    history: Literal["orders", "browsing_history"] | None = None


class RecommendationFollowUp(SpecModel):
    question: ShortText
    reason: ShortText


class PurchaseSpecPatch(SpecModel):
    shopping_intent: Literal["recommend", "lookup", "cancel", "other"] = "other"
    recommendation_requested: bool = False
    direct_recommendation: DirectRecommendation | None = None
    recommendation_follow_up: RecommendationFollowUp | None = None
    recommendation_requirements: dict[str, RecommendationInput] = Field(default_factory=dict)
    category: FactInput[ShortText] | None = None
    category_schema: CategoryAttributes | None = None
    attributes: dict[str, FactInput[AttributeCondition] | None] = Field(default_factory=dict)
    budget: BudgetPatch | None = None
    use_cases: SpecList[FactInput[UseCase]] | None = None
    brands: BrandsPatch | None = None
    requirements: SpecList[FactInput[Requirement]] | None = None
    priorities: SpecList[FactInput[ShortText]] | None = None
    recommendation_count: FactInput[RecommendationCount] | None = None
    recommendation_format: FactInput[RecommendationFormat] | None = None
    output_instructions: FactInput[ShortText] | None = None
    quantity: FactInput[Annotated[int, Field(gt=0, strict=True)]] | None = None
    delivery: FactInput[ShortText] | None = None
    condition: FactInput[ShortText] | None = None
    warranty: FactInput[ShortText] | None = None
    urgency: FactInput[ShortText] | None = None


class PurchaseSpec(SpecModel):
    recommendation_requirements: dict[str, RecommendationBasis] = Field(default_factory=dict)
    candidate_product_ids: list[str] | None = None
    category: Fact[ShortText] | None = None
    category_id: str | None = None
    attributes: dict[str, SpecAttribute] = Field(default_factory=dict)
    budget: Budget = Field(default_factory=Budget)
    use_cases: list[Fact[UseCase]] = Field(default_factory=list)
    brands: Brands = Field(default_factory=Brands)
    requirements: list[Fact[Requirement]] = Field(default_factory=list)
    priorities: list[Fact[ShortText]] = Field(default_factory=list)
    recommendation_count: Fact[RecommendationCount] | None = None
    recommendation_format: Fact[RecommendationFormat] | None = None
    output_instructions: Fact[ShortText] | None = None
    quantity: Fact[int] | None = None
    delivery: Fact[ShortText] | None = None
    condition: Fact[ShortText] | None = None
    warranty: Fact[ShortText] | None = None
    urgency: Fact[ShortText] | None = None

    def model_input(self, *, exclude_none: bool = False) -> dict:
        """Keep persistence identifiers out of prompts while preserving procurement facts."""
        def remove_source_turn(data):
            if isinstance(data, dict):
                fields = ("source_turn", "origin", "constraint", "value")
                omit = {"source_turn"} if all(key in data for key in fields) else set()
                return {key: remove_source_turn(value) for key, value in data.items()
                        if key not in omit}
            if isinstance(data, list):
                return [remove_source_turn(value) for value in data]
            return data

        return remove_source_turn(self.model_dump(mode="json", exclude_none=exclude_none))

    def required_product_condition(self) -> str | None:
        if self.condition and self.condition.constraint == "hard":
            return PRODUCT_CONDITIONS.get(self.condition.value)
        return None

    def required_models(self) -> list[Fact[Requirement]]:
        return [
            item for item in self.requirements
            if item.constraint == "hard"
            and item.value.attribute.casefold() in MODEL_REQUIREMENT_NAMES
        ]

    def required_tags(self) -> list[Fact[Requirement]]:
        return [
            item for item in self.requirements
            if item.constraint == "hard" and item.value.attribute == "product_tag"
        ]


class PurchaseSpecSnapshot(SpecModel):
    purchase_task_id: str | None = None
    version: int | None = None
    spec: PurchaseSpec = Field(default_factory=PurchaseSpec)


class PurchaseTaskSummary(SpecModel):
    id: str
    title: str
    current_version: int
    updated_at: str


class PurchaseSpecVersion(SpecModel):
    version: int
    spec: PurchaseSpec
    source_conversation_id: str
    source_message_position: int
    created_at: str


class PurchaseTaskDetail(PurchaseTaskSummary):
    versions: list[PurchaseSpecVersion]


def make_fact[T](
    value: T,
    source_turn: str,
    constraint: Constraint,
    previous: Fact[T] | None = None,
    origin: Origin = "confirmed",
) -> Fact[T]:
    if origin == "inferred" and constraint == "hard":
        constraint = "soft"
    if previous and (previous.value, previous.origin, previous.constraint) == (
        value,
        origin,
        constraint,
    ):
        return previous
    return Fact(value=value, origin=origin, constraint=constraint, source_turn=source_turn)


def apply_budget(previous: Budget, patch: BudgetPatch | None, source: str) -> Budget:
    if patch is None:
        return Budget()
    data = previous.model_dump()
    updates = patch.model_fields_set
    if "currency" in updates:
        currency = patch.currency or "CNY"
        if currency != previous.currency:
            previous = Budget(currency=currency)
            data = previous.model_dump()
    if "target_price" in updates:
        target = patch.target_price
        data["target_price"] = (
            make_fact(target.amount, source, "soft", previous.target_price) if target else None
        )
        if previous.preferred_range and previous.preferred_range.origin == "derived":
            data["preferred_range"] = None
        if target and target.approximate:
            amount = Decimal(str(target.amount))
            lower = (amount * Decimal("0.80")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            upper = (amount * Decimal("1.05")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            data["preferred_range"] = make_fact(
                PriceRange(min=float(lower), max=float(upper)),
                source,
                "soft",
                previous.preferred_range,
                origin="derived",
            )
    if "preferred_range" in updates:
        interval = patch.preferred_range
        data["preferred_range"] = (
            make_fact(interval, source, "soft", previous.preferred_range) if interval else None
        )
    for key in ("min_price", "max_price"):
        if key in updates:
            amount = getattr(patch, key)
            data[key] = (
                make_fact(amount, source, "hard", getattr(previous, key))
                if amount is not None
                else None
            )
    return Budget.model_validate(data)


def apply_spec_patch(previous: PurchaseSpec, patch: PurchaseSpecPatch, source: str) -> PurchaseSpec:
    updated = dict(previous)
    if (
        "category" in patch.model_fields_set
        and previous.category
        and (patch.category is None or previous.category.value != patch.category.value)
    ):
        updated["requirements"] = []
    if "category_schema" in patch.model_fields_set:
        schema = patch.category_schema
        category_id = schema.category_id if schema else None
        stored = previous.attributes if category_id == previous.category_id else {}
        updated["category_id"] = category_id
        updated["attributes"] = (
            {
                definition.key: apply_attribute(
                    definition, stored.get(definition.key), patch.attributes, source
                )
                for definition in schema.attributes
            }
            if schema
            else {}
        )
    for key in patch.model_fields_set:
        if key in (
            "category_schema",
            "attributes",
            "shopping_intent",
            "recommendation_requested",
            "direct_recommendation",
            "recommendation_follow_up",
            "recommendation_requirements",
        ):
            continue
        value = getattr(patch, key)
        old = getattr(previous, key)
        if key == "budget":
            updated[key] = apply_budget(old, value, source)
        elif key == "brands":
            brands = old.model_dump() if value is not None else {}
            if value is not None:
                for name in value.model_fields_set:
                    entries = getattr(value, name)
                    brands[name] = (
                        make_fact(
                            entries,
                            source,
                            "soft" if name == "preferred" else "hard",
                            getattr(old, name),
                        )
                        if entries is not None
                        else None
                    )
            updated[key] = brands
        elif key in ("use_cases", "requirements", "priorities"):
            updated[key] = [
                make_fact(
                    item.value,
                    source,
                    item.constraint,
                    next((fact for fact in old if fact.value == item.value), None),
                    item.origin,
                )
                for item in value or []
            ]
        else:
            updated[key] = (
                make_fact(value.value, source, value.constraint, old, value.origin)
                if value is not None
                else None
            )
    if patch.category_schema:
        mapped_names = {
            name.casefold()
            for definition in patch.category_schema.attributes
            if updated["attributes"][definition.key].preference
            for name in (definition.key, definition.label, *definition.aliases)
        }
        updated["requirements"] = [
            item
            for item in updated["requirements"]
            if item.value.attribute.casefold() not in mapped_names
        ]
    return PurchaseSpec.model_validate(updated)


def accepts_attribute(
    definition: AttributeDefinition | SpecAttribute, condition: AttributeCondition
) -> bool:
    value, operator = condition.value, condition.operator
    if isinstance(value, list):
        if not value or operator not in ("one_of", "exclude"):
            return False
        values = value
    elif operator == "one_of":
        return False
    else:
        values = [value]
    if operator in ("gt", "gte", "lt", "lte") and definition.type != "number":
        return False
    if operator == "contains" and definition.type != "text":
        return False
    if definition.type == "boolean":
        return all(isinstance(item, bool) for item in values)
    if definition.type == "text":
        return all(isinstance(item, str) for item in values)
    return all(
        type(item) in (int, float) and 0 <= item <= 1e12 and isfinite(item) for item in values
    )


def apply_attribute(
    definition: AttributeDefinition,
    stored: SpecAttribute | None,
    changes: dict[str, FactInput[AttributeCondition] | None],
    source: str,
) -> SpecAttribute:
    preference = (
        stored.preference
        if stored and (stored.type, stored.unit) == (definition.type, definition.unit)
        else None
    )
    if definition.key in changes:
        change = changes[definition.key]
        if change is None:
            preference = None
        elif accepts_attribute(definition, change.value):
            preference = make_fact(
                change.value, source, change.constraint, preference, change.origin
            )
    return SpecAttribute(
        label=definition.label, type=definition.type, unit=definition.unit, preference=preference
    )


def unchanged_patch_fields(
    previous: PurchaseSpec, latest: PurchaseSpec, patch: PurchaseSpecPatch
) -> bool:
    for key in patch.model_fields_set:
        if key in (
            "shopping_intent", "recommendation_requested", "direct_recommendation",
            "recommendation_follow_up",
        ):
            continue
        if key == "category_schema":
            if (previous.category_id, previous.category) != (latest.category_id, latest.category):
                return False
            if "category" in patch.model_fields_set and previous.attributes != latest.attributes:
                return False
            continue
        if key == "attributes":
            if any(
                previous.attributes.get(name) != latest.attributes.get(name)
                for name in patch.attributes
            ):
                return False
            continue
        change = getattr(patch, key)
        before, after = getattr(previous, key), getattr(latest, key)
        if (
            isinstance(change, (BudgetPatch, BrandsPatch))
            and "currency" not in change.model_fields_set
        ):
            fields = change.model_fields_set
            if isinstance(change, BudgetPatch):
                fields = fields | {"currency"}
                if "target_price" in fields:
                    fields = fields | {"preferred_range"}
            if any(getattr(before, field) != getattr(after, field) for field in fields):
                return False
        elif before != after:
            return False
    return True
