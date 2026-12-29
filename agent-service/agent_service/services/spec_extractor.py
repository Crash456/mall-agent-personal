import asyncio
import json

from agent_service.core.config import SERVICE_DIR, Settings
from agent_service.models.chat import ChatMessage
from agent_service.models.purchase_spec import PurchaseSpec, PurchaseSpecPatch
from agent_service.services.agent_runtime import model_client

SPEC_PROMPT_PATH = SERVICE_DIR / "prompts" / "purchase-spec.md"


async def extract_spec(
    previous: PurchaseSpec, message: str, history: list[ChatMessage], settings: Settings
) -> PurchaseSpecPatch:
    prompt = SPEC_PROMPT_PATH.read_text(encoding="utf-8")
    inputs = {
        "previous_spec": previous.model_dump(mode="json", exclude_none=True),
        "recent_messages": [{"role": item.role, "content": item.content} for item in history[-6:]],
        "current_user_message": message,
    }
    config = settings.model
    extra_body = {key: value for key, value in config.extra_body.items() if key != "max_tokens"}
    async with model_client(settings) as client, asyncio.timeout(config.timeout_seconds):
        for _ in range(2):
            response = await client.chat.completions.create(
                model=config.name,
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(inputs, ensure_ascii=False)},
                ],
                response_format={"type": "json_object"},
                max_tokens=max(config.max_tokens, 2048),
                extra_body=extra_body,
            )
            content = response.choices[0].message.content if response.choices else None
            if content and content.strip():
                return PurchaseSpecPatch.model_validate_json(content)
    return PurchaseSpecPatch.model_validate_json("")
