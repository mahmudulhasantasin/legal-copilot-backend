# Architecture

> Status: INITIALIZED
> Last Verified: 2026-11-08

## System context
The `legal-copilot-backend` (named ContractMind API / Advotech Copilot) is a specialized legal technology platform for Bangladesh Law. It serves three distinct user personas:
1. General Users (B2C): Citizens asking legal queries and individuals auditing personal contracts.
2. Enterprise Teams (B2B): Corporate legal and procurement teams auditing contracts against internal compliance playbooks and managing member credit pools.
3. Verified Lawyers: Advocates licensed by the Bangladesh Bar Council who participate in the Human-in-the-Loop (HITL) review marketplace to certify contract audits.
4. System Admins: Platform administrators approving lawyer registrations, enterprise accounts, manual bKash top-ups, and lawyer payout withdrawals.

External systems interfacing with this backend include:
- Supabase PostgreSQL (via asyncpg connection pooler)
- Supabase Cloud Storage (PDF/DOCX contracts and lawyer verification documents)
- Qdrant Cloud (vector database holding 35,000+ Bangladesh legal gazette sections)
- Render Standalone MCP Server (`https://bd-legal-mcp-server-z1ea.onrender.com/mcp`)
- Groq Cloud API & Google Gemini AI APIs
- Tavily Search API & DuckDuckGo Search
- Google Gmail API & SMTP servers

## Runtime components
| Component | Responsibility | Entry point | Technology |
|---|---|---|---|
| FastAPI Application Server | API routing, request validation, authentication, orchestration | `app.main:app` | FastAPI, Uvicorn, Pydantic v2 |
| QA Copilot Agent (LangGraph) | Legal query routing, hybrid statutory retrieval, and structured answer generation | `app.agents.qa_graph:qa_graph` | LangGraph, LangChain Core |
| Contract Audit Agent (LangGraph) | Multi-stage contract risk analysis, statutory grounding, and playbook enforcement | `app.agents.contract_graph:contract_graph` | LangGraph, LangChain Core |
| Standalone Legal MCP Server | Verbatim statutory lookup, live precedent search, citation validation | `app.services.mcp_server:mcp` | FastMCP, Tavily, DDGS |
| Background Cron Scheduler | Periodic HITL offer rotation, SLA breach auto-refunds, payment expiry | `app.services.cron:scheduler` | APScheduler (`AsyncIOScheduler`) |
| Vector Database Client | Hybrid similarity search with Qdrant cloud server-side embeddings | `app.services.vector_store:vector_manager` | QdrantClient (`cloud_inference=True`) |
| Database Engine & ORM | Asynchronous relational data access and transaction management | `app.core.database:engine` | SQLAlchemy 2.0 AsyncIO, asyncpg |

## Major flows

### 1. Legal QA Query Flow (RAG Pipeline)
```
User HTTP Request (POST /api/chat/query)
  │
  ├── 1. Session & Permission Validation (app.api.chat)
  ├── 2. Language Detection (app.core.security:detect_language -> 'bn' | 'en' | 'banglish')
  ├── 3. Row-Lock Credit Deduction (app.core.security:check_and_deduct_credits)
  │      - 1 credit deducted from user wallet or enterprise pool; lawyer monthly free pool handled
  │
  ├── 4. LangGraph Execution (app.agents.qa_graph)
  │      ├── Node: classify_query
  │      │     - Fast-path check: explicit section detected or follow-up to clarification
  │      │     - Router LLM classification: ANSWERABLE | NEEDS_CLARIFICATION | OUT_OF_SCOPE | INSUFFICIENT_EVIDENCE
  │      │     - Determines if live case law / precedent search is needed (`needs_case_law`)
  │      │
  │      ├── Node: retrieve (if ANSWERABLE)
  │      │     ├── Path A (Statutes): HybridRetriever -> Qdrant (Targeted section scroll + Dense semantic)
  │      │     └── Path B (Precedents, if needed): Remote MCP Server -> search_live_bd_judgements (Tavily/DDGS)
  │      │
  │      └── Node: generate_answer
  │            - Combines verified statutes + web precedents
  │            - LLM generates structured JSON output (`SYSTEM_QA_PROMPT`)
  │            - Fallback regex extractor if JSON truncated
  │
  ├── 5. Citation & Case Law Verification
  │      - Verifier checks statutory sections against remote MCP server (`verify_legal_citation`)
  │      - Local regex fallback if MCP server times out
  │
  ├── 6. Persistence & Metrics
  │      - ChatMessage created with citations, latency, and model metadata
  │      - Rolling summary generated if session > 10 messages
  │
  └── HTTP Response (200 OK with StructuredLegalResponse)
```

### 2. Contract Risk Audit Flow
```
User HTTP Request (POST /api/contract/upload)
  │
  ├── 1. File Type & Credit Check (get_audit_cost: B2C = 25 credits, B2B = 50 credits)
  ├── 2. File Upload to Supabase Storage Bucket
  ├── 3. Document Text Extraction (app.services.ingestion)
  │      - Digital text extraction via pypdf / python-docx
  │      - Scanned document OCR fallback (Google Cloud Vision / Lens API)
  ├── 4. Enterprise Playbook Retrieval (if user belongs to active enterprise)
  ├── 5. LangGraph Execution (app.agents.contract_graph)
  │      ├── Node: retrieve_statutes (Extracts text snippet -> Qdrant statutory search)
  │      └── Node: analyze_risks (Cross-references contract clauses vs Bangladesh laws + Playbook rules)
  ├── 6. Metric Calculation (Counts HIGH, MODERATE, LOW risks and computes 0-100 score)
  ├── 7. DB Persistence (Creates Contract and ContractMemo rows)
  └── HTTP Response (200 OK with ContractMemoResponse)
```

### 3. Human-in-the-Loop (HITL) Lawyer Verification Flow
```
Client clicks "Verify with Lawyer" (POST /api/contract/{id}/request-verification)
  │
  ├── 1. Deducts 1500 credits (৳1000 lawyer payout + ৳500 platform fee)
  ├── 2. Ranks top 5 eligible lawyers using scoring formula:
  │      Score = 0.40*Spec + 0.35*Load + 0.15*Rep + 0.10*Newcomer + 0.15*Risk
  ├── 3. First lawyer offered task (status: OFFERED, 3-hour window)
  ├── 4. Email notification sent to lawyer via Gmail API
  │
  ├── Periodic Cron Check (every 15 min):
  │      ├── If lawyer doesn't accept in 3 hours -> status: EXPIRED -> Offer advances to next ranked lawyer
  │      ├── If lawyer accepts -> status: ASSIGNED -> Lawyer has 3 hours submit deadline
  │      └── If lawyer misses 3-hour submit deadline -> Task re-queued to next candidate
  │
  ├── Periodic Cron Check (every 1 hour):
  │      └── If global 3-day SLA (72 hours) expires without completion -> Auto-refund 1500 credits to client
  │
  └── Lawyer Completes Task (POST /api/lawyer/active/{id}/submit)
         - Uploads redline diff, notes, and digital signature
         - Payout credited to lawyer wallet (BDT 1,000)
         - Memo status becomes COMPLETED; Client notified via email
```

## Data architecture
- Relational Database (PostgreSQL / Supabase):
  - Async access via `SQLAlchemy[asyncio]` + `asyncpg`.
  - Transaction pooling compatibility: `statement_cache_size=0` and `prepared_statement_cache_size=0` prevent PgBouncer prepared statement collision errors.
  - Connection Pool: `pool_size=15`, `max_overflow=10`, `pool_pre_ping=True`.
- Vector Database (Qdrant Cloud):
  - Collection: `bd_laws_e5_small`.
  - Dimension: 384.
  - Metric: Cosine similarity.
  - Embedding model: `intfloat/multilingual-e5-small` executed server-side via Qdrant Cloud inference (`cloud_inference=True`).
- File Storage (Supabase Storage):
  - Buckets for uploaded contracts, lawyer verification certificates, profile avatars, and signed audit proofs.

## Integration boundaries
| Integration | Direction | Protocol | Relevant modules |
|---|---|---|---|
| Supabase PostgreSQL | Outbound | PostgreSQL wire protocol (`asyncpg`) | `app/core/database.py`, `app/models/*` |
| Supabase Storage | Outbound | REST / HTTPS | `app/api/contract.py`, `app/api/settings.py` |
| Qdrant Cloud | Outbound | gRPC / REST HTTPS | `app/services/vector_store.py`, `app/services/retriever.py` |
| Standalone MCP Server | Outbound | HTTP / SSE Streamable HTTP (`mcp` protocol) | `app/services/verifier.py`, `app/agents/qa_graph.py` |
| Groq API | Outbound | HTTPS REST (`langchain-groq`) | `app/services/llm_provider.py` |
| Google Gemini API | Outbound | HTTPS REST (`langchain-google-genai`) | `app/services/llm_provider.py` |
| Tavily Search API | Outbound | HTTPS REST (`tavily-python`) | `app/services/mcp_server.py` |
| DuckDuckGo Search | Outbound | HTTPS (`duckduckgo-search`) | `app/services/mcp_server.py` |
| Google Gmail API | Outbound | HTTPS REST (OAuth 2.0) | `app/services/email_service.py` |

## Cross-cutting concerns
- Authentication & RBAC:
  - Centralized in `app/core/security.py`. All protected endpoints declare `current_user: User = Depends(get_current_user)`.
  - Role gating via `require_roles([UserRole.ADMIN])` or `require_verified_enterprise_member()`.
- Concurrency & Race Condition Prevention:
  - Row locking (`select(...).with_for_update()`) used during credit balance modification and background cron status updates.
- Language & Localization:
  - Automatic language detection distinguishes English, Bengali, and Banglish (phonetic Bengali in Latin alphabet).
  - Normalization translation tables map Bengali numerals (`০-৯`) to ASCII digits (`0-9`).
- Observability & Telemetry:
  - Unified structured performance tracking via `timed_event` context manager logging to `metric_events` table.
  - Real-time health check endpoint pings Postgres and Qdrant (`/health`).

## Architectural decisions
| Decision | Rationale | Evidence/source | Confidence |
|---|---|---|---|
| Dual-model fallback (Groq -> Gemini) | Prevents chat failures caused by Groq rate limits (8K TPM) or Gemini timeouts | `app/services/llm_provider.py#L15-L56` | High |
| Server-side embeddings via Qdrant Cloud inference | Eliminates need for heavy local PyTorch/transformers runtime in production containers | `app/services/vector_store.py#L20` | High |
| Remote MCP server with local regex fallback | Decouples live web search from core backend while guaranteeing resilience during MCP downtime | `app/services/verifier.py#L133-L140` | High |
| Opaque credit abstraction | Prevents users from reverse-engineering fixed BDT conversion rates while offering package discounts | `app/core/pricing.py#L4-L17` | High |
| 5-second sleep in lifespan before cron startup | Prevents APScheduler from blocking Uvicorn port binding on Render cloud | `app/main.py#L53-L64` | High |

## Risks and unknowns
1. External MCP Dependency: The citation verification and live precedent search rely on a remote Render instance (`https://bd-legal-mcp-server-z1ea.onrender.com/mcp`), which may incur cold-start latency after inactivity.
2. OCR Dependency Chain: Production PDF OCR renders pages via `pypdfium2` + `Pillow` and transcribes via `chrome-lens-py`; optional `pdf2image` fallback is unpinned, `google-cloud-vision` is pinned in `requirements.txt` with transitive guards (`urllib3`, `protobuf`, `google-api-core`) verified via `pip check` on 2026-12-19.
3. Production Test Suite: Active regression and integration suite lives in `tests/` and runs in CI (`.github/workflows/ci.yml`).
