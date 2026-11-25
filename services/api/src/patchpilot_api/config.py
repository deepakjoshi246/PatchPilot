from pathlib import Path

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
    run_timeout_seconds: int = 120
    runner_url: str = "http://localhost:8001"
    runner_image: str = "patchpilot-runner:latest"

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
