"""
ContractMind production enhancement helpers:
- 5-rule quick deal preferences -> structured playbook rules & deterministic checks
- Page-indexed source text extraction for click-to-jump UI inspection
- Deterministic obligation & deadline timeline extraction
- HMAC-SHA256 expiring read-only verification share tokens
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from typing import Any, Dict, List, Optional

from app.config import settings

_PAGE_SPLIT_RE = re.compile(r"\[\[PAGE:(\d+)\]\]")
_BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def _norm(text: str) -> str:
    return (text or "").translate(_BN_TO_EN_DIGITS)


def parse_deal_preferences(raw_json: Optional[str]) -> Dict[str, Any]:
    """Safely parses JSON string of user deal preferences."""
    if not raw_json or not raw_json.strip():
        return {}
    try:
        data = json.loads(raw_json)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def deal_preferences_to_playbook_rules(prefs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Converts quick 5-rule user deal preferences into structured playbook rules
    compatible with `analyze_contract_risk_async` and `_ensure_playbook_coverage`.
    """
    if not prefs:
        return []

    rules: List[Dict[str, Any]] = []

    payment_days = prefs.get("payment_days")
    if payment_days is not None and str(payment_days).strip():
        days_str = str(payment_days).strip()
        rules.append({
            "rule_id": "PREF-PAYMENT-01",
            "category": "Payment Terms",
            "rule_description": f"Invoices must be paid within {days_str} calendar days without indefinite acceptance delays.",
            "severity": "HIGH",
            "suggested_redline": f"All undisputed invoices shall be paid within {days_str} days of receipt.",
        })

    ip_ownership = str(prefs.get("ip_ownership") or "").strip().upper()
    if ip_ownership == "CLIENT_ON_PAYMENT":
        rules.append({
            "rule_id": "PREF-IP-01",
            "category": "Intellectual Property",
            "rule_description": "Foreground IP transfers to the Client only upon full payment; background IP remains with the creator.",
            "severity": "HIGH",
            "suggested_redline": "Intellectual property rights in Deliverables transfer upon full receipt of corresponding fees; Background IP remains the exclusive property of its owner.",
        })
    elif ip_ownership == "CLIENT_FULL":
        rules.append({
            "rule_id": "PREF-IP-01",
            "category": "Intellectual Property",
            "rule_description": "All foreground deliverables and work-made-for-hire IP must be assigned exclusively to the Client.",
            "severity": "HIGH",
            "suggested_redline": "Upon full payment, all right, title, and interest in Deliverables shall vest exclusively in the Client.",
        })
    elif ip_ownership == "VENDOR_LICENSE":
        rules.append({
            "rule_id": "PREF-IP-01",
            "category": "Intellectual Property",
            "rule_description": "Service Provider retains underlying IP and grants Client a non-exclusive license to deliverables.",
            "severity": "HIGH",
            "suggested_redline": "Provider retains all IP rights and grants Client a non-exclusive, perpetual license for internal use.",
        })

    liability_cap = str(prefs.get("liability_cap") or "").strip().upper()
    if liability_cap == "FEE_CAPPED":
        rules.append({
            "rule_id": "PREF-LIAB-01",
            "category": "Liability Cap",
            "rule_description": "Aggregate liability must be mutual and capped at fees paid in the preceding 12 months (or total contract value).",
            "severity": "HIGH",
            "suggested_redline": "Neither party's aggregate liability shall exceed the total fees paid under this Agreement in the twelve (12) months preceding the claim.",
        })

    term_days = prefs.get("termination_notice_days")
    if term_days is not None and str(term_days).strip():
        td_str = str(term_days).strip()
        rules.append({
            "rule_id": "PREF-TERM-01",
            "category": "Termination Notice",
            "rule_description": f"Termination for convenience must be mutual with at least {td_str} days prior written notice and payment for work performed.",
            "severity": "MODERATE",
            "suggested_redline": f"Either party may terminate for convenience upon {td_str} days written notice, with pro-rata payment for all work completed to date.",
        })

    gov_law = str(prefs.get("governing_law") or "").strip().upper()
    if gov_law == "BANGLADESH":
        rules.append({
            "rule_id": "PREF-LAW-01",
            "category": "Governing Law",
            "rule_description": "Agreement must be governed by the laws of Bangladesh with venue/arbitration seated in Dhaka.",
            "severity": "HIGH",
            "suggested_redline": "This Agreement shall be governed by the laws of the People's Republic of Bangladesh, with seat of arbitration in Dhaka.",
        })

    return rules


def run_deal_preference_checks(
    clauses_ast: List[Dict[str, Any]],
    full_text: str,
    prefs: Dict[str, Any],
    language: str = "en",
) -> List[Dict[str, Any]]:
    """
    Deterministic verification of quick deal preferences against extracted clauses.
    Never waits on LLM; surfaces concrete mismatches with exact page/clause anchors.
    """
    if not prefs or not clauses_ast:
        return []

    is_bn = str(language or "").lower().startswith("bn")
    findings: List[Dict[str, Any]] = []
    norm_full = _norm(full_text)

    # 1. Payment window check (e.g., user wants <= 30 days, contract says 45/60/90 days)
    pref_pay = prefs.get("payment_days")
    if pref_pay is not None:
        try:
            max_days = int(str(pref_pay).strip())
        except ValueError:
            max_days = 0
        if max_days > 0:
            for c in clauses_ast:
                ctext = _norm(c.get("clause_text") or "")
                m = re.search(
                    r"(?:net\s*|within\s+)(\d{1,3})\s*(?:calendar\s+|business\s+|working\s+)?days",
                    ctext,
                    re.IGNORECASE,
                )
                if m and re.search(r"pay|invoice|fee|remit|compensation|মূল্য|পরিশোধ", ctext, re.IGNORECASE):
                    found_days = int(m.group(1))
                    if found_days > max_days:
                        findings.append({
                            "rule_tag": "DET_PREF_PAYMENT",
                            "source_clause_number": str(c.get("source_clause_number") or ""),
                            "clause_title": str(c.get("clause_title") or "Payment Terms"),
                            "page_number": c.get("page_number"),
                            "clause_type": "PAYMENT_PENALTY",
                            "finding_category": "COMMERCIAL_EXPOSURE",
                            "severity": "HIGH",
                            "priority": "MUST_FIX",
                            "confidence": "HIGH",
                            "statutory_status": "COMMERCIAL_ISSUE",
                            "flagged_text": str(c.get("clause_text") or "")[:320],
                            "violated_law": "Internal Playbook PREF-PAYMENT-01",
                            "issue_headline": f"Payment term ({found_days} days) exceeds your {max_days}-day preference",
                            "explanation": f"This clause allows payment within {found_days} days, exceeding your configured ceiling of {max_days} days.",
                            "commercial_impact": "Extends working-capital lockup and increases non-payment exposure.",
                            "missing_information": "",
                            "negotiation_guidance": f"Request tightening the payment window from {found_days} days to {max_days} days from invoice date.",
                            "counterparty_pushback": "Counterparty may cite monthly accounting cycles; offer Net-30 with automatic late-fee accrual or milestone deposits.",
                            "redline_mode": "MINIMAL_AMENDMENT",
                            "recommendation": f"All undisputed invoices shall be paid within {max_days} calendar days of invoice submission.",
                            "fallback_position": f"Accept {min(found_days, max_days + 15)} days only if paired with a 30% upfront mobilization deposit.",
                            "is_compliant": False,
                        })
                        break

    # 2. Governing Law check (user requires Bangladesh law)
    if str(prefs.get("governing_law") or "").strip().upper() == "BANGLADESH":
        foreign_match = re.search(
            r"governed\s+by\s+(?:the\s+)?laws\s+of\s+(?!the\s+people'?s\s+republic\s+of\s+bangladesh|bangladesh)([A-Za-z\s]{3,40})",
            norm_full,
            re.IGNORECASE,
        )
        if foreign_match:
            target_c = next(
                (
                    c for c in clauses_ast
                    if re.search(r"governed\s+by|jurisdiction|governing\s+law", _norm(c.get("clause_text") or ""), re.IGNORECASE)
                ),
                clauses_ast[-1],
            )
            foreign_country = foreign_match.group(1).strip().rstrip(".")
            findings.append({
                "rule_tag": "DET_PREF_GOV_LAW",
                "source_clause_number": str(target_c.get("source_clause_number") or ""),
                "clause_title": str(target_c.get("clause_title") or "Governing Law"),
                "page_number": target_c.get("page_number"),
                "clause_type": "GOVERNING_LAW",
                "finding_category": "COMMERCIAL_EXPOSURE",
                "severity": "HIGH",
                "priority": "MUST_FIX",
                "confidence": "HIGH",
                "statutory_status": "COMMERCIAL_ISSUE",
                "flagged_text": str(target_c.get("clause_text") or "")[:320],
                "violated_law": "Internal Playbook PREF-LAW-01",
                "issue_headline": f"Foreign governing law ({foreign_country}) conflicts with your Bangladesh law preference",
                "explanation": f"The agreement selects laws of {foreign_country}, forcing cross-border litigation or foreign legal counsel for enforcement.",
                "commercial_impact": "Significantly increases legal enforcement costs and procedural barriers for a Bangladesh entity.",
                "missing_information": "",
                "negotiation_guidance": "Replace foreign governing law with the laws of Bangladesh and seat arbitration in Dhaka under the Arbitration Act, 2001.",
                "counterparty_pushback": "Foreign counterparties often resist local courts; propose neutral Bangladesh law with ICC/SIAC-rules arbitration seated in Dhaka.",
                "redline_mode": "MINIMAL_AMENDMENT",
                "recommendation": "This Agreement shall be governed by and construed in accordance with the laws of the People's Republic of Bangladesh, with disputes resolved by arbitration seated in Dhaka under the Arbitration Act, 2001.",
                "fallback_position": "If foreign governing law is non-negotiable for an overseas client, insist on mutual fee-shifting and online/remote arbitration proceedings.",
                "is_compliant": False,
            })

    # 3. Unlimited liability check when user requires FEE_CAPPED
    if str(prefs.get("liability_cap") or "").strip().upper() == "FEE_CAPPED":
        for c in clauses_ast:
            ctext = _norm(c.get("clause_text") or "")
            if re.search(r"unlimited\s+liability|without\s+any\s+cap|all\s+direct\s+and\s+indirect\s+damages|consequential\s+damages", ctext, re.IGNORECASE):
                findings.append({
                    "rule_tag": "DET_PREF_LIAB_CAP",
                    "source_clause_number": str(c.get("source_clause_number") or ""),
                    "clause_title": str(c.get("clause_title") or "Limitation of Liability"),
                    "page_number": c.get("page_number"),
                    "clause_type": "LIABILITY_CAP",
                    "finding_category": "COMMERCIAL_EXPOSURE",
                    "severity": "CRITICAL",
                    "priority": "MUST_FIX",
                    "confidence": "HIGH",
                    "statutory_status": "COMMERCIAL_ISSUE",
                    "flagged_text": str(c.get("clause_text") or "")[:320],
                    "violated_law": "Internal Playbook PREF-LIAB-01",
                    "issue_headline": "Uncapped or consequential liability violates your fee-cap preference",
                    "explanation": "The clause exposes you to uncapped or consequential damages beyond the contract value.",
                    "commercial_impact": "A single dispute could create financial exposure multiples larger than the fees earned.",
                    "missing_information": "",
                    "negotiation_guidance": "Cap aggregate liability at 100% of fees paid in the prior 12 months and exclude consequential/indirect damages.",
                    "counterparty_pushback": "Counterparty may demand carve-outs for IP infringement or confidentiality; allow a super-cap (e.g. 2x fees) only for willful misconduct.",
                    "redline_mode": "MINIMAL_AMENDMENT",
                    "recommendation": "Neither party shall be liable for indirect or consequential damages, and each party's aggregate liability shall not exceed total fees paid in the twelve (12) months preceding the claim.",
                    "fallback_position": "Offer a 2x fees super-cap solely for gross negligence, willful misconduct, or third-party IP indemnity.",
                    "is_compliant": False,
                })
                break

    return findings


def extract_source_pages(page_marked_text: str, max_chars: int = 45000) -> List[Dict[str, Any]]:
    """
    Splits `[[PAGE:N]]`-annotated sanitized text into clean page objects
    for the frontend split-pane source contract viewer.
    """
    if not page_marked_text or not page_marked_text.strip():
        return []

    clipped = page_marked_text[:max_chars]
    parts = _PAGE_SPLIT_RE.split(clipped)
    pages: List[Dict[str, Any]] = []

    if len(parts) <= 1:
        cleaned = clipped.strip()
        if cleaned:
            pages.append({"page_number": 1, "text": cleaned})
        return pages

    # parts structure: [preamble, page_num_1, text_1, page_num_2, text_2, ...]
    preamble = parts[0].strip()
    if preamble:
        pages.append({"page_number": 1, "text": preamble})

    for i in range(1, len(parts) - 1, 2):
        try:
            pnum = int(parts[i])
        except ValueError:
            pnum = len(pages) + 1
        ptext = (parts[i + 1] or "").strip()
        if ptext:
            pages.append({"page_number": pnum, "text": ptext})

    return pages


def extract_deadlines_timeline(
    clauses_ast: List[Dict[str, Any]],
    deal_metadata: Optional[Dict[str, Any]] = None,
    language: str = "en",
) -> List[Dict[str, Any]]:
    """
    Deterministically builds an Obligation & Deadline Timeline from contract clauses
    and deal metadata so users see every notice window, payment deadline, and renewal trigger.
    """
    is_bn = str(language or "").lower().startswith("bn")
    events: List[Dict[str, Any]] = []
    seen: set[str] = set()

    if deal_metadata and deal_metadata.get("execution_date"):
        events.append({
            "window": str(deal_metadata["execution_date"]),
            "category": "EXECUTION",
            "title": "চুক্তি সম্পাদন / কার্যকরের তারিখ" if is_bn else "Execution / Effective Date",
            "party": "উভয় পক্ষ" if is_bn else "All Parties",
            "source_clause": "শিরোনাম" if is_bn else "Header",
            "page_number": 1,
        })

    patterns = [
        (
            r"(?:within|net)\s+(\d{1,3})\s*(?:calendar|business|working)?\s*days\s*(?:of|from|after)?\s*([^.;\n]{0,70})",
            "DEADLINE",
        ),
        (
            r"(\d{1,3})\s*(?:calendar|business|working)?\s*days['’]?\s*(?:prior\s+)?(?:written\s+)?notice\s*([^.;\n]{0,60})",
            "NOTICE",
        ),
        (
            r"(?:term|period|duration)\s+of\s+(\d{1,3}\s+(?:days?|months?|years?))\s*([^.;\n]{0,60})",
            "TERM",
        ),
        (
            r"auto(?:matic(?:ally)?)?\s*renew(?:al|s|ed)?\s*([^.;\n]{0,80})",
            "RENEWAL",
        ),
    ]

    for c in clauses_ast:
        cnum = str(c.get("source_clause_number") or "").strip()
        ctitle = str(c.get("clause_title") or "Clause").strip()
        page_num = c.get("page_number")
        ctext = _norm(c.get("clause_text") or "")

        for pat, cat in patterns:
            for m in re.finditer(pat, ctext, re.IGNORECASE):
                snippet = re.sub(r"\s+", " ", m.group(0)).strip().rstrip(".,;")
                if len(snippet) < 8:
                    continue
                sig = f"{cnum}:{cat}:{snippet[:35].lower()}"
                if sig in seen:
                    continue
                seen.add(sig)

                # Extract compact window label
                window_m = re.search(r"\d{1,3}\s*(?:calendar|business|working)?\s*(?:days?|months?|years?)", snippet, re.IGNORECASE)
                window_label = window_m.group(0) if window_m else cat.title()

                events.append({
                    "window": window_label,
                    "category": cat,
                    "title": f"{ctitle}: {snippet[:140]}",
                    "party": "See Clause",
                    "source_clause": f"Clause {cnum}" if cnum else ctitle,
                    "page_number": page_num,
                })
                if len(events) >= 12:
                    return events

    return events


def create_share_token(contract_id: int, expires_hours: int = 168) -> Dict[str, Any]:
    """Creates a stateless HMAC-SHA256 expiring read-only verification token."""
    exp = int(time.time()) + (max(1, min(expires_hours, 720)) * 3600)
    payload = f"{contract_id}.{exp}"
    sig = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]
    raw = f"{payload}.{sig}".encode("utf-8")
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {"token": token, "expires_at": exp}


def verify_share_token(token: str) -> Optional[int]:
    """Validates an HMAC-SHA256 share token and returns `contract_id` if valid and unexpired."""
    if not token or len(token) > 256:
        return None
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        cid_str, exp_str, sig = decoded.split(".", 2)
        contract_id = int(cid_str)
        exp = int(exp_str)
    except Exception:
        return None

    if time.time() > exp:
        return None

    expected_sig = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        f"{contract_id}.{exp}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]

    if not hmac.compare_digest(sig, expected_sig):
        return None
    return contract_id
