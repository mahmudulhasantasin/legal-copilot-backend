import io
import docx
import pytest

import app.agents.contract_graph as cg
from app.api.contract import _calculate_metrics
from app.services.clause_segmenter import extract_clauses_from_text
from app.services.contract_checks import resolve_bdlaws_act_url, run_deterministic_bd_checks
from app.services.redline_generator import build_redlined_docx


async def test_analyze_contract_risk_sorts_clauses_without_name_error(monkeypatch):
    async def fake_retrieve_statutes_node(_state):
        return {"retrieved_statutes": []}

    async def fake_analyze_risk_node(_state):
        return {
            "analysis": {
                "overall_risk_score": "HIGH",
                "detected_risks": [
                    {
                        "source_clause_number": "10",
                        "clause_title": "Penalty Clause",
                        "severity": "HIGH",
                        "violated_law": "Commercial Standard",
                        "flagged_text": "10x penalty",
                        "explanation": "Excessive penalty",
                    },
                    {
                        "source_clause_number": "2",
                        "clause_title": "Payment Terms",
                        "severity": "MODERATE",
                        "violated_law": "Commercial Standard",
                        "flagged_text": "Net 90",
                        "explanation": "Delayed payment",
                    },
                ],
            }
        }

    async def fake_cross_clause_node(**_kwargs):
        return []

    async def fake_synthesize_summary_node(**_kwargs):
        return "Synthesized executive summary for contract audit."

    monkeypatch.setattr(cg, "retrieve_statutes_node", fake_retrieve_statutes_node)
    monkeypatch.setattr(cg, "analyze_risk_node", fake_analyze_risk_node)
    monkeypatch.setattr(cg, "analyze_cross_clause_node", fake_cross_clause_node)
    monkeypatch.setattr(cg, "synthesize_summary_node", fake_synthesize_summary_node)

    result = await cg.analyze_contract_risk_async(
        contract_text="2. Payment Terms: Net 90.\n\n10. Penalty Clause: 10x penalty.",
        playbook_rules=[],
        audited_for="CLIENT",
    )

    assert result["memo_summary"] == "Synthesized executive summary for contract audit."
    clause_nums = [r["source_clause_number"] for r in result["detected_risks"]]
    assert clause_nums == ["2", "10"]


async def test_multi_finding_per_clause_preserved_and_unverified_quote_withholds_redline(monkeypatch):
    async def fake_retrieve_statutes_node(_state):
        return {
            "retrieved_statutes": [
                {
                    "act": "The Contract Act, 1872",
                    "section": "74",
                    "title": "Penalty",
                    "text": "When a contract has been broken, reasonable compensation not exceeding the penalty.",
                }
            ]
        }

    async def fake_analyze_risk_node(_state):
        return {
            "analysis": {
                "overall_risk_score": "HIGH",
                "detected_risks": [
                    {
                        "source_clause_number": "3",
                        "clause_title": "PAYMENT TERMS",
                        "clause_type": "SCOPE",
                        "severity": "HIGH",
                        "violated_law": "Commercial Standard",
                        "flagged_text": "The Service Provider shall be entitled to demand additional payments for unexpected technical requirements.",
                        "issue_headline": "Unilateral additional fee right",
                        "explanation": "Allows unilateral fee increases.",
                        "recommendation": "Additional payments require a mutually signed Change Order.",
                        "is_compliant": False,
                    },
                    {
                        "source_clause_number": "3",
                        "clause_title": "PAYMENT TERMS",
                        "clause_type": "PAYMENT_PENALTY",
                        "severity": "HIGH",
                        "violated_law": "The Contract Act, 1872, Section 74",
                        "flagged_text": "Client shall pay a late payment charge of 5% per day on the outstanding amount.",
                        "issue_headline": "Punitive 5% daily late fee",
                        "explanation": "Exceeds reasonable compensation under s.74.",
                        "recommendation": "Late fee capped at 1% per month after 10-day cure notice.",
                        "is_compliant": False,
                    },
                    {
                        "source_clause_number": "1",
                        "clause_title": "PARTIES",
                        "clause_type": "PARTIES",
                        "severity": "MODERATE",
                        "violated_law": "Commercial Standard",
                        "flagged_text": "THIS QUOTE DOES NOT EXIST ANYWHERE IN THE DOCUMENT AT ALL",
                        "issue_headline": "Hallucinated quote test",
                        "explanation": "Testing quote grounding.",
                        "recommendation": "This fabricated redline must be withheld.",
                        "is_compliant": False,
                    },
                ],
            }
        }

    async def fake_cross_clause_node(**_kwargs):
        return []

    async def fake_synthesize_summary_node(**_kwargs):
        return {
            "memo_summary": "Two findings on Clause 3 verified.\n\nAmend before signing.",
            "executive_decision": {
                "decision": "SIGN_WITH_AMENDMENTS",
                "bottom_line": "Amend Clause 3 before signing.",
                "top_issues": ["Clause 3: Unilateral fee right"],
                "exposure_summary": "High payment risk",
                "next_steps": ["Negotiate Clause 3"],
            },
        }

    monkeypatch.setattr(cg, "retrieve_statutes_node", fake_retrieve_statutes_node)
    monkeypatch.setattr(cg, "analyze_risk_node", fake_analyze_risk_node)
    monkeypatch.setattr(cg, "analyze_cross_clause_node", fake_cross_clause_node)
    monkeypatch.setattr(cg, "synthesize_summary_node", fake_synthesize_summary_node)

    async def fake_verify(_payload, _docs):
        return {"all_valid": True, "verified_sections": [{"valid": True}], "verified_cases": []}

    monkeypatch.setattr(cg.verifier, "verify_structured_response", fake_verify)

    contract_text = (
        "[[PAGE:1]]\n"
        "1. PARTIES\n"
        "Party A is Nexora Digital Solutions Ltd. and Party B is ByteCraft Technologies Ltd.\n\n"
        "[[PAGE:2]]\n"
        "3. PAYMENT TERMS\n"
        "The Service Provider shall be entitled to demand additional payments for unexpected technical requirements. "
        "Client shall pay a late payment charge of 5% per day on the outstanding amount."
    )

    result = await cg.analyze_contract_risk_async(contract_text, audited_for="CLIENT")
    risks = result["detected_risks"]

    c3_findings = [r for r in risks if r["source_clause_number"] == "3"]
    assert len(c3_findings) == 2
    assert c3_findings[0]["page_number"] == 2

    sec74 = [r for r in c3_findings if "74" in str(r.get("violated_law", ""))][0]
    assert sec74["is_statute_verified"] is True
    assert "reasonable compensation" in sec74["statute_text"]
    assert sec74["statute_url"] and "act-" in sec74["statute_url"]

    c1_hallucinated = [r for r in risks if r["source_clause_number"] == "1"][0]
    assert c1_hallucinated["is_quote_grounded"] is False
    assert c1_hallucinated["confidence"] == "LOW"
    assert c1_hallucinated["recommendation"] == ""


def test_deterministic_bd_checks_and_page_markers():
    text = (
        "[[PAGE:1]]\n"
        "13. DISPUTE RESOLUTION\n"
        "All disputes shall be referred to binding arbitration in Dhaka.\n\n"
        "[[PAGE:2]]\n"
        "14. GOVERNING LAW\n"
        "The courts of Dhaka shall have exclusive jurisdiction over all disputes.\n\n"
        "3. PAYMENT TERMS\n"
        "Total contract value is BDT 12,00,000. Late payment charge of 5% per day applies."
    )
    clauses = extract_clauses_from_text(text)
    assert clauses[0]["page_number"] == 1
    assert clauses[1]["page_number"] == 2

    det = run_deterministic_bd_checks(clauses, "TECH_SAAS_VENDOR", text, "CLIENT")
    tags = {f["rule_tag"] for f in det}
    assert "DET_SEC_74_PENALTY" in tags
    assert "DET_CROSS_ARB_COURT" in tags
    assert "DET_TAX_TDS_VDS_OMISSION" in tags

    act_url = resolve_bdlaws_act_url("The Contract Act, 1872")
    assert act_url == "http://bdlaws.minlaw.gov.bd/act-26.html"


def test_weighted_metrics_and_redline_docx_generation():
    clauses = [
        {"clause_number": "Clause 3", "clause_type": "PAYMENT_PENALTY", "risk_level": "HIGH", "is_compliant": False, "statutory_status": "STATUTORILY_RESTRICTED", "original_text": "Client pays 5% per day.", "proposed_safe_redline": "Client pays 1% per month."},
        {"clause_number": "Clause 1", "clause_type": "PARTIES", "risk_level": "LOW", "is_compliant": True, "statutory_status": "FULLY_COMPLIANT", "original_text": "Party A and Party B."},
        {"clause_number": "Clause 4", "clause_type": "OTHER", "risk_level": "NOT_ANALYZED", "is_compliant": False, "statutory_status": "REVIEW_REQUIRED", "original_text": "Schedule clause."},
    ]
    counts, score, overall, grade, factors = _calculate_metrics(clauses, [{"title": "UAT", "severity": "MODERATE"}])
    assert counts["high_risk"] == 1
    assert counts["compliant"] == 1
    assert counts["not_analyzed"] == 1
    assert 0 < score < 100
    assert factors

    buf = build_redlined_docx(
        title="SDA-2026-011",
        overall_risk=grade,
        risk_score=score,
        executive_summary="Targeted amendments required.",
        clauses=clauses,
        missing_provisions=[{"title": "UAT Window", "severity": "MODERATE", "risk_explanation": "No UAT.", "statutory_reference": "Commercial Standard", "suggested_clause_draft": "15-day UAT applies."}],
        stamp_duty_advisory="Execute on BDT 300 non-judicial stamp paper.",
        deal_metadata={"domain_name": "SaaS Agreement", "party_a": "Nexora", "party_b": "ByteCraft"},
        executive_decision={"decision": "SIGN_WITH_AMENDMENTS", "bottom_line": "Amend Clause 3."},
    )
    loaded = docx.Document(io.BytesIO(buf.read()))
    full_docx_text = "\n".join(p.text for p in loaded.paragraphs)
    assert "SOVEREIGN" not in full_docx_text
    assert "Amend Clause 3." in full_docx_text
    assert "15-day UAT applies." in full_docx_text


async def test_maternity_section_47_to_50_correction_and_multi_section_verbatim(monkeypatch):
    retrieved_docs = [
        {
            "act": "Bangladesh Labour Act, 2006",
            "section": "Section ২৬",
            "title": "মালিক কর্তৃক চাকুরীর অবসান",
            "text": "২৬। (১) এই অধ্যায়ের অন্যত্র বিধৃত কোন পন্থা ছাড়াও মালিক-...",
        },
        {
            "act": "Bangladesh Labour Act, 2006",
            "section": "Section ৫০",
            "title": "কতিপয় ক্ষেত্রে নারীর চাকুরীর অবসানে বাধা",
            "text": "৫০। যদি কোন নারীর সন্তান প্রসবের পূর্ববর্তী ছয় মাস এবং সন্তান প্রসবের পরবর্তী ৬০ (ষাট) দিন মেয়াদের মধ্যে তাহাকে চাকুরী হইতে ডিসচার্জ, বরখাস্ত বা অপসারণ...",
        },
    ]

    async def fake_verify(payload, _docs):
        secs = [str(s.get("section")) for s in payload.get("cited_sections", [])]
        valid = all(s in ("26", "50") for s in secs)
        return {"all_valid": valid, "verified_sections": [{"valid": valid}], "verified_cases": []}

    monkeypatch.setattr(cg.verifier, "verify_structured_response", fake_verify)

    risks = [
        {
            "source_clause_number": "1",
            "violated_law": "বাংলাদেশ শ্রম আইন, ২০০৬, ধারা ২৬ ও ৪৭",
            "issue_headline": "গর্ভকালীন ছুটিতে চাকরি অবসান অবৈধ",
            "explanation": "বাংলাদেশ শ্রম আইন, ২০০৬ এর ধারা ৪৭ অনুযায়ী গর্ভকালীন বা মাতৃত্বকালীন ছুটির সময়ে কোনো নারীর চাকরি অবসান করা যায় না।",
            "finding_category": "STATUTORY_VIOLATION",
        },
        {
            "source_clause_number": "2",
            "violated_law": "Bangladesh Labour Act, 2006, Section 47",
            "issue_headline": "Maternity benefit payment notice procedure",
            "explanation": "Under Section 47, a pregnant woman gives notice for payment procedure of maternity benefit.",
            "finding_category": "STATUTORY_VIOLATION",
        },
    ]

    verified = await cg._verify_detected_statutes(risks, retrieved_docs)

    # First finding: 47 -> 50 corrected in violated_law and explanation, both 26 & 50 verbatim attached
    assert "৫০" in verified[0]["violated_law"]
    assert "৪৭" not in verified[0]["violated_law"]
    assert "ধারা ৫০ অনুযায়ী" in verified[0]["explanation"]
    assert verified[0]["is_statute_verified"] is True
    assert "২৬।" in verified[0]["statute_text"]
    assert "৫০।" in verified[0]["statute_text"]

    # Second finding: genuine payment procedure under Section 47 is NOT rewritten to 50, and fails verification because 47 wasn't verified
    assert "47" in verified[1]["violated_law"]
    assert verified[1]["is_statute_verified"] is False


def test_deterministic_labour_section_50_maternity_check():
    text = (
        "1. TERMINATION\n"
        "The employer may terminate a female worker during pregnancy or maternity leave due to reduced production."
    )
    clauses = extract_clauses_from_text(text)
    det = run_deterministic_bd_checks(clauses, "EMPLOYMENT_SERVICE", text, "CLIENT", language="bn")
    sec50 = [f for f in det if f.get("rule_tag") == "DET_LABOUR_SEC_50_MATERNITY_TERM"]
    assert len(sec50) == 1
    assert sec50[0]["violated_law"] == "Bangladesh Labour Act, 2006, Section 50"
    assert "ধারা ৫০" in sec50[0]["explanation"]
