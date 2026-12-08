from types import SimpleNamespace
import pytest

from app.agents.qa_graph import classify_query_node
from app.services.legal_normalizer import (
    detect_acts_in_query,
    extract_years,
    latest_amendments_for,
    resolve_act,
    resolve_act_robust,
)
from app.services.retriever import ProductionHybridRetriever


def test_resolve_act_2026_and_nfc_nfd_parity():
    # Exact 2026 enactments (NFC and legacy NFD forms)
    assert resolve_act("বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬") == "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬"
    assert resolve_act("জাতীয় মানবাধিকার কমিশন আইন") == "জাতীয় মানবাধিকার কমিশন আইন, ২০২৬"
    assert resolve_act("জাতীয় মানবাধিকার কমিশন আইন") == "জাতীয় মানবাধিকার কমিশন আইন, ২০২৬"
    assert resolve_act("সাইবার সুরক্ষা আইন, ২০২৬") == "সাইবার সুরক্ষা আইন, ২০২৬"
    assert resolve_act("ব্যক্তিগত উপাত্ত সুরক্ষা আইন, ২০২৬") == "ব্যক্তিগত উপাত্ত সুরক্ষা আইন, ২০২৬"
    assert resolve_act("মাইক্রোফাইন্যান্স ব্যাংক অধ্যাদেশ, ২০২৬") == "মাইক্রোফাইন্যান্স ব্যাংক অধ্যাদেশ, ২০২৬"
    assert resolve_act_robust("শ্রম সংশোধন আইন ২০২৬") == "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬"
    assert resolve_act_robust("Commercial Court Act") or resolve_act_robust("বাণিজ্যিক আদালত আইন, ২০২৬") == "বাণিজ্যিক আদালত আইন, ২০২৬"


def test_extract_years_and_multi_year_act_detection():
    assert extract_years("Contract Act 1872 and Labour Act 2006") == {1872, 2006}
    assert extract_years("বাংলাদেশ শ্রম আইন ২০০৬ ও ২০২৬") == {2006, 2026}

    detected = detect_acts_in_query("Compare Contract Act 1872 Section 74 and Bangladesh Labour Act 2006 Section 26")
    assert "The Contract Act, 1872" in detected
    assert "বাংলাদেশ শ্রম আইন, ২০০৬" in detected


def test_detect_acts_respects_pinned_year_and_amendments():
    assert detect_acts_in_query("বাংলাদেশ শ্রম আইন, ২০০৬ এর ধারা ২৬") == ["বাংলাদেশ শ্রম আইন, ২০০৬"]
    assert detect_acts_in_query("বাংলাদেশ শ্রম সংশোধন আইন ২০২৬ ধারা ৮৩") == ["বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬"]


def test_select_acts_expands_latest_amendments_when_unpinned_or_2026():
    analysis = SimpleNamespace(detected_acts=[])

    # Pinned 2006 -> stays on 2006 consolidated act
    acts_2006 = ProductionHybridRetriever._select_acts_to_search("Bangladesh Labour Act 2006 section 26", analysis)
    assert acts_2006 == ["বাংলাদেশ শ্রম আইন, ২০০৬"]

    # Unpinned year -> searches both base act and latest 2026 amendment
    acts_unpinned = ProductionHybridRetriever._select_acts_to_search("Bangladesh Labour Act maternity leave", analysis)
    assert "বাংলাদেশ শ্রম আইন, ২০০৬" in acts_unpinned
    assert "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬" in acts_unpinned

    # 2006 + 2026 mentioned -> includes both
    acts_both = ProductionHybridRetriever._select_acts_to_search(
        "What changed in Bangladesh Labour Act 2006 in 2026?", analysis
    )
    assert "বাংলাদেশ শ্রম আইন, ২০০৬" in acts_both
    assert "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬" in acts_both
    assert "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬" in latest_amendments_for("বাংলাদেশ শ্রম আইন, ২০০৬")

    # Auto-expanded amendments must be tracked separately from explicit targets
    acts_all, auto_set = ProductionHybridRetriever._select_acts_with_amendments(
        "Bangladesh Labour Act maternity leave", analysis
    )
    assert "বাংলাদেশ শ্রম আইন, ২০০৬" in acts_all
    assert "বাংলাদেশ শ্রম আইন, ২০০৬" not in auto_set
    assert "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬" in auto_set

    # Explicitly naming the 2026 amendment act keeps it out of auto_set (Path A allowed)
    acts_explicit_amend, auto_set_explicit = ProductionHybridRetriever._select_acts_with_amendments(
        "বাংলাদেশ শ্রম সংশোধন আইন ২০২৬ ধারা ৮৩", analysis
    )
    assert acts_explicit_amend == ["বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬"]
    assert "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬" not in auto_set_explicit


@pytest.mark.asyncio
async def test_classify_query_node_bypasses_router_for_2026_acts(monkeypatch):
    # Even if get_llm() were unavailable or had an older cutoff, known 2026 acts route straight to ANSWERABLE
    monkeypatch.setattr("app.agents.qa_graph.get_llm", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("LLM should not be called")))
    out = await classify_query_node({
        "query": "What is the Commercial Court Act 2026 (বাণিজ্যিক আদালত আইন, ২০২৬) and how are commercial disputes resolved under it?",
        "contract_context": "",
        "messages": [],
    })
    assert out["query_type"] == "ANSWERABLE"
    assert out["final_answer"] is None


def test_cross_language_english_labour_act_expands_2026_amendment():
    from app.services.legal_normalizer import resolve_act_robust, latest_amendments_for

    assert resolve_act_robust("Bangladesh Labour Act, 2006") == "বাংলাদেশ শ্রম আইন, ২০০৬"
    assert resolve_act_robust("Bangladesh Labour (Amendment) Act, 2026") == "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬"
    amends = latest_amendments_for("Bangladesh Labour Act, 2006")
    assert "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬" in amends


@pytest.mark.asyncio
async def test_verifier_strips_parenthetical_notes_from_section_citations(monkeypatch):
    from app.services.verifier import CitationVerifier

    calls = []

    async def fake_mcp(act_name, sec_num):
        calls.append((act_name, sec_num))
        return sec_num in {"১৭", "46"}

    monkeypatch.setattr("app.services.verifier._call_remote_verify_mcp", fake_mcp)

    v = CitationVerifier()
    res = await v.verify_structured_response(
        {
            "cited_sections": [
                {"act": "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬", "section": "Section ১৭ (ধারা ৪৭ এর সংশোধন)"},
                {"act": "বাংলাদেশ শ্রম আইন, ২০০৬", "section": "Section 46"},
            ]
        },
        [],
    )
    assert calls == [
        ("বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬", "১৭"),
        ("বাংলাদেশ শ্রম আইন, ২০০৬", "46"),
    ]
    assert res["all_valid"] is True
