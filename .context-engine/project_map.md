# Project Map

> Status: INITIALIZED
> Last Verified: 2026-11-11

## Repository overview
- `app/`: Primary application source code containing configuration, database models, business logic, RAG pipelines, agents, and FastAPI route handlers.
  - `app/api/`: Modular FastAPI route definitions grouped by domain (auth, admin, company, payments, lawyer, chat, contract, settings, platform).
  - `app/core/`: Foundational infrastructure (database async session factory, security/auth helpers, credit pricing, tier rate limits).
  - `app/models/`: SQLAlchemy 2.0 ORM declarative models and enum definitions.
  - `app/services/`: Core business services (vector store, hybrid retriever, query analyzer, LLM provider, verifier, MCP server, ingestion, lawyer assignment, cron, metrics).
  - `app/agents/`: LangGraph agents and workflows (state definitions, prompts, nodes, QA graph, contract audit graph).
- `scripts/`: Operational scripts (database initialization `init_db.py`, law dataset re-ingestion `reingest_small.py`, and benchmark suite stubs).
- `.context-engine/`: Incremental Codebase Context Engine files, tools, and indexes.
- `act_aliases.json`: Large JSON dictionary mapping colloquial and Bengali act names to canonical database titles.

## Entry points
| Path | Purpose | When to inspect |
|---|---|---|
| `app/main.py` | FastAPI application instantiation, lifespan management, CORS middleware, route registration, and health checks | Adding new routes, changing CORS origins, modifying server startup/shutdown |
| `app/services/mcp_server.py` | Standalone FastMCP server running tools for statute lookup, live precedent search, and citation verification | Modifying MCP tools, adding new live search sources, or deploying MCP separately |
| `scripts/init_db.py` | Creates all relational database tables in PostgreSQL via SQLAlchemy metadata | Setting up a new database instance or verifying ORM schema sync |
| `scripts/reingest_small.py` | Indexes raw Bangladesh law JSON documents into Qdrant vector database using FastEmbed / multilingual-e5-small | Rebuilding or updating the Qdrant vector collection |

## Feature/module map
| Feature or domain | Main files | Key symbols | Related tests |
|---|---|---|---|
| Legal Chat Copilot | `app/api/chat.py`, `app/agents/qa_graph.py`, `app/services/retriever.py`, `app/services/voice.py`, `app/agents/prompts.py` | `qa_graph`, `process_chat_query`, `rename_session`, `lookup_statute_section`, `transcribe_chat_voice`, `synthesize_chat_speech`, `hybrid_retriever`, `SYSTEM_QA_PROMPT` | `tests/test_voice_chat.py`, `tests/test_chat.py` (deleted in working copy) |
| Statutory Retrieval | `app/services/retriever.py`, `app/services/vector_store.py`, `app/services/legal_normalizer.py`, `app/services/query_analyzer.py`, `app/services/saudi_laws.py` | `ProductionHybridRetriever`, `QdrantVectorManager`, `analyze_query_dynamically`, `resolve_act_robust`, `search_saudi_laws`, `lookup_saudi_article` | `tests/test_saudi_laws.py`, `tests/test_2026_laws_retrieval.py` |
| Contract Audit | `app/api/contract.py`, `app/agents/contract_graph.py`, `app/agents/nodes.py`, `app/services/ingestion.py` | `contract_graph`, `upload_and_audit`, `analyze_contract_risk_async`, `extract_text_from_file` | `tests/test_contract.py` (deleted in working copy) |
| Enterprise Compliance & Playbooks | `app/api/company.py`, `app/services/playbook_parser.py`, `app/models/playbook.py` | `parse_playbook_to_rules`, `CompanyPlaybook`, `Enterprise` | None currently active |
| HITL Lawyer Verification | `app/api/lawyer.py`, `app/services/lawyer_assignment.py`, `app/models/lawyer.py`, `app/models/memo.py` | `rank_lawyers_for_task`, `assign_next_offer`, `process_sla_breaches`, `LawyerProfile` | None currently active |
| Payments & Credit Ledger | `app/api/payments.py`, `app/services/sslcommerz.py`, `app/services/payment_fulfillment.py`, `app/core/pricing.py`, `app/core/security.py`, `app/models/user.py`, `app/models/audit.py` | `sslcommerz_service`, `verify_sslcommerz_and_fulfill`, `fulfill_approved_payment`, `check_and_deduct_credits`, `Payment`, `CreditTransaction`, `SERVICE_PRICING` | `tests/test_payments.py` (deleted in working copy) |
| Authentication & Onboarding | `app/api/auth.py`, `app/core/security.py`, `app/services/email_service.py` | `get_current_user`, `create_access_token`, `send_otp_email`, `User` | `tests/test_auth.py` (deleted in working copy) |
| Admin Operations | `app/api/admin.py`, `app/services/payment_fulfillment.py`, `app/models/audit.py` | `AuditLog`, gateway payment ledger & reconcile, user/enterprise credit adjustments, approvals for lawyers, enterprises, and multi-channel withdrawals | None currently active |
| Telemetry & Metrics | `app/services/metrics.py`, `app/api/platform.py`, `app/models/metrics.py` | `track_event`, `timed_event`, `get_metrics_summary`, `MetricEvent` | None currently active |
| Live /docs Module | `app/api/docs.py`, `app/api/docs_page.py`, `app/models/docs_config.py`, `app/services/docs_content.py` | `DocsConfig` (singleton visibility/schedule/content JSON), `DocsTeamMember`, `merged_content` (defaults merge), `build_markdown` (export), `GET /docs` HTML page (admin-token preview), access gate via `_is_accessible`/`_gate` | `tests/test_docs_module.py` |

## Shared infrastructure
| Concern | Files | Notes |
|---|---|---|
| Database Connection | `app/core/database.py` | Async engine with `statement_cache_size=0` for Supabase PgBouncer |
| Authentication & RBAC | `app/core/security.py` | JWT verification, password hashing with bcrypt, role checks |
| Model Factory | `app/models/__init__.py` | Critical import nexus to register all models before query execution |
| LLM Factory | `app/services/llm_provider.py` | Gemini primary (`gemini-3.5-flash-lite`) with Groq fallback (`qwen/qwen3.8-27b`) |
| Background Scheduling | `app/services/cron.py` | APScheduler running 15-min and 1-hour periodic tasks |
| Email Delivery | `app/services/email_service.py` | Gmail API via OAuth token or SMTP; logs to `demo_emails.log` if unconfigured |

## Configuration and build
| Path | Purpose |
|---|---|
| `app/config.py` | Application settings schema loaded from environment / `.env` file (`SSLCOMMERZ_*`, `BACKEND_PUBLIC_URL`, `FRONTEND_URL`) |
| `.env.example` | Environment variable template for local/sandbox setup (no secrets committed) |
| `Dockerfile` | Container build instructions for Hugging Face Spaces / Render (`python:3.11-slim`, port 7860) |
| `.dockerignore` | Build context exclusion list |
| `requirements.txt` | Production Python package dependencies |
| `pytest.ini` | Test runner configuration (`asyncio_mode = auto`, `testpaths = tests`) |
| `.agents/mcp_config.json` | Configuration for external Serena MCP server command |

## Testing map
| Test area | Test paths | What it covers |
|---|---|---|
| Authentication & AuthZ | `tests/test_auth.py` (tracked in git, deleted in working copy) | Registration, OTP validation, login, and token generation |
| Legal Chat & RAG | `tests/test_chat.py` (tracked in git, deleted in working copy) | Session creation, message processing, and citation return |
| Contract Audit | `tests/test_contract.py` (tracked in git, deleted in working copy) | File upload, risk analysis, and memo generation |
| Payments & Ledger | `tests/test_payments.py` (tracked in git, deleted in working copy) | Package selection, credit deduction, and transaction ledger |
| Benchmarking Suite | `scripts/benchmark/` | Benchmark evaluators and test datasets (currently stubs) |

## Retrieval hints
- For Chat / RAG questions: Start at `app/api/chat.py` -> `app/agents/qa_graph.py` -> `app/services/retriever.py`.
- For Contract Audit: Start at `app/api/contract.py` -> `app/agents/contract_graph.py` -> `app/agents/nodes.py`.
- For Lawyer HITL logic: Start at `app/api/lawyer.py` -> `app/services/lawyer_assignment.py` -> `app/services/cron.py`.
- For Credit Deduction & Billing: Start at `app/core/security.py:check_and_deduct_credits` -> `app/core/pricing.py`.
- For Database Models: Start at `app/models/__init__.py` -> check respective submodel file (`user.py`, `memo.py`, etc.).
- For External MCP Server: Inspect `app/services/mcp_server.py` and client calls in `app/services/verifier.py`.
