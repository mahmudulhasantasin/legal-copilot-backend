import logging
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# ⚠️ CRITICAL: Import all models FIRST so SQLAlchemy resolves all relationships
import app.models  # noqa: F401

# ── Import Routers ──
from app.api import (
    auth,
    admin,
    company,
    payments,
    lawyer,
    chat,
    contract,
    settings,
    platform,
    inquiries,
    docs,
    docs_page,
)

# ── Import Database & Services ──
from app.core.database import get_db
from app.services.vector_store import vector_manager

# ── Import Cron Scheduler ──
from app.services.cron import start_scheduler, shutdown_scheduler

# ── Configure Logging ──
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────
# LIFESPAN EVENTS (Startup & Shutdown)
# ──────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Handles startup and shutdown events.
    Runs DB schema verification and scheduler startup asynchronously after yield
    so Uvicorn binds Render's dynamic $PORT immediately without blocking on DB locks.
    """
    logger.info("Starting ContractMind API...")

    async def _run_startup_tasks():
        await asyncio.sleep(1)
        try:
            from app.core.database import engine, Base, sync_postgres_enums

            async with engine.begin() as conn:
                if engine.dialect.name == "postgresql":
                    await conn.execute(text("SET LOCAL lock_timeout = '3000ms';"))
                await conn.run_sync(Base.metadata.create_all)

                # Auto-migrate missing columns on existing PostgreSQL tables
                migration_sqls = [
                    "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS suggested_follow_ups JSON;",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_session_key VARCHAR(120);",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS val_id VARCHAR(120);",
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_payments_val_id ON payments (val_id) WHERE val_id IS NOT NULL;",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS bank_tran_id VARCHAR(120);",
                    "CREATE INDEX IF NOT EXISTS ix_payments_bank_tran_id ON payments (bank_tran_id);",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS card_type VARCHAR(80);",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS card_issuer VARCHAR(120);",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS card_brand VARCHAR(60);",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS store_amount_bdt NUMERIC(10, 2);",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_status VARCHAR(40);",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_validated_at TIMESTAMPTZ;",
                    "ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_raw_response JSON;",
                    "ALTER TABLE withdrawal_requests ADD COLUMN IF NOT EXISTS payout_method VARCHAR(30) DEFAULT 'BKASH' NOT NULL;",
                    "ALTER TABLE withdrawal_requests ADD COLUMN IF NOT EXISTS account_number VARCHAR(60);",
                    "ALTER TABLE withdrawal_requests ADD COLUMN IF NOT EXISTS bank_name VARCHAR(120);",
                    "ALTER TABLE withdrawal_requests ADD COLUMN IF NOT EXISTS branch_name VARCHAR(120);",
                    "ALTER TABLE withdrawal_requests ALTER COLUMN bkash_number TYPE VARCHAR(60);",
                    "ALTER TABLE lawyer_profiles ADD COLUMN IF NOT EXISTS auto_accept_offers BOOLEAN DEFAULT FALSE;",
                    "ALTER TABLE lawyer_profiles ADD COLUMN IF NOT EXISTS max_concurrent_tasks INTEGER DEFAULT 5;",
                    "ALTER TABLE enterprises ADD COLUMN IF NOT EXISTS pending_admin_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS enterprise_id INTEGER REFERENCES enterprises(id) ON DELETE SET NULL;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS company_role VARCHAR(50);",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS member_approval_status VARCHAR(50);",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS member_credit_quota INTEGER;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS member_credit_used INTEGER;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_failed_attempts INTEGER DEFAULT 0 NOT NULL;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_locked_until TIMESTAMPTZ;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER DEFAULT 1 NOT NULL;",
                    # ── Docs Module tables ──
                    "CREATE TABLE IF NOT EXISTS docs_config (id INTEGER PRIMARY KEY DEFAULT 1, visibility VARCHAR(20) DEFAULT 'SCHEDULED' NOT NULL, schedule_start TIMESTAMPTZ, schedule_end TIMESTAMPTZ, pitch_deck JSON, tech_docs JSON, changelog JSON, roadmap JSON, custom_sections JSON, updated_at TIMESTAMPTZ DEFAULT NOW(), updated_by VARCHAR(120));",
                    "CREATE TABLE IF NOT EXISTS docs_team_members (id SERIAL PRIMARY KEY, full_name VARCHAR(120) NOT NULL, role VARCHAR(150) NOT NULL, email VARCHAR(200), image_url TEXT, bio TEXT, linkedin_url TEXT, github_url TEXT, display_order INTEGER DEFAULT 0, is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMPTZ DEFAULT NOW());",
                    "INSERT INTO docs_config (id, visibility, schedule_start, schedule_end) SELECT 1, 'ON', '2027-06-10T00:00:00+06:00', '2027-06-14T23:59:59+06:00' WHERE NOT EXISTS (SELECT 1 FROM docs_config WHERE id = 1);",
                    # One-time flip: pre-existing rows seeded with the old placeholder
                    # schedule become public. Deliberate admin changes (OFF/custom
                    # window) are respected — only the untouched placeholder matches.
                    "UPDATE docs_config SET visibility='ON' WHERE id=1 AND visibility='SCHEDULED' AND schedule_start='2027-06-10T00:00:00+06:00' AND schedule_end='2027-06-14T23:59:59+06:00';",
                    # Draft & versioning columns (idempotent)
                    "ALTER TABLE docs_config ADD COLUMN IF NOT EXISTS draft JSON;",
                    "ALTER TABLE docs_config ADD COLUMN IF NOT EXISTS content_versions JSON;",

                    "UPDATE users SET member_approval_status = 'APPROVED', company_role = 'ADMIN' WHERE role = 'ENTERPRISE_ADMIN' AND (member_approval_status IS NULL OR member_approval_status != 'APPROVED' OR company_role IS NULL OR company_role != 'ADMIN');",
                    "INSERT INTO credit_packages (name, tier, description, price_bdt, base_credits, bonus_credits, applies_to, is_active, display_order, badge_text, created_at) SELECT 'Enterprise Growth', 'ENTERPRISE', 'For growing legal teams (up to 5 members).', 5000.00, 5000, 500, 'ENTERPRISE', TRUE, 4, 'Team Choice', NOW() WHERE NOT EXISTS (SELECT 1 FROM credit_packages WHERE name = 'Enterprise Growth');",
                    "INSERT INTO credit_packages (name, tier, description, price_bdt, base_credits, bonus_credits, applies_to, is_active, display_order, badge_text, created_at) SELECT 'Enterprise Scale', 'ENTERPRISE', 'For corporate legal teams (5-10 members).', 10000.00, 8000, 3500, 'ENTERPRISE', TRUE, 5, 'Most Popular', NOW() WHERE NOT EXISTS (SELECT 1 FROM credit_packages WHERE name = 'Enterprise Scale' OR name = 'Enterprise Pack');",
                    "UPDATE credit_packages SET name = 'Enterprise Scale', description = 'For corporate legal teams (5-10 members).', price_bdt = 10000.00, base_credits = 8000, bonus_credits = 3500, badge_text = 'Most Popular' WHERE name = 'Enterprise Pack';",
                    # ── Contract Memo structured persistence columns (idempotent) ──
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS domain VARCHAR(80);",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS domain_name VARCHAR(200);",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS audited_for VARCHAR(30) DEFAULT 'CLIENT';",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS party_a VARCHAR(255);",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS party_b VARCHAR(255);",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS missing_provisions JSON DEFAULT '[]';",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS stamp_duty_advisory TEXT;",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS deal_metadata JSON DEFAULT '{}';",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS executive_decision JSON DEFAULT '{}';",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS risk_factors JSON DEFAULT '[]';",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS audit_metadata JSON DEFAULT '{}';",
                    "ALTER TABLE contract_memos ADD COLUMN IF NOT EXISTS pii_redactions_count INTEGER DEFAULT 0;",
                    "ALTER TABLE contracts ADD COLUMN IF NOT EXISTS document_sha256 VARCHAR(64);",
                    # ── System Config table (Instant Judge Mode) ──
                    "CREATE TABLE IF NOT EXISTS system_configs (id INTEGER PRIMARY KEY DEFAULT 1, instant_judge_mode BOOLEAN DEFAULT FALSE NOT NULL, fixed_judge_lawyer_id INTEGER REFERENCES lawyer_profiles(id) ON DELETE SET NULL, updated_at TIMESTAMPTZ DEFAULT NOW(), updated_by VARCHAR(120));",
                    "INSERT INTO system_configs (id, instant_judge_mode) SELECT 1, FALSE WHERE NOT EXISTS (SELECT 1 FROM system_configs WHERE id = 1);",
                ]
                for sql in migration_sqls:
                    try:
                        async with conn.begin_nested():
                            await conn.execute(text(sql))
                    except Exception as sql_err:
                        logger.warning(f"Migration note ({sql}): {sql_err}")

            await sync_postgres_enums(engine, log=logger)
            logger.info("✅ Database tables and columns verified/migrated.")
        except Exception as db_err:
            logger.warning(f"Database schema auto-sync note: {db_err}")

        # ── Presentation/demo seeding (opt-in via env, never fatal) ──
        # * ADMIN_DEMO_PASSWORD set -> seed/rotate the judge-admin account with
        #   that password (admin is credential-only, never demo-login issuable).
        # * Demo login enabled -> guarantee the fixed demo-lawyer profile exists
        #   so judge-mode routing always has its target before any demo login.
        try:
            from app.config import settings as _settings

            if _settings.ADMIN_DEMO_PASSWORD or _settings.demo_login_enabled:
                import secrets as _secrets

                from sqlalchemy import select as _select

                from app.core.database import AsyncSessionLocal
                from app.core.security import get_password_hash
                from app.models.lawyer import LawyerAvailability, LawyerProfile, LawyerStatus
                from app.models.user import SubscriptionTier, User, UserRole

                async with AsyncSessionLocal() as session:
                    if _settings.ADMIN_DEMO_PASSWORD:
                        admin_user = await session.scalar(
                            _select(User).where(User.email == "superadmin@contractmind.ai")
                        )
                        if not admin_user:
                            admin_user = User(
                                email="superadmin@contractmind.ai",
                                hashed_password=get_password_hash(_settings.ADMIN_DEMO_PASSWORD),
                                full_name="System Administrator",
                                role=UserRole.ADMIN,
                                subscription_tier=SubscriptionTier.ENTERPRISE,
                                credit_balance=99999,
                                is_active=True,
                                is_verified=True,
                            )
                            session.add(admin_user)
                        else:
                            admin_user.hashed_password = get_password_hash(_settings.ADMIN_DEMO_PASSWORD)
                            admin_user.role = UserRole.ADMIN
                            admin_user.is_active = True
                            admin_user.is_verified = True
                        await session.flush()

                    if _settings.demo_login_enabled:
                        lawyer_user = await session.scalar(
                            _select(User).where(User.email == "advocate.tanvir@supremecourt.bd")
                        )
                        if not lawyer_user:
                            lawyer_user = User(
                                email="advocate.tanvir@supremecourt.bd",
                                hashed_password=f"DEMO_SEALED${get_password_hash(_secrets.token_urlsafe(32))}",
                                full_name="Advocate Tanvir Ahmed (Demo Lawyer)",
                                role=UserRole.LAWYER,
                                subscription_tier=SubscriptionTier.PRO,
                                credit_balance=100,
                                is_active=True,
                                is_verified=True,
                            )
                            session.add(lawyer_user)
                            await session.flush()

                        lawyer_profile = await session.scalar(
                            _select(LawyerProfile).where(LawyerProfile.user_id == lawyer_user.id)
                        )
                        if not lawyer_profile:
                            session.add(
                                LawyerProfile(
                                    user_id=lawyer_user.id,
                                    bar_council_id="BC-48291/2019",
                                    experience_years=8,
                                    specializations=["Corporate & Labour Law", "Commercial Contracts", "Arbitration"],
                                    status=LawyerStatus.APPROVED,
                                )
                            )
                        else:
                            if lawyer_profile.status != LawyerStatus.APPROVED:
                                lawyer_profile.status = LawyerStatus.APPROVED
                            if lawyer_profile.availability == LawyerAvailability.ON_LEAVE:
                                lawyer_profile.availability = LawyerAvailability.AVAILABLE

                    await session.commit()
                logger.info("Presentation demo accounts verified/seeded.")
        except Exception as seed_err:
            logger.warning(f"Presentation demo seeding note: {seed_err}")

        try:
            start_scheduler()
            logger.info("✅ Background Cron Scheduler started successfully.")
        except Exception as e:
            logger.error(f"❌ Failed to start scheduler: {e}")

    startup_task = asyncio.create_task(_run_startup_tasks())

    yield  # Application is running — $PORT is bound immediately

    logger.info("Shutting down ContractMind API...")
    if not startup_task.done():
        startup_task.cancel()
    try:
        shutdown_scheduler()
        logger.info("🛑 Background Cron Scheduler stopped.")
    except Exception as e:
        logger.error(f"Error during scheduler shutdown: {e}")


# ──────────────────────────────────────────────────────────
# APP INITIALIZATION
# ──────────────────────────────────────────────────────────

app = FastAPI(
    title="ContractMind API",
    description="AI-powered Legal Assistant & Contract Auditor for Bangladesh Law",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",       # Swagger UI
    redoc_url="/api/redoc",     # ReDoc
    openapi_url="/api/openapi.json"
)


# ──────────────────────────────────────────────────────────
# MIDDLEWARE (CORS & Security Headers)
# ──────────────────────────────────────────────────────────

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",     
        "http://localhost:5173",     
        "http://localhost:3001",     
        "https://advotech-copilot.vercel.app",  # Production domain
        "https://outliers-omega.vercel.app",     # Production mirror
        "https://legal-copilot-backend-088i.onrender.com",
        "https://legal-copilot-backend-npq7.onrender.com",
    ],
    allow_origin_regex=r"https://(advotech-copilot|outliers)(-[a-zA-Z0-9_-]+)?\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ──────────────────────────────────────────────────────────
# REGISTER ROUTERS
# ──────────────────────────────────────────────────────────

# Authentication & Onboarding
app.include_router(auth.router)

# System Admin
app.include_router(admin.router)

# Enterprise Admin
app.include_router(company.router)

# Payments (SSLCommerz Gateway)
app.include_router(payments.router)

# Lawyer HITL (Offers, Submissions, Withdrawals)
app.include_router(lawyer.router)

# Legal Chat (RAG)
app.include_router(chat.router)

# Contract Audit (LangGraph)
app.include_router(contract.router)

# User Settings
app.include_router(settings.router)

# ✅ Platform Metrics, Architecture & Pitch Deck (NEW)
app.include_router(platform.router)
app.include_router(inquiries.router)

# Documentation & Pitch Deck
app.include_router(docs.router)

# Live /docs HTML page (access-gated, admin preview)
app.include_router(docs_page.router)


# ──────────────────────────────────────────────────────────
# SYSTEM HEALTH & ROOT
# ──────────────────────────────────────────────────────────

@app.api_route("/", methods=["GET", "HEAD"], tags=["System"])
async def root():
    return {
        "app": "ContractMind API",
        "status": "online",
        "docs": "/api/docs"
    }

@app.api_route("/health", methods=["GET", "HEAD"], tags=["System"])
async def health_check(db: AsyncSession = Depends(get_db)):
    """
    ✅ FIX: Real-time health check.
    Pings the PostgreSQL database and Qdrant Cloud to verify connectivity.
    """
    health_status = {
        "status": "healthy",
        "service": "ContractMind API",
        "components": {
            "database": "unknown",
            "qdrant": "unknown"
        }
    }
    
    is_healthy = True

    # 1. Check PostgreSQL Database
    try:
        await db.execute(text("SELECT 1"))
        health_status["components"]["database"] = "connected"
    except Exception as e:
        logger.error(f"[HealthCheck] DB connection failed: {e}")
        health_status["components"]["database"] = "error"
        is_healthy = False

    # 2. Check Qdrant Vector Database
    try:
        vector_manager.client.get_collection(vector_manager.collection_name)
        health_status["components"]["qdrant"] = "connected"
    except Exception as e:
        logger.error(f"[HealthCheck] Qdrant connection failed: {e}")
        health_status["components"]["qdrant"] = "error"
        is_healthy = False

    # 3. Update Overall Status
    if not is_healthy:
        health_status["status"] = "degraded"

    return JSONResponse(status_code=200, content=health_status)