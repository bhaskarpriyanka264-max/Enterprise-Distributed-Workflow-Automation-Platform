from __future__ import annotations

import os


class Settings:
    """Small environment-backed settings object; no external settings package required."""

    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./workflow_platform.db")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    app_secret_key: str = os.getenv(
        "APP_SECRET_KEY", "local-development-secret-change-before-deployment"
    )
    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "ChangeMe123!")
    access_token_minutes: int = int(os.getenv("ACCESS_TOKEN_MINUTES", "720"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
    execution_stream: str = "workflow:executions"
    execution_group: str = "workflow-workers"


settings = Settings()
