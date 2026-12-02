"""Application configuration loaded from the environment."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Values come from environment variables or a local .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "DoorDoctor API"
    api_prefix: str = "/api/v1"
    environment: str = Field(default="development")

    database_url: str = Field(default="sqlite:///./doordoc.db", alias="DATABASE_URL")
    jwt_secret: str = Field(default="change-this-in-development", alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_expire_minutes: int = Field(default=1440, alias="JWT_EXPIRE_MINUTES")
    # bcrypt's work factor. 12 is the cost every password in this codebase has
    # been hashed at since Phase 1 and it is the only value production should
    # ever see. It exists as a setting for exactly one reason: the test suite
    # verifies ~180 passwords per run at 0.73s each, which was most of a
    # nine-minute suite. `tests/conftest.py` sets it to 4.
    bcrypt_rounds: int = Field(default=12, alias="BCRYPT_ROUNDS")
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173", alias="CORS_ORIGINS")
    # Where password-reset links point. The API never serves that page.
    frontend_base_url: str = Field(default="http://localhost:5173", alias="FRONTEND_BASE_URL")

    # --- LLM (Phases 6 and 7) ---------------------------------------------
    # Groq's OpenAI-compatible endpoint, called with httpx. Any other
    # OpenAI-compatible provider drops in by changing the base URL and model.
    # Every one of these may be absent: the platform's deterministic output is
    # the product, and the model is an optional polish pass.
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")
    groq_base_url: str = Field(default="https://api.groq.com/openai/v1", alias="GROQ_BASE_URL")
    assistant_enabled: bool = Field(default=True, alias="ASSISTANT_ENABLED")

    # --- Uploads (Phase 10) ------------------------------------------------
    # Where dose photos land. RECORDED: under `backend/app/uploads/`, and never
    # served statically — `routers/attachments.py` streams them behind the same
    # authorization every other patient record goes through. A setting rather
    # than a constant so the test suite writes into its own temp directory
    # instead of the source tree.
    upload_root: str = Field(default="app/uploads", alias="UPLOAD_ROOT")

    # --- Reports (Phase 6) -------------------------------------------------
    # False under tests: `TestClient` as a context manager runs the lifespan,
    # and a test suite must not start a background scheduler thread.
    reports_scheduler_enabled: bool = Field(default=True, alias="REPORTS_SCHEDULER_ENABLED")

    # --- Intelligence layers (Phase 12) -------------------------------------
    # Every one of these may be absent. With the defaults, uploads are stored
    # and their text layers read, and a scanned page is marked "needs manual
    # entry" rather than failing: OCR is an engine the platform can do without.
    documents_enabled: bool = Field(default=True, alias="DOCUMENTS_ENABLED")
    # `none` | `chandra_local` (llama-server or vLLM on our own hardware) |
    # `chandra_api` (a hosted OpenAI-compatible endpoint; documents leave us).
    ocr_engine: str = Field(default="none", alias="OCR_ENGINE")
    chandra_base_url: str = Field(default="http://127.0.0.1:8080/v1", alias="CHANDRA_BASE_URL")
    chandra_api_key: str = Field(default="", alias="CHANDRA_API_KEY")
    chandra_model: str = Field(default="chandra-ocr-2", alias="CHANDRA_MODEL")
    # Per page. A 4B vision model on a laptop GPU takes seconds to tens of seconds.
    ocr_timeout_s: float = Field(default=120.0, alias="OCR_TIMEOUT_S")
    # The background document worker. False under tests, for the same reason
    # as the report scheduler: a suite must not start a thread per client.
    intelligence_worker_enabled: bool = Field(default=True, alias="INTELLIGENCE_WORKER_ENABLED")
    # Layer 3 (Phase 12): deterioration risk. Empty path -> the committed model
    # in app/intelligence/risk/artifacts; a missing file -> the rules scorer.
    risk_enabled: bool = Field(default=True, alias="RISK_ENABLED")
    risk_model_path: str = Field(default="", alias="RISK_MODEL_PATH")
    # Layer 2 (Phase 12): caseload and route proposals. An OSRM server gives real
    # road distances; empty means straight-line distance times a detour factor.
    routing_enabled: bool = Field(default=True, alias="ROUTING_ENABLED")
    osrm_base_url: str = Field(default="", alias="OSRM_BASE_URL")

    @field_validator("cors_origins")
    @classmethod
    def _strip_origins(cls, value: str) -> str:
        return value.strip()

    @property
    def llm_configured(self) -> bool:
        """Whether an LLM call is even worth attempting.

        Checked before building a prompt so that the no-key path costs nothing
        and logs nothing.
        """
        return self.assistant_enabled and bool(self.groq_api_key.strip())

    @property
    def is_development(self) -> bool:
        """Gates development-only affordances such as `debug_reset_url`."""
        return self.environment.strip().lower() == "development"

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS origins as a list; `*` disables the allow-list."""
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
