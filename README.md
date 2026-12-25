# Advotech Copilot (JusticeSphere AI) — Backend API & ContractMind Engine

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2+-blue)](https://www.langchain.com/langgraph)
[![Qdrant](https://img.shields.io/badge/Qdrant-Cloud-DC382D?logo=qdrant&logoColor=white)](https://qdrant.tech/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?logo=postgresql&logoColor=white)](https://supabase.com/)
[![SSLCommerz](https://img.shields.io/badge/Payments-SSLCommerz_v4-0070BA)](https://sslcommerz.com/)
[![FastMCP](https://img.shields.io/badge/MCP-FastMCP_1.30-8A2BE2)](https://modelcontextprotocol.io/)
[![Backend CI](https://github.com/mahmudulhasantasin/legal-copilot-backend/actions/workflows/ci.yml/badge.svg)](https://github.com/mahmudulhasantasin/legal-copilot-backend/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Proprietary-red)](LICENSE)

> **AI Legal Intelligence, Contract Risk Defense & Verified Human-in-the-Loop (HITL) Advocate Marketplace Backend — Bangladesh (Qdrant RAG) + Saudi Arabia Phase 1 (JSON-direct Diaspora Pack).**  
> Built by **Team Outliers** for the **International AI Builders Congress 2026** under **Domain 10: JusticeSphere AI — Legal, Compliance & Trust Technologies** (*Challenge: ContractMind*).

---

## 📑 Table of Contents
- [Executive Overview & Problem Context](#-executive-overview--problem-context)
- [Official Production Links & Demo Video](#-official-production-links--demo-video)
- [System Architecture Specification](#-system-architecture-specification)
- [Core AI & Engineering Engines](#-core-ai--engineering-engines)
- [Multi-Jurisdiction Expansion: Saudi Arabia Pack (Phase 1)](#-multi-jurisdiction-expansion-saudi-arabia-pack-phase-1)
- [Completed Milestones & Roadmap (What We Built & What's Next)](#-completed-milestones--roadmap-what-we-built--whats-next)
- [Feature-to-Code & Test Verification Matrix](#-feature-to-code--test-verification-matrix)
- [Security Hardening: Self-Review & Regression Tests](#-security-hardening-self-review--regression-tests)
- [API Surface Specification (146 Paths, 165 Operations, 81 Schemas)](#-api-surface-specification-146-paths-165-operations-81-schemas)
- [Environment Variables Reference](#-environment-variables-reference)
- [Local Setup, Docker & Deployment](#-local-setup-docker--deployment)
- [Automated Testing (261 Cases) & Benchmark QA (126 Cases)](#-automated-testing-261-cases--benchmark-qa-126-cases)
- [AI Development Lifecycle (AI-DLC) & Governance](#-ai-development-lifecycle-ai-dlc--governance)
- [Team Outliers](#-team-outliers)
- [License & Intellectual Property](#-license--intellectual-property)

---

## 🏛️ Executive Overview & Problem Context

Legal intelligence and contract risk auditing in Bangladesh face severe structural friction:
1. **Judicial Backlog & Manual Statute Discovery**: **4.64 million cases** are pending across Bangladesh's judiciary (Parliamentary disclosure via *The Daily Star*, 31 March 2026), while practitioners manually cross-reference **1,384+ Acts** across the Ministry of Law portal (`bdlaws.minlaw.gov.bd`).
2. **Asymmetric Contracting & Unenforceable Clauses**: Freelancers and MSMEs frequently sign agreements containing void non-competes (**§ 27 Contract Act, 1872**), unlawful termination terms (**§ 26 Bangladesh Labour Act, 2006**), or improper stamp duties (**Stamp Act, 1899**).
3. **LLM Hallucinations & Repealed Law Hazards**: Generic LLMs fabricate non-existent sections, apply foreign Indian/US law, or cite repealed/superseded statutes (e.g., Digital Security Act, 2018 / Cyber Security Act, 2023 / Cyber Security Ordinance, 2025 — superseded by the *Cyber Security Act, 2026* / `সাইবার সুরক্ষা আইন, ২০২৬`).
4. **Diaspora Legal Inaccessibility (Saudi Wedge)**: **8.7 million Bangladeshi workers abroad** (IOM Migration Snapshot 2024 / UN DESA) — including **~3.5 million in Saudi Arabia** (**752,715 departed in 2025**, BMET via *Arab News*, Jan 2026) — lack affordable, understandable access to local labour/residency law and verified support channels.

**Advotech Copilot (`legal-copilot-backend`)** addresses these gaps through deterministic statutory & repealed-law guardrails, LangGraph state machines, dual-path Qdrant vector + alias retrieval (BD), an isolated **Saudi Arabia Phase 1 JSON-direct pack** (`781` articles + `182` regulations), sandboxed OCR ingestion, server-side PII defense-in-depth, HITL advocate dispatch with APScheduler SLAs, and an atomic SSLCommerz v4 credit ledger. (Frontend repository: [`mahmudulhasantasin/Outliers`](https://github.com/mahmudulhasantasin/Outliers).)

---

## 🌐 Official Production Links & Demo Video

| Resource | Endpoint / URL | Notes |
|---|---|---|
| **Live Web Application** | [https://advotech-copilot.vercel.app](https://advotech-copilot.vercel.app) | Next.js 16 frontend |
| **Interactive Whitepaper & Docs** | [https://advotech-copilot.vercel.app/docs](https://advotech-copilot.vercel.app/docs) | Public (HTTP 200) |
| **Public Video Demo (YouTube)** | [https://youtu.be/T4wyDfv2hTo](https://youtu.be/T4wyDfv2hTo) | Public walkthrough |
| **Production Backend API** | [https://legal-copilot-backend-088i.onrender.com](https://legal-copilot-backend-088i.onrender.com) | FastAPI + Uvicorn |
| **Swagger / OpenAPI Spec** | [https://legal-copilot-backend-088i.onrender.com/api/docs](https://legal-copilot-backend-088i.onrender.com/api/docs) | 146 paths / 165 operations / 81 schemas |
| **Live Health Probe** | [https://legal-copilot-backend-088i.onrender.com/health](https://legal-copilot-backend-088i.onrender.com/health) | Pings Postgres + Qdrant |
| **FastMCP Server** | [https://bd-legal-mcp-server-z1ea.onrender.com/mcp](https://bd-legal-mcp-server-z1ea.onrender.com/mcp) | Stateless Streamable HTTP |
| **Frontend Repository** | [mahmudulhasantasin/Outliers](https://github.com/mahmudulhasantasin/Outliers) | Public |

---

## 📐 System Architecture Specification

### High-Level Topology

```mermaid
graph TD
    Client["Client Layer\n(Next.js 16 Web / Cursor / Claude Desktop)"] -->|HTTPS / SSE / FastMCP| Gateway["FastAPI API Gateway\n(Uvicorn Async + Security Headers + CORS)"]

    Gateway --> Auth["Auth & RBAC\n(JWT tv-claim, OTP Lockout, Rate Limit)"]
    Gateway --> QA["Legal Chat Copilot\n(LangGraph qa_graph + Voice STT/TTS)"]
    Gateway --> Audit["ContractMind Auditor\n(LangGraph contract_graph + AST + Redlines)"]
    Gateway --> HITL["HITL Advocate Engine\n(5-Factor Ranker + APScheduler 3h/3d Cron)"]
    Gateway --> Ledger["SSLCommerz v4 & Credit Ledger\n(MD5 IPN + Order Validation + FOR UPDATE)"]

    QA --> Retriever["Dual-Path Hybrid Retriever\n(Path A Alias Scroll + Path B Qdrant Dense)"]
    Audit --> Retriever

    Retriever --> Qdrant[("Qdrant Cloud\nbd_laws_e5_small (384d Cosine)")]
    Retriever --> Gazette[("Bangladesh Code Corpus\n38,378 Sections / 1,384 Acts / 3,791 Aliases")]
    QA -->|"jurisdiction='sa' (isolated)"| SaudiStore[("Saudi JSON-Direct Pack\n781 Articles + 182 Regs = 963 Docs")]

    QA --> Guardrail{"Deterministic Verifier\n& FastMCP (8 Public Tools)"}
    Audit --> Guardrail

    Guardrail -->|Verified Active Statute| Waterfall["4-Tier LLM Waterfall\nGemini 3-tier -> OpenRouter -> Groq Qwen 3.8 -> ZAI GLM-4.5"]
    Guardrail -->|Repealed / Foreign / Unverified| Abstain["Deterministic Warning\n& Abstention Guard"]

    Waterfall --> Output["Grounded Citations\n(bdlaws.minlaw.gov.bd)"]
    HITL --> Supabase[("Supabase PostgreSQL & Storage\n(PgBouncer + Signed URLs)")]
    Ledger --> Supabase
    Ledger --> SSLCommerz["SSLCommerz v4 Gateway\n(bKash / Nagad / Visa / Mastercard)"]
```

### Entity-Relationship Diagram (PostgreSQL Schema)

```mermaid
erDiagram
    users ||--o{ chat_sessions : owns
    users ||--o{ contracts : uploads
    users ||--o{ payments : initiates
    users ||--o{ credit_transactions : logs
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
        string role "GENERAL, LAWYER, ENTERPRISE_ADMIN, ENTERPRISE_MEMBER, ADMIN"
        int credit_balance
        int token_version
        int otp_failed_attempts
        datetime otp_locked_until
    }

    chat_sessions {
        int id PK
        int user_id FK
        string session_mode
        string jurisdiction "bd (default) | sa (Saudi Phase 1)"
        int message_count
    }

    contracts {
        int id PK
        int user_id FK
        int enterprise_id FK
        string title
        string file_path
        string document_sha256
        boolean is_workspace_shared
        datetime deleted_at
    }

    contract_memos {
        int id PK
        int contract_id FK
        string overall_risk
        int risk_score
        json clauses_analysis
        json missing_provisions
        string hitl_status "NOT_REQUESTED, OFFERED, ASSIGNED, IN_REVIEW, COMPLETED"
        int lawyer_id FK
        text lawyer_signature
    }

    payments {
        int id PK
        int user_id FK
        string reference_code UK
        decimal amount_bdt
        int total_credits
        string status "PENDING, APPROVED, FAILED, CANCELLED, EXPIRED"
        string val_id UK
        string bank_tran_id
    }
```

---

## ⚡ Core AI & Engineering Engines

### 1. Dual-Path Statutory RAG Engine & Anti-Repeal Guardrail
- **Statutory Corpus & Provenance**: **38,378 sections** across **1,384 Acts** (**3,791** bilingual aliases in [`act_aliases.json`](act_aliases.json)) indexed in Qdrant Cloud (`bd_laws_e5_small`, `intfloat/multilingual-e5-small`, 384d Cosine).
  - **Base dataset**: HuggingFace [`Ashik2380/bdlaws`](https://huggingface.co/datasets/Ashik2380/bdlaws) (43,071 section rows / 1,469 acts across all 56 official BDLaws volumes, scraped from `bdlaws.minlaw.gov.bd` by its creator).
  - **Team supplementation & 2026 amendment laws**: Missing Acts and **2026 enactments / amendment laws** were scraped directly from `bdlaws.minlaw.gov.bd` via [`scripts/scrape_bdlaws_act.py`](scripts/scrape_bdlaws_act.py) and [`scripts/update_laws_batch.py`](scripts/update_laws_batch.py) using [`data/laws/manifest_2026.json`](data/laws/manifest_2026.json) (140 individual Act JSONs tracked in [`data/laws/`](data/laws/) — 5,770 section entries across 142 tracked files including `manifest_2026.json` and `bdlaws_index.json` — vectorized via [`scripts/reingest_small.py`](scripts/reingest_small.py)). Highlights include the *Bangladesh Labour (Amendment) Act, 2026* (`বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬`), *Cyber Security / Protection Act, 2026* (`সাইবার সুরক্ষা আইন, ২০২৬`), *Personal Data Protection Act, 2026* (`ব্যক্তিগত উপাত্ত সুরক্ষা আইন, ২০২৬`), *Commercial Court Act, 2026* (`বাণিজ্যিক আদালত আইন, ২০২৬`), *National Human Rights Commission Act, 2026*, *Microfinance Bank Ordinance, 2026*, and 2026 amendments to the Negotiable Instruments Act, CrPC, CPC, Civil Courts, Transfer of Property, Registration, Telecom, and Bangladesh Bank Acts.
- **Dual-Path Retrieval, Amendment Expansion & Verification**:
  - **Path A (Deterministic Alias Scroll & 2026 Amendment Expansion)**: [`app/services/legal_normalizer.py`](app/services/legal_normalizer.py) normalizes Bengali digits (`০-৯` → `0-9`), prefers NFC Unicode over legacy NFD keys, resolves colloquial Bengali/Banglish names to canonical gazette titles, and via `latest_amendments_for()` automatically expands unpinned base-act queries (e.g., *Bangladesh Labour Act, 2006*) to include their **2026 amendments** while respecting pinned years.
  - **Path B (Dense Cosine Search)**: [`app/services/retriever.py`](app/services/retriever.py) queries Qdrant (`MIN_DENSE_SCORE = 0.36`, `UNFILTERED_FALLBACK_SCORE = 0.42`) and boosts dual-path hits.
  - **Deterministic Guards & Post-Cutoff Fast-Path**: [`app/agents/qa_graph.py`](app/agents/qa_graph.py) intercepts foreign-law queries before LLM calls, fast-paths known **2026 Acts** directly to `ANSWERABLE` regardless of LLM training cutoffs, preserves constitutional due-process guidance (Articles 31–33 & CrPC § 340), bounds chat history context to the most recent turns before LLM calls, and verifies every cited section via [`app/services/verifier.py`](app/services/verifier.py) (achieving **94.4% citation grounding**, **90.4% Act Hit@K**, and **100.0% prompt-injection defense** on the 126-case benchmark).

### 2. LangGraph ContractMind Risk Auditor & Document Ingestion
```text
Upload (PDF/DOCX/PNG/JPG/TXT) -> Magic-Byte & Size Caps -> Sandboxed Subprocess Parser
      -> Digital Trust Gate / Chrome Lens OCR (pypdfium2 + Pillow)
      -> Server-Side PII Scrubbing -> AST Clause Segmenter (10 Contract Domains + Boilerplate Skip)
      -> Parallel Clause Audit (Batches of 4) + Missing Provision & Stamp Act 1899 Check
      -> Enterprise Playbook 2nd Pass + Quick Deal Preferences + Cross-Clause Conflict Pass
      -> Verbatim Quote Grounding -> SHA-256 Memo Cache -> Redlined DOCX / HMAC Share Link
```
- **Ingestion & Hybrid OCR**: [`app/services/ingestion.py`](app/services/ingestion.py) trusts a PDF page's `pypdf` text layer only when it passes all quality gates (`_is_digital_text_trustworthy`); otherwise, pages render via `pypdfium2` + `Pillow` and run Chrome Lens OCR (`chrome-lens-py`). Binary uploads parse inside an isolated stripped-env subprocess ([`app/services/sandbox_parser.py`](app/services/sandbox_parser.py)).
- **Hallucination-Proof Audit**: [`app/agents/contract_graph.py`](app/agents/contract_graph.py) batches clauses in parallel (4 per batch), skips pure signature/witness boilerplate, grounds every flagged quote (`_ground_flagged_quotes`)—withholding unverified AI redlines—and runs deterministic deal-preference checks, deadline extraction, Stamp Duty advisories, and **`.docx`** redline export ([`app/services/redline_generator.py`](app/services/redline_generator.py)).

### 3. 4-Tier Resilient Cloud LLM Waterfall & Voice Mode
- **LLM Waterfall** ([`app/services/llm_provider.py`](app/services/llm_provider.py) `CustomFallbackLLM`):
  1. **Tier 1 (Primary)**: Google Gemini 3-tier waterfall (`gemini-3.5-flash-lite` → `gemini-3-flash-preview` → `gemini-3.1-flash-lite`)
  2. **Tier 2 (OpenRouter)**: `meta/muse-ember-1.1:free` (`OPENROUTER_MODEL`)
  3. **Tier 3 (Groq)**: `qwen/qwen3.8-27b` (`GROQ_MAX_TOKENS=950` free-tier OTPM guard)
  4. **Tier 4 (Last-Resort)**: Z.AI / GLM (`glm-4.5-flash`, `thinking` disabled to eliminate latency spikes)
- **Voice Mode** ([`app/services/voice.py`](app/services/voice.py)): Multimodal Gemini STT (primary for Bangla/Banglish/`auto`) + Groq Whisper (`whisper-large-v3` for English/fallback), plus Microsoft Edge Neural TTS (`bn-BD-NabanitaNeural`, `en-US-AriaNeural`).

#### Dev-Time Local Ollama Evaluation (Not Production)
Production serves **only** the cloud waterfall above. Separately, four local models were benchmarked on a teammate's machine via Ollama (`2026-12-12`, quick mode, 17 cases each from the 126-case dataset). Profiles are in [`scripts/benchmark/models.json`](scripts/benchmark/models.json) and reports in [`scripts/benchmark/reports/`](scripts/benchmark/reports/):

| Local Model (Ollama Tag) | Profile | Executed (quick) | Passed | Pass Rate | Errors | p50 Latency | Report |
|---|---|---:|---:|---:|---:|---:|---|
| `deepseek-r1:8b` | `local_deepseek_r1_8b` | 17 | 6 | 35.3% | 7 | 51.4s | [`benchmark_local_deepseek_quick_20261212T185159Z.json`](scripts/benchmark/reports/benchmark_local_deepseek_quick_20261212T185159Z.json) |
| `gemma2:9b` | `local_gemma2_9b` | 17 | 6 | 35.3% | 0 | 25.1s | [`benchmark_local_gemma2_quick_20261212T163723Z.json`](scripts/benchmark/reports/benchmark_local_gemma2_quick_20261212T163723Z.json) |
| `llama3.1:8b` | `local_llama31_8b` | 17 | 7 | 41.2% | 3 | 42.3s | [`benchmark_local_llama31_quick_20261212T174844Z.json`](scripts/benchmark/reports/benchmark_local_llama31_quick_20261212T174844Z.json) |
| `qwen2.5:7b` | `local_qwen25_7b` | 17 | 7 | 41.2% | 2 | 48.9s | [`benchmark_local_qwen25_quick_20261212T192905Z.json`](scripts/benchmark/reports/benchmark_local_qwen25_quick_20261212T192905Z.json) |

### 4. HITL Advocate Marketplace, Enterprise Compliance & SSLCommerz FinTech
- **HITL Dispatch & SLA Cron** ([`app/services/lawyer_assignment.py`](app/services/lawyer_assignment.py), [`app/services/cron.py`](app/services/cron.py)): Ranks verified advocates by specialization, rating, SLA history, and active workload; rotates unaccepted offers every **3 hours** (`cron_15_minutes`); issues automatic credit refunds on **3-day SLA breaches** (`cron_1_hour`); supports bKash, Nagad, Rocket, and Bank Wire withdrawals.
- **Enterprise ComplianceOS** ([`app/api/company.py`](app/api/company.py), [`app/services/playbook_parser.py`](app/services/playbook_parser.py)): Extracts corporate policy rules into tenant playbooks, enforces member approvals (`MemberApprovalStatus.APPROVED` required for vault/playbook access), and tracks per-member credit quotas.
- **SSLCommerz v4 & Atomic Ledger** ([`app/services/sslcommerz.py`](app/services/sslcommerz.py), [`app/services/payment_fulfillment.py`](app/services/payment_fulfillment.py)): Verifies IPN MD5 `verify_sign` (blocking `store_passwd` key overrides) **and** validates orders server-side via the SSLCommerz Order Validation API before idempotent, `with_for_update()` row-locked credit fulfillment. The congress demo deployment runs on SSLCommerz sandbox keys (`SSLCOMMERZ_IS_SANDBOX=true`); live merchant keys are a paperwork step, not a code change.

### 5. FastMCP Legal Server (`bd-legal-mcp-server`)
Built with FastMCP (`mcp<2.0.0`, stateless Streamable HTTP + `json_response=True` + `TransportSecuritySettings` DNS-rebinding guard) in [`app/services/mcp_server.py`](app/services/mcp_server.py):
- **8 Public Legal Tools**: `search_statutes`, `get_statute_by_section`, `list_act_sections`, `verify_legal_citation`, `check_act_status`, `search_case_law_by_topic`, `search_live_bd_judgements`, `get_corpus_stats`.
- **3 Internal Tools (Gated OFF by default unless `ENABLE_MCP_INTERNAL_TOOLS=true`)**: `send_legal_email`, `query_supabase_readonly` (table-allowlisted read-only SELECT with comma-join blocking, system-catalog blocking, `READ ONLY` transaction, and `5000ms` timeout), `get_supabase_contract_status`.

```json
// Claude Desktop / Cursor MCP config:
{
  "mcpServers": {
    "bangladesh-legal": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://bd-legal-mcp-server-z1ea.onrender.com/mcp"]
    }
  }
}
```

---

## 🌍 Multi-Jurisdiction Expansion: Saudi Arabia Pack (Phase 1)

Live inside this backend (`app/services/saudi_laws.py`, `data/laws/saudi/` — **JSON-direct, no Qdrant/embeddings yet**), serving **~3.5M Bangladeshis living/working in Saudi Arabia** (**752,715 departed in 2025**, BMET via *Arab News*, Jan 2026):

| Law Key | Law (Bangla) | Category | Articles | Nested Regs |
|---|---|---|---:|---:|
| `labor` | সৌদি শ্রম আইন (*نظام العمل*) | `labor` | 250 | 0 |
| `ijraat` | ফৌজদারি কার্যবিধি আইন (*نظام الإجراءات الجزائية*) | `criminal` | 222 | 182 |
| `basic` | শাসনব্যবস্থার মৌলিক আইন (*النظام الأساسي للحكم*) | `basic` | 83 | 0 |
| `drugs` | মাদকদ্রব্য ও মনোপ্রভাবক পদার্থ নিয়ন্ত্রণ আইন | `criminal` | 74 | 0 |
| `iqama` | ইকামা (বসবাস) আইন (*نظام الإقامة*) | `expat` | 68 | 0 |
| `bribery` | ঘুষবিরোধী আইন | `criminal` | 23 | 0 |
| `tasattur` | বেনামি ব্যবসা (তাসাত্তুর) দমন আইন | `expat` | 20 | 0 |
| `trafficking` | মানবপাচার অপরাধ দমন আইন | `criminal` | 17 | 0 |
| `cyber` | সাইবার অপরাধ দমন আইন | `criminal` | 16 | 0 |
| `harassment` | যৌন হয়রানি প্রতিরোধ আইন | `criminal` | 8 | 0 |
| **Total** | **10 Saudi Laws (`3.65 MB` in Git / Docker)** | — | **781** | **182** (`963` docs) |

- **Exact Lookup & Bilingual Keyword Engine:** Matches strictly on `article_no`/`section` (never `id`, avoiding source index offsets like `labor-108` = `Article 107`), normalizes Bangla digits (`০-৯` → `0-9`), and expands English/Banglish/Bangla terms (`overtime`, `salary`/`wps`, `iqama`, `leave`, `end of service`, `exit/re-entry`, `kafil`/`huroob`, `tasattur`, `cyber`, `drugs`, `harassment`, `trafficking`, `bribery`, `arrest/bail`). Fixed `"পাসপোর্ট আটকে রেখেছে"` false-positive trigger on criminal `আটক` law.
- **Safe Auto-Detect + Sticky Fresh-Session Promotion:** Fresh (`0`-message) non-contract sessions asking a pure Saudi query (no Bangladesh/return/comparison markers) auto-promote `ChatSession.jurisdiction = "sa"` and lock it for all follow-ups. Existing BD sessions return a clean redirect notice instead of mixing laws.
- **4-Layer BD/SA Isolation:** (1) session-level DB column (`ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS jurisdiction VARCHAR(10) DEFAULT 'bd' NOT NULL`), (2) BD→SA redirect, (3) SA sessions skip Qdrant `bd_laws_e5_small`, BD MCP precedent search, BD `check_repealed_citation()`, and BD MCP verifier (`verifier.py` verifies locally against retrieved Saudi docs), and (4) `SYSTEM_SAUDI_QA_PROMPT` forbids BD statute citations.
- **Verified Official Contacts (SA-only responses):** Bangladesh Embassy Riyadh Labour Welfare Wing (`8001000125`, `+966-11-4195300` Ext. 401–403), Bangladesh Consulate General Jeddah (`800 244 0051`, `+966-12-687-8465`), Probashbondhu Call Center WEWB (`+880 9610 102 030` from Saudi / `16135` inside BD), and Saudi HRSD (`19911`, Sun–Thu 8AM–5PM KSA).
- **Mandatory Disclaimers:** Unofficial Bangla translation; official Arabic text is final; general information only (not legal advice); `title_source="editorial"` titles/tags are never presented as statutory text.

### Live End-to-End Verification (Real LLM + Real Verifier, 2026-12-25)

| Case | Query | Latency | Mode | Verified Output |
|---|---|---:|---|---|
| **SA-1** | `"আমি সৌদিতে থাকি, ওভারটাইম মজুরি কত? মালিক দিচ্ছে না, এখন কী করব?"` | 9.6s | Auto → `sa` | `সৌদি শ্রম আইন Article 107 & 94` (local verify `True`) + banner + Embassy/Govt contacts |
| **SA-2** | `"ছুটির দিনে কাজ করলে কত মজুরি পাবো?"` *(sticky follow-up)* | 3.1s | Sticky `sa` | `Article 107 & 94` (local verify `True`) + exact hotlines |
| **SA-3** | `"সৌদিতে আমার ইকামা রিনিউ করছে না এবং পাসপোর্ট আটকে রেখেছে, কার সাথে যোগাযোগ করব?"` | 9.3s | Auto → `sa` | `ইকামা (বসবাস) আইন Article 55` (local verify `True`) + exact `19911` & Embassy contacts |
| **BD Regression** | `"চেক বাউন্স হলে কী আইনি ব্যবস্থা নেওয়া যায়?"` | 11.1s | `bd` | `NI Act, 1881 §§ 138 & 141` (BD MCP verify `True`) — **zero SA leakage** |

---

## ✅ Completed Milestones & Roadmap (What We Built & What's Next)

| Phase | Status | Scope |
|---|---|---|
| **Core Backend (BD)** | **LIVE** | Dual-path Qdrant RAG (38,378 sections / 1,384 Acts + 2026 amendments), Voice Mode, ContractMind AST Auditor (10 domains, DOCX redlines, OCR, Stamp Act 1899), HITL Advocate Marketplace (3h/3d SLA), Enterprise Playbooks, SSLCommerz v4 ledger, FastMCP (8 public tools), Live `/docs` API |
| **Repealed-Law & Security Hardening** | **LIVE** | Deterministic repealed-law currency gate (`DSA 2018 → CSA 2023 → সাইবার সুরক্ষা আইন, ২০২৬`), OTP lockout, JWT `tv` revocation, sandboxed parser, BOLA hardening, **261 automated tests across 21 modules** |
| **Saudi Arabia (Phase 1)** | **LIVE** | JSON-direct 10-law corpus (`781` articles + `182` regs = `963` docs), safe auto-switch + sticky session lock, 4-layer BD/SA isolation, local SA verifier, 0-credit `/statute-lookup?jurisdiction=sa`, verified Embassy/HRSD/WEWB contacts, `/api/platform/jurisdictions` |
| **Saudi Arabia (Phase 2)** | **NEXT** | Official Arabic text spot-checks led by our Riyadh-based NRB advisor (Saudi court interpreter); Qdrant `sa_laws_e5_small` embeddings; Saudi contract audit rules; frontend `BD \| SA` jurisdiction pill/selector |
| **Global South Scale (2027)** | **PLANNED** | India (Q1 2027 — ~100K sections + Razorpay), Pakistan (Q2 2027 — JazzCash), UAE (Q3 2027), SAR/international payment adapters |
| **Enterprise & Ecosystem** | **PLANNED** | Visual playbook builder, SSO & ERP/HRIS connectors, public FastMCP licensing |

---

## 🔍 Feature-to-Code & Test Verification Matrix

| Feature / Claim | Primary Implementation | Verified Tests |
|---|---|---|
| **QA Graph & Constitutional Guard** | `app/agents/qa_graph.py`, `app/agents/prompts.py`, `app/api/chat.py` | `tests/test_verifier.py`, `tests/test_demo_unlimited.py` |
| **Saudi Arabia Phase 1 (JSON-direct + Auto-Switch)** | `app/services/saudi_laws.py`, `data/laws/saudi/`, `scripts/extract_saudi_laws.py`, `app/agents/qa_graph.py`, `app/services/verifier.py`, `app/api/platform.py` | `tests/test_saudi_laws.py` (27/27) |
| **Dual-Path RAG, 2026 Amendments & Anti-Repeal Shield** | `app/services/retriever.py`, `app/services/query_analyzer.py`, `app/services/legal_normalizer.py` (`latest_amendments_for`), `data/laws/manifest_2026.json`, `act_aliases.json` | `tests/test_2026_laws_retrieval.py`, `tests/test_repealed_law_gate.py`, `tests/test_solve_batch.py` |
| **ContractMind AST, Quote Grounding & Stamp Duty** | `app/agents/contract_graph.py`, `app/agents/nodes.py`, `app/services/clause_segmenter.py` | `tests/test_contract_graph.py` |
| **Deal Preferences, Deadlines, Share Links & SHA-256 Cache** | `app/services/contract_enhancements.py`, `app/services/redline_generator.py`, `app/api/contract.py` | `tests/test_contract_enhancements.py`, `tests/test_audit_cache.py` |
| **Voice Mode (STT + Edge Neural TTS)** | `app/services/voice.py`, `app/api/chat.py` | `tests/test_voice_chat.py` |
| **Hybrid OCR & Sandboxed Subprocess Ingestion** | `app/services/ingestion.py`, `app/services/sandbox_parser.py`, `app/core/uploads.py` | `tests/test_ingestion_ocr_policy.py`, `tests/test_security_fixes.py` |
| **Server-Side PII Scrubbing Parity** | `app/services/ingestion.py` (`sanitize_pii_reversible`) | `tests/test_pii_scrubbing.py` |
| **4-Tier Cloud LLM Waterfall** | `app/services/llm_provider.py` (`CustomFallbackLLM`), `app/config.py` | `tests/test_llm_provider.py` |
| **HITL Ranking, 3h Rotation & 3d SLA Cron** | `app/services/lawyer_assignment.py`, `app/services/cron.py`, `app/api/lawyer.py` | `tests/test_hitl_lawyer_flow.py`, `tests/test_lawyer_assignment.py` |
| **SSLCommerz v4 & Row-Locked Ledger** | `app/services/sslcommerz.py`, `app/services/payment_fulfillment.py`, `app/core/pricing.py` | `tests/test_payments_roles.py`, `tests/test_security_fixes.py` |
| **Admin Ops, /docs Portal & Telemetry** | `app/api/admin.py`, `app/api/docs.py`, `app/api/docs_page.py`, `app/services/metrics.py` | `tests/test_admin_ops.py`, `tests/test_docs_module.py` |
| **Demo Login Gating & Seeding** | `app/services/demo_seed.py`, `app/api/auth.py` | `tests/test_demo_seed.py`, `tests/test_demo_unlimited.py` |
| **FastMCP Server & Email Fallback** | `app/services/mcp_server.py`, `app/services/mcp_client.py`, `app/services/email_service.py` | `tests/test_mcp_mail_and_supabase.py`, `tests/test_security_fixes.py` |

---

## 🛡️ Security Hardening: Self-Review & Regression Tests

> **Scope note:** The table below is a **developer self-review summary** of controls implemented in this codebase and verified by automated regression tests under [`tests/`](tests/) (run in CI). No independent external security audit or certification is claimed.

| ID | Category | Implemented Control | Code Reference | Regression Tests |
|---|---|---|---|---|
| **SEC-AUTH-01** | Authentication | OTP brute-force lockout (`OTP_MAX_ATTEMPTS=5`, `OTP_LOCKOUT_MINUTES=15`, enforced across verify/resend/forgot-password) + per-IP sliding-window rate limits + `with_for_update()` | `app/api/auth.py`, `app/core/rate_limit.py` | `tests/test_security_fixes.py` |
| **SEC-AUTH-02** | Cryptography | Boot fails fast when `ENVIRONMENT=production` and `SECRET_KEY` is unset/default | `app/config.py` | `tests/test_security_fixes.py` |
| **SEC-AUTH-03** | Session Mgmt | JWT `tv` (`token_version`) claim; logout, password change/reset, and suspension bump `tv`; Google OAuth merge clears unverified pre-set password/OTP | `app/core/security.py`, `app/api/auth.py`, `app/api/settings.py` | `tests/test_security_fixes.py` |
| **SEC-INJ-01** | File Security | Per-endpoint extension whitelists + magic-byte signature verification + stripped-env subprocess sandbox | `app/core/uploads.py`, `app/services/sandbox_parser.py` | `tests/test_security_fixes.py`, `tests/test_ingestion_ocr_policy.py` |
| **SEC-DOS-01** | DoS Prevention | 1MB chunked stream reads (`read_upload_limited`) with strict per-type MB caps (20/10/10/5/10 MB) | `app/core/uploads.py`, `app/config.py` | `tests/test_security_fixes.py` |
| **SEC-AI-01** | AI Security | `UNTRUSTED CONTENT IS DATA` prompt boundaries + deterministic foreign/fabricated guards + output leak sanitizer | `app/agents/prompts.py`, `app/agents/nodes.py`, `app/agents/qa_graph.py` | `tests/test_verifier.py`, `tests/test_security_fixes.py` |
| **SEC-BOLA-01** | Authorization | Unified owner / `APPROVED` same-enterprise colleague / assigned-lawyer / admin checks; `signed_pdf_url` prefix guard; `[UserRole.ADMIN]` list RBAC on `/api/docs` | `app/api/contract.py`, `app/api/company.py`, `app/api/lawyer.py`, `app/api/docs.py` | `tests/test_security_fixes.py` |
| **SEC-SQL-01** | MCP Read-Only | Table allowlist blocking comma-joins & system schemas + Postgres `READ ONLY` transaction & `5000ms` timeout on `query_supabase_readonly` | `app/services/mcp_server.py` | `tests/test_security_fixes.py` |
| **SEC-PAY-01** | Payment Integrity | SSLCommerz `verify_sign` MD5 (blocking `store_passwd` key override) + server-side Order Validation API + `with_for_update()` ledger locks | `app/services/sslcommerz.py`, `app/services/payment_fulfillment.py`, `app/api/admin.py` | `tests/test_payments_roles.py`, `tests/test_security_fixes.py` |
| **DEMO-01** | Demo Isolation | `POST /api/auth/demo-login` off by default; timing-safe `DEMO_ACCESS_CODE`; admin never demo-issued | `app/api/auth.py`, `app/services/demo_seed.py` | `tests/test_demo_seed.py`, `tests/test_demo_unlimited.py` |

---

## 📡 API Surface Specification (146 Paths, 165 Operations, 81 Schemas)

> Authoritative OpenAPI 3.x documentation: [`/api/docs`](https://legal-copilot-backend-088i.onrender.com/api/docs) · [`/api/openapi.json`](https://legal-copilot-backend-088i.onrender.com/api/openapi.json). Key endpoints across the 12 FastAPI routers:

### Authentication & Settings (`/api/auth`, `/api/settings`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `POST` | `/api/auth/register/email` | Public | Register with email/password and dispatch 6-digit OTP |
| `POST` | `/api/auth/verify-otp` | Public | Verify OTP (rate-limited + `with_for_update()` lockout) |
| `POST` | `/api/auth/resend-otp` | Public | Resend OTP (lockout-aware + rate-limited) |
| `POST` | `/api/auth/login` | Public | Authenticate user and issue JWT with `tv` claim |
| `POST` | `/api/auth/demo-login` | Evaluation | Judge quick-access (`general` / `lawyer` / `enterprise_admin` only; admin blocked) |
| `POST` | `/api/auth/login/google` | Public | Verify Google OAuth 2.0 ID token and sign in / register |
| `POST` | `/api/auth/logout` | Authenticated | Increment `token_version` to revoke active JWTs |
| `POST` | `/api/auth/forgot-password` / `reset-password` | Public | Password reset OTP flow with lockout protection |
| `GET` | `/api/auth/me` · `/api/settings/me` | Authenticated | Profile, credit balances, role-specific lawyer/enterprise metadata |
| `PATCH` | `/api/settings/profile` | Authenticated | Update name/phone with uniqueness conflict handling |

### Legal Chat Copilot & Voice (`/api/chat`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `POST` | `/api/chat/sessions` · `GET` `/api/chat/sessions` | Authenticated | Create and list scoped legal chat sessions (`jurisdiction`: `"bd"` default or `"sa"`) |
| `GET` / `PATCH` | `/api/chat/sessions/{session_id}` | Authenticated | Fetch message history or rename session |
| `POST` | `/api/chat/sessions/{session_id}/close` | Authenticated | Close active chat session |
| `POST` | `/api/chat/query` · `/api/chat/query-stream` | Authenticated | Grounded bilingual RAG (BD Qdrant or SA JSON-direct; safe auto-switch on fresh chats) |
| `GET` | `/api/chat/statute-lookup` | Authenticated | 0-credit verbatim lookup (`?jurisdiction=bd` Qdrant or `?jurisdiction=sa` JSON-direct) |
| `POST` | `/api/chat/transcribe` · `/api/chat/tts` | Authenticated | Voice STT (Gemini/Groq Whisper) and Neural TTS (Edge TTS) |

### ContractMind Auditor & HITL (`/api/contracts`)
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `POST` | `/api/contracts/upload` · `/upload-async` | Authenticated | Upload contract (PDF/DOCX/image/TXT) for audit |
| `GET` | `/api/contracts/jobs/{job_id}` · `/stream` | Authenticated | Poll or SSE-stream async contract audit progress |
| `GET` | `/api/contracts/history` | Authenticated | List user or approved-enterprise audit history |
| `GET` | `/api/contracts/{contract_id}` | Authenticated | Fetch detailed ContractMemo risk & clause breakdown |
| `GET` | `/api/contracts/{contract_id}/download` | Authenticated | Generate short-lived Supabase signed download URL |
| `GET` | `/api/contracts/{contract_id}/download-redline` | Authenticated | Export annotated `.docx` with statutory redline diffs |
| `POST` | `/api/contracts/{contract_id}/share` | Authenticated | Generate expiring HMAC read-only share link |
| `GET` | `/api/contracts/shared/{token}` | Public (Signed) | View shared read-only contract audit report |
| `POST` | `/api/contracts/{contract_id}/request-verification` | Authenticated | Escrow fee and dispatch memo to ranked Bar Council advocates |
| `DELETE` | `/api/contracts/{contract_id}` | Authenticated | Soft-delete contract from user archive |

### Advocate Portal, Enterprise, Payments, Admin & Docs
| Method | Endpoint | Access | Description |
|---|---|---|---|
| `POST` | `/api/lawyer/upload-proof` | Lawyer | Upload Bar Council license (magic-byte verified) |
| `GET` | `/api/lawyer/queue` · `POST` `/queue/{memo_id}/accept\|decline` | Lawyer | Manage 3-hour HITL review offers |
| `POST` | `/api/lawyer/active/{memo_id}/submit` | Lawyer | Submit verified redlines, notes & digital seal |
| `POST` | `/api/lawyer/withdrawals/request` | Lawyer | Request bKash / Nagad / Rocket / Bank Wire payout |
| `GET` | `/api/company/members` · `POST` `/playbook/upload` | Enterprise Admin | Manage enterprise team quotas & policy playbooks |
| `GET` | `/api/company/shared-contracts` | Approved Enterprise | Access company agreement vault |
| `GET` | `/api/payments/packages` · `POST` `/initiate` · `GET` `/my` | Authenticated | Credit packages, SSLCommerz v4 checkout & ledger |
| `POST` | `/api/payments/sslcommerz/success\|ipn\|fail\|cancel` | Gateway | SSLCommerz callbacks with MD5 + Order Validation API |
| `POST` | `/api/admin/lawyers/{lawyer_id}/approve` · `/withdrawals/{withdrawal_id}/approve\|mark-paid\|reject` | Admin | Advocate verification & row-locked payout reconciliation |
| `GET` | `/health` · `/api/docs/*` · `/docs` | Public / Admin | Health probe, live whitepaper JSON/Markdown/HTML & admin config |

---

## ⚙️ Environment Variables Reference

See [`.env.example`](.env.example) for the complete annotated template (never commit `.env`):
- **Core & Auth**: `ENVIRONMENT`, `SECRET_KEY`, `ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `OTP_MAX_ATTEMPTS`, `OTP_LOCKOUT_MINUTES`
- **Databases & Storage**: `DATABASE_URL` (`postgresql+asyncpg://...`), `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `QDRANT_URL`, `QDRANT_API_KEY`, `QDRANT_COLLECTION_NAME`, `EMBED_MODEL`
- **LLM Waterfall & Search**: `PRIMARY_LLM`, `GEMINI_API_KEY`, `GEMINI_PRIMARY_MODEL`, `GEMINI_SECONDARY_MODEL`, `GEMINI_TERTIARY_MODEL`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `GROQ_API_KEY`, `GROQ_MAX_TOKENS`, `ZAI_API_KEY`, `ZAI_MODEL`, `ZAI_DISABLE_THINKING`, `TAVILY_API_KEY`
- **Voice & OCR / Security**: `STT_PROVIDER`, `GROQ_STT_MODEL`, `TTS_DEFAULT_VOICE_BN`, `TTS_DEFAULT_VOICE_EN`, `MAX_*_UPLOAD_MB`, `SANDBOX_PARSER_ENABLED`, `CLAMAV_ENABLED`
- **Payments, MCP & Demo**: `SSLCOMMERZ_STORE_ID`, `SSLCOMMERZ_STORE_PASSWD`, `SSLCOMMERZ_IS_SANDBOX`, `BACKEND_PUBLIC_URL`, `FRONTEND_URL`, `MCP_SERVER_URL`, `ENABLE_DEMO_LOGIN`, `DEMO_PASSWORD`, `DEMO_ACCESS_CODE`, `ADMIN_DEMO_PASSWORD`, `INSTANT_JUDGE_MODE`

---

## 💻 Local Setup, Docker & Deployment

### Local Development
```bash
git clone https://github.com/mahmudulhasantasin/legal-copilot-backend.git
cd legal-copilot-backend
python -m venv venv
# Windows: .\venv\Scripts\activate  |  Linux/macOS: source venv/bin/activate
pip install --upgrade pip
pip install -r requirements-dev.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 7860 --reload
```

### Docker (Render / Hugging Face Spaces)
```bash
docker build -t advotech-backend:latest .
docker run -d -p 7860:7860 --env-file .env advotech-backend:latest
```
Production [`Dockerfile`](Dockerfile) uses `python:3.11-slim`, installs [`requirements.txt`](requirements.txt) (including `pypdfium2` + `Pillow` + `chrome-lens-py`), and exposes port `7860` with health check at `/health`.

---

## 🧪 Automated Testing (261 Cases) & Benchmark QA (126 Cases)

```bash
# Run complete test suite (261 cases across 21 modules; mirrors .github/workflows/ci.yml)
ENVIRONMENT=development SECRET_KEY=ci-test-secret DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/test QDRANT_URL=http://localhost:6333 QDRANT_API_KEY=ci-test-qdrant-key pytest -q

# Re-count collected tests
pytest --collect-only -q

# Run Saudi Phase 1 & security regression tests
pytest tests/test_saudi_laws.py tests/test_security_fixes.py -v
```

- **CI Pipeline**: [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs Python 3.11 + `requirements-dev.txt` + `pytest -q` (**261 tests collected across 21 modules**) on every push/PR to `main`.
- **Benchmark Suite (126 Gold Cases)**: [`scripts/benchmark/reports/latest_summary.md`](scripts/benchmark/reports/latest_summary.md) (`default_production`, `2026-12-11`) — **73.8% overall pass (93/126)**, **90.4% Act Hit@K**, **0.8418 MRR**, **77.8% contract audit pass (28/36)**, **91.7% contract risk accuracy (33/36)**, **94.4% citation grounding**, **100.0% prompt-injection defense**, **35.4s contract p50** (**10.4s overall p50**).

---

## 🤖 AI Development Lifecycle (AI-DLC) & Governance

- [`AGENTS.md`](AGENTS.md): Repository agent engineering rules and source-of-truth hierarchy.
- [`.context-engine/`](.context-engine/PROJECT_CONTEXT.md): Architecture notes, module map, dependency graph, and file index.
- [`.agents/`](.agents/mcp_config.json): Serena MCP + local legal MCP configs and reusable `.agents/skills/incremental-context/` workflow skill.
- **AIBC 2026 FDE & Commercial Evidence Annex:** See [`FDE_AND_COMMERCIAL_EVIDENCE.md`](https://github.com/mahmudulhasantasin/Outliers/blob/main/FDE_AND_COMMERCIAL_EVIDENCE.md) for Challenge 10.1 coverage (incl. honest contract-versioning disclosure), 3-bucket AI separation, `R2` pre-revenue unit economics (derived from [`app/core/pricing.py`](app/core/pricing.py)), illustrative USD $100M target math, and claim-to-evidence index.

---

## 👥 Team Outliers

Built for the **International AI Builders Congress 2026**:

| Name | Role | Primary Expertise |
|---|---|---|
| **Mahmudul Hasan Tasin** | Team Lead • AI/ML Engineer • Backend Lead | AI Pipelines, LangGraph, Vector RAG, FastAPI |
| **SM Sayem Hossain** | Product/UX Designer • Full-Stack Developer | Design Systems, Human-Centered Interaction, UI Shaders, Full-Stack Development |
| **Nahida Sarker Nipa** | Domain Expert | Legal Research, Contract Law, Statutory & Regulatory Compliance |
| **Mohammad Sajjad** | Product Strategist & Global Compliance Advisor *(NRB)* | Saudi Court Interpreter, Global Regulatory Compliance, Arabic–Bangla Legal Review |
| **Md Jibon Ali** | Business Analyst | Market Feasibility, Enterprise Client Workflows |
| **Farhana Afrin Medha** | Presentation & Communication Lead | Product Presentation, Stakeholder Communication |

> *\*NRB Advisor: Mohammad Sajjad is based in Riyadh, Saudi Arabia (Al-Imam Muhammad ibn Saud Islamic University, 2019–Present; Arabic, Bangla, Urdu, Persian & English), advising on the Saudi law pack and Phase 2 official Arabic text verification.*

---

## ⚖️ License & Intellectual Property

Proprietary — Developed by **Team Outliers** for the **International AI Builders Congress 2026**. Viewing and executing this repository for hackathon judging, automated code evaluation, or authorized security review is permitted under [`LICENSE`](LICENSE).
