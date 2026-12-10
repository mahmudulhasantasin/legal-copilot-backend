"""End-to-end OCR -> Clause Segmentation -> Full Contract Audit runner for 4 test contracts (2 digital + 2 scanned)."""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agents.contract_graph import analyze_contract_risk_async
from app.services.clause_segmenter import classify_contract_domain, extract_clauses_from_text
from app.services.ingestion import extract_text_from_file
from scripts.benchmark.run_benchmark import (
    MODELS_FILE,
    REPORTS_DIR,
    build_llm_from_profile,
    load_json,
    override_app_llm,
)

E2E_DIR = ROOT / "scripts" / "benchmark" / "datasets" / "fixtures" / "e2e_contracts"

E2E_CONTRACTS: List[Dict[str, str]] = [
    {
        "id": "E2E-DIG-001",
        "mode": "digital",
        "language": "en",
        "file": "digital_agreement_2.pdf",
        "title": "Software Development Agreement (NTS/SDA/2026/014)",
    },
    {
        "id": "E2E-DIG-002",
        "mode": "digital",
        "language": "en",
        "file": "digital_sda_2026_011.pdf",
        "title": "Software Development & Technology Service Agreement (SDA-2026-011)",
    },
    {
        "id": "E2E-SCN-001",
        "mode": "scanned",
        "language": "bn",
        "file": "scanned_agreement_for_sale_immovable_property.pdf",
        "title": "Bilingual Land Sale Agreement (LSA-2026-002, Scanned)",
    },
    {
        "id": "E2E-SCN-002",
        "mode": "scanned",
        "language": "en",
        "file": "scanned_software_contract.pdf",
        "title": "Software Development, Maintenance & Data Processing Agreement (NEX-CON-002, Scanned)",
    },
]


async def run_single(case: Dict[str, str], ocr_only: bool) -> Dict[str, Any]:
    pdf_path = E2E_DIR / case["file"]
    if not pdf_path.exists():
        return {"id": case["id"], "status": "MISSING_FILE", "file": str(pdf_path)}

    t0 = time.perf_counter()
    raw_bytes = pdf_path.read_bytes()
    text = await extract_text_from_file(case["file"], raw_bytes)
    ocr_ms = int((time.perf_counter() - t0) * 1000)

    clauses = extract_clauses_from_text(text or "")
    domain = classify_contract_domain(text or "")

    out: Dict[str, Any] = {
        "id": case["id"],
        "mode": case["mode"],
        "language": case["language"],
        "file": case["file"],
        "title": case["title"],
        "ocr_ms": ocr_ms,
        "extracted_chars": len(text or ""),
        "clause_count": len(clauses),
        "domain": domain.get("domain") if isinstance(domain, dict) else domain,
        "domain_name": domain.get("domain_name") if isinstance(domain, dict) else None,
    }

    if ocr_only:
        out["status"] = "OK_OCR" if len(text or "") >= 500 and len(clauses) >= 3 else "WEAK_OCR"
        return out

    t1 = time.perf_counter()
    audit = await analyze_contract_risk_async(contract_text=text, language=case["language"])
    audit_ms = int((time.perf_counter() - t1) * 1000)
    risks = audit.get("detected_risks") or []
    out.update(
        {
            "status": "OK_AUDIT",
            "audit_ms": audit_ms,
            "total_ms": ocr_ms + audit_ms,
            "overall_risk": audit.get("overall_risk_score"),
            "risk_count": len(risks),
            "high_or_critical": sum(1 for r in risks if str(r.get("severity", "")).upper() in ("HIGH", "CRITICAL")),
            "llm_degraded": bool(audit.get("llm_degraded")),
            "summary_preview": str(audit.get("memo_summary") or "")[:240],
        }
    )
    return out


async def main_async(profile_name: str, ocr_only: bool, tag: str) -> int:
    models = load_json(MODELS_FILE).get("profiles", {})
    profile = models.get(profile_name)
    if not ocr_only and not profile:
        raise ValueError(f"Unknown profile '{profile_name}'. Available: {list(models.keys())}")

    results: List[Dict[str, Any]] = []
    if ocr_only:
        for c in E2E_CONTRACTS:
            results.append(await run_single(c, ocr_only=True))
    else:
        llm = build_llm_from_profile(profile_name, profile)
        with override_app_llm(llm):
            for c in E2E_CONTRACTS:
                results.append(await run_single(c, ocr_only=False))

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = REPORTS_DIR / f"e2e_ocr_audit_{tag}_{ts}.json"
    out_file.write_text(
        json.dumps({"profile": profile_name, "ocr_only": ocr_only, "results": results}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"Saved E2E report: {out_file}")
    for r in results:
        print(
            f"- {r['id']} ({r['mode']}): status={r['status']} chars={r.get('extracted_chars')} "
            f"clauses={r.get('clause_count')} domain={r.get('domain')} ocr_ms={r.get('ocr_ms')}"
            + (f" risk={r.get('overall_risk')} findings={r.get('risk_count')} audit_ms={r.get('audit_ms')}" if not ocr_only else "")
        )
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Run E2E OCR -> Contract Audit on 2 digital + 2 scanned contracts.")
    p.add_argument("--profile", default="default_production", help="Profile from models.json")
    p.add_argument("--ocr-only", action="store_true", help="Only run OCR + clause segmentation (no LLM calls)")
    p.add_argument("--tag", default="e2e", help="Tag for output report filename")
    args = p.parse_args()
    return asyncio.run(main_async(args.profile, args.ocr_only, args.tag))


if __name__ == "__main__":
    raise SystemExit(main())
