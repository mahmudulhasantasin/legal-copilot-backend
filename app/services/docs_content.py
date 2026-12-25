# app/services/docs_content.py
"""
Default content for the live /docs page (pitch deck + technical documentation).

Every fact here is sourced from the real system:
  - Market / business model numbers come from app/api/platform.py /pitchdeck.
  - Benchmark numbers are the banked 2026-11-15 benchmark run (real, zero mocks).
  - Changelog entries mirror the actual git history of this repository.

Admins can override any of these via PUT /api/docs/content — the values stored
in docs_config (JSON blobs) always win over these defaults (see merged_content).
"""

from __future__ import annotations

from typing import Any, Dict, List

from app.services.architecture_data import get_architecture_systems

# ──────────────────────────────────────────────────────────
# PITCH DECK (YC-style)
# ──────────────────────────────────────────────────────────

DEFAULT_PITCH_DECK: Dict[str, Any] = {
    "company": "Advotech Copilot",
    "team_name": "Team Outliers",
    "tagline": "AI-powered Legal Intelligence for the Global South",
    "one_liner": "AI contract audits for ৳28 ($0.25) — verified by real lawyers. Legal help that 80% of South Asians can actually afford.",
    "problem": {
        "headline": "Structural cost, language, and hallucination barriers in legal access",
        "points": [
            "4.64 million cases are pending across Bangladesh's judiciary (Parliamentary disclosure via The Daily Star, 31 March 2026), while practitioners manually cross-reference 1,384+ Acts.",
            "Legal texts are predominantly English/formal legalese whereas citizens transact in Bengali or Banglish; traditional chamber contract review takes days and is priced out of reach for freelancers and MSMEs.",
            "Generic LLMs fabricate non-existent sections, confuse foreign Indian/US law, and cite repealed statutes (e.g. Digital Security Act 2018 vs Cyber Security / Protection Acts).",
            "8.7 million Bangladeshi workers abroad (IOM Migration Snapshot 2024 / UN DESA; 4.9M+ in Western Asia/GCC) lack affordable access to verified local advocates.",
        ],
    },
    "solution": {
        "headline": "An AI-native legal platform with three verified pillars: Ask, Audit & Countersign",
        "points": [
            "Copilot Chat & Voice Mode: grounded legal Q&A over 38,378 Bangladesh Code sections (incl. 2026 amendments) in Bengali, English, and Banglish + Gemini/Whisper STT & Edge Neural TTS.",
            "ContractMind Audit: upload PDF, DOCX, or scanned image agreements (Chrome Lens hybrid OCR) for clause-by-clause risk scoring (35.4s p50 on benchmark), quote-grounded redlines, Stamp Act 1899 advisory, and DOCX export.",
            "Human-in-the-Loop marketplace: Bar-Council-verified advocates review and countersign AI audits under a 3-hour offer rotation and 3-day SLA refund guarantee.",
            "Enterprise ComplianceOS: corporate policy playbooks enforced as a second audit pass, pooled credit wallets, member quotas, and approved-member shared vaults.",
            "Saudi Arabia Phase 1 Diaspora Pack (JSON-direct): 10 laws (781 articles + 182 regulations = 963 docs) with safe fresh-session auto-switch, 4-layer BD/SA isolation, and verified Bangladesh Embassy / HRSD / WEWB support hotlines.",
        ],
    },
    "why_now": {
        "headline": "Three curves just crossed",
        "points": [
            "LLM reasoning quality crossed the reliability threshold for bilingual legal retrieval (our Bengali RAG is benchmarked, not claimed).",
            "Bangladesh digital payments (SSLCommerz: bKash, Nagad, Rocket, cards) make ৳28 micro-payments finally collectable.",
            "Legal-tech in the Global South is still near-empty: global legal AI spends its budget on US/UK corpora, leaving 1.7B people underserved.",
        ],
    },
    "product_demo": {
        "headline": "Live, judgeable, and real",
        "points": [
            "Contract audit: upload a real PDF → severity-ranked findings with clause citations (typically under 3 min; 35.4s p50 on benchmark).",
            "Grounded chat: ask in Banglish ('সামান্য চুক্তি ভাঙলে কী হবে?') → answer cites the exact statute.",
            "Every AI claim is verifiable: citation precision and retrieval metrics are published on the live metrics page, not slideware.",
            "Open the app: the deployment is live on Render; /api/health pings the database and vector store in real time.",
        ],
    },
    "market": {
        "headline": "$1-2B Bangladesh legal services → $70B+ global legal tech by 2030",
        "points": [
            "Bangladesh legal services market: $1-2B annually, almost entirely offline.",
            "Beachhead wedge: contracts — high-frequency, high-pain, low-judgment work AI does reliably today.",
            "10,000+ foreign companies operating in Bangladesh need local compliance review.",
            "Global legal-tech: $28B (2024) growing to $70B+ by 2030; South Asia is the unclaimed chunk.",
        ],
    },
    "business_model": {
        "headline": "Three revenue engines, one billing rail",
        "points": [
            "B2C top-up: credit-based micro-payments via SSLCommerz (cards, bKash, Nagad, Rocket, NetBanking) — audited full engine with ledger, fulfilment and expiry cron.",
            "B2B enterprise: monthly subscriptions for corporate playbooks, team quotas and shared workspaces.",
            "MCP licensing: our legal MCP server (act lookup, section retrieval, case-law search) is licensable to other AI agent developers.",
        ],
    },
    "traction": {
        "headline": "Real numbers, zero mocks",
        "points": [
            "Contract Audit benchmark: 77.8% pass rate (28/36), 91.7% overall risk accuracy (33/36), 100% domain accuracy and 100% playbook detection on the 126-case suite.",
            "RAG benchmark (126-case suite, 2026-12-11): Act Hit@K 90.4%, MRR 0.8418, citation grounding 94.4%; Bengali alias resolution included in gold set.",
            "Prompt-injection defense: 100% on the 126-case benchmark \u2014 out-of-scope and fabricated-section attacks deterministically blocked/abstained.",
            "Full backend test suite: 261 unit and integration tests collected across 21 modules, including Saudi Phase 1 isolation, repealed-law gate, and security regression tests.",
            "38,378 Bangladesh statutes ingested; payments engine (SSLCommerz + ledger) fully built and deployed.",
        ],
    },
    "competition": {
        "headline": "Global tools don't read Bengali; local lawyers don't scale",
        "points": [
            " Harvey / general LLMs: strong English, weak Bengali grounding, hallucinate statutes — we retrieve then generate, with deterministic guards.",
            "Traditional firms: 7 days + ৳50,000 per review vs our < 3 min + ৳28.",
            "Local legal aggregators: directories, not AI — no audit engine, no payments, no benchmarks.",
        ],
    },
    "unique_advantage": {
        "headline": "Benchmarked bilingual legal RAG + a lawyer marketplace no pure-AI rival has",
        "points": [
            "3,791-alias index + hybrid 2-path retrieval: reproducible accuracy numbers, not vibes.",
            "Deterministic safety layer: foreign-jurisdiction and non-existent-section guards make hallucination a test case, not a hope.",
            "HITL marketplace converts AI speed into lawyer-verified trust — a two-sided moat an LLM wrapper cannot copy.",
            "MCP server means our legal data becomes infrastructure for the whole agent ecosystem.",
        ],
    },
    "go_to_market": {
        "headline": "Land on contracts, expand into conversations",
        "points": [
            "Phase 1: young professionals & SMEs signing first rental/employment/vendor contracts (pay-per-audit, zero friction).",
            "Phase 2: law students & junior lawyers via Lawyer Research Mode and the MCP server.",
            "Phase 3: enterprises with playbooks + quotas; diaspora via remittance-friendly pricing.",
        ],
    },
    "vision": {
        "headline": "The default legal layer for the Global South",
        "points": [
            "Jurisdiction-agnostic core: Bangladesh (Qdrant RAG) is the beachhead and Saudi Arabia Phase 1 (JSON-direct, 963 docs) is already live; Saudi Phase 2 (Qdrant + Arabic advisor spot-check), India (Q1 2027), Pakistan (Q2 2027), and UAE (Q3 2027) follow the same modular path.",
            "Every statute, every language, every contract type — one AI layer humans trust enough to countersign.",
        ],
    },
    "the_ask": "$500K seed to expand the legal data engineering team and launch 3 new South Asian jurisdictions.",
}

# ──────────────────────────────────────────────────────────
# TECH DOCS
# ──────────────────────────────────────────────────────────

DEFAULT_TECH_DOCS: Dict[str, Any] = {
    "product_overview": {
        "what_it_does": "Backend API for an AI-native Bangladesh legal platform: grounded bilingual legal chat (incl. 2026 amendments & Voice Mode), fast contract audits (typically under 3 min; 35.4s p50 on benchmark) with DOCX redlines & OCR, HITL advocate marketplace, enterprise playbooks, SSLCommerz v4 payments, and a FastMCP legal server.",
        "target_users": ["General users (Bengali/English/Banglish)", "Lawyers (research mode + marketplace)", "Enterprises (playbooks, quotas, shared audits)", "AI agent developers (MCP server)"],
        "core_use_cases": ["Ask a legal question with statute citations", "Audit a contract PDF for risky/missing clauses", "Get a lawyer to countersign an AI audit", "Buy credits and manage enterprise teams"],
    },
    "feature_matrix": [
        {"name": "AI Contract Audit (PDF/DOCX/IMG → severity-ranked findings)", "status": "LIVE", "note": "35.4s p50, 77.8% pass rate (28/36), 91.7% risk accuracy, 100% playbook detection, verbatim quote grounding & Stamp Act 1899 advisory"},
        {"name": "Grounded Legal Chat (RAG over 1,384 Acts)", "status": "LIVE", "note": "Act Hit@K 90.4%, MRR 0.8418, citation grounding 94.4% across 38,378 sections"},
        {"name": "2026 Enactments & Amendment Expansion", "status": "LIVE", "note": "Ingested 2026 Labour (Amendment), Cyber Protection, Personal Data Protection, Commercial Court & NI/CrPC/CPC amendments"},
        {"name": "Voice Mode (Bangla/Banglish STT + Edge Neural TTS)", "status": "LIVE", "note": "Gemini multimodal STT + Groq Whisper (whisper-large-v3) + Microsoft Edge Neural TTS"},
        {"name": "Annotated DOCX Redlines, Cache & HMAC Share Links", "status": "LIVE", "note": "python-docx +/- redlines, SHA-256 memo cache, Deal Preferences, Deadlines Timeline & /shared/{token}"},
        {"name": "HITL Lawyer Marketplace (3h/3d SLA & Payouts)", "status": "LIVE", "note": "5-factor ranking, 3-hour offer rotation, 3-day SLA auto-refund, digital seal & bKash/Nagad/Rocket/Bank payouts"},
        {"name": "Credits & Payments (SSLCommerz v4 + FOR UPDATE Ledger)", "status": "LIVE", "note": "MD5 verify_sign + Order Validation API, idempotent fulfillment & 24h expiry cron (sandbox keys on demo)"},
        {"name": "Legal MCP Server (8 public legal tools + 3 gated internal)", "status": "LIVE", "note": "FastMCP Streamable HTTP (MCP SDK 1.30) with DNS-rebinding shield & comma-join-safe read-only SQL"},
        {"name": "Enterprise Workspaces, Playbooks & Vault", "status": "LIVE", "note": "Playbook 2nd-pass audit enforcement, pooled wallets, member quotas & approved-member vault"},
        {"name": "Deterministic Hallucination & Injection Guards", "status": "LIVE", "note": "Foreign-jurisdiction guard, non-existent-section guard & output leak scrubbing (100% injection defense)"},
        {"name": "Hybrid PDF OCR & Subprocess Sandbox", "status": "LIVE", "note": "pypdfium2 + Pillow + Chrome Lens OCR inside stripped-env subprocess (16/17 OCR cases = 94.1%)"},
        {"name": "Saudi Arabia Phase 1 Diaspora Pack (JSON-direct)", "status": "LIVE", "note": "10 laws (781 articles + 182 regs = 963 docs), safe fresh-session auto-switch, 4-layer BD/SA isolation, local verifier, ?jurisdiction=sa popup & verified Embassy/HRSD/WEWB hotlines"},
        {"name": "Deterministic Repealed-Law Currency Gate", "status": "LIVE", "note": "Blocks repealed/superseded statutes (DSA 2018 -> CSA 2023 -> সাইবার সুরক্ষা আইন, ২০২৬) across verifier, contract audit & MCP"},
        {"name": "India / Pakistan / UAE & Saudi Phase 2", "status": "PLANNED", "note": "Saudi Qdrant sa_laws_e5_small + Arabic spot-check by Riyadh NRB advisor; India/PK/UAE Q1-Q3 2027"},
    ],
    "architecture_mermaid": """flowchart LR
    UI[Web Client] -->|HTTPS JWT| API[FastAPI Backend]
    API --> AUTH[Auth / RBAC / token_version]
    API --> CHAT[Chat Router - LangGraph qa_graph]
    API --> AUDIT[Contract Router - Audit Graph]
    API --> PAY[Payments - SSLCommerz + Ledger]
    API --> LAW[Lawyer Marketplace - HITL SLA]
    API --> DOCS[/docs Module - this page/]
    CHAT --> RET[H Hybrid 2-path Retriever]
    RET --> Q[(Qdrant Cloud - e5-small)]
    RET --> PG[(Supabase PostgreSQL - 1384 acts)]
    CHAT --> LLM[LLM Ladder - Gemini -> OpenRouter -> Groq -> ZAI]
    AUDIT --> LLM
    PAY --> PG
    LAW --> PG
    DOCS --> PG
    MCP[Legal MCP Server - FastMCP 8 public tools] --> RET""",
    "dataflow_mermaid": """flowchart LR
    IN[Input: question or PDF] --> PRE[Language detect + route guard]
    PRE -->|chat| RET2[Hybrid retrieval: acts + case-law]
    PRE -->|audit| PARSE[PDF parse / OCR + clause split]
    RET2 --> GEN[LLM generation with citations]
    PARSE --> RULE[Rule verification layer + playbooks]
    RULE --> SEV[Severity ranking]
    GEN --> GUARD[Leak / injection / absence guards]
    SEV --> OUT[Output: cited answer or audit memo]
    OUT --> FB[metric_events feedback + live metrics]""",
    "tech_stack": [
        {"layer": "Backend", "items": "FastAPI (async), SQLAlchemy 2, Pydantic, LangGraph agent graphs"},
        {"layer": "AI", "items": "Gemini 3-tier waterfall → OpenRouter (Muse Spark) → Groq Qwen 3.8 27B → Z.AI GLM-4.5 (last resort); hybrid 2-path retriever + 2026 amendment expansion, deterministic guards; local Ollama models evaluated dev-time only (quick benchmark, Dec 2026: deepseek-r1:8b, gemma2:9b, llama3.1:8b, qwen2.5:7b — production remains the cloud waterfall; evidence: scripts/benchmark/models.json + scripts/benchmark/reports/benchmark_local_*_quick_*.json)"},
        {"layer": "Data", "items": "Supabase PostgreSQL, Qdrant Cloud (e5-small inference), 3,791-alias / 1,384-act index (38,378 sections)"},
        {"layer": "Payments", "items": "SSLCommerz (cards, bKash, Nagad, Rocket, NetBanking), credit ledger + expiry cron"},
        {"layer": "Infra", "items": "Render (auto-deploy on push), health checks ping DB + vector store"},
        {"layer": "Integrations", "items": "MCP server (FastMCP, 8 public + 3 gated internal tools), email OTP, cron scheduler"},
    ],
    "api_docs": [
        {"group": "Auth", "endpoints": "POST /api/auth/register/email · /verify-otp · /login · /forgot-password", "auth": "JWT + token_version revocation"},
        {"group": "Chat", "endpoints": "POST /api/chat (grounded Q&A, persona routing, case-law search)", "auth": "JWT; credits per message"},
        {"group": "Contract Audit", "endpoints": "POST /api/contracts/upload · GET /api/contracts/history · download", "auth": "JWT + BOLA owner/enterprise check"},
        {"group": "Payments", "endpoints": "POST /api/payments/initiate · SSLCommerz callback + IPN · ledger", "auth": "JWT + signed gateway callbacks"},
        {"group": "Lawyer", "endpoints": "Inquiries, SLA queue, countersigning, profiles", "auth": "JWT, LAWYER role gates"},
        {"group": "Platform", "endpoints": "GET /api/platform/metrics · /architecture · /pitchdeck · /jurisdictions", "auth": "Public"},
        {"group": "Docs", "endpoints": "GET /api/docs/access · /content · /team · /live-stats · /export.md", "auth": "Public when visibility window open; admin bypass"},
        {"group": "System", "endpoints": "GET /health · GET / · GET /api/docs (Swagger UI)", "auth": "Public"},
    ],
    "data_layer": {
        "sources": ["38,378 Bangladesh statute sections / 1,384 acts (3,791 bilingual aliases) in the vector & act store — base corpus from HuggingFace dataset Ashik2380/bdlaws (43,071 section rows / 1,469 acts, itself scraped from official bdlaws.minlaw.gov.bd), supplemented by team scraping of bdlaws for missing/new acts (scripts/scrape_bdlaws_act.py, scripts/update_laws_batch.py)", "Gold benchmark sets (contract, RAG, hallucination, OCR) maintained as executable tests", "No user data is scraped — uploads are user-initiated only"],
        "storage": "Supabase PostgreSQL (users, chats, memos, ledger, metric_events, docs_config) + Qdrant Cloud for vectors",
        "privacy": "OTP codes masked in emails, JWT token_version revocation, PII redacted in the browser on chat & .txt uploads and scrubbed server-side (sanitize_pii_reversible) before LLM calls on binary PDF/DOCX/images (original files owner-only in Supabase Storage), traversal-proof temp file handling for uploads",
    },
    "ai_layer": {
        "models": "Google Gemini 3-tier → OpenRouter (Muse Spark) → Groq Qwen 3.8 27B → Z.AI GLM-4.5 (last resort); local Ollama models evaluated dev-time only in quick benchmark (Dec 2026: deepseek-r1:8b, gemma2:9b, llama3.1:8b, qwen2.5:7b; 17 executed cases each — reports in scripts/benchmark/reports/, profiles in scripts/benchmark/models.json). Production serves cloud APIs exclusively; no local runtime ships.",
        "retrieval": "Hybrid 2-path retriever (3,791 bilingual aliases + 2026 amendment auto-expansion → Qdrant dense 0.36 cutoff + FastMCP precedent lookup). Act Hit@K 90.4%, MRR 0.8418 on the tracked 126-case benchmark (2026-12-11).",
        "personalization": "Persona routing (GENERAL vs LAWYER vs ENTERPRISE) adapts tone and playbook enforcement, never retrieval accuracy — all grounded on the verified 38,378-section corpus.",
        "explainability": "Every answer carries act + section citations; contract findings reference verbatim grounded quotes (unverified redlines withheld); guards return deterministic refusals instead of silent guesses.",
    },
    "performance": {
        "load_expectation": "Single-region launch (Bangladesh): 35.4s contract audit p50 and 10.4s overall p50 on the 126-case benchmark; async SQLAlchemy pool (pool_size=15, max_overflow=10, statement_cache_size=0 for PgBouncer).",
        "optimization": "Async FastAPI everywhere, APScheduler background cron for 3h/3d SLA & expiry, SHA-256 contract memo caching, parallel 4-clause audit batching, boilerplate skipping, and 4-tier LLM retry waterfall.",
    },
    "security": {
        "auth": "JWT with token_version revocation (logout bumps version), OTP-verified signup, RBAC (GENERAL/LAWYER/ENTERPRISE/ADMIN), production fails fast on weak SECRET_KEY.",
        "rbac": "Role-gated routers; enterprise members require admin approval; downloads use explicit owner-or-enterprise checks (BOLA-hardened).",
        "data_protection": "Prompt-injection hardening + leak guards on audit output, traversal-proof temp files, OTP masking, admin-only docs/publish controls.",
    },
}

# ──────────────────────────────────────────────────────────
# ROADMAP + CHANGELOG
# ──────────────────────────────────────────────────────────

DEFAULT_ROADMAP: Dict[str, Any] = {
    "short_term": [
        "Close the two remaining benchmark rotation fails (OCR table-PDF, RAG edge cases)",
        "Ship the 180-sec product video + submission polish",
        "Docs page admin panel refinements (drag/drop section ordering)",
    ],
    "mid_term": [
        "Visual drag-and-drop compliance playbook designer & CI/CD legal linting",
        "Enterprise ERP/HRIS (SAP, Oracle, Workday) automated billing & SSO integration",
        "MCP server public licensing program",
        "Dispute-preparation assistant (notice drafting, timeline building)",
    ],
    "long_term": [
        "India launch (Q1 2027) — 100,000 statute ingestion, Razorpay rail",
        "Pakistan (Q2 2027) and UAE (Q3 2027) following the same zero-code expansion path",
        "Lawyer network expansion into diaspora-heavy markets (UK, US, Gulf)",
    ],
}

DEFAULT_CHANGELOG: List[Dict[str, Any]] = [
    {"date": "2026-12-25", "version": "v1.5.0", "changes": [
        "Launched Saudi Arabia Phase 1 Diaspora Pack (JSON-direct: 10 laws, 781 articles + 182 regulations = 963 docs) with safe fresh-session auto-switch & 4-layer BD/SA isolation",
        "Added verified Bangladesh Embassy Riyadh, Jeddah Consulate, Probashbondhu (WEWB), and Saudi HRSD (19911) contacts to SA responses + fixed 'আটকে' retrieval edge case",
        "Wired deterministic repealed-law currency gate across verifier, contract audit, and MCP; live end-to-end verified on real LLM (SA-1 Art 107/94, SA-2 sticky follow-up, SA-3 Iqama Art 55, BD regression NI Act 138/141)",
        "Backend suite expanded to 261 tests collected across 21 modules (incl. 27/27 test_saudi_laws.py)",
    ]},
    {"date": "2026-12-16", "version": "v1.4.0", "changes": [
        "Hardened docs admin RBAC ([UserRole.ADMIN]), enterprise member approval BOLA, MCP comma-join SQL allowlist, SSLCommerz IPN store_passwd guard, Google OAuth merge, and Markdown link sanitization",
        "202/202 backend pytest cases passing in CI; added Pillow to production requirements for Docker PDF OCR",
        "Ingested 2026 enactments & amendment laws (Labour, Cyber Protection, PDP, Commercial Court) with post-cutoff router fast-path",
        "Completed 126-case production benchmark (73.8% pass, 94.4% citation grounding, 35.4s contract p50) + dev-time local Ollama quick evaluations",
    ]},
    {"date": "2026-11-20", "version": "v1.0.0", "changes": [
        "Official submission: production-grade sovereign legal copilot & contract audit intelligence",
        "Applied comprehensive OWASP security hardening, rate-limiting, and regression test suite (202/202 passing)",
        "Grounded statutory legal research across 38,378 Bangladesh statute sections with citation-verified answers (94.4% grounded on the tracked benchmark)",
        "Full client-side sovereign PII redaction and enterprise compliance playbook engine",
    ]},
    {"date": "2026-11-15", "version": "v1.0.0-rc2", "changes": [
        "Live /docs module: models, API router, access scheduler, and architecture explorer",
        "Deterministic cited_cases backfill from referenced live precedents",
        "MCP tool-call retry ladder — survives Render SSE stream disconnects",
        "Case-law search now fires on doctrine/precedent lawyer queries",
    ]},
    {"date": "2026-11-12", "version": "v1.0.0-rc1", "changes": [
        "Initial architecture milestone: Advotech Copilot, ContractMind PDF audit, and SSLCommerz billing",
        "Solve-batch: foreign-jurisdiction router guard, non-existent-section absence guard",
        "Injection hardening + leak guards; JWT token_version revocation + logout",
    ]},
]

DEFAULT_CUSTOM_SECTIONS: List[Dict[str, Any]] = []


def merged_content(cfg) -> Dict[str, Any]:
    """
    Merge the singleton DocsConfig row with defaults.
    Admin-stored JSON blobs win; missing/null fields fall back to defaults so
    the /docs page is never empty ("trust the data as real").
    """
    pitch = dict(DEFAULT_PITCH_DECK)
    stored_pitch = cfg.pitch_deck or {}
    for key, value in stored_pitch.items():
        if value is not None:
            pitch[key] = value

    if not pitch.get("company") or "ContractMind" in str(pitch.get("company")):
        pitch["company"] = "Advotech Copilot"

    tech = dict(DEFAULT_TECH_DOCS)
    stored_tech = cfg.tech_docs or {}
    for key, value in stored_tech.items():
        if value is not None:
            tech[key] = value

    roadmap = dict(DEFAULT_ROADMAP)
    stored_roadmap = cfg.roadmap or {}
    for key, value in stored_roadmap.items():
        if value is not None:
            roadmap[key] = value

    changelog = cfg.changelog if cfg.changelog else DEFAULT_CHANGELOG
    custom = cfg.custom_sections if cfg.custom_sections else DEFAULT_CUSTOM_SECTIONS

    return {
        "pitch_deck": pitch,
        "tech_docs": tech,
        "roadmap": roadmap,
        "changelog": changelog,
        "custom_sections": custom,
        "architecture_systems": get_architecture_systems(),
    }


# ──────────────────────────────────────────────────────────
# MARKDOWN EXPORT
# ──────────────────────────────────────────────────────────

def _md_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


def _md_block(title: str, data: Any, depth: int = 0) -> str:
    """Recursively render dicts/lists as Markdown (used by the .md export)."""
    lines: List[str] = []
    if isinstance(data, dict):
        if title:
            lines.append(f"{'#' * (depth + 2)} {title}\n")
        for key, value in data.items():
            if isinstance(value, (dict, list)):
                lines.append(_md_block(_key_to_title(key), value, depth + 1))
            elif value is not None:
                lines.append(f"- **{_key_to_title(key)}:** {_md_scalar(value)}")
        lines.append("")
    elif isinstance(data, list):
        if title:
            lines.append(f"{'#' * (depth + 2)} {title}\n")
        for item in data:
            if isinstance(item, dict):
                for key, value in item.items():
                    if isinstance(value, (dict, list)):
                        lines.append(_md_block(_key_to_title(key), value, depth + 1))
                    elif value is not None:
                        lines.append(f"- **{_key_to_title(key)}:** {_md_scalar(value)}")
                lines.append("")
            else:
                lines.append(f"- {_md_scalar(item)}")
        lines.append("")
    elif data is not None:
        if title:
            lines.append(f"{'#' * (depth + 2)} {title}\n")
        lines.append(f"{_md_scalar(data)}\n")
    return "\n".join(lines)


def _key_to_title(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


def build_markdown(content: Dict[str, Any], team: List[Dict[str, Any]], stats: Dict[str, Any], schedule: Dict[str, Any]) -> str:
    """Build the full Markdown export of the /docs page."""
    pitch = content.get("pitch_deck", {})
    tech = content.get("tech_docs", {})
    out: List[str] = []
    out.append(f"# {pitch.get('company', 'Advotech Copilot')} — Live Documentation & Pitch Deck\n")
    out.append(f"> {pitch.get('tagline', '')}\n")
    out.append(f"> {pitch.get('one_liner', '')}\n")

    out.append(_md_block("Pitch Deck", pitch))
    out.append(_md_block("Technology & Architecture", tech))
    out.append(_md_block("Roadmap", content.get("roadmap", {})))
    out.append(_md_block("Changelog", content.get("changelog", [])))
    out.append(_md_block("Custom Sections", content.get("custom_sections", [])))

    out.append("## Team\n")
    for m in team:
        email = f" — {m['email']}" if m.get("email") else ""
        out.append(f"- **{m['full_name']}** ({m['role']}){email}")
    out.append("")

    out.append("## Live System Stats\n")
    for key, value in stats.items():
        out.append(f"- **{_key_to_title(key)}:** {_md_scalar(value)}")
    out.append("")

    out.append("## Visibility Schedule\n")
    out.append(f"- Visibility: {schedule.get('visibility')}")
    out.append(f"- Start: {schedule.get('schedule_start') or '—'}")
    out.append(f"- End: {schedule.get('schedule_end') or '—'}")
    out.append("")
    out.append(f"_Exported {schedule.get('exported_at', '')}_")
    return "\n".join(out)


# Optional: keep import surface explicit
__all__ = [
    "DEFAULT_PITCH_DECK",
    "DEFAULT_TECH_DOCS",
    "DEFAULT_ROADMAP",
    "DEFAULT_CHANGELOG",
    "DEFAULT_CUSTOM_SECTIONS",
    "merged_content",
    "build_markdown",
]
