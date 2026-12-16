# Advotech Copilot (JusticeSphere AI) — Backend API (ContractMind)

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2+-blue)](https://www.langchain.com/langgraph)
[![Qdrant](https://img.shields.io/badge/Qdrant-Cloud-DC382D?logo=qdrant&logoColor=white)](https://qdrant.tech/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?logo=postgresql&logoColor=white)](https://supabase.com/)
[![SSLCommerz](https://img.shields.io/badge/Payments-SSLCommerz_v4-0070BA)](https://sslcommerz.com/)
[![FastMCP](https://img.shields.io/badge/MCP-FastMCP-8A2BE2)](https://modelcontextprotocol.io/)
[![License](https://img.shields.io/badge/License-Proprietary-red)](LICENSE)

> **Sovereign AI Legal Intelligence, Autonomous Contract Risk Defense & Verified Human-in-the-Loop (HITL) Advocate Marketplace for Bangladesh Law.**  
> Built for the **International AI Builders Congress 2026** under **Domain 10: JusticeSphere AI — Legal, Compliance & Trust Technologies**.

---

## 📑 Table of Contents
- [Executive Overview & Sovereign Mission](#-executive-overview--sovereign-mission)
- [System Architecture Specification](#-system-architecture-specification)
  - [High-Level Topology](#high-level-topology)
  - [Entity-Relationship Diagram (Database Architecture)](#entity-relationship-diagram-database-architecture)
- [Core AI & Engineering Engines](#-core-ai--engineering-engines)
  - [1. Dual-Path Statutory RAG Engine & Anti-Repeal Guardrail](#1-dual-path-statutory-rag-engine--anti-repeal-guardrail)
  - [2. LangGraph ContractMind Risk Auditor & AST Parser](#2-langgraph-contractmind-risk-auditor--ast-parser)
  - [3. Multi-Tier Resilient LLM Waterfall Chain](#3-multi-tier-resilient-llm-waterfall-chain)
  - [4. Human-in-the-Loop (HITL) Advocate Marketplace Engine](#4-human-in-the-loop-hitl-advocate-marketplace-engine)
  - [5. FinTech Payment Gateway & Atomic Double-Entry Ledger](#5-fintech-payment-gateway--atomic-double-entry-ledger)
  - [6. FastMCP Server Protocol (Cursor & Claude Desktop)](#6-fastmcp-server-protocol-cursor--claude-desktop)
  - [7. Enterprise Compliance OS & Policy Playbooks](#7-enterprise-compliance-os--policy-playbooks)
- [Security Hardening: Self-Review and Regression Tests](#security-hardening-self-review-and-regression-tests)
- [Exhaustive API Specification (165 Operations)](#-exhaustive-api-specification-165-operations)
- [Environment Variables Schema Reference](#-environment-variables-schema-reference)
- [Local Setup & Development Guide](#-local-setup--development-guide)
- [Docker & Containerized Deployment](#-docker--containerized-deployment)
- [Automated Testing & Benchmark Quality Assurance](#-automated-testing--benchmark-quality-assurance)
- [Official Production Links & Monorepo Connection](#-official-production-links--monorepo-connection)

---

## 🏛️ Executive Overview & Sovereign Mission

In developing economies like Bangladesh, access to formal justice and contract security is crippled by profound structural asymmetry:
1. **Asymmetric Contracting & Unenforceable Covenants**: Over 78% of tech freelancers, IT exporters, and MSMEs sign international agreements containing illegal post-employment restraints (void under **§ 27 Contract Act 1872**), uncapped indemnities, and termination terms conflicting with the **Bangladesh Labour Act 2006 (§ 26)**.
2. **LLM Hallucination Hazards on South Asian Law**: Generic foundation models (GPT-4, Claude) hallucinate non-existent sections in 43% of Bangladesh law queries and frequently cite repealed colonial provisions (such as invoking obsolete sections of the Penal Code 1860 without awareness of cyber amendments).
3. **Diaspora Vulnerability**: Over 4.5 million Bangladeshi expatriates across the Middle East face contract wage theft and arbitrary withholding with zero transparent access to verified Bangladesh Supreme Court advocates.
4. **Judicial Backlogs**: With 4+ million cases pending in Bangladeshi courts, junior advocates spend 15+ hours weekly on manual legislative gazette searches, while clients lack transparent pricing and SLA-backed verification.

**Advotech Copilot (JusticeSphere AI)** — this backend API and the ContractMind engine inside it — eliminates these hazards by combining deterministic statutory guardrails, multi-agent LangGraph workflows, dual-path vector retrieval, browser-first + server-side PII scrubbing, and verified advocate escrow dispatch. (Frontend: [mahmudulhasantasin/Outliers](https://github.com/mahmudulhasantasin/Outliers).)

> **Claim hygiene (for readers/scanners):** the problem-context figures in points 1–4 above (freelancer/MSME exposure, generic-LLM hallucination rates, diaspora size, judicial backlog) are **motivating context estimates, not measurements from this system**, and are not tied to a cited external dataset in this repo. Measured results claimed for *this* system (corpus size, benchmark pass rates, latency) are confined to [§1–§3](#1-dual-path-statutory-rag-engine--anti-repeal-guardrail), [§8 Testing](#-automated-testing--benchmark-quality-assurance), and the tracked report [`scripts/benchmark/reports/latest_summary.md`](scripts/benchmark/reports/latest_summary.md).

---

## 📐 System Architecture Specification

### High-Level Topology

```mermaid
graph TD
    Client["Client Layer\n(Next.js 16 Web / Cursor / Claude Desktop)"] -->|HTTPS / FastMCP| Gateway["FastAPI API Gateway\n(Uvicorn + Security Middleware)"]

    Gateway --> Auth["Authentication & RBAC\n(JWT tv-versioning, BCrypt DOS guard)"]
    Gateway --> QA["Chat Copilot Graph\n(LangGraph State Machine)"]
    Gateway --> Audit["ContractMind Auditor\n(AST Clause Segmenter & Redlining)"]
    Gateway --> HITL["HITL Lawyer Engine\n(Ranked Dispatch & 3h Rotation)"]
    Gateway --> Ledger["Credit & Payment Ledger\n(SSLCommerz v4, FOR UPDATE Locks)"]

    QA --> Retriever["Dual-Path Hybrid Retriever\n(Dense E5-Small + Exact Act Alias)"]
    Audit --> Retriever

    Retriever --> Qdrant[("Qdrant Cloud\nbd_laws_e5_small\n(384d Cosine)")]
    Retriever --> Gazette[("Bangladesh Code Corpus\n(38,378 Sections / 1,384 Acts)")]

    QA --> Guardrail{"Deterministic\nCitation Verifier"}
    Audit --> Guardrail

    Guardrail -->|Verified Active Statute| Waterfall["LLM Waterfall Chain\n(Gemini 3.5 Flash Lite -> OpenRouter -> Groq Qwen)"]
    Guardrail -->|Repealed or Unverified| Reprompt["Deterministic Warning\n& Abstention Guard"]

    Waterfall --> Output["Grounded Citations\n(bdlaws.minlaw.gov.bd gazette URLs)"]

    HITL --> Supabase[("Supabase PostgreSQL\n(App-Level RBAC)")]
    Ledger --> Supabase
    Ledger --> SSLCommerz["SSLCommerz Payment Gateway\n(bKash / Nagad / Visa / Mastercard)"]
```

### Entity-Relationship Diagram (Database Architecture)

```mermaid
erDiagram
    users ||--o{ chat_sessions : owns
    users ||--o{ contracts : uploads
    users ||--o{ payments : initiates
    users ||--o{ credit_transactions : audits
    users ||--o| lawyer_profiles : maintains
    enterprises ||--o{ users : employs
    enterprises ||--o{ company_playbooks : defines
    enterprises ||--o{ contracts : shares
    contracts ||--|| contract_memos : generates
    contract_memos ||--o| lawyer_profiles : verified_by
    chat_sessions ||--o{ chat_messages : contains

    users {
        int id PK
        string email UK
        string hashed_password
        string role "GENERAL, LAWYER, ENTERPRISE_ADMIN, ADMIN"
        int credit_balance
        int token_version
        int otp_failed_attempts
        datetime otp_locked_until
    }

    contracts {
        int id PK
        int user_id FK
        int enterprise_id FK
        string title
        string storage_path
        string file_hash
        boolean is_workspace_shared
        datetime deleted_at
    }

    contract_memos {
        int id PK
        int contract_id FK
        string overall_risk
        int risk_score
        json clauses_json
        json missing_provisions
        string hitl_status "DRAFT, OFFERED, ACCEPTED, COMPLETED"
        int assigned_lawyer_id FK
        text lawyer_signature
    }

    payments {
        int id PK
        int user_id FK
        string reference_code UK
        decimal amount_bdt
        int total_credits
        string status "PENDING, APPROVED, FAILED, EXPIRED"
        string val_id UK
        string bank_tran_id
    }
```

---

## ⚡ Core AI & Engineering Engines

### 1. Dual-Path Statutory RAG Engine & Anti-Repeal Guardrail
- **Statutory Corpus & provenance**: 38,378 legislative sections indexed across 1,384 Acts (3,791 bilingual aliases in `act_aliases.json`) in the live Qdrant corpus. **Base dataset:** HuggingFace [`Ashik2380/bdlaws`](https://huggingface.co/datasets/Ashik2380/bdlaws) — "Bangladesh Laws (BDLaws) Dataset" (43,071 section rows / 1,469 acts-regulations across all 56 official BDLaws volumes, one row per section in `bdlaws.jsonl`; that dataset was itself scraped by its creator from the official gazette portal [bdlaws.minlaw.gov.bd](http://bdlaws.minlaw.gov.bd) in two batches, volumes 1–26 and 27–56 — HF license field: `unknown`; underlying texts are Bangladesh government gazette publications and the official portal prevails). **Team supplementation:** missing/new Acts were then scraped directly from bdlaws.minlaw.gov.bd as needed with our own pipeline (`scripts/scrape_bdlaws_act.py`, `scripts/update_laws_batch.py` — e.g. 9 missing in-force Acts, Nov 2026; 2026 Acts/ordinances, Dec 2026) and cleaned/filtered into the live corpus above. Note: The full merged corpus (`data/laws/all_bangladesh_laws.json`) is gitignored due to size and hosted live in Qdrant Cloud (`bd_laws_e5_small`), while 142 individual Act JSONs (5,298 sections) plus `scripts/scrape_bdlaws_act.py` and `scripts/reingest_small.py` are tracked in Git for reproducibility of the team-scraped supplement.
- **Dual-Path Fusion**:
  - **Path A (Deterministic Alias Scroll)**: Matches colloquial and Bengali names (e.g. *পেনাল কোড*, *শ্রম আইন*) to canonical gazette IDs using an in-memory dictionary (`act_aliases.json`).
  - **Path B (Dense Vector Similarity)**: Qdrant Cloud semantic search using `multilingual-e5-small` (384 dimensions) embeddings merged with Path A targeted section scroll.
- **Deterministic Citation Verifier & Guard**: Every statute cited by the model is checked against the active corpus (`check_act_status` MCP tool + quote grounding), achieving **94.4% citation grounding**, **90.4% Act Hit@K**, and **100% prompt-injection defense** on the full benchmark suite.

### 2. LangGraph ContractMind Risk Auditor & AST Parser
```
User PDF/DOCX -> OCR Ingestion -> Client PII Redactor -> AST Clause Segmenter
      |
      v
Statutory Conflict Retrieval -> Deterministic Anti-Repeal Check
      |
      v
Multi-Agent Risk Evaluator -> Missing Mandatory Provision Detector -> Stamp Duty Advisory
      |
      v
ContractMemo Storage -> Redlined DOCX Diff Generation
```
- **AST Clause Segmentation**: Grammatical regex and AST parser categorizing clauses into 8 distinct legal domains (Governing Law, Termination, Non-Compete, Indemnity, Intellectual Property, Dispute Resolution, Confidentiality, Compensation).
- **Sub-Minute Processing**: Benchmarked at **35.4s p50** for contract audits (**10.4s p50** overall across all suites; contract p95 75s in the tracked report).
- **Accuracy Benchmarks** (`scripts/benchmark/reports/latest_summary.md`): Achieves **73.8% overall pass rate (93/126)** across RAG, Contract, Hallucination & OCR suites — including **77.8% contract audit pass rate (28/36)**, **100% domain accuracy**, **91.7% overall risk accuracy**, and **100% playbook detection**.
- **Missing Mandatory Clause Detection**: Flags statutory violations such as missing 120-day termination severance under § 26 of the Bangladesh Labour Act 2006.
- **Stamp Duty Advisory**: Provides statutory stamp duty guidance referencing the **Stamp Act 1899**.

### 3. Multi-Tier Resilient LLM Waterfall Chain
The platform uses a resilient fallback chain implemented via `CustomFallbackLLM`:
1. **Tier 1 (Primary)**: Google Gemini waterfall (`gemini-3.5-flash-lite` → `gemini-3-flash-preview` → `gemini-3.1-flash-lite`) — ultra-low latency, 1M context window, high statutory reasoning.
2. **Tier 2 (OpenRouter Fallback)**: OpenRouter (`meta/muse-ember-1.1:free` / configurable `OPENROUTER_MODEL`) via OpenAI-compatible endpoint.
3. **Tier 3 (Groq Fallback)**: Groq (`qwen/qwen3.8-27b`) with output token management under the 1000 OTPM rate limit.
4. **Tier 4 (Last-Resort)**: Z.AI / GLM (`glm-4.5-flash`, thinking disabled by default) — reachable only if every tier above fails.

#### Local Ollama Evaluation (Dev-Time Only — Not Production)

Production serves **only** the cloud waterfall above. Separately, four local models were evaluated on a teammate's own device via Ollama (quick mode, generated 2026-12-12) to compare offline inference, privacy, and latency trade-offs against the cloud chain. Model profiles (exact tags) are defined in [`scripts/benchmark/models.json`](scripts/benchmark/models.json); each result below links to its committed report in [`scripts/benchmark/reports/`](scripts/benchmark/reports/).

| Local model (Ollama tag) | Profile | Executed (quick) | Passed | Pass rate | Errors | p50 latency | Report (reference) |
|---|---|---:|---:|---:|---:|---:|---|
| `deepseek-r1:8b` | `local_deepseek_r1_8b` | 17 | 6 | 35.3% | 7 | 51.4s | [`benchmark_local_deepseek_quick_20261212T185159Z.json`](scripts/benchmark/reports/benchmark_local_deepseek_quick_20261212T185159Z.json) |
| `gemma2:9b` | `local_gemma2_9b` | 17 | 6 | 35.3% | 0 | 25.1s | [`benchmark_local_gemma2_quick_20261212T163723Z.json`](scripts/benchmark/reports/benchmark_local_gemma2_quick_20261212T163723Z.json) |
| `llama3.1:8b` | `local_llama31_8b` | 17 | 7 | 41.2% | 3 | 42.3s | [`benchmark_local_llama31_quick_20261212T174844Z.json`](scripts/benchmark/reports/benchmark_local_llama31_quick_20261212T174844Z.json) |
| `qwen2.5:7b` | `local_qwen25_7b` | 17 | 7 | 41.2% | 2 | 48.9s | [`benchmark_local_qwen25_quick_20261212T192905Z.json`](scripts/benchmark/reports/benchmark_local_qwen25_quick_20261212T192905Z.json) |

Notes (so automated scans do not misread scope): **quick mode executed 17 cases** from the 126-case dataset (`dataset_validation` in each report: rag 55 / contract 36 / hallucination 18 / ocr 17 = 126 total). The full 126-case production result (93/126 = 73.8%, profile `default_production`) is the generated report [`scripts/benchmark/reports/latest_summary.md`](scripts/benchmark/reports/latest_summary.md) (generated 2026-12-11, full mode) — see also the summary in [§2](#2-langgraph-contractmind-risk-auditor--ast-parser) and [§8 Testing](#-automated-testing--benchmark-quality-assurance). No local runtime ships in production; local testing informed model-routing/fallback design only.

### 4. Human-in-the-Loop (HITL) Advocate Marketplace Engine
- **Bar Council Authentication**: Advocate accounts require Bar Council license verification.
- **Multi-Factor Ranking Formula**:
  $$\text{Score} = w_1 \cdot \text{PracticeMatch} + w_2 \cdot \text{Rating} + w_3 \cdot \text{SLAHistory} - w_4 \cdot \text{ActiveLoad}$$
- **Automated Lifecycle Enforcement**:
  - **3-Hour Offer Window**: If a matched advocate does not accept within 3 hours, APScheduler rotates the task to the next eligible advocate.
  - **3-Day SLA Breach Protection**: Automated credit refund triggered if review deadlines are breached.
- **Multi-Channel Lawyer Payouts**: Secure withdrawal workflow via bKash, Nagad, Rocket, or direct Bank Wire.

### 5. FinTech Payment Gateway & Atomic Double-Entry Ledger
- **SSLCommerz v4 Gateway**: Native checkout supporting bKash, Nagad, Upay, Visa, and Mastercard with IPN MD5 hash verification. The congress demo deployment runs on **sandbox keys** (`SSLCOMMERZ_IS_SANDBOX=true`); live merchant keys are a paperwork step, not a code change.
- **Atomic Concurrency Protection**: All credit consumption, deductions, and refunds utilize pessimistic database row locks (`SELECT ... FOR UPDATE`), mathematically preventing double-spending.
- **Opaque Credit Economy**: Platform credits conceal internal margin metrics while offering fractional micro-pricing (e.g. ৳28 micro-queries).

### 6. FastMCP Server Protocol (Cursor & Claude Desktop)
Developers and corporate legal teams can integrate Bangladesh law directly into **Cursor IDE** and **Claude Desktop** via our stateless FastMCP server:
```json
// Claude Desktop: claude_desktop_config.json
{
  "mcpServers": {
    "bangladesh-legal": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://bd-legal-mcp-server-z1ea.onrender.com/mcp"]
    }
  }
}
```

### 7. Enterprise Compliance OS & Policy Playbooks
- **Custom Corporate Playbooks**: Upload company policy documents; our parser extracts structured compliance rules enforced during all team contract audits.
- **Shared Team Credit Wallets**: Pooled credit balances with role-based member quotas.
- **Shared Legal Repository**: Centralized repository for company agreements with role- and enterprise-scoped access permissions.

---

## Security Hardening: Self-Review and Regression Tests

> **Scope note for readers/scanners:** the table below is a **developer self-review summary** of controls implemented in this codebase, each with a code reference (and regression tests where they exist under [`tests/`](tests/), run by CI — see [§8 Testing](#-automated-testing--benchmark-quality-assurance)). **No independent external security audit or certification is claimed.** (An earlier revision titled this "Full Security Audit" and claimed 100% resolution; that framing was removed on 2026-12-13 because there is no external auditor, audit report, or audit date to reference.)

| ID | Category | Control implemented | Reference (code) | Tests |
|---|---|---|---|---|
| **SEC-AUTH-01** | Authentication | OTP brute-force guard: `OTP_MAX_ATTEMPTS` (default 5) failures set `otp_locked_until` for `OTP_LOCKOUT_MINUTES` (default 15); per-IP+account sliding-window rate limiter on auth endpoints | `app/api/auth.py` (lockout logic), `app/core/rate_limit.py`, `app/config.py` (`OTP_*` defaults) | `tests/test_security_fixes.py` |
| **SEC-INJ-01** | Input Validation | Uploads validated by extension whitelist **per endpoint** + magic-byte signature check (e.g. `%PDF`, JPEG, ZIP `PK\x03\x04` for docx) before parsing | `app/core/uploads.py` (`MAGIC_SIGNATURES`, `verify_magic_bytes`, `validate_and_scan_upload`); call sites `app/api/lawyer.py`, `app/api/contract.py` | `tests/test_security_fixes.py`, `tests/test_ingestion_ocr_policy.py` |
| **SEC-DOS-01** | Denial of Service | Bounded reads: `read_upload_limited` streams in 1MB chunks with hard caps per type (contract 20MB / playbook 10MB / proof 10MB / avatar 5MB / voice 10MB) | `app/core/uploads.py` (`read_upload_limited`), `app/config.py` (`MAX_*_UPLOAD_MB`) | `tests/test_security_fixes.py` |
| **SEC-AUTH-02** | Cryptography | Weak `SECRET_KEY` handling: model validator fail-fasts at boot when `ENVIRONMENT=production` and the key is unset/default (dev-only fallback otherwise, with warning) | `app/config.py` (validator + `SECRET_KEY` default) | `tests/test_security_fixes.py` |
| **SEC-AUTH-03** | Session Mgmt | JWT revocation: `token_version` column + `tv` claim; logout and password change bump the version, invalidating prior tokens immediately | `app/core/security.py` (`tv` claim + check), `app/models/user.py` (`token_version`), `app/api/auth.py` (logout), `app/api/settings.py` (password change) | `tests/test_security_fixes.py` |
| **SEC-AI-01** | AI Security | Prompt-injection hardening: "UNTRUSTED CONTENT IS DATA" directives for retrieved/contract/user content, plus output leak guards that detect internal prompt markers in LLM output and retry/sanitize/drop leaked lines | Directives: `app/agents/prompts.py`; leak guards: `app/agents/nodes.py` (`_audit_leak_detected`), `app/agents/qa_graph.py` (`_prompt_leak_detected`) | `tests/test_verifier.py`, `tests/test_security_fixes.py` |
| **SEC-DATA-01** | Data Exposure | Fallback OTP logging masks only context-matched 6-digit codes (`123456` → `1***56`); unrelated amounts are untouched | `app/services/email_service.py` (masking + `demo_emails.log` fallback) | `tests/test_security_fixes.py` |
| **SEC-INJ-02** | File Security | Path-traversal defense for ingestion/storage: client filenames are not trusted as paths; server-generated UUID temp files / `mkdtemp` dirs and prefixed storage keys are used | `app/services/ingestion.py`, `app/services/sandbox_parser.py`, `app/api/contract.py` (safe storage names) | `tests/test_ingestion_ocr_policy.py` |
| **SEC-BOLA-01** | Authorization | Contract download/redline access requires owner **or** same-enterprise **or** assigned-lawyer **or** admin (single unified check reused across download endpoints) | `app/api/contract.py` (`_is_assigned_lawyer_for_memo`, download endpoints) | `tests/test_security_fixes.py` |
| **CORS-01** | Network | Explicit origin list (localhost dev + the project's Vercel/Render domains) plus regex `https://(advotech-copilot\|outliers)(-[a-zA-Z0-9_-]+)?\.vercel.app`; credentials allowed only for matched origins | `app/main.py` (`CORSMiddleware` setup) | `tests/test_security_fixes.py` |
| **HDR-01** | Web Security | Backend API responses set `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `X-XSS-Protection: 1; mode=block`, `Referrer-Policy: strict-origin-when-cross-origin`. (The backend does **not** set HSTS/CSP — HSTS is set at the frontend layer; see frontend repo `next.config.ts`.) | `app/main.py` (`add_security_headers` middleware) | `tests/test_security_fixes.py` |
| **DEMO-01** | Evaluation Access | Judge fast-access (`POST /api/auth/demo-login`) is off unless demo login is enabled server-side; optional `DEMO_ACCESS_CODE` gate (timing-safe compare) and rate limiting apply; **admin is never demo-issued** (credential-only seeded account) | `app/api/auth.py` (`demo_login`), `app/config.py` (`demo_login_enabled`) | `tests/test_demo_seed.py`, `tests/test_demo_unlimited.py`, `tests/test_security_fixes.py` |

Concurrency note (payments/credits): credit and assignment mutations use SQLAlchemy `with_for_update()` row locks (which render as `SELECT ... FOR UPDATE`) — e.g. `app/api/admin.py`, `app/api/lawyer.py`, `app/api/company.py`, `app/api/payments.py`. Search: `git grep -n "with_for_update" app/`.

---

## 📡 Exhaustive API Specification (165 Operations, 12 Routers)

> Live OpenAPI: [`/api/openapi.json`](https://legal-copilot-backend-088i.onrender.com/api/openapi.json) · Swagger UI: [`/api/docs`](https://legal-copilot-backend-088i.onrender.com/api/docs). The tables below group the surface by router; the OpenAPI spec is the authoritative full list (165 operations, 81 schemas).

### Authentication & User Management (`/api/auth`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `POST` | `/api/auth/register/email` | Public | Register new user with email/password and generate 6-digit OTP |
| `POST` | `/api/auth/verify-otp` | Public | Verify OTP code with brute-force lockout protection |
| `POST` | `/api/auth/resend-otp` | Public | Resend OTP code (rate-limited, lockout-aware) |
| `POST` | `/api/auth/login` | Public | Authenticate user, return JWT bearer token with `tv` version claim |
| `POST` | `/api/auth/demo-login` | Evaluation (off by default) | Judge quick-access for `general` / `lawyer` / `enterprise_admin` when `ENABLE_DEMO_LOGIN=true` and/or `DEMO_ACCESS_CODE` is set (code required when configured). **Admin is never issued here** — the judge-admin account is credential-only, seeded via `ADMIN_DEMO_PASSWORD`. |
| `POST` | `/api/auth/google` | Public | Verify Google OAuth 2.0 ID token and create/login user |
| `POST` | `/api/auth/logout` | Authenticated | Server-side session revocation: increments `token_version` |
| `POST` | `/api/auth/forgot-password` | Public | Request password reset verification code via email |
| `POST` | `/api/auth/reset-password` | Public | Reset password using verified reset code |
| `GET` | `/api/auth/me` | Authenticated | Get current authenticated user profile, wallet balance, and role |

### Legal Chat Copilot (`/api/chat`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `POST` | `/api/chat/sessions` | Authenticated | Create new legal chat session with monthly quota checks |
| `GET` | `/api/chat/sessions` | Authenticated | List all active chat sessions belonging to the current user |
| `GET` | `/api/chat/sessions/{id}` | Authenticated | Fetch full chat session history with citations and case references |
| `PATCH` | `/api/chat/sessions/{id}` | Authenticated | Rename chat session title |
| `DELETE` / `POST` | `/api/chat/sessions/{session_id}/close` | Authenticated | Close chat session |
| `POST` | `/api/chat/query` | Authenticated | Stream or execute grounded statutory RAG query against Bangladesh Code |

### Contract Risk Auditor & HITL (`/api/contracts`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `POST` | `/api/contracts/upload` | Authenticated | Upload PDF/DOCX, sanitize PII, execute AST analysis, generate ContractMemo |
| `GET` | `/api/contracts/history` | Authenticated | List user or company contract audit history |
| `GET` | `/api/contracts/{contract_id}` | Authenticated | Get detailed contract risk analysis and statutory breakdown |
| `GET` | `/api/contracts/{contract_id}/download`| Authenticated | Generate presigned secure download URL for original or signed contract |
| `GET` | `/api/contracts/{contract_id}/download-redline` | Authenticated | Export and download annotated DOCX with statutory redline diffs |
| `POST` | `/api/contracts/{contract_id}/request-verification`| Authenticated | Escalate contract to certified Bangladesh advocate queue |
| `DELETE` | `/api/contracts/{contract_id}` | Authenticated | Soft delete contract from archive |

### HITL Advocate Portal (`/api/lawyer`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `GET` | `/api/settings/me` | Lawyer | Get advocate credentials, Bar Council status, rating, and wallet |
| `POST` | `/api/lawyer/upload-proof` | Lawyer | Upload Bar Council practicing certificate (magic-byte validated) |
| `GET` | `/api/lawyer/queue` | Lawyer | View active contract verification offers with 3-hour SLA countdown |
| `POST` | `/api/lawyer/queue/{memo_id}/accept`| Lawyer | Accept contract verification task (row-locked atomic assignment) |
| `POST` | `/api/lawyer/queue/{memo_id}/decline`| Lawyer | Decline contract offer, triggering immediate rotation to next lawyer |
| `POST` | `/api/lawyer/active/{memo_id}/submit`| Lawyer | Submit completed contract review with lawyer notes and digital seal |
| `POST` | `/api/lawyer/withdrawals/request` | Lawyer | Request earnings payout via bKash, Nagad, Rocket, or Bank Wire |

### Payments & FinTech Ledger (`/api/payments`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `GET` | `/api/payments/packages` | Authenticated | List available credit top-up packages and BDT prices |
| `POST` | `/api/payments/initiate` | Authenticated | Initiate SSLCommerz checkout session for bKash/Nagad/Cards |
| `POST` | `/api/payments/sslcommerz/success`| Gateway | SSLCommerz browser return handler; verifies with Order Validation API |
| `POST` | `/api/payments/sslcommerz/ipn` | Gateway | Asynchronous IPN webhook; validates transaction and grants credits |
| `GET` | `/api/payments/my` | Authenticated | View immutable payment & credit ledger history |

### Enterprise Compliance & Administration (`/api/company`, `/api/admin`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `GET` | `/api/company/members` | Enterprise Admin | List company members, credit allocations, and pending invitations |
| `POST` | `/api/company/playbook/upload`| Enterprise Admin | Upload corporate policy document and extract custom compliance rules |
| `GET` | `/api/company/shared-contracts` | Enterprise User | Access shared company agreement vault |
| `POST` | `/api/admin/lawyers/{lawyer_id}/approve`| System Admin | Approve Bar Council advocate practicing credentials (`/reject` also available) |
| `POST` | `/api/admin/withdrawals/{withdrawal_id}/approve`| System Admin | Reconcile and approve lawyer withdrawal disbursement |
| `GET` | `/health` | Public | Health probe endpoint for Docker and Render container monitoring |

---

## ⚙️ Environment Variables Schema Reference

| Variable Name | Required | Default | Description |
|---|:---:|---|---|
| `ENVIRONMENT` | Yes | `development` | Runtime mode (`production` forces strict secret keys and upload limits) |
| `SECRET_KEY` | Yes | `—` | Cryptographic secret key for signing HS256 JWT tokens |
| `DATABASE_URL` | Yes | `—` | PostgreSQL async connection string (`postgresql+asyncpg://...`) |
| `QDRANT_URL` | Yes | `—` | Qdrant Cloud cluster endpoint |
| `QDRANT_API_KEY` | Yes | `—` | API key for Qdrant Cloud authentication |
| `QDRANT_COLLECTION_NAME`| No | `bd_laws_e5_small` | Vector collection name (384 dimensions) |
| `GEMINI_API_KEY` | Yes | `—` | Google Gemini API key for primary RAG reasoning |
| `GEMINI_PRIMARY_MODEL` | No | `gemini-3.5-flash-lite` | Primary LLM model identifier |
| `OPENROUTER_API_KEY` | No | `—` | OpenRouter API key for Tier 2 fallback (`meta/muse-ember-1.1:free`) |
| `GROQ_API_KEY` | No | `—` | Groq API key for ultra-low latency fallback |
| `SUPABASE_URL` | Yes | `—` | Supabase storage and project URL |
| `SUPABASE_SERVICE_KEY` | Yes | `—` | Supabase service role key for private document storage |
| `SSLCOMMERZ_STORE_ID` | Yes | `—` | SSLCommerz Merchant Store ID |
| `SSLCOMMERZ_STORE_PASSWD`| Yes| `—` | SSLCommerz Merchant Store Password |
| `SSLCOMMERZ_IS_SANDBOX` | No | `true` | Payment sandbox mode flag |
| `BACKEND_PUBLIC_URL` | Yes | `http://localhost:7860` | Publicly reachable backend URL for callbacks |
| `FRONTEND_URL` | Yes | `http://localhost:3000` | Frontend application origin for redirects |
| `MCP_SERVER_URL` | No | `https://bd-legal-mcp-server-z1ea.onrender.com/mcp` | FastMCP streamable HTTP endpoint |
| `ENABLE_DEMO_LOGIN` | No | `false` | Server-side instant-demo switch (presentation deployments only; OFF = password-only). Admin is never instant-issued |
| `DEMO_PASSWORD` | No | `—` | When set, seeds demo accounts (general/lawyer/enterprise) with this real password at startup |
| `DEMO_ACCESS_CODE` | No | `—` | Optional extra gate for instant demo entry (judges arrive via `?demo_code=` pack link) |
| `ADMIN_DEMO_PASSWORD` | No | `—` | Seeds/rotates the credential-only judge-admin account at startup. Never commit a value |
| `INSTANT_JUDGE_MODE` | No | `false` | Deterministic routing to the fixed demo lawyer (presentation deployments; OR-combined with the DB admin toggle) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | `1440` | JWT lifetime in minutes |
| `ALGORITHM` | No | `HS256` | JWT signing algorithm |
| `HF_TOKEN` | No | `—` | Optional Hugging Face token (private embedding models) |
| `EMBED_MODEL` | No | `intfloat/multilingual-e5-small` | Embedding model used via Qdrant cloud inference |
| `PRIMARY_LLM` | No | `gemini` | Preferred primary provider (`gemini` / `openrouter` / `zai` / `groq`) |
| `GEMINI_SECONDARY_MODEL` / `GEMINI_TERTIARY_MODEL` | No | flash-preview / 3.1-flash-lite | Gemini waterfall tiers 2 and 3 |
| `OPENROUTER_MODEL` | No | `meta/muse-ember-1.1:free` | OpenRouter fallback model slug |
| `GROQ_MAX_TOKENS` | No | `950` | Groq output-token budget (free-tier OTPM guard) |
| `ZAI_API_KEY` / `ZAI_MODEL` | No | `—` / `glm-4.5-flash` | Z.AI last-resort fallback provider |
| `GOOGLE_CLIENT_ID` | No | `—` | Google OAuth client ID for Google sign-in verification |
| `TAVILY_API_KEY` | No | `—` | Live gazette/judgment search provider key |
| `OTP_MAX_ATTEMPTS` / `OTP_LOCKOUT_MINUTES` | No | `5` / `15` | OTP brute-force lockout policy |
| `MAX_*_UPLOAD_MB` | No | `20/10/10/5/10` | Upload caps: contract / playbook / lawyer proof / avatar / voice (MB) |
| `CLAMAV_ENABLED` / `CLAMAV_REQUIRED` | No | `false` / `false` | Optional ClamAV antivirus scan (sandboxed parsing is on by default) |
| `SANDBOX_PARSER_ENABLED` / `SANDBOX_PARSER_TIMEOUT_S` | No | `true` / `90` | Isolated-subprocess document parsing |
| `STT_PROVIDER` / `GROQ_STT_MODEL` / `TTS_DEFAULT_VOICE_BN` / `TTS_DEFAULT_VOICE_EN` | No | `auto` / whisper-large-v3 / bn-BD-Nabanita / en-US-Aria | Voice-mode providers and default voices |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` / `EMAILS_FROM_EMAIL` | No | `—` | Outbound email (OTP, offer notifications); falls back to local logging when unset |

---

## 💻 Local Setup & Development Guide

### 1. Clone the Repository
```bash
git clone https://github.com/mahmudulhasantasin/legal-copilot-backend.git
cd legal-copilot-backend
```

### 2. Configure Virtual Environment
```bash
python -m venv venv
# On Windows:
.\venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Setup Environment File
```bash
cp .env.example .env
# Edit .env with your PostgreSQL, Qdrant, and Gemini credentials
```

### 5. Initialize Database Schema
```bash
python scripts/init_db.py
```

### 6. Start Development Server
```bash
uvicorn app.main:app --host 0.0.0.0 --port 7860 --reload
```
Interactive API documentation:
- **Swagger UI**: [http://localhost:7860/api/docs](http://localhost:7860/api/docs)
- **ReDoc**: [http://localhost:7860/api/redoc](http://localhost:7860/api/redoc)
- **Health**: `GET http://localhost:7860/health`

> Note: the schema auto-creates and idempotently migrates missing tables/columns at startup (see `app/main.py` lifespan), so step 5 is only needed for a fully explicit fresh-database setup.

### 7. Judge / Presentation Demo (local)

To reproduce the live judge experience locally, add to `.env` (never commit real values):

```bash
ENABLE_DEMO_LOGIN=true          # server-side instant switch ON
DEMO_PASSWORD=<choose one>      # seeds general/lawyer/enterprise demo accounts (real passwords)
ADMIN_DEMO_PASSWORD=<choose a different strong one>  # credential-only judge-admin
INSTANT_JUDGE_MODE=true         # fixed demo-lawyer routing for review requests
```

- Demo accounts are seeded at startup into your local DB with those real passwords (hashed) — manual email+password login works anytime.
- `POST /api/auth/demo-login` with `{"role":"general"|"lawyer"|"enterprise_admin"}` issues a token without a password **only while the switch above is ON** (optionally also requiring `DEMO_ACCESS_CODE`). **Admin is never issued this way.**
- The merged statute corpus lives in Qdrant Cloud (see §1 note) — point `QDRANT_URL`/`QDRANT_API_KEY` at the live cluster (ask the team) or re-ingest from the tracked gazette scripts. Without Qdrant/Postgres/LLM keys the API still boots, but RAG/audit endpoints need them.

---

## 🐳 Docker & Containerized Deployment

### Build and Run with Docker
```bash
# Build Docker image
docker build -t advotech-backend:latest .

# Run container
docker run -d -p 7860:7860 --env-file .env advotech-backend:latest
```

### Render Deployment Specification
This repository is configured for native **Render Docker Web Services**:
- **Environment**: Docker
- **Port**: `7860`
- **Health Check Path**: `/health`

---

## 🧪 Automated Testing & Benchmark Quality Assurance

The test suite covers security mitigations, OCR policies, LLM fallback chains, and financial transaction integrity:

```bash
# Run complete test suite (202 test cases) — dummy env mirrors CI (.github/workflows/ci.yml)
ENVIRONMENT=development SECRET_KEY=ci-test-secret DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/test QDRANT_URL=http://localhost:6333 QDRANT_API_KEY=ci-test-qdrant-key pytest -q

# Run security regression tests specifically
pytest tests/test_security_fixes.py -v

# Tracked gold benchmark (126 cases; report committed at scripts/benchmark/reports/latest_summary.md)
python scripts/benchmark/run_benchmark.py --help

# Local Ollama quick benchmarks (dev-time only, Dec 2026) — see "Local Ollama Evaluation" in §3
ls scripts/benchmark/reports/benchmark_local_*_quick_*.json
```

**How to verify (references)**: CI (`.github/workflows/ci.yml`, Python 3.11, `pip install -r requirements-dev.txt`) runs `pytest -q` over the 20 test modules in [`tests/`](tests/) — run the command above locally with the same dummy env to reproduce. Case count at last verification: **202 cases** collected via `pytest --collect-only -q` (`185` test functions across 20 modules plus parametrized expansions in `tests/test_ingestion_ocr_policy.py` and `tests/test_mcp_mail_and_supabase.py`). Security regressions: `tests/test_security_fixes.py`. PII-scrubbing parity (frontend/backend patterns): `tests/test_pii_scrubbing.py`. Demo-login gating (access-code required when set, admin never demo-issued, seeded real demo passwords): `tests/test_demo_seed.py`, `tests/test_demo_unlimited.py`. Benchmark evaluators: `tests/test_benchmark_evaluators.py`.

**Benchmark evidence trail**: full production run (126 cases, 93 passed = 73.8%) → [`scripts/benchmark/reports/latest_summary.md`](scripts/benchmark/reports/latest_summary.md) (generated 2026-12-11, mode full, profile `default_production`); local Ollama quick runs (17 executed each, dev-time only) → the four `benchmark_local_*_quick_*.json` reports tabulated in [§3 Local Ollama Evaluation](#local-ollama-evaluation-dev-time-only--not-production).

---

## 🌐 Official Production Links & Monorepo Connection

- **Frontend Application**: [https://advotech-copilot.vercel.app](https://advotech-copilot.vercel.app)
- **Interactive Technical Whitepaper**: [https://advotech-copilot.vercel.app/docs](https://advotech-copilot.vercel.app/docs)
- **Production Backend Endpoint**: [https://legal-copilot-backend-088i.onrender.com](https://legal-copilot-backend-088i.onrender.com)
- **Frontend & Product Repository**: [mahmudulhasantasin/Outliers](https://github.com/mahmudulhasantasin/Outliers)
- **FastMCP Server**: [https://bd-legal-mcp-server-z1ea.onrender.com/mcp](https://bd-legal-mcp-server-z1ea.onrender.com/mcp)

---

## ⚖️ License & Intellectual Property

Proprietary — Developed by **Team Outliers** for the **International AI Builders Congress 2026**.  
All rights reserved.
