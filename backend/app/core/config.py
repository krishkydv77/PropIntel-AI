from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BACKEND_DIR.parent
DEFAULT_SECRET = "dev-only-change-me-dev-only-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(str(PROJECT_DIR / ".env"), str(BACKEND_DIR / ".env")), extra="ignore")

    app_name: str = "PropIntel AI"
    app_version: str = "3.0.0"
    environment: str = "development"  # development | testing | production
    debug: bool = False

    # --- database (MySQL / MariaDB) ---
    database_url: str = "mysql+pymysql://propintel:propintel_pw@127.0.0.1:3306/propintel?charset=utf8mb4"
    db_pool_size: int = 10
    db_echo: bool = False

    # --- security ---
    secret_key: str = DEFAULT_SECRET
    encryption_key: str = ""  # optional separate key for connector credential encryption
    access_token_minutes: int = 30
    refresh_token_days: int = 14
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    password_min_length: int = 10
    cors_origins: str = "http://localhost:8000,http://127.0.0.1:8000"
    rate_limit_per_minute: int = 300
    auth_rate_limit_per_minute: int = 20
    rate_limit_enabled: bool = True
    require_email_verification: bool = False
    expose_dev_tokens: bool = False  # return verification/reset tokens in API responses (dev/test only)

    # --- storage ---
    storage_dir: str = str(PROJECT_DIR / "storage")
    max_upload_mb: int = 15
    max_pdf_mb: int = 25

    # --- jobs ---
    job_backend: str = "thread"  # thread | inline | celery
    redis_url: str = "redis://localhost:6379/0"
    scheduler_enabled: bool = False
    import_batch_size: int = 500

    # --- vector DB + embeddings ---
    vector_backend: str = "chroma"  # chroma | faiss
    vector_persist_dir: str = ""  # default: <storage_dir>/vectors
    chroma_host: str = ""  # set to use a Chroma SERVER (required when running several API workers/replicas)
    chroma_port: int = 8000
    embedding_backend: str = "hash"  # hash | sentence-transformers | gemini
    embedding_dim: int = 384
    sentence_transformer_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    reranker_backend: str = "lexical"  # lexical | cross-encoder
    cross_encoder_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"

    # --- LLM (Gemini or Groq) ---
    llm_provider: str = "auto"  # auto | gemini | groq | none
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "text-embedding-004"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    llm_timeout_seconds: int = 45
    llm_max_retries: int = 2

    # --- RAG / quality ---
    rag_min_evidence_score: float = 0.22
    freshness_days: int = 90
    match_auto_threshold: float = 0.95
    match_review_threshold: float = 0.85
    base_currency: str = "INR"

    # --- billing ---
    payment_gateway: str = "mock"  # mock | razorpay
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    mock_webhook_secret: str = "mock-webhook-secret-change-me"
    trial_days: int = 14

    # --- logging / observability ---
    log_dir: str = str(PROJECT_DIR / "logs")
    log_level: str = "INFO"
    log_retention_days: int = 30
    log_archive_after_days: int = 7
    log_to_console: bool = True
    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    metrics_enabled: bool = True

    # --- email / OIDC ---
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "no-reply@propintel.local"
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""

    # --- frontend ---
    frontend_dir: str = str(PROJECT_DIR / "frontend")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def _production_guards(self):
        if self.environment == "production":
            if self.secret_key == DEFAULT_SECRET or len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be set to a strong random value (>=32 chars) in production")
            if self.expose_dev_tokens:
                raise ValueError("EXPOSE_DEV_TOKENS must be false in production")
            if self.payment_gateway == "mock":
                raise ValueError("PAYMENT_GATEWAY=mock is not allowed in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
