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


class Settings(BaseSettings):
    app_name: str = "agent-service"
    host: str = "127.0.0.1"
    port: int = 8001
    mall_service_url: str = "http://127.0.0.1:8002"
    mall_mcp_url: HttpUrl = HttpUrl("http://127.0.0.1:8003/mcp/")
    database_path: Path
    model: ModelConfig
    deepseek_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="DEEPSEEK_API_KEY")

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
