from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str = "sqlite:///./patchpilot.db"
    cors_origins: str = "http://localhost:3000"
    api_rate_limit_per_minute: int = Field(default=60, ge=1)
    max_upload_mb: int = Field(default=25, gt=0)
    max_expanded_mb: int = Field(default=250, gt=0)
    max_files: int = Field(default=5000, gt=0)
    max_path_depth: int = Field(default=20, gt=0)
    max_compression_ratio: int = Field(default=100, gt=0)
    workspace_root: Path = Path("data/workspaces")
    context_max_files: int = Field(default=20, gt=0)
    context_max_file_bytes: int = Field(default=8192, gt=0)
    context_max_total_bytes: int = Field(default=40000, ge=256)
    provider_timeout_seconds: float = Field(default=15, gt=0)
    ai_provider: Literal["mock", "nebius"] = "mock"
    nebius_base_url: str = "https://api.studio.nebius.ai/v1"
    nebius_api_key: SecretStr = SecretStr("")
    nebius_model: str = ""
    ai_timeout_seconds: float = Field(default=90, gt=0)
    ai_max_retries: int = Field(default=2, ge=0, le=2)
    ai_max_output_tokens: int = Field(default=4096, gt=0)
    ai_max_repair_attempts: int = Field(default=3, ge=1, le=3)
    ai_enable_review: bool = True
    ai_mock_mode: bool = False
    patch_max_files: int = Field(default=10, gt=0)
    patch_max_source_file_bytes: int = Field(default=1_048_576, gt=0)
    runner_max_output_bytes: int = Field(default=100_000, gt=0)
    run_timeout_seconds: int = 120
    runner_url: str = "http://localhost:8001"
    runner_image: str = "patchpilot-runner:latest"

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def provider_mode(self) -> Literal["mock", "nebius"]:
        return "mock" if self.ai_mock_mode else self.ai_provider

    @property
    def provider_stage_timeout_seconds(self) -> float:
        if self.provider_mode == "mock":
            return self.provider_timeout_seconds
        retry_delays = 0.0
        for attempt in range(self.ai_max_retries):
            retry_delays += min(0.25 * (2**attempt), 1.0)
        attempt_count = self.ai_max_retries + 1
        provider_requests_per_stage = 2
        return (
            provider_requests_per_stage * (self.ai_timeout_seconds * attempt_count + retry_delays)
            + 1
        )
