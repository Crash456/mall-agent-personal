import asyncio
import json
import logging
from typing import Literal

import httpx
from openai import AsyncOpenAI, InternalServerError
from pydantic import ValidationError

from agent_service.core.config import SERVICE_DIR, ModelConfig, Settings
from agent_service.core.prompts import business_prompt
from agent_service.models.catalog import CatalogCategory
from agent_service.models.chat import ChatMessage
from agent_service.models.purchase_spec import (
    FactInput,
    PurchaseSpec,
    PurchaseSpecPatch,
    ShortText,
    SpecModel,
)
from agent_service.services.agent_runtime import model_client
from agent_service.services.mall_client import MallCatalogUnavailable, mall_session

SPEC_PROMPT_PATH = SERVICE_DIR / "prompts" / "purchase-spec.md"
CATEGORY_PROMPT_PATH = SERVICE_DIR / "prompts" / "purchase-category.md"
logger = logging.getLogger(__name__)


class InvalidSpecExtraction(ValueError):
    pass


class CategoryDecision(SpecModel):
    action: Literal["keep", "choose", "clear"]
    intent: Literal["recommend", "lookup", "cancel", "other"] = "other"
    category_id: ShortText | None = None
    category_name: ShortText | None = None


def match_category(categories: list[CatalogCategory], name: str | None) -> CatalogCategory | None:
    if not name:
        return None
    return next(
        (
            category
            for category in categories
            if name.casefold()
            in {value.casefold() for value in (category.id, category.name, *category.aliases)}
        ),
        None,
    )


async def model_json(
    client: AsyncOpenAI,
    config: ModelConfig,
    prompt: str,
    inputs: dict[str, object],
    max_tokens: int,
) -> str:
    extra_body = {key: value for key, value in config.extra_body.items() if key != "max_tokens"}
    for attempt in range(2):
        try:
            response = await client.chat.completions.create(
                model=config.name,
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(inputs, ensure_ascii=False)},
                ],
                response_format={"type": "json_object"},
                max_tokens=max_tokens,
                extra_body=extra_body,
            )
        except InternalServerError:
            if attempt:
                raise
            continue
        content = response.choices[0].message.content if response.choices else None
        if content and content.strip():
            return content
    return ""


async def extract_json[T: SpecModel](
    schema: type[T],
    client: AsyncOpenAI,
    config: ModelConfig,
    prompt: str,
    inputs: dict[str, object],
    max_tokens: int,
) -> T:
    for attempt in (1, 2):
        content = await model_json(client, config, prompt, inputs, max_tokens)
        try:
            return schema.model_validate_json(content)
        except ValidationError as exc:
            errors = sorted({error["type"] for error in exc.errors(include_input=False)})
            logger.warning(
                "%s output failed validation (attempt %d): %s", schema.__name__, attempt, errors
            )
            if attempt == 2:
                raise InvalidSpecExtraction from exc
        prompt += (
            "\n\n上一份输出未通过结构校验。请根据原始输入重新提取完整的本轮变更，"
            "检查字段名、字段类型和枚举值。数字字段使用 JSON 数字，保留用户明确提出的限制。"
        )
    raise AssertionError("Extraction attempts exhausted")


async def extract_spec(
    previous: PurchaseSpec, message: str, history: list[ChatMessage], settings: Settings
) -> PurchaseSpecPatch:
    recent = [{"role": item.role, "content": item.content} for item in history[-6:]]
    conversation = {"recent_messages": recent, "current_user_message": message}
    config = settings.model
    # Catalog metadata is used by the workflow before the Agent's REST/MCP tools run.
    async with (
        model_client(settings) as client,
        asyncio.timeout(config.timeout_seconds),
        mall_session(settings, "rest") as mall,
    ):
        try:
            categories = await mall.list_categories()
        except (httpx.HTTPError, ValueError) as exc:
            raise MallCatalogUnavailable from exc
        previous_name = previous.category.value if previous.category else None
        existing = match_category(categories, previous.category_id or previous_name)
        decision = await extract_json(
            CategoryDecision,
            client,
            config,
            business_prompt(CATEGORY_PROMPT_PATH),
            {
                **conversation,
                "previous_category": previous_name,
                "catalog": [item.model_dump() for item in categories],
            },
            min(config.max_tokens, 512),
        )
        if decision.intent in ("lookup", "cancel"):
            return PurchaseSpecPatch(shopping_intent=decision.intent)
        category = existing
        category_name = previous_name
        if decision.action == "clear":
            category, category_name = None, None
        elif decision.action == "choose":
            category = match_category(categories, decision.category_id) or match_category(
                categories, decision.category_name
            )
            category_name = category.name if category else decision.category_name
            if category and existing and category.id == existing.id and previous_name:
                category_name = previous_name
            if not category_name:
                category, category_name = existing, previous_name

        try:
            schema = await mall.get_category_attributes(category.id) if category else None
        except (httpx.HTTPError, ValueError) as exc:
            raise MallCatalogUnavailable from exc
        if schema and schema.category_id != category.id:
            raise MallCatalogUnavailable

        category_changed = (category.id if category else None) != (
            existing.id if existing else None
        )
        category_changed |= category is None and category_name != previous_name
        baseline = previous.model_input(exclude_none=True)
        if category_changed and previous.category:
            baseline = PurchaseSpec().model_input(exclude_none=True)
        raw = await extract_json(
            PurchaseSpecPatch,
            client,
            config,
            business_prompt(SPEC_PROMPT_PATH),
            {
                **conversation,
                "previous_spec": baseline,
                "category": category_name,
                "category_changed": category_changed,
                "category_attributes": [item.model_dump() for item in schema.attributes]
                if schema
                else [],
            },
            max(config.max_tokens, 2048),
        )
        updates = {
            key: getattr(raw, key)
            for key in raw.model_fields_set
            if key not in ("category", "category_schema", "shopping_intent")
        }
        updates["category_schema"] = schema
        updates["shopping_intent"] = decision.intent
        updates["recommendation_follow_up"] = raw.recommendation_follow_up
        if category_changed or category_name != previous_name or decision.action == "choose":
            updates["category"] = (
                FactInput(value=category_name, constraint="hard") if category_name else None
            )
        return PurchaseSpecPatch.model_validate(updates)
