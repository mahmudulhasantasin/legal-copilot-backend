from datetime import datetime, timezone
import time

import pytest

from app.agents import contract_graph
from app.services.contract_enhancements import (
    create_share_token,
    deal_preferences_to_playbook_rules,
    extract_deadlines_timeline,
    extract_source_pages,
    parse_deal_preferences,
    run_deal_preference_checks,
    verify_share_token,
)
from app.services.ingestion import restore_pii, sanitize_pii_reversible


def test_reversible_pii_mask_and_restore():
    raw = (
        "Agreement between Shamim Ahmed (shamim@example.com, +8801712345678, "
        "NID 19901234567890123) and Nexus Technologies Ltd. Contact shamim@example.com."
    )
    scrubbed, stats, token_map = sanitize_pii_reversible(raw)
    assert stats["total"] >= 4
    assert "shamim@example.com" not in scrubbed
    assert "01712345678" not in scrubbed
    assert "19901234567890123" not in scrubbed
    assert "Shamim Ahmed" not in scrubbed
    assert "[REDACTED_EMAIL_1]" in scrubbed

    restored = restore_pii(scrubbed, token_map)
    assert restored == raw


def test_deal_preferences_and_deterministic_checks():
    prefs = parse_deal_preferences(
        '{"payment_days": 30, "ip_ownership": "CLIENT_ON_PAYMENT", '
        '"liability_cap": "FEE_CAPPED", "termination_notice_days": 30, "governing_law": "BANGLADESH"}'
    )
    rules = deal_preferences_to_playbook_rules(prefs)
    assert len(rules) == 5

    clauses_ast = [
        {
            "source_clause_number": "3",
            "clause_title": "Payment Terms",
            "page_number": 2,
            "clause_text": "Client shall pay invoices within 60 days of acceptance.",
        },
        {
            "source_clause_number": "7",
            "clause_title": "Liability",
            "page_number": 3,
            "clause_text": "Vendor accepts unlimited liability for all direct and indirect damages.",
        },
        {
            "source_clause_number": "12",
            "clause_title": "Governing Law",
            "page_number": 4,
            "clause_text": "This Agreement shall be governed by the laws of Singapore.",
        },
    ]
    full_text = "\n".join(c["clause_text"] for c in clauses_ast)
    findings = run_deal_preference_checks(clauses_ast, full_text, prefs)
    tags = {f["rule_tag"] for f in findings}
    assert "DET_PREF_PAYMENT" in tags
    assert "DET_PREF_LIAB_CAP" in tags
    assert "DET_PREF_GOV_LAW" in tags


def test_extract_source_pages_and_timeline():
    marked = (
        "[[PAGE:1]]\nDate of Execution: 15 January 2026\n"
        "Clause 1: Payment\nClient shall pay within 30 calendar days of invoice.\n"
        "[[PAGE:2]]\nClause 2: Termination\nEither party may terminate upon 45 days prior written notice."
    )
    pages = extract_source_pages(marked)
    assert len(pages) == 2
    assert pages[0]["page_number"] == 1
    assert pages[1]["page_number"] == 2

    timeline = extract_deadlines_timeline(
        [
            {
                "source_clause_number": "1",
                "clause_title": "Payment",
                "page_number": 1,
                "clause_text": "Client shall pay within 30 calendar days of invoice.",
            },
            {
                "source_clause_number": "2",
                "clause_title": "Termination",
                "page_number": 2,
                "clause_text": "Either party may terminate upon 45 days prior written notice.",
            },
        ],
        {"execution_date": "15 January 2026"},
    )
    windows = [item["window"] for item in timeline]
    assert "15 January 2026" in windows
    assert any("30" in w for w in windows)
    assert any("45" in w for w in windows)


def test_share_token_roundtrip_and_tamper_rejection():
    info = create_share_token(contract_id=42, expires_hours=24)
    tok = info["token"]
    assert verify_share_token(tok) == 42

    # Tampered token must fail verification
    tampered = tok[:-2] + ("AA" if tok[-2:] != "AA" else "BB")
    assert verify_share_token(tampered) is None
    assert verify_share_token("not-a-valid-token") is None


async def test_analyze_contract_supports_bundle_and_progress(monkeypatch):
    stages = []

    async def fake_progress(stage: str, pct: int, detail: str):
        stages.append((stage, pct))

    async def fake_retrieve(state):
        return {"retrieved_statutes": []}

    async def fake_analyze(state):
        return {
            "analysis": {
                "overall_risk_score": "MODERATE",
                "detected_risks": [],
                "llm_failed": False,
            }
        }

    async def fake_cross(**kwargs):
        return []

    async def fake_synth(**kwargs):
        return {
            "memo_summary": "Summary ok.",
            "executive_decision": {"decision": "SIGN_WITH_AMENDMENTS", "bottom_line": "Review terms."},
        }

    monkeypatch.setattr(contract_graph, "retrieve_statutes_node", fake_retrieve)
    monkeypatch.setattr(contract_graph, "analyze_risk_node", fake_analyze)
    monkeypatch.setattr(contract_graph, "analyze_cross_clause_node", fake_cross)
    monkeypatch.setattr(contract_graph, "synthesize_summary_node", fake_synth)

    out = await contract_graph.analyze_contract_risk_async(
        contract_text="[[PAGE:1]]\nClause 1: Payment\nFees are payable within 30 days.",
        deal_preferences={"payment_days": 15},
        supporting_docs=[{"filename": "SOW.pdf", "text": "Clause 1: Scope\nDeliverable schedule."}],
        progress_cb=fake_progress,
    )

    assert "SOW.pdf" in (out["deal_metadata"].get("supporting_documents") or [])
    assert len(out["deal_metadata"].get("deadlines_timeline") or []) >= 1
    assert any(r.get("rule_tag") == "DET_PREF_PAYMENT" for r in out["detected_risks"])
    assert [s[0] for s in stages] == [
        "PARSING_CLAUSES",
        "RETRIEVING_STATUTES",
        "ANALYZING_CLAUSES",
        "VERIFYING_CITATIONS",
        "SYNTHESIZING_MEMO",
    ]


async def test_sandbox_parser_ignores_stdout_noise(tmp_path):
    """Ensure [INFO] stdout logs inside ingestion never corrupt sandbox_parser JSON."""
    import asyncio
    import json
    import sys
    from app.services import sandbox_parser

    # Simulate a txt upload via the real subprocess entrypoint
    sample = b"Clause 1: Payment\nFees payable within 30 days."
    extracted = await sandbox_parser.extract_text_sandboxed("test.txt", sample, include_page_markers=True)
    assert "Payment" in extracted

    # Also test parsing stdout that has noisy [INFO] lines before the JSON payload
    noisy_stdout = "[INFO] All 1 page(s) verified.\n" + json.dumps({"text": "Clean text"}) + "\n"
    json_line = ""
    for line in reversed(noisy_stdout.strip().splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            json_line = s
            break
    assert json.loads(json_line)["text"] == "Clean text"

