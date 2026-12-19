import os
from typing import Optional
from dotenv import load_dotenv
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Override existing environment variables with .env file values
load_dotenv(override=True)


class Settings(BaseSettings):
    # Relational Database (Supabase PostgreSQL)
    DATABASE_URL: str = os.getenv("DATABASE_URL", "")

    # Qdrant Vector DB Settings
    QDRANT_URL: str = os.getenv("QDRANT_URL", "")
    QDRANT_API_KEY: str = os.getenv("QDRANT_API_KEY", "")

    # ✅ Hugging Face API Key
    HF_TOKEN: str = os.getenv("HF_TOKEN", "")

    # Vector Store & Embedding Model
    QDRANT_COLLECTION_NAME: str = os.getenv("QDRANT_COLLECTION_NAME", "bd_laws_e5_small")
    EMBED_MODEL: str = os.getenv("EMBED_MODEL", "intfloat/multilingual-e5-small")

    # Security & JWT Configuration
    # ✅ SEC-AUTH-02: "production" environments must set a real SECRET_KEY — the weak
    # fallback below is only tolerated in development (a warning is logged there).
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")
    # Demo login is OFF unless explicitly enabled for a presentation deployment:
    # set ENABLE_DEMO_LOGIN=true and/or a DEMO_ACCESS_CODE (when a code is set it
    # is required, timing-safe compared). Admin is never issuable via demo-login.
    ENABLE_DEMO_LOGIN: bool = os.getenv("ENABLE_DEMO_LOGIN", "false").strip().lower() in ("1", "true", "yes", "on")
    DEMO_ACCESS_CODE: str = os.getenv("DEMO_ACCESS_CODE", "").strip()
    # When set, startup seeds the demo accounts (general/lawyer/enterprise)
    # with this as their REAL password (hashed in DB), so judges can also sign
    # in manually with email+password. Instant (passwordless) demo issuance
    # still only happens when demo login is enabled server-side (see below).
    DEMO_PASSWORD: str = os.getenv("DEMO_PASSWORD", "")
    # When set, startup seeds/rotates the judge-admin account
    # (superadmin@contractmind.ai) with this password. Never commit a value.
    ADMIN_DEMO_PASSWORD: str = os.getenv("ADMIN_DEMO_PASSWORD", "")
    # Env-level presentation switch for fixed-demo-lawyer routing. Effective
    # instant-judge mode = DB flag OR this env var (see lawyer_assignment).
    INSTANT_JUDGE_MODE: bool = os.getenv("INSTANT_JUDGE_MODE", "false").strip().lower() in ("1", "true", "yes", "on")
    SECRET_KEY: str = os.getenv("SECRET_KEY", "temporary-fallback-secret-key-change-in-env")
    ALGORITHM: str = os.getenv("ALGORITHM", "HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))

    # ✅ SEC-AUTH-01: OTP brute-force protection
    OTP_MAX_ATTEMPTS: int = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
    OTP_LOCKOUT_MINUTES: int = int(os.getenv("OTP_LOCKOUT_MINUTES", "15"))

    # ✅ SEC-DOS-01: upload size caps (MB)
    MAX_CONTRACT_UPLOAD_MB: int = int(os.getenv("MAX_CONTRACT_UPLOAD_MB", "20"))
    MAX_PLAYBOOK_UPLOAD_MB: int = int(os.getenv("MAX_PLAYBOOK_UPLOAD_MB", "10"))
    MAX_PROOF_UPLOAD_MB: int = int(os.getenv("MAX_PROOF_UPLOAD_MB", "10"))
    MAX_AVATAR_UPLOAD_MB: int = int(os.getenv("MAX_AVATAR_UPLOAD_MB", "5"))
    MAX_VOICE_UPLOAD_MB: int = int(os.getenv("MAX_VOICE_UPLOAD_MB", "10"))

    # ✅ SEC-UPLOAD-01: Antivirus (ClamAV clamd) & isolated subprocess parsing
    CLAMAV_ENABLED: bool = os.getenv("CLAMAV_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    CLAMAV_HOST: str = os.getenv("CLAMAV_HOST", "127.0.0.1")
    CLAMAV_PORT: int = int(os.getenv("CLAMAV_PORT", "3310"))
    CLAMAV_REQUIRED: bool = os.getenv("CLAMAV_REQUIRED", "false").strip().lower() in ("1", "true", "yes", "on")
    SANDBOX_PARSER_ENABLED: bool = os.getenv("SANDBOX_PARSER_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
    SANDBOX_PARSER_TIMEOUT_S: int = int(os.getenv("SANDBOX_PARSER_TIMEOUT_S", "90"))

    # Voice Mode (Gemini Multimodal + Groq Whisper STT, Microsoft Edge TTS)
    STT_PROVIDER: str = os.getenv("STT_PROVIDER", "auto")
    GROQ_STT_MODEL: str = os.getenv("GROQ_STT_MODEL", "whisper-large-v3")
    TTS_DEFAULT_VOICE_BN: str = os.getenv("TTS_DEFAULT_VOICE_BN", "bn-BD-NabanitaNeural")
    TTS_DEFAULT_VOICE_EN: str = os.getenv("TTS_DEFAULT_VOICE_EN", "en-US-AriaNeural")

    # AI Model Keys
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_BASE_URL: str = os.getenv("GEMINI_BASE_URL", "").strip().rstrip("/")
    GEMINI_PROXY_SECRET: str = os.getenv("GEMINI_PROXY_SECRET", "").strip()
    # Gemini 3-tier waterfall chain: 1st -> 2nd -> 3rd
    GEMINI_PRIMARY_MODEL: str = os.getenv("GEMINI_PRIMARY_MODEL", "gemini-3.5-flash-lite")
    GEMINI_SECONDARY_MODEL: str = os.getenv("GEMINI_SECONDARY_MODEL", "gemini-3-flash-preview")
    GEMINI_TERTIARY_MODEL: str = os.getenv("GEMINI_TERTIARY_MODEL", "gemini-3.1-flash-lite")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "")
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    # ✅ Groq free tier enforces an OTPM (output tokens/min) cap of 1000 — max_tokens must stay below it
    GROQ_MAX_TOKENS: int = int(os.getenv("GROQ_MAX_TOKENS", "950"))
    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_BASE_URL: str = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
    OPENROUTER_MODEL: str = os.getenv("OPENROUTER_MODEL", "meta/muse-ember-1.1:free")
    ZAI_API_KEY: str = os.getenv("ZAI_API_KEY", "")
    ZAI_BASE_URL: str = os.getenv("ZAI_BASE_URL", "https://open.bigmodel.cn/api/paas/v4/")
    ZAI_MODEL: str = os.getenv("ZAI_MODEL", "glm-4.5-flash")
    ZAI_DISABLE_THINKING: bool = os.getenv("ZAI_DISABLE_THINKING", "true").strip().lower() in (
        "1", "true", "yes", "on"
    )
    PRIMARY_LLM: str = os.getenv("PRIMARY_LLM", "gemini")
    GOOGLE_APPLICATION_CREDENTIALS: str = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")
    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "")

    # Live Search Provider (Tavily)
    TAVILY_API_KEY: Optional[str] = os.getenv("TAVILY_API_KEY", None)

    # Supabase Storage Configuration (Contract & Document Blobs)
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_SERVICE_KEY: str = os.getenv("SUPABASE_SERVICE_KEY", "")

    # Legacy bKash reference config (retained for backward compatibility)
    BKASH_MERCHANT_NUMBER: str = os.getenv("BKASH_MERCHANT_NUMBER", "01700000000")

    # SSLCommerz Payment Gateway Config (Sandbox / Live)
    SSLCOMMERZ_STORE_ID: str = os.getenv("SSLCOMMERZ_STORE_ID", "")
    SSLCOMMERZ_STORE_PASSWD: str = os.getenv("SSLCOMMERZ_STORE_PASSWD", "")
    SSLCOMMERZ_IS_SANDBOX: bool = os.getenv("SSLCOMMERZ_IS_SANDBOX", "true").strip().lower() in (
        "1", "true", "yes", "on"
    )
    # Opt-in demo fallback when SSLCommerz sandbox is unreachable.
    # Strictly ignored whenever SSLCOMMERZ_IS_SANDBOX=false (live mode).
    SSLCOMMERZ_ALLOW_MOCK_CHECKOUT: bool = os.getenv(
        "SSLCOMMERZ_ALLOW_MOCK_CHECKOUT", "false"
    ).strip().lower() in ("1", "true", "yes", "on")
    BACKEND_PUBLIC_URL: str = os.getenv("BACKEND_PUBLIC_URL", "http://localhost:7860").rstrip("/")
    FRONTEND_URL: str = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")

    MCP_SERVER_URL: str = os.getenv("MCP_SERVER_URL", "https://bd-legal-mcp-server-z1ea.onrender.com/mcp")
    # Per-call timeout (s) for MCP tool calls — whole retry ladder capped by this
    MCP_TOOL_TIMEOUT_S: int = int(os.getenv("MCP_TOOL_TIMEOUT_S", "40"))

    # Pydantic Settings Configuration
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def demo_login_enabled(self) -> bool:
        """Demo login opt-in: explicit flag, or presence of an access code."""
        return bool(self.ENABLE_DEMO_LOGIN or self.DEMO_ACCESS_CODE)

    @model_validator(mode="after")
    def _check_secret_key_for_production(self) -> "Settings":
        """SEC-AUTH-02: refuse to boot production with the insecure fallback secret."""
        is_production = (self.ENVIRONMENT or "").strip().lower() in ("production", "prod")
        if is_production and (
            not self.SECRET_KEY or self.SECRET_KEY == "temporary-fallback-secret-key-change-in-env"
        ):
            raise RuntimeError(
                "SECRET_KEY is required when ENVIRONMENT=production. "
                "Set a strong random value (e.g. `python -c \"import secrets; print(secrets.token_urlsafe(64))\"`)."
            )
        if self.SECRET_KEY == "temporary-fallback-secret-key-change-in-env":
            import logging

            logging.getLogger(__name__).warning(
                "SECRET_KEY falls back to the insecure development default — never use in production."
            )
        return self


settings = Settings()

# Direct exports for backward compatibility
DATABASE_URL = settings.DATABASE_URL
QDRANT_URL = settings.QDRANT_URL
QDRANT_API_KEY = settings.QDRANT_API_KEY
QDRANT_COLLECTION_NAME = settings.QDRANT_COLLECTION_NAME
EMBED_MODEL = settings.EMBED_MODEL
SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.ACCESS_TOKEN_EXPIRE_MINUTES
GEMINI_API_KEY = settings.GEMINI_API_KEY
GROQ_API_KEY = settings.GROQ_API_KEY
ZAI_API_KEY = settings.ZAI_API_KEY
ZAI_BASE_URL = settings.ZAI_BASE_URL
ZAI_MODEL = settings.ZAI_MODEL
ZAI_DISABLE_THINKING = settings.ZAI_DISABLE_THINKING
PRIMARY_LLM = settings.PRIMARY_LLM
GOOGLE_APPLICATION_CREDENTIALS = settings.GOOGLE_APPLICATION_CREDENTIALS
SUPABASE_URL = settings.SUPABASE_URL
SUPABASE_SERVICE_KEY = settings.SUPABASE_SERVICE_KEY
BKASH_MERCHANT_NUMBER = settings.BKASH_MERCHANT_NUMBER
SSLCOMMERZ_STORE_ID = settings.SSLCOMMERZ_STORE_ID
SSLCOMMERZ_STORE_PASSWD = settings.SSLCOMMERZ_STORE_PASSWD
SSLCOMMERZ_IS_SANDBOX = settings.SSLCOMMERZ_IS_SANDBOX
SSLCOMMERZ_ALLOW_MOCK_CHECKOUT = settings.SSLCOMMERZ_ALLOW_MOCK_CHECKOUT
BACKEND_PUBLIC_URL = settings.BACKEND_PUBLIC_URL
FRONTEND_URL = settings.FRONTEND_URL

# Direct exports for external utility modules
TAVILY_API_KEY = settings.TAVILY_API_KEY
MCP_SERVER_URL = settings.MCP_SERVER_URL
