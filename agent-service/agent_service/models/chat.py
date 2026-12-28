from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

HISTORY_LIMIT = 20

MessageText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: MessageText = Field(max_length=16_000)


class ChatRequest(BaseModel):
    message: MessageText = Field(max_length=4_000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=HISTORY_LIMIT)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=64)
    expected_message_count: int | None = Field(default=None, ge=0)


class ChatResponse(BaseModel):
    output: str
    conversation_id: str


class ConversationSummary(BaseModel):
    id: str
    title: str
    updated_at: str


class ConversationDetail(ConversationSummary):
    messages: list[ChatMessage]
