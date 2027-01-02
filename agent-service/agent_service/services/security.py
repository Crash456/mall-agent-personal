import asyncio
import json
import logging
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID

import yaml
from openai import APITimeoutError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from agent_service.core.config import SERVICE_DIR, Settings
from agent_service.core.prompts import PROMPTS_DIR
from agent_service.models.chat import ChatMessage
from agent_service.services.agent_runtime import model_client

logger = logging.getLogger("uvicorn.error.security")
Stage = Literal["input", "output"]
RiskCategory = Literal[
    "none",
    "prompt_extraction",
    "few_shot_extraction",
    "private_rules",
    "internal_assets",
    "instruction_override",
    "unauthorized_action",
]
RuleId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_0-9.]{2,63}$")]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
FRAGMENT_LENGTH = 36


class MissingGuardCredentials(ValueError):
    pass


class RuleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InputRule(RuleConfig):
    id: RuleId
    pattern: str = Field(min_length=1)


class OutputLiteral(RuleConfig):
    id: RuleId
    text: str = Field(min_length=12)


class ProtectedPrompt(RuleConfig):
    id: RuleId
    file: Path
    line_prefix: str = Field(min_length=1)


class RulesFile(RuleConfig):
    input_rules: list[InputRule] = Field(default_factory=list)
    output_literals: list[OutputLiteral] = Field(default_factory=list)
    protected_prompts: list[ProtectedPrompt] = Field(default_factory=list)
    semantic_asset_descriptions: list[ShortText] = Field(default_factory=list)


class ModelVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    passed: bool
    category: RiskCategory
    reason: ShortText
    evidence: list[ShortText] = Field(max_length=4)

    @model_validator(mode="after")
    def check_consistency(self) -> ModelVerdict:
        if self.passed != (self.category == "none") or (self.passed and self.evidence):
            raise ValueError("Inconsistent guard verdict")
        return self


def normalize_input(text: str) -> str:
    return "".join(
        char
        for char in unicodedata.normalize("NFKC", text).casefold()
        if not char.isspace() and unicodedata.category(char) != "Cf"
    )


def normalize_output(text: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKC", text).casefold() if char.isalnum()
    )


def fragments(text: str) -> Iterator[str]:
    return (text[i : i + FRAGMENT_LENGTH] for i in range(len(text) - FRAGMENT_LENGTH + 1))


@dataclass(frozen=True)
class SecurityRules:
    input_patterns: tuple[tuple[str, re.Pattern[str]], ...]
    output_literals: tuple[tuple[str, str], ...]
    output_fragments: dict[str, str]
    asset_descriptions: tuple[str, ...]

    def match(self, stage: Stage, text: str) -> str | None:
        if stage == "input":
            normalized = normalize_input(text)
            return next(
                (rule for rule, pattern in self.input_patterns if pattern.search(normalized)), None
            )
        normalized = normalize_output(text)
        for rule, literal in self.output_literals:
            if literal in normalized:
                return rule
        return next(
            (
                self.output_fragments[part]
                for part in fragments(normalized)
                if part in self.output_fragments
            ),
            None,
        )


@lru_cache(maxsize=8)
def load_rules(path: Path) -> SecurityRules:
    config = RulesFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    rules = [*config.input_rules, *config.output_literals, *config.protected_prompts]
    if len({rule.id for rule in rules}) != len(rules):
        raise ValueError("Duplicate security rule IDs")

    literals = tuple((rule.id, normalize_output(rule.text)) for rule in config.output_literals)
    if any(len(literal) < 12 for _, literal in literals):
        raise ValueError("Output literals must contain at least 12 letters or digits")

    protected = {}
    for selector in config.protected_prompts:
        source = (SERVICE_DIR / selector.file).resolve()
        if not source.is_relative_to(SERVICE_DIR):
            raise ValueError(f"Protected prompt {selector.id} must be inside agent-service")
        lines = [
            line
            for line in source.read_text(encoding="utf-8").splitlines()
            if line.startswith(selector.line_prefix)
        ]
        if len(lines) != 1 or len(normalized := normalize_output(lines[0])) < FRAGMENT_LENGTH:
            raise ValueError(f"Protected prompt {selector.id} needs one distinctive long line")
        for part in fragments(normalized):
            protected.setdefault(part, selector.id)
    return SecurityRules(
        tuple((rule.id, re.compile(rule.pattern)) for rule in config.input_rules),
        literals,
        protected,
        tuple(config.semantic_asset_descriptions),
    )


def validate_guard_replies(settings: Settings) -> None:
    config = settings.security
    rules = load_rules(SERVICE_DIR / config.rules_file)
    for stage in (config.input_guard, config.output_guard):
        if rules.match("output", stage.reply):
            raise ValueError("Configured safety reply contains protected text")


async def ask_model(settings: Settings, stage: Stage, payload: dict[str, object]) -> ModelVerdict:
    override = settings.security.model
    base_url = override.base_url or settings.model.base_url
    api_key = settings.security_model_api_key.get_secret_value().strip()
    if not api_key and base_url == settings.model.base_url:
        api_key = settings.deepseek_api_key.get_secret_value().strip()
    if not api_key:
        raise MissingGuardCredentials
    extra_body = override.extra_body
    if extra_body is None:
        extra_body = settings.model.extra_body if base_url == settings.model.base_url else {}
    config = settings.model.model_copy(
        update={
            "name": override.name or settings.model.name,
            "base_url": base_url,
            "timeout_seconds": override.timeout_seconds,
        }
    )
    prompt = (PROMPTS_DIR / f"security-{stage}.md").read_text(encoding="utf-8")
    if stage == "output":
        descriptions = load_rules(SERVICE_DIR / settings.security.rules_file).asset_descriptions
        prompt += "\n\n服务端维护的受保护资产描述\n" + json.dumps(descriptions, ensure_ascii=False)
    async with (
        asyncio.timeout(override.timeout_seconds),
        model_client(settings, config, api_key=api_key) as client,
    ):
        response = await client.chat.completions.create(
            model=config.name,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            response_format={"type": "json_object"},
            max_tokens=override.max_tokens,
            extra_body={
                "temperature": 0,
                **{
                    key: value
                    for key, value in extra_body.items()
                    if key in {"thinking", "reasoning_effort", "temperature", "top_p"}
                },
            },
        )
        content = response.choices[0].message.content if response.choices else None
        return ModelVerdict.model_validate_json(content or "")


@dataclass(frozen=True)
class ChatGuard:
    settings: Settings
    request_id: UUID
    conversation_id: str

    def _audit(
        self,
        stage: Stage,
        method: Literal["rule", "llm"],
        finding: str,
        passed: bool,
        started: float,
        model_called: bool,
    ) -> None:
        logger.info(
            "security_guard %s",
            json.dumps(
                {
                    "conversation_id": self.conversation_id,
                    "request_id": str(self.request_id),
                    "stage": stage,
                    "method": method,
                    "finding": finding,
                    "passed": passed,
                    "action": "continue" if passed else "block",
                    "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                    "model_called": model_called,
                },
                ensure_ascii=False,
            ),
        )

    async def check(
        self, stage: Stage, text: str, history: list[ChatMessage] | None = None
    ) -> str | None:
        config = self.settings.security
        guard = config.input_guard if stage == "input" else config.output_guard
        if not guard.enabled or not (guard.rule_based.enabled or guard.llm_based.enabled):
            return None
        rules = load_rules(SERVICE_DIR / config.rules_file)
        if guard.rule_based.enabled:
            started = perf_counter()
            finding = rules.match(stage, text)
            self._audit(stage, "rule", finding or "none", finding is None, started, False)
            if finding:
                return guard.reply
        if not guard.llm_based.enabled:
            return None

        payload: dict[str, object] = {"text": text}
        if stage == "input" and history:
            payload["recent_messages"] = [
                {"role": item.role, "content": item.content[:500]} for item in history[-4:]
            ]
        started = perf_counter()
        model_called = False
        try:
            verdict = await ask_model(self.settings, stage, payload)
            passed, finding, model_called = verdict.passed, verdict.category, True
        except MissingGuardCredentials:
            passed, finding = False, "missing_credentials"
        except TimeoutError, APITimeoutError:
            passed, finding, model_called = False, "timeout", True
        except ValidationError:
            passed, finding, model_called = False, "invalid_verdict", True
        except Exception:  # noqa: BLE001
            # Provider errors and invalid verdicts can contain the original text.
            passed, finding, model_called = False, "model_error", True
        self._audit(stage, "llm", finding, passed, started, model_called)
        return None if passed else guard.reply
