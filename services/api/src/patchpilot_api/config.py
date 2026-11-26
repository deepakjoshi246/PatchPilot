from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str = "sqlite:///./patchpilot.db"
    cors_origins: str = "http://localhost:3000"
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
    provider_mode: Literal["mock"] = "mock"
    patch_max_files: int = Field(default=10, gt=0)
    patch_max_source_file_bytes: int = Field(default=1_048_576, gt=0)
    runner_max_output_bytes: int = Field(default=100_000, gt=0)
    run_timeout_seconds: int = 120
    runner_url: str = "http://localhost:8001"
    runner_image: str = "patchpilot-runner:latest"

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
