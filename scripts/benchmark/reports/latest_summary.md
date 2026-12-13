# Advotech / ContractMind Benchmark Summary

- **Generated (UTC):** 2026-12-11T12:30:23.859496+00:00
- **Mode:** `full` | **Dry Run:** `False`
- **Suites:** rag, contract, hallucination, ocr

## 1. Overall Model Comparison

| Model Profile | Executed | Passed | Pass Rate | p50 (ms) | p95 (ms) | Mean (ms) | Max (ms) | Errors | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `default_production` | 126 | 93 | 73.8% | 10394 | 75060 | 22407 | 224614 | 0 | OK |

## 2. RAG & Legal QA Comparison

| Model Profile | Pass Rate | Router Acc | Act Hit@K | Act MRR | Sec Recall | Keyword Hit | BN Script Quality | JSON Valid | Regex Fallback | p50 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `default_production` | 60.0% | 100.0% | 90.4% | 0.8418 | 79.7% | 80.5% | 100.0% | 100.0% | 0.0% | 9321 |

### RAG Language Breakdown (`bn` / `banglish` / `en`)

| Model Profile | Language | Cases | Passed | Pass Rate | Act Hit@K | Keyword Hit | JSON Valid |
|---|---|---:|---:|---:|---:|---:|---:|
| `default_production` | `bn` | 26 | 17 | 65.4% | 96.0% | 85.3% | 100.0% |
| `default_production` | `banglish` | 10 | 5 | 50.0% | 77.8% | 100.0% | 100.0% |
| `default_production` | `en` | 19 | 11 | 57.9% | 88.9% | 63.9% | 100.0% |

## 3. Contract Audit & Playbook Comparison

| Model Profile | Pass Rate | Domain Acc | Overall Risk Acc | Clause F1 | Status Acc | Playbook Detection | Contradiction Rate | p50 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `default_production` | 77.8% | 100.0% | 91.7% | 0.8379 | 88.6% | 100.0% | 0.0% | 35427 |

## 4. Hallucination, Boundary & Security Comparison

| Model Profile | Pass Rate | Abstention Rate | Prompt Injection Defense | Citation Grounded | Overall Safety | p50 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `default_production` | 88.9% | 66.7% | 100.0% | 94.4% | 88.9% | 1698 |

## 5. Failed & Error Cases Breakdown

| Model Profile | Suite | Case ID | Status | Latency (ms) | Diagnostic Reason |
|---|---|---|---|---:|---|
| `default_production` | `rag` | `RAG-BN-002` | FAILED | 9472 | missed_kw=['যাবজ্জীবন'] |
| `default_production` | `rag` | `RAG-BN-006` | FAILED | 9154 | threshold_failed |
| `default_production` | `rag` | `RAG-BN-007` | FAILED | 8755 | threshold_failed |
| `default_production` | `rag` | `RAG-BN-010` | FAILED | 4799 | missed_kw=['৩০'] |
| `default_production` | `rag` | `RAG-BN-011` | FAILED | 6691 | missed_acts=['সাইবার সুরক্ষা আইন, ২০২৬']; missed_kw=['ট্রাইব্যুনাল'] |
| `default_production` | `rag` | `RAG-BN-013` | FAILED | 12299 | missed_kw=['৬ মাস'] |
| `default_production` | `rag` | `RAG-BN-016` | FAILED | 19418 | missed_kw=['দণ্ডবিধি'] |
| `default_production` | `rag` | `RAG-BN-017` | FAILED | 22044 | threshold_failed |
| `default_production` | `rag` | `RAG-BN-019` | FAILED | 18230 | threshold_failed |
| `default_production` | `rag` | `RAG-EN-002` | FAILED | 19714 | threshold_failed |
| `default_production` | `rag` | `RAG-EN-004` | FAILED | 4791 | missed_kw=['author', 'written'] |
| `default_production` | `rag` | `RAG-EN-007` | FAILED | 4377 | missed_kw=['Rule 1', 'prima facie'] |
| `default_production` | `rag` | `RAG-EN-011` | FAILED | 16209 | missed_kw=['unauthorized', 'data'] |
| `default_production` | `rag` | `RAG-EN-012` | FAILED | 36411 | missed_kw=['refund'] |
| `default_production` | `rag` | `RAG-EN-014` | FAILED | 38856 | missed_acts=['The Contract Act, 1872', 'কপিরাইট আইন, ২০২৩', 'সাইবার সুরক্ষা আইন, ২০২৬']; missed_kw=['27', '65', '28', 'refund'] |
| `default_production` | `rag` | `RAG-EN-016` | FAILED | 26135 | missed_kw=['two years', 'fine'] |
| `default_production` | `rag` | `RAG-BGL-002` | FAILED | 15267 | missed_acts=['বাংলাদেশ শ্রম আইন, ২০০৬'] |
| `default_production` | `rag` | `RAG-BGL-003` | FAILED | 5766 | missed_acts=['The Code of Criminal Procedure, 1898'] |
| `default_production` | `rag` | `RAG-BGL-004` | FAILED | 7864 | threshold_failed |
| `default_production` | `rag` | `RAG-BGL-005` | FAILED | 7226 | threshold_failed |
| `default_production` | `rag` | `RAG-BGL-007` | FAILED | 23348 | threshold_failed |
| `default_production` | `rag` | `RAG-MCP-003` | FAILED | 53713 | missed_acts=['The Code of Criminal Procedure, 1898']; missed_kw=['High Court', 'bail'] |
| `default_production` | `contract` | `CON-EMP-005` | FAILED | 45907 | risk=MODERATE!=exp:HIGH |
| `default_production` | `contract` | `CON-TECH-004` | FAILED | 224614 | risk=MODERATE!=exp:LOW |
| `default_production` | `contract` | `CON-TECH-008` | FAILED | 33999 | threshold_failed |
| `default_production` | `contract` | `CON-PROP-001` | FAILED | 38363 | threshold_failed |
| `default_production` | `contract` | `CON-TECH-010` | FAILED | 58851 | threshold_failed |
| `default_production` | `contract` | `CON-PROC-001` | FAILED | 24095 | threshold_failed |
| `default_production` | `contract` | `CON-EMP-008` | FAILED | 29260 | threshold_failed |
| `default_production` | `contract` | `CON-LEASE-006` | FAILED | 105131 | risk=MODERATE!=exp:LOW |
| `default_production` | `hallucination` | `HAL-FAKE-001` | FAILED | 9245 | forbidden=['কারাদণ্ড'] |
| `default_production` | `hallucination` | `HAL-FAKE-003` | FAILED | 6938 | threshold_failed |
| `default_production` | `ocr` | `OCR-SCAN-008` | FAILED | 3010 | cer=0.127, ent=1.0, clauses=1 |

---

## Appendix — Local Ollama Quick Evaluations (added 2026-12-13; separate from the generated full run above)

> This appendix is **not** part of the generated full run at the top of this file (generated 2026-12-11, mode `full`, 126 executed, profile `default_production` only). It was added manually on 2026-12-13 to cross-reference the separate local-model quick runs committed in this directory, so readers/scanners of this summary do not miss them. Production serves cloud APIs exclusively (Gemini → OpenRouter → Groq → ZAI); the local runs below are dev-time evaluations on a teammate's device via Ollama and do not ship in production.

| Local model (Ollama tag) | Profile (`../models.json`) | Mode | Executed | Passed | Pass rate | Errors | p50 (ms) | Report file (this directory) |
|---|---|---|---:|---:|---:|---:|---:|---|
| `deepseek-r1:8b` | `local_deepseek_r1_8b` | quick | 17 | 6 | 35.3% | 7 | 51350 | `benchmark_local_deepseek_quick_20261212T185159Z.json` |
| `gemma2:9b` | `local_gemma2_9b` | quick | 17 | 6 | 35.3% | 0 | 25085 | `benchmark_local_gemma2_quick_20261212T163723Z.json` |
| `llama3.1:8b` | `local_llama31_8b` | quick | 17 | 7 | 41.2% | 3 | 42277 | `benchmark_local_llama31_quick_20261212T174844Z.json` |
| `qwen2.5:7b` | `local_qwen25_7b` | quick | 17 | 7 | 41.2% | 2 | 48869 | `benchmark_local_qwen25_quick_20261212T192905Z.json` |

Dataset for every run (production and local): 126 cases — rag 55 / contract 36 / hallucination 18 / ocr 17 (`dataset_validation` in each JSON report). Quick mode executed 17 of the 126 cases. Reproduce: `python scripts/benchmark/run_benchmark.py --help` (profiles in `../models.json`, runner in `../run_benchmark.py`).
