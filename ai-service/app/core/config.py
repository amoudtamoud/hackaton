from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.schemas.agent import UserRole
from app.schemas.learning import RankingWeights

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Service configuration, read from environment variables and ai-service/.env."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        # Keep rejected values (possibly secrets) out of startup error messages.
        hide_input_in_errors=True,
    )

    app_name: str = "learning-ai-service"
    app_env: str = "development"
    app_port: int = Field(default=8001, ge=1, le=65535)

    llm_provider: str = "openai_compatible"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_base_url: str = ""
    llm_timeout_seconds: float = Field(default=30, gt=0)
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    llm_max_output_tokens: int = Field(default=800, ge=1)
    # The final answer is longer than a plan.
    synthesis_max_output_tokens: int = Field(default=1800, ge=1)
    # Providers without JSON-schema support can use function_calling instead.
    llm_structured_output_method: Literal["json_schema", "function_calling"] = "json_schema"

    backend_base_url: str = "http://localhost:8080"
    mock_backend: bool = True
    # The AI agent API of the business backend.
    backend_context_path: str = "/api/agent/context"
    backend_api_prefix: str = "/api/agent/compliance"
    backend_analytics_prefix: str = "/api/agent/analytics"
    backend_learning_prefix: str = "/api/agent/learning"
    backend_data_quality_prefix: str = "/api/agent/data-quality"
    backend_timeout_seconds: float = Field(default=10, gt=0)

    max_llm_calls: int = Field(default=2, ge=0)
    max_tool_calls: int = Field(default=4, ge=0)

    # JSON in the environment, such as {"goal_relevance": 50}; omitted weights keep defaults.
    recommendation_weights: RankingWeights = RankingWeights()
    learning_synonyms_file: Path = ENV_FILE.with_name("config") / "learning_synonyms.json"

    # Role of the synthetic user in development, until the backend provides identities.
    dev_user_role: UserRole = UserRole.MANAGER

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
