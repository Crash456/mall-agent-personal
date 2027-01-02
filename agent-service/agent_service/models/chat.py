from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from agent_service.models.purchase_spec import PurchaseSpecSnapshot
from agent_service.models.recommendation import RecommendationPlan

HISTORY_LIMIT = 20
ShoppingTool = Literal["search_products", "get_product_inventory", "prepare_order"]
MallTransport = Literal["rest", "mcp"]

MessageText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class OrderPreview(BaseModel):
    id: UUID
    sku: str
    name: str
    quantity: int = Field(gt=0)
    unit_price: int = Field(ge=0)
    total: int = Field(ge=0)


class ProductSnapshot(BaseModel):
    sku: str
    name: str
    price: int = Field(ge=0)
    stock: int = Field(ge=0)
    category_id: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ShoppingActivity(BaseModel):
    name: ShoppingTool
    products: list[ProductSnapshot]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: MessageText = Field(max_length=16_000)
    order_preview: OrderPreview | None = Field(default=None, exclude_if=lambda value: value is None)
    shopping_activity: list[ShoppingActivity] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    purchase_spec: PurchaseSpecSnapshot | None = Field(default=None, exclude_if=lambda v: v is None)
    turn_id: UUID | None = Field(default=None, exclude_if=lambda v: v is None)


class ChatRequest(BaseModel):
    message: MessageText = Field(max_length=4_000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=HISTORY_LIMIT)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=64)
    expected_message_count: int | None = Field(default=None, ge=0)
    mall_transport: MallTransport = "rest"
    user_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")] | None = None
    purchase_task_id: str | None = Field(default=None, min_length=1, max_length=64)
    restore_version: int | None = Field(default=None, gt=0)
    turn_id: UUID | None = None


class ChatResponse(BaseModel):
    output: str
    conversation_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    order_preview: OrderPreview | None = Field(default=None, exclude_if=lambda value: value is None)
    shopping_activity: list[ShoppingActivity] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    purchase_spec: PurchaseSpecSnapshot | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ConversationSummary(BaseModel):
    id: str
    title: str
    updated_at: str
    message_count: int
    last_message: str


class ConversationDetail(ConversationSummary):
    messages: list[ChatMessage]
    user_id: str
    recommendation_plans: list[RecommendationPlan] = Field(default_factory=list)
