from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from typing import Dict, Optional

_WEAK_PREFIXES = ("dev-", "change-me", "changeme", "secret", "password", "test-weak")


def _is_weak_secret(value: str) -> bool:
    if not value or len(value.strip()) < 32:
        return True
    low = value.strip().lower()
    return any(low.startswith(p) for p in _WEAK_PREFIXES)


def _load_or_create_onprem_secrets(db_path: str) -> Dict[str, str]:
    """Persist randomly generated cryptographic secrets next to an On-Prem DB with mode 0600."""
    if not db_path or db_path == ":memory:":
        return {
            "jwt_secret": secrets.token_urlsafe(48),
            "license_secret": secrets.token_urlsafe(48),
        }
    base_dir = os.path.dirname(os.path.abspath(db_path)) or "."
    os.makedirs(base_dir, exist_ok=True)
    secret_path = os.path.join(base_dir, ".erp_secrets.json")
    data: Dict[str, str] = {}
    if os.path.isfile(secret_path):
        try:
            with open(secret_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
                if isinstance(loaded, dict):
                    data = {k: str(v) for k, v in loaded.items()}
        except (OSError, ValueError):
            data = {}
    changed = False
    for key in ("jwt_secret", "license_secret"):
        if _is_weak_secret(data.get(key, "")):
            data[key] = secrets.token_urlsafe(48)
            changed = True
    if changed:
        fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        try:
            os.chmod(secret_path, 0o600)
        except OSError:
            pass
    return data


@dataclass
class AppConfig:
    deployment_mode: str = "onprem"  # "onprem" | "saas"
    db_backend: str = "sqlite"       # "sqlite" | "postgres"
    db_path: str = "./data/erp.db"
    database_url: str = ""
    db_schema: str = ""              # PostgreSQL only: an area of its own in a database that another app uses too
    storage_backend: str = "local"   # "local" | "s3"
    storage_dir: str = "./data/storage"
    s3_bucket: str = ""
    s3_region: str = "ap-south-1"
    queue_backend: str = "inprocess"  # "inprocess" | "persistent"
    ai_provider: str = "local"        # "local" | "ollama" | "cloud_llm"
    ai_endpoint: str = ""
    ai_api_key: str = ""
    jwt_secret: str = ""
    license_secret: str = ""
    host: str = "127.0.0.1"
    port: int = 8080
    default_currency: str = "INR"
    default_country: str = "IN"
    default_language: str = "en"
    enforce_license: bool = False
    license_file: Optional[str] = None
    setup_code: str = ""              # asked for before the first company is made; needed where strangers can open the address
    hosted_function: bool = False     # runs per request (Vercel): no disk that lasts, and nothing goes on between requests
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.deployment_mode = (self.deployment_mode or "onprem").lower()
        if self.deployment_mode == "saas":
            if _is_weak_secret(self.jwt_secret):
                raise RuntimeError(
                    "JWT_SECRET must be explicitly set to a strong random secret (>= 32 chars) in SaaS mode."
                )
            if _is_weak_secret(self.license_secret):
                raise RuntimeError(
                    "LICENSE_SECRET must be explicitly set to a strong random secret (>= 32 chars) in SaaS mode."
                )
        else:
            if _is_weak_secret(self.jwt_secret) or _is_weak_secret(self.license_secret):
                generated = _load_or_create_onprem_secrets(self.db_path)
                if _is_weak_secret(self.jwt_secret):
                    self.jwt_secret = generated["jwt_secret"]
                if _is_weak_secret(self.license_secret):
                    self.license_secret = generated["license_secret"]

    @classmethod
    def from_env(cls, **overrides: object) -> "AppConfig":
        kwargs: Dict[str, object] = {
            "deployment_mode": os.environ.get("DEPLOYMENT_MODE", "onprem").lower(),
            "db_backend": os.environ.get("DB_BACKEND", "sqlite").lower(),
            "db_path": os.environ.get("DB_PATH", "./data/erp.db"),
            "database_url": os.environ.get("DATABASE_URL", ""),
            "db_schema": os.environ.get("DB_SCHEMA", ""),
            "storage_backend": os.environ.get("STORAGE_BACKEND", "local").lower(),
            "storage_dir": os.environ.get("STORAGE_DIR", "./data/storage"),
            "s3_bucket": os.environ.get("S3_BUCKET", ""),
            "s3_region": os.environ.get("S3_REGION", "ap-south-1"),
            "queue_backend": os.environ.get("QUEUE_BACKEND", "inprocess").lower(),
            "ai_provider": os.environ.get("AI_PROVIDER", "local").lower(),
            "ai_endpoint": os.environ.get("AI_ENDPOINT", ""),
            "ai_api_key": os.environ.get("AI_API_KEY", ""),
            "jwt_secret": os.environ.get("JWT_SECRET", ""),
            "license_secret": os.environ.get("LICENSE_SECRET", ""),
            "host": os.environ.get("HOST", "127.0.0.1"),
            "port": int(os.environ.get("PORT", "8080")),
            "default_currency": os.environ.get("DEFAULT_CURRENCY", "INR"),
            "default_country": os.environ.get("DEFAULT_COUNTRY", "IN"),
            "default_language": os.environ.get("DEFAULT_LANGUAGE", "en"),
            "enforce_license": os.environ.get("ENFORCE_LICENSE", "false").lower() in ("1", "true", "yes"),
            "license_file": os.environ.get("LICENSE_FILE") or None,
            "setup_code": os.environ.get("SETUP_CODE", "").strip(),
        }
        for key, value in overrides.items():
            if value is not None:
                kwargs[key] = value
        return cls(**kwargs)  # type: ignore[arg-type]

    @property
    def is_saas(self) -> bool:
        return self.deployment_mode == "saas"

    @property
    def is_onprem(self) -> bool:
        return not self.is_saas
