"""Unit tests for the deterministic repealed-law / currency gate."""

from unittest.mock import AsyncMock

import pytest

from app.agents.contract_graph import _verify_detected_statutes
from app.services.legal_normalizer import (
    REPEALED_REPLACEMENTS,
    check_repealed_citation,
)
from app.services.verifier import CitationVerifier


class TestCheckRepealedCitation:
    @pytest.mark.parametrize(
        "act_name,section,expected_successor",
        [
            ("Digital Security Act, 2018", "25", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("The Digital Security Act 2018", None, "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("ডিজিটাল নিরাপত্তা আইন, ২০১৮", "২৫", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("Cyber Security Act, 2023", "28", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("সাইবার নিরাপত্তা আইন, ২০২৩", "২৮", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("সাইবার সুরক্ষা অধ্যাদেশ, ২০২৫", "10", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("সাইবার সুরক্ষা (সংশোধন) অধ্যাদেশ, ২০২৫", None, "সাইবার সুরক্ষা আইন, ২০২৬"),
            (
                "মানব পাচার প্রতিরোধ ও দমন আইন, ২০১২",
                "3",
                "মানব পাচার ও অভিবাসী চোরাচালান প্রতিরোধ ও দমন আইন, ২০২৬",
            ),
            (
                "Prevention and Suppression of Human Trafficking Act, 2012",
                "3",
                "মানব পাচার ও অভিবাসী চোরাচালান প্রতিরোধ ও দমন আইন, ২০২৬",
            ),
            (
                "মানব পাচার ও অভিবাসী চোরাচালান প্রতিরোধ ও দমন অধ্যাদেশ, ২০২৬",
                "5",
                "মানব পাচার ও অভিবাসী চোরাচালান প্রতিরোধ ও দমন আইন, ২০২৬",
            ),
            ("Copyright Act, 2000", "71", "কপিরাইট আইন, ২০২৩"),
            ("কপিরাইট আইন, ২০০০", "৭১", "কপিরাইট আইন, ২০২৩"),
            ("Information and Communication Technology Act, 2006", "57", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("ICT Act, 2006", "57(1)", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("তথ্য ও যোগাযোগ প্রযুক্তি আইন, ২০০৬", "ধারা ৫৭", "সাইবার সুরক্ষা আইন, ২০২৬"),
            ("Digital Security Act, 2018, Section 25", None, "সাইবার সুরক্ষা আইন, ২০২৬"),
        ],
    )
    def test_detects_repealed_acts_and_sections(self, act_name, section, expected_successor):
        hit = check_repealed_citation(act_name, section)
        assert hit is not None
        assert hit["status"] == "repealed"
        assert hit["replaced_by"] == expected_successor
        assert hit["note"]

    @pytest.mark.parametrize(
        "act_name,section",
        [
            ("সাইবার সুরক্ষা আইন, ২০২৬", "25"),
            ("মানব পাচার ও অভিবাসী চোরাচালান প্রতিরোধ ও দমন আইন, ২০২৬", "10"),
            ("কপিরাইট আইন, ২০২৩", "71"),
            ("The Contract Act, 1872", "27"),
            ("বাংলাদেশ শ্রম আইন, ২০০৬", "26"),
            ("ICT Act, 2006", "46"),
            ("তথ্য ও যোগাযোগ প্রযুক্তি আইন, ২০০৬", "৪৬"),
        ],
    )
    def test_in_force_laws_are_not_flagged_repealed(self, act_name, section):
        assert check_repealed_citation(act_name, section) is None

    def test_single_source_of_truth_shared_with_mcp(self):
        from app.services import mcp_server

        assert mcp_server.REPEALED_REPLACEMENTS is REPEALED_REPLACEMENTS


@pytest.mark.asyncio
async def test_verifier_blocks_repealed_citations_without_calling_mcp(monkeypatch):
    mock_mcp = AsyncMock(return_value=True)
    monkeypatch.setattr("app.services.verifier._call_remote_verify_mcp", mock_mcp)

    cv = CitationVerifier()
    res = await cv.verify_structured_response(
        {
            "cited_sections": [
                {"act": "সাইবার নিরাপত্তা আইন, ২০২৩", "section": "Section 28"},
                {"act": "ICT Act, 2006", "section": "Section 57"},
                {"act": "The Contract Act, 1872", "section": "Section 27"},
            ]
        },
        [],
    )
    assert res["all_valid"] is False
    # Only the in-force Contract Act section should hit MCP
    mock_mcp.assert_awaited_once_with("The Contract Act, 1872", "27")

    by_act = {item["act"]: item for item in res["verified_sections"]}
    assert by_act["সাইবার নিরাপত্তা আইন, ২০২৩"]["valid"] is False
    assert by_act["সাইবার নিরাপত্তা আইন, ২০২৩"]["currency_status"] == "repealed"
    assert by_act["সাইবার নিরাপত্তা আইন, ২০২৩"]["replaced_by"] == "সাইবার সুরক্ষা আইন, ২০২৬"
    assert by_act["ICT Act, 2006"]["valid"] is False
    assert by_act["ICT Act, 2006"]["currency_status"] == "repealed"
    assert by_act["The Contract Act, 1872"]["valid"] is True


@pytest.mark.asyncio
async def test_contract_graph_marks_repealed_even_if_present_in_retrieved_docs(monkeypatch):
    mock_verify = AsyncMock()
    monkeypatch.setattr("app.agents.contract_graph.verifier.verify_structured_response", mock_verify)

    risks = [
        {
            "violated_law": "সাইবার নিরাপত্তা আইন, ২০২৩, ধারা ২৮",
            "finding_category": "STATUTORY_VIOLATION",
            "explanation": "Sample finding",
        },
        {
            "violated_law": "Digital Security Act, 2018",
            "finding_category": "STATUTORY_VIOLATION",
            "explanation": "No section number cited",
        },
        {
            "violated_law": "The Contract Act, 1872, Section 27",
            "finding_category": "STATUTORY_VIOLATION",
            "explanation": "Restraint of trade",
        },
    ]
    # Simulate stale repealed section still sitting inside retrieved_docs
    retrieved_docs = [
        {
            "act": "সাইবার নিরাপত্তা আইন, ২০২৩",
            "section": "28",
            "text": "28. Penalty for...",
        },
        {
            "act": "The Contract Act, 1872",
            "section": "27",
            "text": "27. Agreement in restraint of trade void.",
        },
    ]
    mock_verify.return_value = {"all_valid": True, "verified_sections": [{"valid": True}]}

    out = await _verify_detected_statutes(risks, retrieved_docs)

    # First two MUST be marked REPEALED (not VERIFIED via retrieved_docs fallback)
    for idx in (0, 1):
        assert out[idx]["is_statute_verified"] is False
        assert out[idx]["verification_status"] == "REPEALED"
        assert out[idx]["currency_status"] == "repealed"
        assert out[idx]["replaced_by"] == "সাইবার সুরক্ষা আইন, ২০২৬"
        assert out[idx]["finding_category"] == "COMMERCIAL_EXPOSURE"
        assert out[idx]["statute_text"] == ""
        assert "Repealed" in out[idx]["statute_verified_label"]

    # Third (Contract Act 1872 s.27) remains VERIFIED
    assert out[2]["is_statute_verified"] is True
    assert out[2]["verification_status"] == "VERIFIED"
    assert mock_verify.await_count == 1
