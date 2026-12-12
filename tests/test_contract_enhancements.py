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


async def test_bangla_language_party_value_coverage_and_statute_grounding(monkeypatch):
    """Regression coverage for Bangla language enforcement, party/value extraction, coverage deduplication, and local Qdrant statute verification."""
    from app.services.clause_segmenter import (
        classify_contract_domain,
        detect_document_language,
        extract_deal_metadata,
        generate_stamp_duty_advisory,
    )
    from app.agents import contract_graph

    bangla_deed = (
        "বায়নানামা চুক্তি\n"
        "বিক্রেতা: মোঃ আব্দুল করিম।\n"
        "ক্রেতা নিম্নলিখিতভাবে অর্থ পরিশোধ করবেন:\n"
        "১. চুক্তি স্বাক্ষরের সময় অগ্রিম: ৫,০০,০০০ টাকা।\n"
        "৪. উক্ত ১০ শতাংশ জমির মোট বিক্রয়মূল্য নির্ধারণ করা হলো ২৫,০০,০০০ (পঁচিশ লক্ষ) টাকা।\n"
        "৮. বায়না চুক্তি সম্পাদন ও নিবন্ধন।\n"
    )
    assert detect_document_language(bangla_deed, fallback="en") == "bn"

    cls_res = classify_contract_domain(bangla_deed)
    assert cls_res["party_a"] == "মোঃ আব্দুল করিম"
    assert "নিম্নলিখিতভাবে" not in cls_res["party_b"]

    meta = extract_deal_metadata(
        cls_res["domain"], cls_res["domain_name"], bangla_deed, cls_res["party_a"], cls_res["party_b"]
    )
    assert "25,00,000" in (meta["contract_value"] or "")

    advisory_bn = generate_stamp_duty_advisory("PROPERTY_SALE_TRANSFER", bangla_deed, language="bn")
    assert "স্ট্যাম্প আইন, ১৮৯৯" in advisory_bn

    # Clause 3 must NOT appear in both risky findings and compliant clauses
    risks = [
        {"source_clause_number": "3", "severity": "HIGH", "is_compliant": False, "flagged_text": "risky text"},
        {"source_clause_number": "3", "severity": "COMPLIANT", "is_compliant": True, "flagged_text": "duplicate compliant"},
    ]
    clauses_ast = [
        {"source_clause_number": "3", "clause_title": "মালিকানা", "clause_text": "body"},
        {"source_clause_number": "4", "clause_title": "বিক্রয়মূল্য", "clause_text": "body 4"},
    ]
    covered = contract_graph._fill_clause_coverage(risks, clauses_ast, language="bn")
    c3_rows = [r for r in covered if str(r.get("source_clause_number")) == "3"]
    assert len(c3_rows) == 1 and c3_rows[0]["is_compliant"] is False
    c4_rows = [r for r in covered if str(r.get("source_clause_number")) == "4"]
    assert len(c4_rows) == 1 and c4_rows[0]["is_compliant"] is True and c4_rows[0]["violated_law"] == "বাণিজ্যিক মানদণ্ড"

    # Verbatim Qdrant statute text with cited section verifies cleanly even if MCP returns False
    async def fake_verify_structured(payload, docs):
        return {"all_valid": False, "verified_sections": [{"valid": False}], "verified_cases": []}

    monkeypatch.setattr(contract_graph.verifier, "verify_structured_response", fake_verify_structured)
    verified = await contract_graph._verify_detected_statutes(
        [{"violated_law": "The Registration Act, 1908, Section 17A"}],
        [{"act": "The Registration Act, 1908", "section": "17A", "text": "17A. (1) Contract for sale shall be registered within 30 days."}],
    )
    assert verified[0]["is_statute_verified"] is True
    assert verified[0]["verification_status"] == "VERIFIED"


def test_explainable_risk_factors_reconciliation_and_inference():
    from app.api.contract import _calculate_metrics, _infer_clause_type

    assert _infer_clause_type({"clause_type": "OTHER", "clause_title": "মালিকানা ও স্বত্ব", "flagged_text": "পর্চা ও খতিয়ান অনুযায়ী"}) == "TITLE_OWNERSHIP"
    assert _infer_clause_type({"clause_type": "OTHER", "clause_title": "Possession", "flagged_text": "Vacant possession handover"}) == "POSSESSION_DELIVERY"
    assert _infer_clause_type({"clause_type": "OTHER", "issue_headline": "Registration within 30 days under s.17A"}) == "REGISTRATION_STAMP"

    # 8 distinct risk domains should collapse into top 5 + REMAINING_DOMAINS and sum strictly to score
    sample_clauses = [
        {"clause_type": "OTHER", "clause_title": "মালিকানা ও খতিয়ান", "severity": "HIGH", "risk_level": "HIGH", "is_compliant": False},
        {"clause_type": "OTHER", "clause_title": "দখল হস্তান্তর", "severity": "HIGH", "risk_level": "HIGH", "is_compliant": False},
        {"clause_type": "TERMINATION", "severity": "HIGH", "risk_level": "HIGH", "is_compliant": False},
        {"clause_type": "PAYMENT_PENALTY", "severity": "HIGH", "risk_level": "HIGH", "is_compliant": False},
        {"clause_type": "REGISTRATION_STAMP", "severity": "HIGH", "risk_level": "HIGH", "is_compliant": False},
        {"clause_type": "TAX_TDS_VDS", "severity": "MODERATE", "risk_level": "MODERATE", "is_compliant": False},
        {"clause_type": "INDEMNITY", "severity": "HIGH", "risk_level": "HIGH", "is_compliant": False},
        {"clause_type": "WARRANTY", "severity": "MODERATE", "risk_level": "MODERATE", "is_compliant": False},
    ]
    _, score, _, _, factors = _calculate_metrics(sample_clauses, [])
    assert sum(f["contribution"] for f in factors) == score
    assert any(f["key"] == "TITLE_OWNERSHIP" for f in factors)
    assert any(f["key"] == "REMAINING_DOMAINS" for f in factors)
    assert all(f["key"] != "OTHER" for f in factors)


def test_extract_deal_metadata_preserves_lakh_and_word_values():
    from app.services.clause_segmenter import extract_deal_metadata, generate_stamp_duty_advisory

    cases = [
        ("Total Contract Value: Tk. 5 lakh.", "Tk. 5 lakh"),
        ("Total Contract Value: Tk. 5 Lakhs.", "Tk. 5 Lakhs"),
        ("Contract Value: Tk. 5 (Five) Lakh.", "Tk. 5 (Five) Lakh"),
        ("Contract Value: Tk. 500000.", "Tk. 500000"),
        ("The fee shall be BDT 5.5 crore.", "BDT 5.5 crore"),
        ("Contract Price: 5 lakh taka.", "5 lakh taka"),
        ("Contract Value: Tk. Five Lakh.", "Tk. Five Lakh"),
        ("Total Contract Value: Five Lakh Taka.", "Five Lakh Taka"),
        ("Total Contract Value: 5 lakh.", "5 lakh"),
    ]
    for text, expected in cases:
        meta = extract_deal_metadata("CONSTRUCTION_EPC", "Construction", text, "A", "B")
        assert meta["contract_value"] == expected, f"Failed for {text!r}: got {meta['contract_value']!r}"

    advisory = generate_stamp_duty_advisory("PROPERTY_SALE_TRANSFER", "Total Contract Value: Tk. 5 lakh.", language="en")
    assert "Tk. 5 lakh" in advisory




