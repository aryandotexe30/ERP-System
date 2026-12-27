from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AppConfig:
    deployment_mode: str = "onprem"  # "onprem" | "saas"
    db_backend: str = "sqlite"       # "sqlite" | "postgres"
    db_path: str = "./data/erp.db"
    database_url: str = ""
    storage_backend: str = "local"   # "local" | "s3"
    storage_dir: str = "./data/storage"
    s3_bucket: str = ""
    s3_region: str = "ap-south-1"
    queue_backend: str = "inprocess"  # "inprocess" | "persistent"
    ai_provider: str = "local"        # "local" | "ollama" | "cloud_llm"
    ai_endpoint: str = ""
    ai_api_key: str = ""
    jwt_secret: str = "dev-erp-jwt-secret-change-in-production"
    license_secret: str = "dev-erp-license-secret-change-in-production"
    host: str = "127.0.0.1"
    port: int = 8080
    default_currency: str = "INR"
    default_country: str = "IN"
    default_language: str = "en"
    enforce_license: bool = False
    license_file: Optional[str] = None
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls, **overrides: object) -> "AppConfig":
        cfg = cls(
            deployment_mode=os.environ.get("DEPLOYMENT_MODE", "onprem").lower(),
            db_backend=os.environ.get("DB_BACKEND", "sqlite").lower(),
            db_path=os.environ.get("DB_PATH", "./data/erp.db"),
            database_url=os.environ.get("DATABASE_URL", ""),
            storage_backend=os.environ.get("STORAGE_BACKEND", "local").lower(),
            storage_dir=os.environ.get("STORAGE_DIR", "./data/storage"),
            s3_bucket=os.environ.get("S3_BUCKET", ""),
            s3_region=os.environ.get("S3_REGION", "ap-south-1"),
            queue_backend=os.environ.get("QUEUE_BACKEND", "inprocess").lower(),
            ai_provider=os.environ.get("AI_PROVIDER", "local").lower(),
            ai_endpoint=os.environ.get("AI_ENDPOINT", ""),
            ai_api_key=os.environ.get("AI_API_KEY", ""),
            jwt_secret=os.environ.get("JWT_SECRET", "dev-erp-jwt-secret-change-in-production"),
            license_secret=os.environ.get("LICENSE_SECRET", "dev-erp-license-secret-change-in-production"),
            host=os.environ.get("HOST", "127.0.0.1"),
            port=int(os.environ.get("PORT", "8080")),
            default_currency=os.environ.get("DEFAULT_CURRENCY", "INR"),
            default_country=os.environ.get("DEFAULT_COUNTRY", "IN"),
            default_language=os.environ.get("DEFAULT_LANGUAGE", "en"),
            enforce_license=os.environ.get("ENFORCE_LICENSE", "false").lower() in ("1", "true", "yes"),
            license_file=os.environ.get("LICENSE_FILE") or None,
        )
        for key, value in overrides.items():
            if value is not None and hasattr(cfg, key):
                setattr(cfg, key, value)
        return cfg

    @property
    def is_saas(self) -> bool:
        return self.deployment_mode == "saas"

    @property
    def is_onprem(self) -> bool:
        return not self.is_saas
