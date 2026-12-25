# Project Context

> Status: INITIALIZED
> Last Verified: 2026-11-13
> Engine Version: 1.0.0

## Project identity
- Name: ContractMind API (Advotech Copilot Backend)
- Purpose: AI-powered legal copilot, statutory research assistant, and contract compliance auditor specialized for Bangladesh Law, featuring a Human-in-the-Loop (HITL) verified lawyer review marketplace.
- Repository root: `c:\Users\tasin\Downloads\test\legal-copilot-backend`
- Primary languages: Python 3.11+
- Main frameworks: FastAPI 0.115+, LangGraph 0.2+, LangChain Core 0.3+, SQLAlchemy 2.0+ (AsyncIO), Pydantic v2
- Runtime / package managers: CPython 3.11/3.14, pip / virtualenv, Docker (Python 3.11-slim)

## System overview
- Entry points:
  - Web Server: `app.main:app` via Uvicorn (`uvicorn app.main:app --host 0.0.0.0 --port 7860`)
  - Standalone MCP Server: `app/services/mcp_server.py` (`FastMCP("Bangladesh-Legal-MCP-Server")`)
  - Database Initialization Script: `scripts/init_db.py`
  - Law Re-ingestion Script: `scripts/reingest_small.py`
- Major applications/services:
  - Legal Chat Copilot: Hybrid RAG over 35,000+ Bangladesh statutes + Live MCP Precedent Web Search.
  - Contract Risk Auditor: Statutory conflict detection, clause redlining, and enterprise playbook enforcement.
  - Human-in-the-Loop (HITL) Marketplace: Ranked lawyer matching, 3-hour offer timeouts, 3-day global SLA tracking, and multi-channel lawyer payout workflow (bKash, Nagad, Rocket, Bank Transfer).
  - Credit & Payment Engine: Opaque credit consumption ledger, SSLCommerz v4 online checkout (Sandbox/Live) with Order Validation API & IPN MD5 verification.
- Main execution flow:
  - User Query -> `app.api.chat:process_chat_query` -> Credit deduction (row-locked) -> `app.agents.qa_graph` (`classify_query` -> `retrieve` -> `generate_answer`) -> MCP citation verification -> Structured response.
  - Contract Upload -> `app.api.contract:upload_and_audit` -> Credit deduction -> Document text extraction (`pypdf`/`docx`/OCR) -> `app.agents.contract_graph` (`retrieve_statutes` -> `analyze_risks`) -> DB ContractMemo storage.
- External integrations:
  - Supabase PostgreSQL: Relational database via `asyncpg` (`statement_cache_size=0`).
  - Supabase Storage: Document storage bucket for uploaded contracts and lawyer proofs.
  - Qdrant Cloud: Vector database for semantic and filtered statutory search (`bd_laws_e5_small` collection).
  - Remote Legal MCP Server: `https://bd-legal-mcp-server-z1ea.onrender.com/mcp` (Streamable HTTP MCP Client).
  - LLM Providers (3-tier auto-fallback chain via `CustomFallbackLLM`): Google Gemini API (Primary: `gemini-3.5-flash-lite`) -> Z.ai/Zhipu GLM OpenAI-compatible API (`glm-4.5-flash`, thinking disabled to kill 11-57s latency spikes) -> Groq API (`qwen/qwen3.8-27b`). `PRIMARY_LLM` env can override primary to `zai` or `groq`.
  - Search Providers: Tavily API (Tier 1 Bangladesh Gov and Tier 2 News domains) and DuckDuckGo (`duckduckgo-search`).
  - Email Notification: Google Gmail API (OAuth 2.0) and standard SMTP with local log fallback.
- Law corpus maintenance:
  - `data/laws/` holds per-act JSON files (Contract Act/Labour/ICT/Cyber Security/Telecom/Copyright/PDPA/etc.), `bdlaws_index.json` (master index), and `all_bangladesh_laws.json` (merged corpus; a `.bak-20261113` backup exists untracked).
  - `scripts/scrape_bdlaws_act.py` scrapes acts from bdlaws.minlaw.gov.bd into `data/laws/`.

## Architecture
- Architectural style: Asynchronous REST API + Modular Graph-based AI Agent Pipeline (LangGraph).
- Frontend: Decoupled Next.js / React application deployed on Vercel (`advotech-copilot.vercel.app`).
- Backend: FastAPI async service with modular routers under `app/api/` and shared service layer under `app/services/`.
- Data layer:
  - Relational: SQLAlchemy AsyncSession with PostgreSQL (Supabase) using async connection pool.
  - Vector: Qdrant Cloud vector collection (`bd_laws_e5_small`, 384 dimensions, Cosine metric, `intfloat/multilingual-e5-small` embeddings).
- Background jobs / queues:
  - APScheduler `AsyncIOScheduler` running in `app/services/cron.py`:
    - 15-minute interval: Expired HITL 3-hour lawyer offer rotation, lawyer submit deadline enforcement.
    - 1-hour interval: Global 3-day SLA breach refund execution, pending SSLCommerz payment expiration (24h).
- Authentication / authorization:
  - JWT Bearer tokens with HS256 (`python-jose`).
  - Role-based Access Control (RBAC): `GENERAL`, `LAWYER`, `ENTERPRISE_ADMIN`, `ENTERPRISE_MEMBER`, `ADMIN`.
  - Multi-tenancy: Enterprise members isolated by `enterprise_id` with company admin approval workflows.
- Deployment/runtime:
  - Hugging Face Spaces / Render Cloud: Containerized via Dockerfile (`EXPOSE 7860`, non-root/standard uvicorn entry).
  - Render dynamic port binding delay (5s sleep before starting background scheduler to unblock Uvicorn bind).

## Key modules
| Module/path | Responsibility | Important symbols | Depends on |
|---|---|---|---|
| `app/main.py` | App entry point, lifespan, CORS, and router registration | `app`, `lifespan`, `health_check` | `app.api.*`, `app.core.database`, `app.services.cron` |
| `app/config.py` | Environment configuration using Pydantic Settings | `Settings`, `settings` | `pydantic_settings`, `dotenv` |
| `app/core/database.py` | Async SQLAlchemy engine, session dependency, and PG enum sync | `engine`, `AsyncSessionLocal`, `Base`, `get_db`, `collect_postgres_enum_values`, `sync_postgres_enums` | `sqlalchemy.ext.asyncio` |
| `app/core/security.py` | Password hashing, JWT token handling, RBAC dependencies, credit deduction & refund | `get_current_user`, `require_roles`, `check_and_deduct_credits`, `refund_credits`, `detect_language` | `app.models.*`, `app.core.database`, `bcrypt`, `jose` |
| `app/core/pricing.py` | Single source of truth for credit pricing, BDT values, and packages | `SERVICE_PRICING`, `DEFAULT_PACKAGES`, `get_audit_cost`, `get_service_cost` | `app.models.user.UserRole` |
| `app/core/tier_limits.py` | Tier limits for chat sessions, messages, and caps | `TIER_LIMITS`, `get_chat_limits`, `get_session_limit` | `app.models.user.UserRole` |
| `app/models/` | SQLAlchemy declarative database models | `User`, `Enterprise`, `LawyerProfile`, `Contract`, `ContractMemo`, `Payment`, `AuditLog`, `ChatSession`, `ChatMessage`, `MetricEvent` | `app.core.database.Base` |
| `app/services/llm_provider.py` | Centralized LLM factory with Gemini primary, ZAI (GLM) mid-tier, and Groq fallback | `CustomFallbackLLM`, `get_llm`, `get_chat_llm` | `langchain_google_genai`, `langchain_groq`, `langchain_openai` |
| `app/services/vector_store.py` | Qdrant Cloud client with cloud inference support | `QdrantVectorManager`, `vector_manager` | `qdrant_client`, `app.config` |
| `app/services/retriever.py` | Production hybrid retriever (Targeted Scroll + Dense Search + Fusion) | `ProductionHybridRetriever`, `hybrid_retriever` | `app.services.vector_store`, `app.services.query_analyzer`, `app.services.legal_normalizer` |
| `app/services/legal_normalizer.py` | Act alias resolution and Bengali/English section normalization | `resolve_act_robust`, `normalize_act`, `normalize_section`, `get_section_variants` | `act_aliases.json` |
| `app/services/query_analyzer.py` | Dynamic LLM-driven legal query analyzer and act/section extractor | `analyze_query_dynamically`, `AnalyzedQuery` | `app.services.llm_provider` |
| `app/services/saudi_laws.py` | Saudi Arabia Phase 1 JSON-direct legal corpus (10 laws, 781 articles + 182 regulations = 963 docs; no Qdrant/embeddings yet) | `search_saudi_laws`, `lookup_saudi_article`, `get_saudi_corpus_stats`, `load_saudi_corpus` | `json`, `functools`, `re` |
| `app/services/verifier.py` | Statutory citation and precedent verifier via remote MCP (BD) or local check (SA Phase 1) | `CitationVerifier`, `verifier` | `mcp`, `app.services.mcp_server` |
| `app/services/mcp_server.py` | FastMCP standalone server for live web search and citation verification | `mcp`, `search_live_bd_judgements`, `get_statute_by_section`, `verify_legal_citation` | `mcp.server.fastmcp`, `tavily`, `duckduckgo_search` |
| `app/services/voice.py` | Voice Mode STT (Gemini multimodal primary for Bangla/Banglish/auto + `whisper-large-v3-turbo` via Groq for English/fallback) and Microsoft Edge Neural TTS (`edge-tts`) | `transcribe_audio`, `synthesize_speech`, `prepare_text_for_tts`, `resolve_tts_voice` | `groq`, `google-genai`, `edge_tts`, `app.core.security` |
| `app/services/ingestion.py` | Document parser (PDF, DOCX, Images). OCR is the DEFAULT path; a PDF page is read directly only when its text layer is positively verified as clean English digital text (`_is_digital_text_trustworthy`), otherwise it is rendered and OCR'd per page | `DocumentProcessor`, `extract_text_from_file`, `_is_digital_text_trustworthy`, `_should_run_pdf_ocr`, `_run_hybrid_ocr` | `pypdf`, `docx`, `pdf2image`/`pypdfium2`, `chrome_lens_py`, `google-cloud-vision` |
| `app/services/clause_segmenter.py` | Structural AST parser, domain classifier, missing mandatory clause detector, and Stamp Act advisory | `extract_clauses_from_text`, `classify_contract_domain`, `detect_missing_mandatory_provisions`, `generate_stamp_duty_advisory` | `re`, `logging` |
| `app/services/contract_enhancements.py` | Quick deal preferences, deterministic preference checks, page-indexed source extraction, deadline timeline, HMAC share tokens | `deal_preferences_to_playbook_rules`, `run_deal_preference_checks`, `extract_source_pages`, `extract_deadlines_timeline`, `create_share_token`, `verify_share_token` | `app.config` |
| `app/services/playbook_parser.py` | Extracts compliance rules from company policy documents | `extract_playbook_text`, `parse_playbook_to_rules` | `app.services.llm_provider`, `app.services.ingestion` |
| `app/services/lawyer_assignment.py` | HITL ranking algorithm, offer rotation, and SLA monitoring | `rank_lawyers_for_task`, `assign_next_offer`, `process_sla_breaches` | `app.models.*`, `app.services.email_service` |
| `app/services/email_service.py` | Email notifications (Gmail API / SMTP) with demo fallback | `send_otp_email`, `send_lawyer_offer_email`, `send_sla_refund_email` | `google-api-python-client`, `smtplib` |
| `app/services/cron.py` | Background APScheduler lifecycle and scheduled periodic tasks | `start_scheduler`, `shutdown_scheduler`, `cron_15_minutes`, `cron_1_hour` | `apscheduler`, `app.services.lawyer_assignment` |
| `app/services/metrics.py` | Performance and telemetry logging, event tracking, and KPI summaries | `track_event`, `timed_event`, `get_metrics_summary` | `app.models.metrics.MetricEvent` |
| `app/services/sslcommerz.py` | Async SSLCommerz v4 client (checkout session, validation, query, IPN MD5 verification) | `SSLCommerzService`, `sslcommerz_service` | `httpx`, `app.config` |
| `app/services/payment_fulfillment.py` | Row-locked atomic credit granting and idempotent SSLCommerz reconciliation | `fulfill_approved_payment`, `verify_sslcommerz_and_fulfill`, `mark_payment_terminal_state` | `app.models.*`, `app.services.sslcommerz` |
| `app/api/inquiries.py` | Feedback suggestions and newsletter subscribers endpoints | `FeedbackSuggestion`, `NewsletterSubscriber` | `app.models.inquiry` |
| `app/services/redline_generator.py` | Redlined DOCX generation from audit results | `generate_redlined_docx` | `docx` |
| `app/services/sslcommerz.py` | Async SSLCommerz v4 client (session, validation, IPN MD5) | `SSLCommerzService`, `sslcommerz_service` | `httpx`, `app.config` |
| `app/agents/contract_graph.py` | Contract audit pipeline orchestration | `analyze_contract_risk_async`, `_ground_flagged_quotes`, `_fill_clause_coverage`, `_verify_detected_statutes` | `langgraph`, `app.agents.nodes`, `app.services.clause_segmenter`, `app.services.verifier` |
| `app/agents/qa_graph.py` | LangGraph workflow for Legal Chat Copilot | `qa_graph`, `classify_query_node`, `retrieve_node`, `generate_answer_node` | `langgraph`, `app.services.retriever`, `app.services.llm_provider` |
| `app/agents/nodes.py` | Core node logic for statutory retrieval and contract risk audit | `retrieve_statutes_node`, `analyze_risk_node`, `synthesize_summary_node` | `app.services.retriever`, `app.services.llm_provider` |

## Data and API contracts
- Database/schema summary:
  - `users`: User identity, hashed passwords, roles, credit balance, lawyer monthly pool, enterprise affiliations.
  - `enterprises`: Companies, domains, referral codes, shared credit pools, member limits, verification status.
  - `company_playbooks`: JSON rule sets extracted from corporate policy documents.
  - `credit_packages`: Top-up packages with BDT prices and credit allowances.
  - `credit_transactions`: Immutable double-entry-style ledger recording every credit spend/grant/refund.
  - `lawyer_profiles`: Professional credentials, bar council IDs, ratings, wallet balances, availability.
  - `withdrawal_requests`: Lawyer payout requests via bKash, Nagad, Rocket, or Bank Transfer.
  - `contracts`: Metadata and storage pointers for uploaded contract files.
  - `contract_memos`: AI risk audit outputs, clause assessments, and HITL verification lifecycle states.
  - `chat_sessions`: Scoped legal conversations with `jurisdiction` (`bd` default / `sa` Saudi Phase 1), message count tracking, and auto-summaries.
  - `chat_messages`: User and AI messages, statutory citations, cited cases, and latency.
  - `payments`: SSLCommerz checkout sessions, gateway telemetry (`val_id`, `bank_tran_id`, `card_type`), and fulfillment status.
  - `system_configs`: Platform-wide settings, Instant Judge Mode flag, and fixed lawyer routing for demo evaluation.
  - `audit_logs`: Enterprise and system security audit trail.
  - `metric_events`: Structured operational and benchmark telemetry events.
- API route groups:
  - `/api/auth`: Registration, OTP verify, password reset, login, Google OAuth, onboarding, `/me`.
  - `/api/admin`: Approvals (lawyers, enterprises, legacy payments, multi-channel withdrawals), gateway payment ledger & reconciliation, manual credit adjustments, user management, audit logs, financials.
  - `/api/company`: Enterprise team management, member approval, quota allocation, playbook upload/activation.
  - `/api/payments`: Gateway config, package browsing (`ALL`/`GENERAL` for `GENERAL`/`LAWYER`, `ALL`/`ENTERPRISE` for enterprise users), SSLCommerz session initiation (`GENERAL`, `LAWYER`, and active `ENTERPRISE_ADMIN`), callbacks (`/sslcommerz/success|fail|cancel|ipn`), self-verify, payment history.
  - `/api/lawyer`: HITL queue management (accept/decline), active task submission, earnings, payout requests.
  - `/api/chat`: Session creation, listing (`created_at`/`updated_at`), renaming (`PATCH /sessions/{id}`), history retrieval, closing, 0-credit Qdrant verbatim statute lookup (`/statute-lookup`), voice transcription (`/transcribe` via Gemini multimodal + Groq Whisper), Edge neural speech synthesis (`/tts`), and query execution.
  - `/api/contract`: Upload & audit (sync + async job queue `/upload-async`, `/jobs/{id}`, `/jobs/{id}/stream`, supporting bundle docs, quick deal preferences), expiring read-only share links (`/share`, `/shared/{token}`), SHA-256 document hash, reversible PII cache for DOCX redline export, HITL lawyer verification request, audit history, PDF/DOCX download.
  - `/api/settings`: User profile updates, avatar upload, password changes, lawyer settings.
  - `/api/platform`: System architecture, live KPI metrics (`/metrics`), pitch deck, jurisdiction roadmap.
- Important request/response contracts:
  - `ChatResponse`: Contains `session_id`, `message_id`, `answer` (`StructuredLegalResponse` containing `detailed_answer`, `cited_sections`, `cited_cases`, `suggested_next_steps`, `needs_clarification`), `citations`, `credit_deducted`, `remaining_credits`.
  - `ContractMemoResponse`: Contains contract metadata, `overall_risk` (HIGH/MODERATE/LOW), `risk_grade`, `risk_score` (0-100), `executive_summary`, `clauses_analysis` array (with `clause_number`, `statutory_status`, `is_statute_verified`, `commercial_risk`, `negotiation_guidance`), `missing_provisions` array, `audited_for` perspective, and `stamp_duty_advisory`.

## Development conventions
- Development conventions:
  - Formatting/linting: Standard PEP 8, typed Python with Pydantic v2.
  - Testing: Configured for `pytest` in `pytest.ini` (`pythonpath = .`, `testpaths = tests`, `asyncio_mode = auto`).
  - Active test files: `tests/test_llm_provider.py`, `tests/test_contract_graph.py`, `tests/test_contract_enhancements.py`, `tests/test_payments_roles.py`.
  - Benchmark suite: `scripts/benchmark/` is live (no longer stubs) — `run_benchmark.py`, evaluators (`rag`, `contract`, `hallucination`, `pdf`, `performance`), datasets under `datasets/`, reports under `reports/`.
  - Error handling: Custom exceptions (`CreditError`), standard `HTTPException` with explicit status codes (400, 401, 403, 404, 500), graceful fallbacks on external service failures (3-tier LLM fallback, MCP fallback to local regex, email fallback to `demo_emails.log`).
  - Logging/observability: Python `logging` module configured with timestamp and module names; structured latency logging via `MetricEvent` in `app/services/metrics.py`.
  - Naming / module conventions: Snake_case for functions and variables, PascalCase for classes and Pydantic/SQLAlchemy models, uppercase for constants and Enums.

## Important constraints and decisions
- Security:
  - Passwords hashed using bcrypt truncated to 72 bytes.
  - Database row-locking (`with_for_update()`) on credit deduction and SLA checking to prevent concurrency race conditions.
  - Lawyer credit deduction hierarchy in `check_and_deduct_credits`: monthly free chat pool -> purchased personal `user.credit_balance` -> earned `LawyerProfile.wallet_balance`.
  - Strict input validation with Pydantic v2.
  - Frontend origin restrictions on CORS middleware.
- Performance:
  - Dual-model LLM fallback: Gemini (`gemini-3.5-flash-lite`) primary with Groq (`qwen/qwen3.8-27b`) fallback.
  - Context truncation: Statutes truncated to 1500 chars and web snippets to 800 chars to avoid TPM token overflows.
  - Supabase connection pool configured with `statement_cache_size=0` to support PgBouncer transaction pooling.
- Compatibility:
  - Dual language support (Bengali Unicode script and English); Banglish phonetics mapped to Bengali response mode.
  - Bengali numeral normalization (০-৯ -> 0-9) across query analysis, statutory lookup, and section matching.
- Explicitly rejected approaches:
  - Exposing BDT-to-credit conversion rates to frontend clients (pricing engine enforces non-linear rates to keep credits opaque).
  - Fully autonomous uncontrolled LLM actions (structured LangGraph graphs with deterministic router rules and HITL lawyer verification).
- Known technical debt:
  - Benchmark suite evaluator filename typo: `scripts/benchmark/evaluators/performance_evaluater.py` (should be `performance_evaluator`).
  - Active test suite (`tests/`, 198+ cases) covers LLM fallback, contract graph, security regressions, docs module, payments/roles, OCR policy, and PII scrubbing.
  - Scanned PDF OCR uses `pypdfium2` + `Pillow` + `chrome-lens-py` (optional `pdf2image` fallback is unpinned; `google-cloud-vision>=3.10.0,<4.0.0` is pinned in `requirements.txt`, with transitive guards `urllib3>=2.8.0,<3.0.0`, `protobuf>=6.33.5,<8.0.0`, `google-api-core>=2.28.0,<3.0.0` so `pip check` stays clean — verified 2026-12-19).
  - PDF ingestion defaults to OCR: only pages whose pypdf text layer passes all quality gates (min 30 chars, no Bengali script, no control/U+FFFD chars, <10% Latin-1 supplement, >=50% alphabetic, <35% single-char tokens, no embedded images) are read directly. DOCX/TXT/MD still have no OCR path (DOCX reads the XML text layer directly).
  - Untracked backup files `act_aliases.json.bak-20261113` and `data/laws/all_bangladesh_laws.json.bak-20261113` in local working tree (gitignored).
- Recent contract-audit hardening (see `CONTRACT_AUDIT_ENGINE_GAP_ANALYSIS.md` + fixes in commits `3e69d6e`, `b310f9b`, `5461c4c`): The audit pipeline has been made "hallucination-proof": anti-hallucination quote grounding (`_ground_flagged_quotes`), clause-batched audits preserving source clause numbers, clause coverage fill (`_fill_clause_coverage`, degraded mode `NOT_ANALYZED` on LLM outage), year-aware section extraction (`_extract_cited_sections` strips Act years so "1872" is never a section), deduplicated concurrent MCP verification via semaphore, map-reduce executive summary synthesis (`synthesize_summary_node`), Bengali digit normalization (০-৯), Stamp Duty advisory, and redlined DOCX generation.

## Context freshness
- Last analyzed commit: `b62960bdc971f08f960410c932bd6003fb08cc22`
- Last verified: 2026-11-11
- Context schema version: 1
- Known stale areas: None.

## Unknowns requiring confirmation
- Whether the remote standalone MCP server (`https://bd-legal-mcp-server-z1ea.onrender.com/mcp`) experiences cold-start delays on Render free/starter tiers.
