"""Unit tests for the sovereign PII scrubber (app/services/ingestion.py).

Covers ASCII + Bengali digits, spaced/dashed BD numbers, NID lengths,
financial cards, and the reversible variant's round-trip guarantee.
Legal amounts/years/case numbers must survive untouched.
"""
from app.services.ingestion import restore_pii, sanitize_pii, sanitize_pii_reversible


def test_bd_phone_contiguous_and_dashed():
    out, stats = sanitize_pii("Call 01712345678 or +880 1712-345678 now")
    assert "01712345678" not in out
    assert "1712-345678" not in out
    assert stats["phones"] == 2


def test_bd_phone_spaced_grouping():
    out, stats = sanitize_pii("Mobile 01712 345678")
    assert "01712 345678" not in out
    assert stats["phones"] == 1


def test_bengali_digit_phone_and_nid():
    out, stats = sanitize_pii("ফোন ০১৭১২৩৪৫৬৭৮, NID ১৯৯৮১২৩৪৫৬৭৮৯")
    assert "০১৭১২৩৪৫৬৭৮" not in out
    assert "১৯৯৮১২৩৪৫৬৭৮৯" not in out
    assert stats["phones"] == 1
    assert stats["nids"] == 1


def test_nid_lengths_and_no_partial_phone_eat():
    out, stats = sanitize_pii("NID 1998123456789 / 1234567890")
    assert "[REDACTED_NID]" in out
    assert stats["nids"] == 2
    assert stats["phones"] == 0


def test_financial_card_grouped_and_contiguous():
    out, stats = sanitize_pii("Card 4111 1111 1111 1111 alt 4111111111111111")
    assert "4111" not in out
    assert stats["financials"] == 2


def test_email_and_known_party():
    out, stats = sanitize_pii("Shamim Ahmed <shamim@example.com> signed")
    assert "[REDACTED_PARTY]" in out
    assert "[REDACTED_EMAIL]" in out
    assert stats["total"] == 2


def test_legal_numbers_preserved():
    text = "Contract Act 1872 s27, Labour Act 2006, compensation 5000000 BDT, case 1234567"
    out, stats = sanitize_pii(text)
    assert out == text
    assert stats["total"] == 0


def test_reversible_roundtrip_and_no_raw_leak():
    text = "Pay 01712345678, NID 1998123456789, mail a@b.com, amount 5000000 BDT"
    scrubbed, stats, token_map = sanitize_pii_reversible(text)
    assert stats["total"] == 3
    for raw in ("01712345678", "1998123456789", "a@b.com"):
        assert raw not in scrubbed
    assert "5000000" in scrubbed
    assert restore_pii(scrubbed, token_map) == text


def test_international_phone_with_plus_prefix():
    out, stats = sanitize_pii("Reach +1 202 555 0134 tomorrow")
    assert "202 555 0134" not in out
    assert stats["phones"] == 1
