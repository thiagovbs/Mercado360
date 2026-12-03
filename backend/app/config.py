"""Configuração da aplicação, lida do ambiente."""

from __future__ import annotations

import os


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "sim"}


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://mercado360:mercado360@localhost:5432/mercado360",
    )
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 1800}

    TOKEN_TTL_DAYS = int(os.environ.get("TOKEN_TTL_DAYS", "90"))
    ALLOW_REGISTRATION = _bool("ALLOW_REGISTRATION", True)
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

    # Limites do endpoint de sincronização.
    SYNC_MAX_OPERATIONS = int(os.environ.get("SYNC_MAX_OPERATIONS", "200"))
    SYNC_PAGE_SIZE = int(os.environ.get("SYNC_PAGE_SIZE", "500"))

    JSON_SORT_KEYS = False


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test-secret"
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:"
    )
    SQLALCHEMY_ENGINE_OPTIONS: dict = {}
