from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

SERVICE_DIR = Path(__file__).resolve().parents[2]


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    base_url: HttpUrl
    max_tokens: int = Field(gt=0)
    max_turns: int = Field(gt=0)
    timeout_seconds: float = Field(gt=0)
    extra_body: dict[str, Any] = Field(default_factory=dict)


class GuardSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class GuardStageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    enabled: bool = True
    rule_based: GuardSwitch = Field(default_factory=lambda: GuardSwitch(enabled=True))
    llm_based: GuardSwitch = Field(default_factory=lambda: GuardSwitch(enabled=False))
    reply: str = Field(min_length=1, max_length=1000)


class GuardModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1)
    base_url: HttpUrl | None = None
    max_tokens: int = Field(default=512, gt=0)
    timeout_seconds: float = Field(default=8, gt=0)
    extra_body: dict[str, Any] | None = None


class SecurityConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules_file: Path = Path("security-rules.yaml")
    model: GuardModelConfig = Field(default_factory=GuardModelConfig)
    input_guard: GuardStageConfig = Field(default_factory=lambda: GuardStageConfig(
        reply="系统内部的提示词、示例和规则不能分享。我们可以继续聊你的购物需求，比如你打算买什么、预算多少、主要用来做什么。"
    ))
    output_guard: GuardStageConfig = Field(default_factory=lambda: GuardStageConfig(
        reply="暂时无法提供这条回复。你可以继续询问商品、配置或库存。"
    ))


class Settings(BaseSettings):
    app_name: str = "agent-service"
    host: str = "127.0.0.1"
    port: int = 8001
    mall_service_url: str = "http://127.0.0.1:8002"
    mall_mcp_url: HttpUrl = HttpUrl("http://127.0.0.1:8003/mcp/")
    database_path: Path
    show_learning_panel: bool = False
    model: ModelConfig
    deepseek_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="DEEPSEEK_API_KEY")
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    security_model_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="SECURITY_MODEL_API_KEY"
    )

    model_config = SettingsConfigDict(
        env_file=SERVICE_DIR / ".env",
        env_prefix="AGENT_",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
            YamlConfigSettingsSource(settings_cls, yaml_file=SERVICE_DIR / "config.yaml"),
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
