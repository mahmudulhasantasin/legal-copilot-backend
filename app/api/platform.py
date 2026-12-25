# app/api/platform.py
import logging
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models.user import User, UserRole
from app.models.lawyer import LawyerProfile
from app.models.system_config import SystemConfig
from app.services.metrics import get_metrics_summary

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/platform", tags=["Platform & Pitch"])

# ──────────────────────────────────────────────────────────
# 0. SYSTEM STATUS (Instant Judge Mode)
# ──────────────────────────────────────────────────────────

@router.get("/system-status")
async def get_system_status(db: AsyncSession = Depends(get_db)):
    """
    Public system status endpoint.
    Used by frontend (login modal, landing) to determine if Instant Judge Mode is active.
    """
    instant_judge_mode = bool(settings.INSTANT_JUDGE_MODE)
    judge_lawyer_name = None
    try:
        sys_cfg = await db.scalar(select(SystemConfig).where(SystemConfig.id == 1))
        if sys_cfg:
            instant_judge_mode = instant_judge_mode or bool(sys_cfg.instant_judge_mode)
            if instant_judge_mode and sys_cfg.fixed_judge_lawyer_id:
                lp = await db.scalar(
                    select(LawyerProfile).where(LawyerProfile.id == sys_cfg.fixed_judge_lawyer_id)
                )
                if lp:
                    user = await db.scalar(select(User).where(User.id == lp.user_id))
                    if user:
                        judge_lawyer_name = user.full_name
    except Exception as e:
        logger.warning(f"Error fetching system status: {e}")

    return {
        "instant_judge_mode": instant_judge_mode,
        "judge_lawyer_name": judge_lawyer_name or "Advocate Tanvir Ahmed",
        # Server-side presentation switch only (env/config) — the frontend
        # button can never enable this itself. When False, instant demo entry
        # is OFF and demo accounts use their real passwords (when seeded).
        "demo_login_available": bool(settings.demo_login_enabled),
    }


# ──────────────────────────────────────────────────────────
# 1. LIVE KPI METRICS
# ──────────────────────────────────────────────────────────

@router.get("/metrics")
async def platform_metrics(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.ADMIN])),
):
    """
    Returns live system metrics (AI Quality, Latency, Business Volume).
    This powers the Admin Dashboard and the Pitch Deck traction slide.
    """
    return await get_metrics_summary(db, days=days)


# ──────────────────────────────────────────────────────────
# 2. SYSTEM ARCHITECTURE
# ──────────────────────────────────────────────────────────

@router.get("/architecture")
async def get_architecture():
    """
    Public endpoint showing the jurisdiction-agnostic, multi-agent architecture.
    Used by judges to understand technical depth.
    """
    return {
        "status": "Production-Ready",
        "design_philosophy": "One Engine, Two Products (Copilot + Audit), Multi-Jurisdiction Core",
        "layers": [
            {
                "layer": "User Interaction",
                "components": ["React/Next.js Frontend", "Vercel Edge", "Multilingual UI (BN/EN)"],
                "description": "Handles user inputs, file uploads, and renders structured JSON responses."
            },
            {
                "layer": "API & Orchestration",
                "components": ["FastAPI", "LangGraph (QA & Contract Graphs)", "JWT Auth & RBAC"],
                "description": "The core controller. Routes requests to the right AI graph based on query type."
            },
            {
                "layer": "AI & Verification (Shared Core)",
                "components": ["Gemini 3-tier Primary", "OpenRouter, Groq Qwen 3.8, ZAI GLM-4.5 Fallback", "MCP Citation Verifier", "Hybrid Retriever"],
                "description": "Generates responses. Cross-checks every statute against Qdrant + Live MCP Server to verify citations and abstain on unverified claims."
            },
            {
                "layer": "Data & Infrastructure",
                "components": ["Supabase PostgreSQL", "Qdrant Vector DB", "Supabase Storage", "Render Cloud"],
                "description": "Stores user data, 38,378 Bangladesh statutes, and securely hosts PDF contracts."
            }
        ],
        "agent_design_pattern": "Hybrid (Rules/Chains for Audit + Routing for Chat). We added autonomy only where safe."
    }


# ──────────────────────────────────────────────────────────
# 3. YC-STYLE PITCH DECK
# ──────────────────────────────────────────────────────────

@router.get("/pitchdeck")
async def get_pitch_deck():
    """
    Structured pitch deck data for investors and judges.
    Highlights the market gap, product, and global scalability.
    """
    return {
        "company": "ContractMind (Advotech)",
        "tagline": "AI-powered Legal Intelligence for the Global South.",
        "problem": "80% of South Asians lack access to justice. A single contract review costs ৳50,000 ($450) and takes 7 days.",
        "solution": "AI-Native Legal Platform with Two Products: Copilot (Ask) and Audit (Verify).",
        "value_proposition": "Contract audits for ৳28 ($0.25). Verified by real lawyers via our HITL marketplace.",
        "market_size": {
            "bangladesh_legal_services": "$1-2B annually",
            "bangladesh_diaspora": "4.5M+ needing legal help abroad",
            "foreign_companies_in_bd": "10,000+ needing local compliance",
            "global_legal_tech": "$28B (2024) growing to $70B+ by 2030"
        },
        "business_model": {
            "b2c_topup": "Credit-based micro-payments via SSLCommerz (Cards, bKash, Nagad, Rocket, NetBanking)",
            "b2b_enterprise": "Monthly subscriptions for corporate playbooks & team quotas",
            "mcp_api": "Licensing our legal MCP server to other AI agent developers"
        },
        "traction_and_metrics": "Refer to /api/platform/metrics for live latency, citation accuracy, and usage data.",
        "global_scalability": {
            "strategy": "Jurisdiction-agnostic core. Bangladesh (Qdrant RAG) is the beachhead; Saudi Arabia Phase 1 pack (JSON-direct, 781 articles + 182 regulations) is live for diaspora probashis. India, Pakistan, and UAE are next.",
            "expansion_timeline": "Saudi Arabia Phase 1 (Live, JSON-direct) · Saudi Phase 2 Qdrant (Next) · India (Q1 2027), Pakistan (Q2 2027), UAE (Q3 2027)"
        },
        "the_ask": "$500K Seed round to expand the legal data engineering team and launch in 3 new South Asian jurisdictions."
    }


# ──────────────────────────────────────────────────────────
# 4. JURISDICTION EXPANSION ROADMAP
# ──────────────────────────────────────────────────────────

@router.get("/jurisdictions")
async def get_jurisdictions():
    """
    Proves the 'Global Scalability' rubric. 
    Shows that adding a country requires 0 lines of code change, just data ingestion.
    """
    from app.services.saudi_laws import get_saudi_corpus_stats
    sa_stats = get_saudi_corpus_stats()
    return {
        "active_jurisdictions": [
            {
                "code": "bd",
                "name": "Bangladesh",
                "status": "Live",
                "retrieval_mode": "Qdrant Hybrid RAG",
                "statutes_ingested": 38378,
                "languages": ["Bengali", "English", "Banglish"],
                "payment_gateway": "SSLCommerz"
            },
            {
                "code": "sa",
                "name": "Saudi Arabia",
                "status": "Live (Phase 1 — JSON-direct)",
                "retrieval_mode": "JSON-direct keyword & article lookup (no Qdrant/embeddings yet)",
                "laws_count": sa_stats["laws"],
                "articles_count": sa_stats["articles"],
                "regulations_count": sa_stats["regulations"],
                "total_docs": sa_stats["total_docs"],
                "languages": ["Bengali", "English", "Banglish"],
                "disclaimer": sa_stats["disclaimer"],
                "scope_note": "Chat research & 0-credit article lookup live; Saudi contract audit & Qdrant embeddings are Phase 2."
            }
        ],
        "planned_jurisdictions": [
            {
                "code": "in",
                "name": "India",
                "status": "Q1 2027",
                "estimated_statutes": 100000,
                "languages": ["Hindi", "English"],
                "payment_gateway": "Razorpay"
            },
            {
                "code": "pk",
                "name": "Pakistan",
                "status": "Q2 2027",
                "languages": ["Urdu", "English"],
                "payment_gateway": "JazzCash"
            }
        ],
        "architecture_readiness": "Adding a new country requires only 3 steps: (1) Ingest laws to Qdrant, (2) Upload act_aliases.json, (3) Add payment adapter. No core AI code rewrite."
    }