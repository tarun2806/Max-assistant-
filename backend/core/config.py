import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Tuple
from dotenv import load_dotenv


class LLMMode(str, Enum):
    """Explicit policy controlling local vs cloud model usage."""
    LOCAL_ONLY = "local_only"
    HYBRID = "hybrid"
    CLOUD_ONLY = "cloud_only"


class EnvironmentMode(str, Enum):
    """Runtime environment mode."""
    DEVELOPMENT = "development"
    PRODUCTION = "production"


class ConfigError(ValueError):
    """Raised when mandatory configuration is missing or invalid."""


# Anchor all paths to repository layout, never to the caller's cwd.
# When packaged as MAX.app, MAX_USER_DATA_DIR / MAX_LOGS_DIR redirect mutable
# user data outside the read-only bundle (backward-compatible when unset).
CORE_DIR = Path(__file__).resolve().parent
BACKEND_DIR = CORE_DIR.parent
PROJECT_ROOT = BACKEND_DIR.parent

_USER_DATA_OVERRIDE = os.getenv("MAX_USER_DATA_DIR", "").strip()
_USER_LOGS_OVERRIDE = os.getenv("MAX_LOGS_DIR", "").strip()
USER_DATA_ROOT = Path(_USER_DATA_OVERRIDE).expanduser() if _USER_DATA_OVERRIDE else BACKEND_DIR

DATA_DIR = USER_DATA_ROOT / "data"
LOGS_DIR = Path(_USER_LOGS_OVERRIDE).expanduser() if _USER_LOGS_OVERRIDE else (USER_DATA_ROOT / "logs")
MEMORY_DIR = USER_DATA_ROOT / "memory"
SECURE_DIR = USER_DATA_ROOT / "secure"
MODELS_DIR = PROJECT_ROOT / "models"

DEFAULT_CORS_ORIGINS: Tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)


def _parse_llm_mode(raw: str | None) -> LLMMode:
    """Enforces LOCAL_ONLY as an immutable production policy."""
    if not raw or not raw.strip():
        return LLMMode.LOCAL_ONLY
    normalized = raw.strip().lower()
    if normalized == LLMMode.LOCAL_ONLY.value:
        return LLMMode.LOCAL_ONLY
    if normalized in (LLMMode.HYBRID.value, LLMMode.CLOUD_ONLY.value):
        import logging
        logging.getLogger("CONFIG").warning(
            "MAX_LLM_MODE='%s' ignored: MAX enforces immutable local_only inference.",
            raw,
        )
        return LLMMode.LOCAL_ONLY
    raise ConfigError(
        f"Invalid MAX_LLM_MODE '{raw}'. Expected '{LLMMode.LOCAL_ONLY.value}'."
    )


def _parse_environment(raw: str | None) -> EnvironmentMode:
    if not raw:
        return EnvironmentMode.DEVELOPMENT
    normalized = raw.strip().lower()
    for mode in EnvironmentMode:
        if mode.value == normalized:
            return mode
    raise ConfigError(
        f"Invalid MAX_ENV '{raw}'. Expected one of: {', '.join(m.value for m in EnvironmentMode)}."
    )


def _parse_cors_origins(raw: str | None) -> Tuple[str, ...]:
    if not raw or not raw.strip():
        return DEFAULT_CORS_ORIGINS
    origins = tuple(o.strip().rstrip("/") for o in raw.split(",") if o.strip())
    if "*" in origins:
        raise ConfigError(
            "Wildcard '*' is not allowed in MAX_CORS_ORIGINS when credentials are enabled."
        )
    return origins


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    """Centralized, typed runtime configuration for MAX."""
    llm_mode: LLMMode
    default_provider: str
    fallback_provider: str | None
    groq_api_key: str | None
    host: str
    port: int
    access_token: str | None
    memory_key: str | None
    request_timeout_s: float
    require_confirm_high_risk: bool
    environment: EnvironmentMode = EnvironmentMode.DEVELOPMENT
    cors_origins: Tuple[str, ...] = field(default_factory=lambda: DEFAULT_CORS_ORIGINS)
    enable_code_lab: bool = False
    ws_ticket_ttl_s: float = 30.0

    def is_cloud_allowed(self) -> bool:
        """Returns True only when policy explicitly permits cloud providers."""
        return self.llm_mode in (LLMMode.HYBRID, LLMMode.CLOUD_ONLY)

    def has_groq_key(self) -> bool:
        return bool(self.groq_api_key and self.groq_api_key.strip())

    def require_access_token(self) -> str:
        """Returns the configured access token or raises ConfigError (no hardcoded fallback)."""
        if not self.access_token or not self.access_token.strip():
            raise ConfigError(
                "MAX_ACCESS_TOKEN is required and not configured. "
                "Set MAX_ACCESS_TOKEN in your environment or .env file."
            )
        return self.access_token.strip()

    def validate(self, require_auth: bool = True) -> None:
        """Validates mandatory runtime configuration without revealing secret values."""
        if require_auth:
            self.require_access_token()
        if not (1 <= self.port <= 65535):
            raise ConfigError(f"Invalid PORT {self.port}. Must be between 1 and 65535.")
        if "*" in self.cors_origins:
            raise ConfigError("Wildcard '*' is not allowed in CORS origins.")
        if self.ws_ticket_ttl_s <= 0 or self.ws_ticket_ttl_s > 300:
            raise ConfigError("ws_ticket_ttl_s must be between 1 and 300 seconds.")
        if self.llm_mode != LLMMode.LOCAL_ONLY:
            raise ConfigError(
                f"MAX_LLM_MODE='{self.llm_mode.value}' is disabled. MAX enforces LOCAL_ONLY inference policy."
            )

    def safe_summary(self) -> dict:
        """Non-sensitive summary safe for logs and health endpoints."""
        return {
            "environment": self.environment.value,
            "llm_mode": self.llm_mode.value,
            "default_provider": self.default_provider,
            "fallback_provider": self.fallback_provider,
            "cloud_allowed": self.is_cloud_allowed(),
            "groq_configured": self.has_groq_key(),
            "host": self.host,
            "port": self.port,
            "cors_origins_count": len(self.cors_origins),
            "access_token_configured": bool(self.access_token),
            "memory_key_configured": bool(self.memory_key),
            "enable_code_lab": self.enable_code_lab,
            "request_timeout_s": self.request_timeout_s,
            "require_confirm_high_risk": self.require_confirm_high_risk,
        }


def load_settings(load_dotenv_file: bool = True) -> Settings:
    """Loads Settings from .env and process environment."""
    if load_dotenv_file:
        env_file = PROJECT_ROOT / ".env"
        if env_file.exists():
            load_dotenv(env_file, override=False)

    environment = _parse_environment(os.getenv("MAX_ENV"))
    llm_mode = _parse_llm_mode(os.getenv("MAX_LLM_MODE"))
    default_provider = os.getenv(
        "MAX_DEFAULT_PROVIDER",
        "llama_cpp" if llm_mode == LLMMode.LOCAL_ONLY else "groq",
    ).strip().lower()
    raw_fallback = os.getenv("MAX_FALLBACK_PROVIDER")
    fallback_provider = raw_fallback.strip().lower() if raw_fallback else None

    raw_timeout = os.getenv("MAX_REQUEST_TIMEOUT_S", "30")
    try:
        timeout_s = max(1.0, float(raw_timeout))
    except ValueError as exc:
        raise ConfigError(f"Invalid MAX_REQUEST_TIMEOUT_S '{raw_timeout}'.") from exc

    raw_port = os.getenv("PORT", "8000")
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ConfigError(f"Invalid PORT '{raw_port}'.") from exc

    raw_ticket_ttl = os.getenv("MAX_WS_TICKET_TTL_S", "30")
    try:
        ws_ticket_ttl_s = float(raw_ticket_ttl)
    except ValueError as exc:
        raise ConfigError(f"Invalid MAX_WS_TICKET_TTL_S '{raw_ticket_ttl}'.") from exc

    cors_origins = _parse_cors_origins(os.getenv("MAX_CORS_ORIGINS"))
    enable_code_lab = _parse_bool(os.getenv("MAX_ENABLE_CODE_LAB"), default=False)
    require_confirm = _parse_bool(os.getenv("MAX_REQUIRE_CONFIRM_HIGH_RISK"), default=True)

    return Settings(
        llm_mode=llm_mode,
        default_provider=default_provider,
        fallback_provider=fallback_provider,
        groq_api_key=os.getenv("GROQ_API_KEY") or None,
        host=os.getenv("MAX_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=port,
        access_token=os.getenv("MAX_ACCESS_TOKEN") or None,
        memory_key=os.getenv("MAX_MEMORY_KEY") or None,
        request_timeout_s=timeout_s,
        require_confirm_high_risk=require_confirm,
        environment=environment,
        cors_origins=cors_origins,
        enable_code_lab=enable_code_lab,
        ws_ticket_ttl_s=ws_ticket_ttl_s,
    )
