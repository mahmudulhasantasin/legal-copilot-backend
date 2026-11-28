"""
Deterministic Bangladesh Statutory & Commercial Contract Checks + BDLaws Act URL Resolver.

Provides rule-based verification independent of LLM output so mandatory Bangladesh
statutory rules (Contract Act s.27/s.74, Registration Act s.17/s.17A, Labour Act s.26,
Arbitration Act 2001 conflicts, and Income Tax / VAT withholding gaps) are always surfaced
with grounded statutory references.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

from app.services.legal_normalizer import resolve_act_robust

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_BDLAWS_INDEX_PATH = os.path.join(_BASE_DIR, "../../data/laws/bdlaws_index.json")

_ACT_URL_CACHE: Optional[Dict[str, str]] = None
_BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def _load_act_url_map() -> Dict[str, str]:
    """Loads bdlaws_index.json once into a lowercase title -> bdlaws Act URL map."""
    global _ACT_URL_CACHE
    if _ACT_URL_CACHE is not None:
        return _ACT_URL_CACHE

    mapping: Dict[str, str] = {}
    try:
        with open(_BDLAWS_INDEX_PATH, "r", encoding="utf-8") as f:
            items = json.load(f)
        for item in items:
            act_id = item.get("id")
            title = str(item.get("title") or "").strip()
            if act_id and title:
                url = f"http://bdlaws.minlaw.gov.bd/act-{act_id}.html"
                mapping[title.lower()] = url
                no_the = title.lower()[4:].strip() if title.lower().startswith("the ") else title.lower()
                mapping.setdefault(no_the, url)
    except Exception:
        pass

    _ACT_URL_CACHE = mapping
    return mapping


def resolve_bdlaws_act_url(act_name: str) -> Optional[str]:
    """
    Resolves a statute title to its official Act page on bdlaws.minlaw.gov.bd.
    Never guesses unverified internal section HTML IDs (which cause 404s on bdlaws).
    """
    if not act_name:
        return None

    url_map = _load_act_url_map()
    if not url_map:
        return None

    candidates = []
    canonical = resolve_act_robust(act_name)
    if canonical:
        candidates.append(canonical.lower())
    raw_low = act_name.strip().lower()
    candidates.append(raw_low)
    if raw_low.startswith("the "):
        candidates.append(raw_low[4:].strip())
    else:
        candidates.append("the " + raw_low)

    for cand in candidates:
        if cand in url_map:
            return url_map[cand]

    # Partial fallback only on distinctive year + title match
    year_m = re.search(r"\b(1[7-9]\d{2}|20\d{2})\b", raw_low)
    if year_m:
        year = year_m.group(1)
        words = [w for w in re.findall(r"[a-z]{4,}", raw_low) if w not in ("act", "bangladesh", "ordinance", "code")]
        if words:
            for title_key, url in url_map.items():
                if year in title_key and all(w in title_key for w in words[:2]):
                    return url

    return None


def _norm(text: str) -> str:
    return (text or "").translate(_BN_TO_EN_DIGITS)


def _find_sentence_snippet(clause_text: str, pattern: re.Pattern) -> str:
    """Returns the matching sentence from clause_text verbatim, or a bounded excerpt."""
    sentences = re.split(r"(?<=[\.\।\n])\s+", clause_text.strip())
    for sent in sentences:
        if pattern.search(_norm(sent)):
            return sent.strip()[:450]
    m = pattern.search(_norm(clause_text))
    if m:
        start = max(0, m.start() - 60)
        end = min(len(clause_text), m.end() + 180)
        return clause_text[start:end].strip()
    return clause_text.strip()[:350]


def run_deterministic_bd_checks(
    clauses_ast: List[Dict[str, Any]],
    domain: str,
    full_text: str,
    audited_for: str = "CLIENT",
) -> List[Dict[str, Any]]:
    """
    Deterministic, rule-based Bangladesh statutory & commercial checks.
    Returns structured finding dicts compatible with `contract_graph` and UI schemas.
    """
    findings: List[Dict[str, Any]] = []
    norm_full = _norm(full_text)

    # Track arbitration vs exclusive-court conflict across clauses
    arb_clauses: List[Dict[str, Any]] = []
    court_clauses: List[Dict[str, Any]] = []

    for c in clauses_ast:
        cnum = str(c.get("source_clause_number") or "").strip()
        ctitle = str(c.get("clause_title") or f"Clause {cnum}").strip()
        ctext = str(c.get("clause_text") or "").strip()
        page_num = c.get("page_number")
        c_norm = _norm(ctext)

        if not ctext:
            continue

        # 1. Section 27 Contract Act — Post-employment / trade non-compete
        non_compete_re = re.compile(
            r"(?:shall\s+not\s+(?:engage|work|join|carry\s+on|compete)|non[\-\s]?compete|"
            r"not\s+work\s+for\s+any\s+competing|restrain(?:ed)?\s+from\s+(?:practising|exercising|engaging)|"
            r"চাকরি\s+ত্যাগের\s+পর.*প্রতিযোগিতামূলক|অন্য\s+প্রতিষ্ঠানে\s+যোগদান\s+করতে\s+পারবেন\s+না)",
            re.IGNORECASE,
        )
        if domain == "EMPLOYMENT_SERVICE" or "non-compete" in c_norm.lower() or "competing" in c_norm.lower():
            if non_compete_re.search(c_norm):
                findings.append({
                    "rule_tag": "DET_SEC_27_NON_COMPETE",
                    "source_clause_number": cnum,
                    "clause_title": ctitle,
                    "page_number": page_num,
                    "clause_type": "NON_COMPETE",
                    "finding_category": "STATUTORY_VIOLATION",
                    "severity": "HIGH",
                    "priority": "MUST_FIX",
                    "confidence": "HIGH",
                    "statutory_status": "VOID_AB_INITIO",
                    "flagged_text": _find_sentence_snippet(ctext, non_compete_re),
                    "violated_law": "The Contract Act, 1872, Section 27",
                    "issue_headline": "Post-termination restraint of trade is void under Section 27",
                    "explanation": (
                        "Under Section 27 of The Contract Act, 1872, agreements restraining any person from "
                        "exercising a lawful profession, trade, or business after employment ends are void to "
                        "that extent (outside narrow goodwill-sale exceptions). Relying on a post-employment "
                        "non-compete provides no enforceable protection in Bangladesh courts."
                    ),
                    "commercial_impact": (
                        "If challenged, the restraint will be struck down, leaving confidential know-how "
                        "unprotected unless covered by an enforceable NDA and non-solicitation covenant."
                    ),
                    "missing_information": "",
                    "negotiation_guidance": (
                        "Replace post-employment non-compete restrictions with a narrowly tailored trade-secret "
                        "confidentiality covenant and non-solicitation of active clients/staff."
                    ),
                    "redline_mode": "ALTERNATIVE_DRAFT",
                    "recommendation": (
                        "During the term of engagement, the Party shall not undertake conflicting engagements. "
                        "Following termination, without restricting lawful trade or employment under Section 27 "
                        "of The Contract Act, 1872, the Party shall protect all Confidential Information and trade "
                        "secrets and refrain from soliciting active clients or employees for 12 months."
                    ),
                    "fallback_position": (
                        "Limit restriction strictly to confidentiality of proprietary source code, pricing, and "
                        "client lists during and for 24 months post-termination."
                    ),
                    "is_compliant": False,
                })

        # 2. Section 74 Contract Act — Punitive per-day or excessive interest (>2%/month)
        punitive_rate_re = re.compile(
            r"(?:(\d+(?:\.\d+)?)\s*%\s*(?:per\s+day|daily|প্রতিদিন)|"
            r"([3-9]|\d{2,})(?:\.\d+)?\s*%\s*(?:per\s+month|monthly|প্রতি\s*মাসে))",
            re.IGNORECASE,
        )
        if punitive_rate_re.search(c_norm):
            findings.append({
                "rule_tag": "DET_SEC_74_PENALTY",
                "source_clause_number": cnum,
                "clause_title": ctitle,
                "page_number": page_num,
                "clause_type": "PAYMENT_PENALTY",
                "finding_category": "STATUTORY_VIOLATION",
                "severity": "HIGH",
                "priority": "MUST_FIX",
                "confidence": "HIGH",
                "statutory_status": "STATUTORILY_RESTRICTED",
                "flagged_text": _find_sentence_snippet(ctext, punitive_rate_re),
                "violated_law": "The Contract Act, 1872, Section 74",
                "issue_headline": "Punitive late-payment rate is unenforceable as a penalty under Section 74",
                "explanation": (
                    "Under Section 74 of The Contract Act, 1872, a stipulated sum or interest rate operating "
                    "in terrorem as a penalty is not enforceable at face value; courts award only reasonable "
                    "compensation not exceeding the stipulated ceiling."
                ),
                "commercial_impact": (
                    "Creates disputed invoice balances and litigation uncertainty; a commercially standard "
                    "compensatory interest rate paired with a written cure period is far more defensible."
                ),
                "missing_information": "",
                "negotiation_guidance": (
                    "Cap delayed-payment compensation at a commercial bank-aligned rate (e.g., 1%–1.5% per "
                    "month) accruing only after written overdue notice and a 10-business-day cure period."
                ),
                "redline_mode": "MINIMAL_AMENDMENT",
                "recommendation": (
                    "In the event any undisputed invoice remains unpaid beyond the due date and a 10-business-day "
                    "written cure notice, the delayed amount shall accrue reasonable late-payment compensation at "
                    "1% per month (pro-rated daily) until full settlement."
                ),
                "fallback_position": "1.5% per month after a 7-day written reminder, capped at 10% of the overdue invoice.",
                "is_compliant": False,
            })

        # 3. Lease > 1 year without registration (Registration Act 1908 s.17 & s.49)
        if domain == "COMMERCIAL_LEASE":
            long_lease_re = re.compile(
                r"(?:(?:[2-9]|\d{2,})\s*(?:years?|বছর)|(?:1[3-9]|[2-9]\d)\s*(?:months?|মাস))",
                re.IGNORECASE,
            )
            no_reg_re = re.compile(
                r"(?:without\s+registration|not\s+be\s+registered|plain\s+(?:a4\s+)?paper|"
                r"রেজিস্ট্রেশন\s+করা\s+হবে\s+না|নিবন্ধন\s+ব্যতীত|সাদা\s+কাগজে)",
                re.IGNORECASE,
            )
            if long_lease_re.search(c_norm) and (no_reg_re.search(c_norm) or "regist" not in norm_full.lower()):
                findings.append({
                    "rule_tag": "DET_LEASE_REG_17",
                    "source_clause_number": cnum,
                    "clause_title": ctitle,
                    "page_number": page_num,
                    "clause_type": "REGISTRATION_STAMP",
                    "finding_category": "STATUTORY_VIOLATION",
                    "severity": "CRITICAL",
                    "priority": "MUST_FIX",
                    "confidence": "HIGH",
                    "statutory_status": "REGULATORY_NON_COMPLIANT",
                    "flagged_text": _find_sentence_snippet(ctext, no_reg_re if no_reg_re.search(c_norm) else long_lease_re),
                    "violated_law": "The Registration Act, 1908, Section 17",
                    "issue_headline": "Lease exceeding 1 year requires mandatory Sub-Registry registration",
                    "explanation": (
                        "Under Section 17(1)(d) of The Registration Act, 1908 and Section 107 of The Transfer of "
                        "Property Act, 1882, a lease of immovable property from year to year or for any term "
                        "exceeding one year must be made by a registered instrument. Under Section 49, an "
                        "unregistered deed does not affect the immovable property and cannot be received as "
                        "evidence of the lease terms."
                    ),
                    "commercial_impact": (
                        "Tenant or landlord cannot enforce tenure, rent escalation, or lock-in rights in court."
                    ),
                    "missing_information": "Confirm whether the parties intend Sub-Registry execution or an 11-month renewable structure.",
                    "negotiation_guidance": (
                        "Require registration at the jurisdictional Sub-Registry Office within 30 days of execution "
                        "with clear allocation of stamp duty and registration fees."
                    ),
                    "redline_mode": "PROTECTIVE_AMENDMENT",
                    "recommendation": (
                        "This Lease exceeding one (1) year shall be executed on appropriate ad valorem non-judicial "
                        "stamp paper and duly registered before the jurisdictional Sub-Registry Office pursuant to "
                        "Section 17 of The Registration Act, 1908, with registration costs borne as agreed herein."
                    ),
                    "fallback_position": "Limit initial fixed term to 11 months if registration is commercially deferred, with mutual renewal options.",
                    "is_compliant": False,
                })

        # 4. Property Bainanama 30-day registration (Registration Act s.17A)
        if domain == "PROPERTY_SALE_TRANSFER" and re.search(r"(?:baina|বায়না|earnest\s+money|contract\s+for\s+sale)", c_norm, re.IGNORECASE):
            if not re.search(r"(?:30\s*days|৩০\s*দিন|17a|১৭ক)", c_norm, re.IGNORECASE):
                findings.append({
                    "rule_tag": "DET_BAINA_17A",
                    "source_clause_number": cnum,
                    "clause_title": ctitle,
                    "page_number": page_num,
                    "clause_type": "REGISTRATION_STAMP",
                    "finding_category": "STATUTORY_VIOLATION",
                    "severity": "HIGH",
                    "priority": "MUST_FIX",
                    "confidence": "MEDIUM",
                    "statutory_status": "REGULATORY_NON_COMPLIANT",
                    "flagged_text": ctext[:320],
                    "violated_law": "The Registration Act, 1908, Section 17A",
                    "issue_headline": "Contract for sale (Bainanama) must be registered within 30 days under Section 17A",
                    "explanation": (
                        "Under Section 17A of The Registration Act, 1908 (inserted by the Registration (Amendment) "
                        "Act, 2004), every contract for sale of immovable property must be in writing and "
                        "presented for registration within thirty (30) days from execution; otherwise it is void "
                        "and unenforceable for specific performance."
                    ),
                    "commercial_impact": "Buyer risks losing specific-performance enforcement if the Bainanama remains unregistered.",
                    "missing_information": "Verify execution date and whether Sub-Registry presentation within 30 days is scheduled.",
                    "negotiation_guidance": "Insert an explicit covenant obligating both parties to register the Bainanama within 30 days.",
                    "redline_mode": "PROTECTIVE_AMENDMENT",
                    "recommendation": (
                        "Pursuant to Section 17A of The Registration Act, 1908, the Parties shall present this "
                        "Agreement for Sale (Bainanama) for registration before the competent Sub-Registrar within "
                        "thirty (30) days of execution."
                    ),
                    "fallback_position": "Condition release of earnest money beyond token booking amount upon Sub-Registry registration.",
                    "is_compliant": False,
                })

        # 5. Track Arbitration vs Exclusive Court Jurisdiction clauses
        if re.search(r"\b(?:arbitration|arbitrator|সালিস)\b", c_norm, re.IGNORECASE):
            arb_clauses.append(c)
        if re.search(r"\b(?:exclusive\s+jurisdiction|courts\s+of\s+dhaka|একচেটিয়া\s+এখতিয়ার)\b", c_norm, re.IGNORECASE):
            court_clauses.append(c)

    # Cross-clause check: Arbitration AND Exclusive Court Jurisdiction without reconciliation
    if arb_clauses and court_clauses:
        arb_nums = [str(x.get("source_clause_number")) for x in arb_clauses]
        court_nums = [str(x.get("source_clause_number")) for x in court_clauses]
        if arb_nums != court_nums:
            target_c = court_clauses[0]
            cnum = str(target_c.get("source_clause_number") or "").strip()
            findings.append({
                "rule_tag": "DET_CROSS_ARB_COURT",
                "source_clause_number": cnum,
                "clause_title": str(target_c.get("clause_title") or "Governing Law & Jurisdiction"),
                "page_number": target_c.get("page_number"),
                "clause_type": "DISPUTE",
                "finding_category": "DRAFTING_CONTRADICTION",
                "severity": "HIGH",
                "priority": "MUST_FIX",
                "confidence": "HIGH",
                "statutory_status": "COMMERCIAL_ISSUE",
                "flagged_text": str(target_c.get("clause_text") or "")[:350],
                "violated_law": "Arbitration Act, 2001, Section 10",
                "issue_headline": f"Jurisdiction conflict between Clause {arb_nums[0]} (Arbitration) and Clause {cnum} (Exclusive Courts)",
                "explanation": (
                    f"Clause {arb_nums[0]} mandates binding arbitration for all disputes, whereas Clause {cnum} "
                    "grants the courts of Dhaka 'exclusive jurisdiction over all disputes'. Without a carve-out "
                    "clarifying that court jurisdiction is limited to interim relief or award enforcement under "
                    "the Arbitration Act, 2001, a counterparty can raise jurisdictional objections to delay resolution."
                ),
                "commercial_impact": "Invites threshold Section 10 stay applications and parallel litigation delays before arbitration begins.",
                "missing_information": "",
                "negotiation_guidance": (
                    "Reconcile the Governing Law clause so Dhaka courts hold supervisory/interim-relief and "
                    "award-enforcement jurisdiction only, preserving mandatory arbitration for substantive disputes."
                ),
                "redline_mode": "MINIMAL_AMENDMENT",
                "recommendation": (
                    f"Subject to the arbitration provisions in Clause {arb_nums[0]}, this Agreement shall be "
                    "governed by the laws of Bangladesh, and the competent courts of Dhaka shall have exclusive "
                    "supervisory jurisdiction for interim relief and enforcement of arbitral awards under the "
                    "Arbitration Act, 2001."
                ),
                "fallback_position": f"Expressly state 'Subject to Clause {arb_nums[0]} (Dispute Resolution)' at the start of the Jurisdiction sentence.",
                "is_compliant": False,
            })

    # 6. Tax / TDS & VDS allocation omission for B2B service/supply/EPC agreements with monetary consideration
    has_money = bool(re.search(r"(?:BDT|TK|Taka|৳|টাকা|contract\s+value|fee|consideration)", norm_full, re.IGNORECASE))
    has_tax_clause = bool(re.search(r"\b(?:tds|vds|vat|withholding\s+tax|tax\s+deducted\s+at\s+source|আয়কর|ভ্যাট|উৎসে\s+কর)\b", norm_full, re.IGNORECASE))
    if has_money and not has_tax_clause and domain in ("TECH_SAAS_VENDOR", "PROCUREMENT_SUPPLY", "CONSTRUCTION_EPC", "GENERAL_COMMERCIAL"):
        payment_c = next(
            (c for c in clauses_ast if re.search(r"(?:payment|value|fee|consideration|মূল্য|পরিশোধ)", str(c.get("clause_title") or ""), re.IGNORECASE)),
            clauses_ast[0] if clauses_ast else None,
        )
        if payment_c:
            cnum = str(payment_c.get("source_clause_number") or "").strip()
            findings.append({
                "rule_tag": "DET_TAX_TDS_VDS_OMISSION",
                "source_clause_number": cnum,
                "clause_title": str(payment_c.get("clause_title") or "Payment Terms"),
                "page_number": payment_c.get("page_number"),
                "clause_type": "TAX_TDS_VDS",
                "finding_category": "MISSING_INFO",
                "severity": "MODERATE",
                "priority": "SHOULD_FIX",
                "confidence": "HIGH",
                "statutory_status": "COMMERCIAL_ISSUE",
                "flagged_text": str(payment_c.get("clause_text") or "")[:320],
                "violated_law": "Income Tax Act, 2023 & VAT and Supplementary Duty Act, 2012",
                "issue_headline": "Contract is silent on statutory TDS (withholding tax) and VAT/VDS allocation",
                "explanation": (
                    "The agreement specifies monetary consideration without stating whether quoted fees are "
                    "inclusive or exclusive of VAT (typically 15% or applicable service rate) and statutory "
                    "Tax Deducted at Source (TDS) under the Income Tax Act, 2023. In Bangladesh B2B services, "
                    "silence regularly triggers invoice withholding disputes."
                ),
                "commercial_impact": (
                    "Can create an unexpected 10%–25% net margin erosion or payment deadlock when the paying entity "
                    "deducts statutory TDS/VDS at source."
                ),
                "missing_information": "Confirm whether the agreed fee is exclusive of VAT and subject to standard statutory TDS deduction with tax challan.",
                "negotiation_guidance": (
                    "Clarify explicitly whether fees are exclusive of VAT and confirm that Client will deduct TDS "
                    "as required by law and furnish Treasury Challan / Mushak-6.3."
                ),
                "redline_mode": "PROTECTIVE_AMENDMENT",
                "recommendation": (
                    "All fees stated herein are exclusive of applicable VAT under the VAT and Supplementary Duty "
                    "Act, 2012, which shall be invoiced against valid Mushak-6.3. The Client shall deduct statutory "
                    "Tax Deducted at Source (TDS) under the Income Tax Act, 2023 and deliver the official Treasury "
                    "Challan within 15 business days of deduction."
                ),
                "fallback_position": "State fees are inclusive of TDS but exclusive of VAT payable upon Mushak-6.3 submission.",
                "is_compliant": False,
            })

    return findings
