"""
ContractMind - Sovereign Structural Clause Segmentation & AST Engine
Specialized for Bangladesh Commercial and Statutory Contracts (English & Bengali).

Features:
- Bilingual regex-based AST structural parser preserving original clause numbers and titles.
- Weighted, bilingual Contract Domain Classifier covering all major Bangladesh & commercial contract types.
- Bilingual Missing Mandatory Clause / Gap Detector per domain (no SaaS bias on general contracts).
- Bangladesh Stamp Duty (The Stamp Act, 1899) and Registration Act, 1908 Execution Advisory.
"""

import re
import logging
from typing import List, Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)

_BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


_BN_SCRIPT_RE = re.compile(r"[\u0980-\u09FF]")
_EN_ALPHA_RE = re.compile(r"[A-Za-z]")


def detect_document_language(text: str, fallback: str = "en") -> str:
    """
    Detects whether a contract document is predominantly written in Bengali (`bn`)
    or English (`en`) using Unicode script counts so audit output language always
    matches the uploaded contract's language rather than UI chrome toggles.
    """
    sample = (text or "")[:12000]
    bn_count = len(_BN_SCRIPT_RE.findall(sample))
    en_count = len(_EN_ALPHA_RE.findall(sample))
    total = bn_count + en_count
    if total < 20:
        return "bn" if str(fallback or "").lower().startswith("bn") else "en"
    if bn_count >= 40 and (bn_count / total >= 0.25 or bn_count > en_count):
        return "bn"
    return "en"


def _normalize_digits(text: str) -> str:
    return (text or "").translate(_BN_TO_EN_DIGITS)


def _contains_term(text: str, term: str) -> bool:
    """Checks whole-word/phrase match for both English and Bengali without substring false hits (e.g. 'uat' in 'fluctuate')."""
    if not text or not term:
        return False
    pattern = r"(?<!\w)" + re.escape(term.lower()) + r"(?!\w)"
    return re.search(pattern, text) is not None


# ──────────────────────────────────────────────────────────
# DOMAIN CHECKLISTS: MANDATORY PROTECTIVE CLAUSES (EN + BN)
# ──────────────────────────────────────────────────────────

DOMAIN_MANDATORY_PROVISIONS: Dict[str, List[Dict[str, Any]]] = {
    "TECH_SAAS_VENDOR": [
        {
            "provision_id": "IP_ASSIGNMENT",
            "title": "Intellectual Property Assignment & Work Made for Hire",
            "keywords": [
                "intellectual property", "ownership", "work made for hire",
                "assignment of copyright", "source code", "মেধাস্বত্ব", "সোর্স কোড", "কপিরাইট",
            ],
            "statutory_ref": "Copyright Act, 2023 / কপিরাইট আইন, ২০২৩",
            "risk_if_missing": "Client may not legally own custom software source code, creating copyright clouds and licensing exposure.",
            "severity": "HIGH",
        },
        {
            "provision_id": "DATA_BREACH_NOTICE",
            "title": "Data Security & Breach Incident Notification (72h)",
            "keywords": [
                "data security", "data privacy", "incident notification",
                "breach notification", "security measures", "data deletion",
                "তথ্য সুরক্ষা", "ডেটা নিরাপত্তা", "ডেটা ব্রিচ",
            ],
            "negations": [
                "no specific incident notification", "no incident notification",
                "without breach notice", "ব্রিচ নোটিশ ছাড়া",
            ],
            "statutory_ref": "Cyber Security Act, 2026 / সাইবার সুরক্ষা আইন, ২০২৬",
            "risk_if_missing": "Absence of mandatory security breach reporting timelines exposes client databases to regulatory liability.",
            "severity": "HIGH",
        },
        {
            "provision_id": "THIRD_PARTY_OSS_WARRANTY",
            "title": "Third-Party & Open Source Software (OSS) Licensing Warranty",
            "keywords": [
                "third-party software", "open source", "oss", "gpl",
                "third-party components", "proprietary methodologies", "ওপেন সোর্স",
            ],
            "negations": [
                "does not expressly establish ownership or licensing terms for third-party",
            ],
            "statutory_ref": "Copyright Act / Commercial Standard",
            "risk_if_missing": "Silence on OSS licenses may force disclosure of client proprietary business logic under viral copyleft licenses.",
            "severity": "MODERATE",
        },
        {
            "provision_id": "ADVANCE_PAYMENT_REFUND",
            "title": "Termination Refund for Unearned Advance Payments",
            "keywords": [
                "refund", "advance payment", "reimbursement", "unperformed services",
                "return of deposit", "অগ্রিম ফেরত", "টাকা ফেরত",
            ],
            "negations": [
                "no specific refund procedure", "no refund", "strictly non-refundable",
                "অফেরতযোগ্য", "ফেরত দেওয়া হবে না",
            ],
            "statutory_ref": "The Contract Act, 1872 (Sections 64, 65)",
            "risk_if_missing": "Service provider may retain unearned advance fees upon early termination or material breach.",
            "severity": "HIGH",
        },
        {
            "provision_id": "ACCEPTANCE_TESTING_CRITERIA",
            "title": "Objective Deliverable Acceptance & UAT Window",
            "keywords": [
                "acceptance testing", "uat", "testing period", "rejection notice",
                "acceptance criteria", "remedy period", "গ্রহণযোগ্যতা পরীক্ষা",
            ],
            "statutory_ref": "Commercial Standard / General Contract Principle",
            "risk_if_missing": "Deemed acceptance within an unreasonably brief period forces client to accept defective deliverables.",
            "severity": "MODERATE",
        },
        {
            "provision_id": "MUTUAL_IP_INDEMNIFICATION",
            "title": "Vendor Intellectual Property Infringement Indemnity",
            "keywords": [
                "indemnify", "indemnity", "hold harmless", "patent infringement",
                "copyright infringement", "ক্ষতিপূরণ দায়",
            ],
            "statutory_ref": "The Contract Act, 1872 (Section 124)",
            "risk_if_missing": "Client bears full liability if vendor-developed code infringes third-party patents or copyrights.",
            "severity": "HIGH",
        },
    ],
    "EMPLOYMENT_SERVICE": [
        {
            "provision_id": "STATUTORY_NOTICE_PERIOD",
            "title": "Statutory Termination Notice & Severance Pay",
            "keywords": [
                "notice period", "severance", "termination notice", "statutory pay",
                "compensation", "নোটিশ", "নোটিশ পিরিয়ড", "চাকরি অবসান", "ক্ষতিপূরণ",
            ],
            "negations": [
                "without prior notice", "without any severance", "zero statutory severance",
                "নোটিশ ছাড়া", "কোনো নোটিশ ব্যতীত",
            ],
            "statutory_ref": "Bangladesh Labour Act, 2006 / বাংলাদেশ শ্রম আইন, ২০০৬ (Sections 26, 27)",
            "risk_if_missing": "Termination without codified notice (120/60 days or wages in lieu) violates mandatory Bangladesh labour protections.",
            "severity": "HIGH",
        },
        {
            "provision_id": "PROVIDENT_FUND_GRATUITY",
            "title": "Provident Fund, Gratuity & Terminal Benefits",
            "keywords": [
                "gratuity", "provident fund", "pf", "terminal benefits", "separation pay",
                "গ্র্যাচুইটি", "প্রভিডেন্ট ফান্ড", "ভবিষ্যৎ তহবিল", "সার্ভিস বেনিফিট",
            ],
            "statutory_ref": "বাংলাদেশ শ্রম আইন, ২০০৬ (Sections 27, 28)",
            "risk_if_missing": "Failure to articulate statutory terminal benefits exposes enterprise to Labour Court litigation and penalties.",
            "severity": "MODERATE",
        },
        {
            "provision_id": "RESTRAINT_OF_TRADE_LIMITATION",
            "title": "Lawful Post-Employment Restraint Boundaries",
            "keywords": [
                "non-compete", "restraint of trade", "competing business", "post-employment",
                "restricts lawful future employment", "প্রতিযোগিতামূলক ব্যবসা", "অন্য চাকরিতে যোগদান",
            ],
            "statutory_ref": "The Contract Act, 1872 (Section 27)",
            "risk_if_missing": "Post-employment non-compete clauses are void ab initio in Bangladesh; covenant must be limited to trade secret confidentiality.",
            "severity": "HIGH",
        },
    ],
    "COMMERCIAL_LEASE": [
        {
            "provision_id": "SECURITY_DEPOSIT_RETURN",
            "title": "Security Deposit Adjustment & Return Timeline",
            "keywords": [
                "security deposit", "advance rent", "refund of deposit", "deduction from deposit",
                "সিকিউরিটি ডিপোজিট", "জামানত", "অগ্রিম ভাড়া", "অ্যাডভান্স",
            ],
            "negations": [
                "forfeit the entire security deposit", "non-refundable deposit",
                "জামানত ফেরত দেওয়া হবে না", "জামানত বাজেয়াপ্ত",
            ],
            "statutory_ref": "Premises Rent Control Act, 1991 / Transfer of Property Act, 1882",
            "risk_if_missing": "Landlord may withhold security deposit indefinitely without objective dilapidation claims.",
            "severity": "HIGH",
        },
        {
            "provision_id": "STAMP_DUTY_REGISTRATION",
            "title": "Mandatory Registration & Stamp Duty Formalities",
            "keywords": [
                "registration", "sub-registry", "stamp paper", "non-judicial stamp", "stamp duty",
                "রেজিস্ট্রেশন", "নিবন্ধন", "সাব-রেজিস্ট্রি", "নন-জুডিশিয়াল স্ট্যাম্প", "স্ট্যাম্প",
            ],
            "negations": [
                "shall not be registered", "plain a4 paper", "without registration",
                "রেজিস্ট্রেশন করা হবে না", "সাদা কাগজে",
            ],
            "statutory_ref": "The Registration Act, 1908 (Section 17) / The Stamp Act, 1899",
            "risk_if_missing": "Lease exceeding one year executed on plain paper without registration is inadmissible in evidence under Section 49.",
            "severity": "HIGH",
        },
    ],
    "NDA_CONFIDENTIALITY": [
        {
            "provision_id": "STANDARD_EXCLUSIONS",
            "title": "Standard Confidentiality Exclusions (Public Domain, Legal Compulsion)",
            "keywords": [
                "public domain", "prior knowledge", "court order", "required by law",
                "independently developed", "আদালতের নির্দেশ", "আইনগত বাধ্যবাধকতা", "উন্মুক্ত তথ্য",
            ],
            "negations": [
                "never disclose confidential information even if ordered by a competent court",
            ],
            "statutory_ref": "Commercial Standard / The Specific Relief Act, 1877",
            "risk_if_missing": "Absence of carve-outs creates strict liability if information is demanded by law enforcement or regulatory authorities.",
            "severity": "MODERATE",
        },
        {
            "provision_id": "REASONABLE_TERM_SUNSET",
            "title": "Defined Confidentiality Expiration Period (2-5 Years)",
            "keywords": [
                "survival", "sunset", "years after termination", "duration of confidentiality",
                "survive for", "মেয়াদ", "বছর পর্যন্ত বলবৎ",
            ],
            "statutory_ref": "The Contract Act, 1872 (Section 27)",
            "risk_if_missing": "Perpetual confidentiality on ordinary business info may be challenged as an unreasonable restraint of trade.",
            "severity": "MODERATE",
        },
    ],
    "PROPERTY_SALE_TRANSFER": [
        {
            "provision_id": "TITLE_ENCUMBRANCE_WARRANTY",
            "title": "Clear Title & No-Encumbrance Warranty (Chain of Title)",
            "keywords": [
                "title", "encumbrance", "mutation", "khatian", "cs", "rs", "bs",
                "মালিকানা", "নামজারি", "খতিয়ান", "দাগ", "দায়মুক্ত", "নিস্কণ্টক",
            ],
            "statutory_ref": "The Transfer of Property Act, 1882 (Section 55)",
            "risk_if_missing": "Buyer lacks express seller warranty of marketable title and freedom from prior mortgages or litigation.",
            "severity": "HIGH",
        },
        {
            "provision_id": "REGISTRATION_POSSESSION_TIMELINE",
            "title": "Deed Registration Deadline & Vacant Possession",
            "keywords": [
                "registration", "sub-registry", "possession", "handover",
                "রেজিস্ট্রেশন", "সাব-কবলা", "সাফ কবলা", "দখল হস্তান্তর", "দলিল সম্পাদন",
            ],
            "statutory_ref": "The Registration Act, 1908 (Section 17) / The Specific Relief Act, 1877",
            "risk_if_missing": "Unclear registration timeline or earnest money forfeiture rules invite specific-performance disputes.",
            "severity": "HIGH",
        },
    ],
    "PARTNERSHIP_JV": [
        {
            "provision_id": "PROFIT_LOSS_CAPITAL_RATIO",
            "title": "Capital Contribution & Profit/Loss Sharing Ratio",
            "keywords": [
                "profit", "loss", "capital contribution", "equity", "shareholding",
                "মূলধন", "লাভ", "ক্ষতি", "লভ্যাংশ", "অংশ",
            ],
            "statutory_ref": "The Partnership Act, 1932 (Section 13)",
            "risk_if_missing": "Ambiguous profit/loss and capital withdrawal rules trigger deadlock under the Partnership Act, 1932.",
            "severity": "HIGH",
        },
        {
            "provision_id": "EXIT_DISSOLUTION_ARBITRATION",
            "title": "Partner Exit, Valuation & Dispute Resolution Mechanism",
            "keywords": [
                "dissolution", "exit", "buyout", "arbitration", "dispute",
                "বিলুপ্তি", "অবসান", "সালিস", "বিরোধ নিষ্পত্তি",
            ],
            "statutory_ref": "The Partnership Act, 1932 / সালিস আইন, ২০০১",
            "risk_if_missing": "Absence of buyout and arbitration terms forces costly court-supervised dissolution.",
            "severity": "HIGH",
        },
    ],
    "LOAN_FINANCING": [
        {
            "provision_id": "REPAYMENT_INTEREST_DISCLOSURE",
            "title": "Principal, Interest Rate & Repayment Schedule Clarity",
            "keywords": [
                "principal", "interest", "installment", "repayment schedule",
                "আসল", "মুনাফা", "সুদ", "কিস্তি", "পরিশোধ",
            ],
            "statutory_ref": "The Contract Act, 1872 (Section 74) / Negotiable Instruments Act, 1881",
            "risk_if_missing": "Unclear default interest or compounding penalty terms risk judicial reduction under Section 74.",
            "severity": "HIGH",
        },
        {
            "provision_id": "DEFAULT_CURE_COLLATERAL",
            "title": "Event of Default Notice, Cure Period & Collateral Release",
            "keywords": [
                "default", "cure period", "collateral", "mortgage", "release",
                "খেলাপি", "নোটিশ", "জামানত", "বন্ধক", "দায়মুক্তি",
            ],
            "statutory_ref": "The Transfer of Property Act, 1882 / Artha Rin Adalat Ain, 2003",
            "risk_if_missing": "Immediate acceleration without cure period or collateral discharge clause creates severe borrower/lender exposure.",
            "severity": "MODERATE",
        },
    ],
    "CONSTRUCTION_EPC": [
        {
            "provision_id": "DEFECT_LIABILITY_RETENTION",
            "title": "Defect Liability Period & Quality Inspection Milestones",
            "keywords": [
                "defect liability", "retention", "completion certificate", "boq", "specifications",
                "ত্রুটি সংশোধন", "মান নিয়ন্ত্রণ", "নির্মাণ", "নকশা",
            ],
            "statutory_ref": "The Contract Act, 1872 (Sections 73, 74)",
            "risk_if_missing": "Lack of defect liability period leaves employer unprotected against structural defects post-handover.",
            "severity": "HIGH",
        },
        {
            "provision_id": "DELAY_LD_FORCE_MAJEURE",
            "title": "Milestone Extension, Force Majeure & Cap on Liquidated Damages",
            "keywords": [
                "liquidated damages", "force majeure", "extension of time", "delay",
                "দৈবদুর্বিপাক", "বিলম্ব", "সময় বৃদ্ধি",
            ],
            "statutory_ref": "The Contract Act, 1872 (Sections 56, 74)",
            "risk_if_missing": "Uncapped delay penalties or vague Force Majeure terms invite Section 74 disputes.",
            "severity": "MODERATE",
        },
    ],
    "PROCUREMENT_SUPPLY": [
        {
            "provision_id": "INSPECTION_REJECTION_REFUND",
            "title": "Goods Inspection Window, Rejection & Advance Refund",
            "keywords": [
                "inspect", "inspection", "rejection", "defective goods", "refund",
                "পরীক্ষা", "ত্রুটিপূর্ণ পণ্য", "ফেরত", "অগ্রিম",
            ],
            "statutory_ref": "The Sale of Goods Act, 1930 / The Contract Act, 1872 (Section 65)",
            "risk_if_missing": "Absence of objective inspection timelines allows arbitrary rejection or non-refund of advance payments.",
            "severity": "HIGH",
        },
        {
            "provision_id": "DELIVERY_DISPUTE_RESOLUTION",
            "title": "Delivery Terms, Force Majeure & Dispute Resolution",
            "keywords": [
                "arbitration", "dispute", "force majeure", "governing law",
                "সালিস", "বিরোধ নিষ্পত্তি", "দৈবদুর্বিপাক", "প্রযোজ্য আইন",
            ],
            "statutory_ref": "সালিস আইন, ২০০১ / The Contract Act, 1872",
            "risk_if_missing": "Missing dispute forum or Force Majeure boundaries prolongs commercial supply litigation.",
            "severity": "MODERATE",
        },
    ],
    "GENERAL_COMMERCIAL": [
        {
            "provision_id": "TERMINATION_RESTORATION",
            "title": "Termination Notice & Restoration of Unearned Advances",
            "keywords": [
                "termination", "notice", "refund", "cancel", "rescind",
                "চুক্তি বাতিল", "অবসান", "নোটিশ", "ফেরত",
            ],
            "negations": ["no refund", "non-refundable", "অফেরতযোগ্য"],
            "statutory_ref": "The Contract Act, 1872 (Sections 64, 65)",
            "risk_if_missing": "Unclear termination and advance-refund obligations risk unjust retention upon early exit.",
            "severity": "HIGH",
        },
        {
            "provision_id": "DISPUTE_RESOLUTION_FORUM",
            "title": "Governing Law & Lawful Dispute Resolution Forum",
            "keywords": [
                "governing law", "jurisdiction", "arbitration", "dispute", "court",
                "আদালত", "সালিস", "বিরোধ নিষ্পত্তি", "এখতিয়ার", "প্রযোজ্য আইন",
            ],
            "statutory_ref": "The Contract Act, 1872 (Section 28) / সালিস আইন, ২০০১",
            "risk_if_missing": "Absence of clear Bangladesh governing law and lawful arbitration/court forum creates jurisdictional ambiguity.",
            "severity": "MODERATE",
        },
    ],
}


# ──────────────────────────────────────────────────────────
# CLAUSE SPLITTER & AST PARSER (ENGLISH + BENGALI)
# ──────────────────────────────────────────────────────────

# Matches headers like:
#   "### CLAUSE 4: PAYMENT TERMS", "Clause 4. Payment", "Article IV - Indemnity",
#   "1. DEFINITIONS", "1) Definitions", "১। পক্ষসমূহ", "ধারা ৪: চুক্তি মূল্য", "অনুচ্ছেদ ২ - ..."
_EXPLICIT_HEADER_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?"
    r"(?:(?:Clause|Section|Article|Schedule|Part|ধারা|উপধারা|অনুচ্ছেদ|দফা|শর্ত|শর্তাবলি)\s*(?:নং|নম্বর)?\s*([0-9০-৯]{1,3}(?:\.[0-9০-৯]{1,2})?|[IVXLCDM]+)|([0-9০-৯]{1,3}(?:ম|য়|য়|র্থ|ষ্ঠ|তম)?)\s*(?:দফা|ধারা|শর্ত|অনুচ্ছেদ))\s*[\.\:\-\)\।]?\s*(.*)$",
    re.IGNORECASE,
)

# Matches bare numbered headers like "1. PARTIES", "12) GOVERNING LAW", "১। পরিচয়", "২. শর্তাবলি"
_NUMBERED_HEADER_RE = re.compile(
    r"^\s*([0-9০-৯]{1,3}|[IVXLCDM]+)\s*[\.\)\।]\s+(.+)$"
)

# Matches document reference / page number footers that must not be treated as clause text
_FOOTER_NOISE_RE = re.compile(
    r"^\s*(?:দলিল\s*রেফারেন্স|Deed\s*Ref|পৃষ্ঠা\s*[০-৯0-9]+|Page\s*\d+)[\s\S]*$",
    re.IGNORECASE
)

# Matches Word auto-numbered headings that duplicate the section number as a prefix,
# e.g. "1.1 1. PARTIES TO THE AGREEMENT", "1.13 13. SIGNATURES".
# Groups 1-2 = auto-number prefix ("1.1"), group 3 = the real section number,
# group 4 = heading title. Body lines like "2.1 The Service Provider shall ..." never
# match because the second token must be a bare number and it must equal the prefix tail.
_AUTONUM_HEADER_RE = re.compile(
    r"^\s*([0-9০-৯]{1,3})\s*[\.\)]\s*([0-9০-৯]{1,3})\s+([0-9০-৯]{1,3})\s*[\.\)\।\-]?\s+(.+)$"
)


def _split_inline_title_and_body(rest: str) -> Tuple[str, str]:
    """Splits 'TITLE: body...' or 'Title. Long body...' into (title, full_rest)."""
    clean = rest.strip()
    if not clean:
        return "", ""
    # If short standalone heading line, keep whole line as title
    if len(clean) <= 85 and not re.search(r"[\.\।]\s+\S{20,}", clean):
        return clean.rstrip(":.-। "), ""
    # Try splitting inline title before first ':', '.', '।', or '—'
    m = re.match(r"^([^:\.\।\—]{2,70}?)\s*[:\.\।\—]\s+(.+)$", clean)
    if m:
        return m.group(1).strip(), clean
    words = clean.split()
    return " ".join(words[:6]).rstrip(":.,-। "), clean


_PAGE_MARKER_RE = re.compile(r"^\[\[PAGE:(\d+)\]\]$")


def strip_page_markers(text: str) -> str:
    """Removes internal [[PAGE:N]] ingestion markers from contract text."""
    if not text:
        return ""
    return re.sub(r"(?m)^\[\[PAGE:\d+\]\]\s*\n?", "", text).strip()


def extract_clauses_from_text(raw_text: str) -> List[Dict[str, Any]]:
    """
    Splits contract text into distinct structured clauses preserving original
    numbering, headings, and source page numbers. Supports English and Bengali legal drafting formats.
    """
    if not raw_text or not raw_text.strip():
        return []

    lines = raw_text.splitlines()
    clauses: List[Dict[str, Any]] = []

    current_page: Optional[int] = None
    clause_page: Optional[int] = None
    current_number: Optional[str] = None
    current_title: Optional[str] = None
    current_lines: List[str] = []

    def _flush_current() -> None:
        if current_number is not None and current_lines:
            body = "\n".join(current_lines).strip()
            if body:
                clauses.append({
                    "source_clause_number": _normalize_digits(current_number),
                    "clause_title": current_title or f"Clause {_normalize_digits(current_number)}",
                    "clause_text": body,
                    "page_number": clause_page,
                })

    for line in lines:
        stripped = line.strip()
        page_m = _PAGE_MARKER_RE.match(stripped)
        if page_m:
            current_page = int(page_m.group(1))
            continue

        if not stripped:
            if current_lines:
                current_lines.append("")
            continue

        # Ignore page footers, deed reference stamps, and page counters
        if _FOOTER_NOISE_RE.match(stripped):
            continue

        header_match = _EXPLICIT_HEADER_RE.match(stripped)
        autonum_match = None if header_match else _AUTONUM_HEADER_RE.match(stripped)
        num_match = None if (header_match or autonum_match) else _NUMBERED_HEADER_RE.match(stripped)

        # Avoid treating sub-clauses like "1.1 ..." inside an existing clause unless no explicit headers exist,
        # and avoid matching dates/years like "2026." as a clause number.
        is_new_clause = False
        num_token = ""
        rest_text = ""

        if header_match:
            num_token = (header_match.group(1) or header_match.group(2) or "").strip()
            rest_text = (header_match.group(3) or "").strip()
            # Top-level clause if no dot, or if top-level hasn't started yet
            if "." not in _normalize_digits(num_token) or current_number is None:
                is_new_clause = True
        elif autonum_match:
            # Word auto-numbered heading, e.g. "1.1 1. PARTIES TO THE AGREEMENT".
            # Only accept when the real section number equals the auto-number prefix tail
            # (prevents false positives on body lines like "3.2 30% upon completion").
            prefix_num = autonum_match.group(1).strip()
            prefix_tail = autonum_match.group(2).strip()
            real_num = autonum_match.group(3).strip()
            rest_candidate = autonum_match.group(4).strip()
            if (
                _normalize_digits(prefix_tail) == _normalize_digits(real_num)
                and len(rest_candidate) >= 2
            ):
                is_new_clause = True
                num_token = real_num
                rest_text = rest_candidate
        elif num_match:
            candidate_num = num_match.group(1).strip()
            norm_num = _normalize_digits(candidate_num)
            rest_candidate = num_match.group(2).strip()
            # Reject 4-digit years or single lowercase roman 'i.' sub-bullets inside an active clause
            is_reasonable_num = (
                (norm_num.isdigit() and 1 <= int(norm_num) <= 200)
                or (candidate_num.isupper() and len(candidate_num) <= 5)
            )
            if is_reasonable_num and len(rest_candidate) >= 2:
                is_new_clause = True
                num_token = candidate_num
                rest_text = rest_candidate

        if is_new_clause:
            _flush_current()
            title_part, _ = _split_inline_title_and_body(rest_text)
            current_number = num_token
            current_title = title_part or f"Clause {_normalize_digits(num_token)}"
            clause_page = current_page
            current_lines = [stripped]
        else:
            current_lines.append(line)

    _flush_current()

    # Fallback: If regex matched fewer than 2 clauses, try blank-line paragraph splitting
    if len(clauses) < 2:
        clean_raw = strip_page_markers(raw_text)
        paragraphs = re.split(r"\n\s*\n+", clean_raw)
        fallback_clauses: List[Dict[str, Any]] = []
        for idx, p in enumerate(paragraphs, start=1):
            p_strip = p.strip()
            if not p_strip or len(p_strip) < 25:
                continue
            first_line = p_strip.splitlines()[0].strip()[:70]
            fallback_clauses.append({
                "source_clause_number": str(idx),
                "clause_title": first_line,
                "clause_text": p_strip,
                "page_number": current_page,
            })
        if len(fallback_clauses) > len(clauses):
            return fallback_clauses

    return clauses


# ──────────────────────────────────────────────────────────
# WEIGHTED BILINGUAL CONTRACT DOMAIN CLASSIFIER
# ──────────────────────────────────────────────────────────

_DOMAIN_SIGNALS: Dict[str, Dict[str, Any]] = {
    "TECH_SAAS_VENDOR": {
        "name": "Technology / SaaS & Software Services Agreement",
        "title_keywords": [
            "saas", "software development", "software services", "cloud services", "api integration",
            "সফটওয়্যার", "ওয়েবসাইট", "অ্যাপ", "আইটি সেবা",
        ],
        "body_keywords": [
            "software development", "software", "saas", "source code", "platform data",
            "api integration", "cloud-based", "deliverable", "deliverables", "uat",
            "acceptance testing", "sub-processor", "sub-processors", "open source", "open-source", "gpl",
            "সোর্স কোড", "সফটওয়্যার", "ডেটা নিরাপত্তা", "সার্ভার",
        ],
    },
    "EMPLOYMENT_SERVICE": {
        "name": "Employment & Professional Services Agreement",
        "title_keywords": [
            "employment agreement", "employment offer", "appointment letter", "offer letter", "service bond",
            "নিয়োগপত্র", "চাকরির চুক্তি", "কর্মসংস্থান চুক্তি",
        ],
        "body_keywords": [
            "employment agreement", "appointment letter", "probation period", "gratuity",
            "provident fund", "salary per month", "gross monthly salary", "salary", "resignation", "resign",
            "labour act", "earned leave", "sick leave", "casual leave", "severance", "employee", "employer",
            "বেতন", "নিয়োগ", "কর্মচারী", "কর্মী", "চাকরি", "ছুটি", "গ্র্যাচুইটি", "প্রভিডেন্ট ফান্ড", "শ্রম আইন",
        ],
    },
    "COMMERCIAL_LEASE": {
        "name": "Commercial Real Estate & Premises Lease",
        "title_keywords": [
            "lease agreement", "tenancy agreement", "rental agreement", "rent agreement",
            "ভাড়া চুক্তি", "বাড়ি ভাড়া", "দোকান ভাড়া", "ফ্ল্যাট ভাড়া", "ইজারা চুক্তি",
        ],
        "body_keywords": [
            "lease agreement", "lease", "tenancy", "premises rent", "landlord", "tenant",
            "security deposit", "monthly rent", "rent", "vacant handover", "sub-registry",
            "ভাড়াটিয়া", "বাড়িওয়ালা", "মালিক", "মাসিক ভাড়া", "জামানত", "অগ্রিম ভাড়া", "ইজারা",
        ],
    },
    "NDA_CONFIDENTIALITY": {
        "name": "Non-Disclosure & Confidentiality Agreement",
        "title_keywords": [
            "non-disclosure", "nda", "confidentiality agreement",
            "গোপনীয়তা চুক্তি", "নন-ডিসক্লোজার",
        ],
        "body_keywords": [
            "non-disclosure", "confidentiality agreement", "receiving party",
            "disclosing party", "trade secret", "confidential information", "unaided memory",
            "গোপনীয় তথ্য", "প্রকাশকারী পক্ষ", "গ্রহণকারী পক্ষ", "বাণিজ্যিক গোপনীয়তা",
        ],
    },
    "PROPERTY_SALE_TRANSFER": {
        "name": "Property Sale, Bainanama & Land Transfer Deed",
        "title_keywords": [
            "sale deed", "bainanama", "agreement for sale", "conveyance",
            "বায়নাপত্র", "বায়নানামা", "সাফ কবলা", "বিক্রয় চুক্তি", "জমি ক্রয়", "হেবা",
        ],
        "body_keywords": [
            "earnest money", "sale consideration", "chain of title", "immovable property",
            "mouza", "khatian", "dag no", "বায়না", "মৌজা", "খতিয়ান", "দাগ", "কাঠা", "শতাংশ",
            "বিক্রয় মূল্য", "নামজারি", "সাব-কবলা",
        ],
    },
    "PARTNERSHIP_JV": {
        "name": "Partnership & Joint Venture Agreement",
        "title_keywords": [
            "partnership", "joint venture", "consortium agreement", "shareholders agreement",
            "অংশীদারি চুক্তি", "যৌথ ব্যবসা", "পার্টনারশিপ",
        ],
        "body_keywords": [
            "partnership act", "profit and loss", "capital contribution", "joint venture",
            "managing partner", "dissolution of partnership",
            "অংশীদার", "লভ্যাংশ", "মূলধন", "যৌথ মূলধন", "অংশীদারি আইন",
        ],
    },
    "LOAN_FINANCING": {
        "name": "Loan, Credit Facility & Mortgage Agreement",
        "title_keywords": [
            "loan agreement", "facility agreement", "mortgage deed", "promissory note",
            "ঋণ চুক্তি", "বন্ধকী চুক্তি", "কর্জ চুক্তি",
        ],
        "body_keywords": [
            "borrower", "lender", "principal amount", "interest rate", "collateral",
            "mortgage", "repayment schedule", "promissory",
            "ঋণগ্রহীতা", "ঋণদাতা", "আসল টাকা", "কিস্তি", "বন্ধক", "জামানত",
        ],
    },
    "CONSTRUCTION_EPC": {
        "name": "Construction, Civil Works & EPC Contract",
        "title_keywords": [
            "construction", "epc contract", "civil works", "building contract",
            "নির্মাণ চুক্তি", "ঠিকাদারি চুক্তি",
        ],
        "body_keywords": [
            "contractor", "defect liability", "bill of quantities", "boq", "site handover",
            "architect", "retention money", "ঠিকাদার", "নির্মাণ কাজ", "ভবন নির্মাণ", "নকশা",
        ],
    },
    "PROCUREMENT_SUPPLY": {
        "name": "Procurement & Commercial Supply Agreement",
        "title_keywords": [
            "procurement", "supply agreement", "purchase order", "distribution agreement",
            "সরবরাহ চুক্তি", "ক্রয় চুক্তি", "পরিবেশক চুক্তি",
        ],
        "body_keywords": [
            "procurement", "purchase order", "supply agreement", "bill of lading",
            "delivery of goods", "supplier", "buyer", "defective goods",
            "পণ্য সরবরাহ", "সরবরাহকারী", "ক্রেতা", "মালামাল", "ডেলিভারি",
        ],
    },
}


def classify_contract_domain(text: str) -> Dict[str, Any]:
    """
    Classifies any English or Bengali contract using weighted title + body scoring,
    preventing single stray keywords from misclassifying the entire contract.
    """
    lower = (text or "").lower()
    # Inspect the title/preamble (first 2 lines or 180 chars) for strong title signal
    first_lines = "\n".join(lower.splitlines()[:2])
    header_slice = first_lines[:200]

    best_domain = "GENERAL_COMMERCIAL"
    best_name = "General Commercial Contract"
    best_score = 0

    for domain_key, cfg in _DOMAIN_SIGNALS.items():
        score = 0
        for kw in cfg["title_keywords"]:
            if _contains_term(header_slice, kw):
                score += 5
            elif _contains_term(lower, kw):
                score += 1
        for kw in cfg["body_keywords"]:
            if _contains_term(lower, kw):
                score += 1
        if score > best_score:
            best_score = score
            best_domain = domain_key
            best_name = cfg["name"]

    # Require at least 2 signals (or a title match) so one generic word doesn't override GENERAL_COMMERCIAL
    if best_score < 2:
        best_domain = "GENERAL_COMMERCIAL"
        best_name = "General Commercial Contract"

    # Bilingual party extraction
    doc_lang = detect_document_language(text)
    if doc_lang == "bn":
        _DOMAIN_NAMES_BN = {
            "TECH_SAAS_VENDOR": "সফটওয়্যার, SaaS ও আইটি সেবা চুক্তি",
            "EMPLOYMENT_SERVICE": "নিয়োগ ও পেশাগত সেবা চুক্তি",
            "COMMERCIAL_LEASE": "বাণিজ্যিক ও বাসস্থান ভাড়া/ইজারা চুক্তি",
            "NDA_CONFIDENTIALITY": "গোপনীয়তা ও নন-ডিসক্লোজার চুক্তি (NDA)",
            "PROPERTY_SALE_TRANSFER": "স্থাবর সম্পত্তি বিক্রয় ও বায়নানামা চুক্তি",
            "PARTNERSHIP_JV": "অংশীদারি ও যৌথ ব্যবসা চুক্তি",
            "LOAN_FINANCING": "ঋণ ও বন্ধকী চুক্তি",
            "CONSTRUCTION_EPC": "নির্মাণ ও ঠিকাদারি (EPC) চুক্তি",
            "PROCUREMENT_SUPPLY": "পণ্য সরবরাহ ও ক্রয় চুক্তি",
            "GENERAL_COMMERCIAL": "সাধারণ বাণিজ্যিক চুক্তি",
        }
        best_name = _DOMAIN_NAMES_BN.get(best_domain, best_name)
    party_a = "প্রথম পক্ষ / বিক্রেতা" if doc_lang == "bn" else "Client / First Party"
    party_b = "দ্বিতীয় পক্ষ / ক্রেতা" if doc_lang == "bn" else "Service Provider / Second Party"

    # Bengali PDFs frequently store য় decomposed (য + nukta U+09AF U+09BC) while
    # our patterns use the precomposed form (U+09DF) — normalize before matching.
    party_search_text = ((text or "").replace("\u09af\u09bc", "\u09df"))[:2800]

    _VERB_NOISE_RE = re.compile(
        r"(?:\b(?:shall|will|agrees?|must|may|hereby|undertakes?|warrants?|pays?|performs?)\b|"
        r"করবেন|করিবেন|থাকবেন|থাকিবেন|হইবে|হবে|দিবেন|পাবেন|নিম্নলিখিত|জানান|বলেন)",
        re.IGNORECASE,
    )

    def _clean_party_val(raw_val: str) -> Optional[str]:
        val = re.sub(r"\s+", " ", (raw_val or "")).strip().rstrip(".,;:|।:- ")
        if not val or len(val) < 3 or len(val) > 85:
            return None
        if val.lower() in _ROLE_WORDS or val in _ROLE_WORDS:
            return None
        if _VERB_NOISE_RE.search(val):
            return None
        return val

    def _extract_party(label_pattern: str, fallback: str) -> str:
        """
        Resolves a party label in the header/preamble to its legal entity name.
        Ignores body sentences containing role words followed by obligations/verbs.
        """
        for m in re.finditer(label_pattern, party_search_text, re.IGNORECASE):
            # 1. Inline value after explicit separator ("Party A: Nexora Ltd." / "বিক্রেতা: মোঃ করিম")
            inline = (m.group(1) or "").strip() if m.lastindex else ""

            # 2. Look ahead a few lines for entity/name declaration
            lookahead = party_search_text[m.end(): m.end() + 350]
            company_m = re.search(
                r"(?:Company\s*Name|Company|Organization|Organisation|Entity|প্রতিষ্ঠান)\s*[:\-]\s*([^\n\r,;।]+)",
                lookahead,
                re.IGNORECASE,
            )
            if company_m:
                cleaned = _clean_party_val(company_m.group(1))
                if cleaned:
                    return cleaned

            suffix_m = re.search(
                r"([^\n\r,;।]{3,80}?\s(?:ltd|limited|llc|inc|plc|pvt|corporation|company)\b\.?)",
                lookahead,
                re.IGNORECASE,
            )
            if suffix_m:
                cleaned = _clean_party_val(suffix_m.group(1))
                if cleaned:
                    return cleaned

            # 2b. Bengali deeds: the party's legal name sits on the next "নাম: ..." line
            name_m = re.search(r"নাম\s*[:\-]\s*([^\n\r,;।]+)", lookahead)
            if name_m:
                cleaned = _clean_party_val(name_m.group(1))
                if cleaned:
                    return cleaned

            # 3. Valid inline capture
            cleaned_inline = _clean_party_val(inline)
            if cleaned_inline:
                return cleaned_inline
        return fallback

    _ROLE_WORDS = {
        "client", "vendor", "service provider", "employer", "employee",
        "buyer", "seller", "landlord", "tenant", "lender", "borrower",
        "first party", "second party", "party a", "party b",
        "বিক্রেতা", "ক্রেতা", "ভাড়াটিয়া", "বাড়িওয়ালা", "মালিক", "নিয়োগকর্তা",
        "কর্মচারী", "ঋণদাতা", "ঋণগ্রহীতা", "ঠিকাদার", "প্রথম পক্ষ", "দ্বিতীয় পক্ষ",
    }

    party_a = _extract_party(
        r"(?:^|[\n\r,;।])\s*(?:Party\s*A|First\s*Party|Client|Employer|Landlord|Disclosing\s*Party|Seller|Lender|"
        r"প্রথম\s*পক্ষ|১ম\s*পক্ষ|মালিক|নিয়োগকর্তা|বিক্রেতা|ঋণদাতা)"
        r"\s*[:\—\-]\s*([^\n\r,;।]*)",
        party_a,
    )

    party_b = _extract_party(
        r"(?:^|[\n\r,;।])\s*(?:Party\s*B|Second\s*Party|Service\s*Provider|Vendor|Employee|Tenant|Receiving\s*Party|Buyer|Borrower|"
        r"দ্বিতীয়\s*পক্ষ|২য়\s*পক্ষ|ভাড়াটিয়া|কর্মচারী|(?<!বি)ক্রেতা|ঠিকাদার|ঋণগ্রহীতা)"
        r"\s*[:\—\-]\s*([^\n\r,;।]*)",
        party_b,
    )

    return {
        "domain": best_domain,
        "domain_name": best_name,
        "party_a": party_a,
        "party_b": party_b,
    }


# ──────────────────────────────────────────────────────────
# MISSING PROVISIONS DETECTOR (BILINGUAL, NO SAAS BIAS)
# ──────────────────────────────────────────────────────────

# Playbook category → keywords indicating the contract actually contains a
# provision of that category. If an enterprise playbook has a rule in a category
# but the contract has NO provision touching that category at all, the playbook
# requirement cannot be satisfied and must surface as a missing provision.
PLAYBOOK_CATEGORY_PROVISION_KEYWORDS: Dict[str, List[str]] = {
    "Liability": ["liability", "indemnity", "indemnification", "ক্ষতিপূরণ", "দায়"],
    "Payment": ["payment", "invoice", "payment terms", "পেমেন্ট", "মূল্যপরিশোধ"],
    "Termination": ["termination", "terminate", "চুক্তি বাতিল", "সমাপ্তি"],
    "Governing Law": ["governing law", "jurisdiction", "applicable law", "প্রযোজ্য আইন", "এখতিয়ার"],
    "Confidentiality": ["confidential", "non-disclosure", "nda", "গোপনীয়তা"],
}


_PROVISION_DRAFTS: Dict[str, str] = {
    "IP_ASSIGNMENT": (
        "All custom deliverables, source code, documentation, and work product created specifically for the Client "
        "under this Agreement shall vest exclusively in the Client upon milestone payment, and the Service Provider "
        "hereby irrevocably assigns all right, title, and copyright therein pursuant to the Copyright Act, 2023."
    ),
    "DATA_BREACH_NOTICE": (
        "The Service Provider shall notify the Client in writing within twenty-four (24) hours of discovering any "
        "actual or reasonably suspected unauthorized access, disclosure, or security incident affecting Client data, "
        "and shall fully cooperate in statutory remediation and notification."
    ),
    "THIRD_PARTY_OSS_WARRANTY": (
        "The Service Provider warrants that no third-party or open-source software subject to copyleft licensing "
        "obligations (such as GPL/AGPL) shall be incorporated into the deliverables without the Client's prior "
        "written approval and complete bill-of-materials disclosure."
    ),
    "ADVANCE_PAYMENT_REFUND": (
        "Upon termination or rescission prior to completion, the Service Provider shall refund within fifteen (15) "
        "business days all unearned advance payments corresponding to unperformed milestones or rejected deliverables, "
        "in accordance with Sections 64 and 65 of The Contract Act, 1872."
    ),
    "ACCEPTANCE_TESTING_CRITERIA": (
        "Each deliverable shall undergo an objective User Acceptance Testing (UAT) period of fifteen (15) business days "
        "against agreed written specifications. Deliverables shall not be deemed accepted until formal written sign-off "
        "or failure to raise documented defects within the UAT window."
    ),
    "MUTUAL_IP_INDEMNIFICATION": (
        "The Service Provider shall indemnify and hold harmless the Client against any third-party claims, damages, "
        "and reasonable legal costs alleging that the deliverables infringe any copyright, patent, or trade secret."
    ),
    "STATUTORY_NOTICE_PERIOD": (
        "Termination of employment shall strictly adhere to written notice periods and statutory separation/service "
        "benefits prescribed under Sections 26 and 27 of the Bangladesh Labour Act, 2006 (or agreed contractual notice "
        "if the Employee is engaged in a bona fide managerial/administrative capacity)."
    ),
    "PROVIDENT_FUND_GRATUITY": (
        "Eligible employees shall receive statutory terminal benefits, gratuity, and contributory provident fund "
        "entitlements in accordance with the Bangladesh Labour Act, 2006 and applicable company service rules."
    ),
    "RESTRAINT_OF_TRADE_LIMITATION": (
        "Post-employment covenants shall be strictly limited to non-disclosure of proprietary trade secrets and "
        "confidential business data, without imposing any unlawful restraint on trade or profession void under "
        "Section 27 of The Contract Act, 1872."
    ),
    "SECURITY_DEPOSIT_RETURN": (
        "The Landlord shall refund the Security Deposit in full within thirty (30) days of vacant handover of the "
        "premises, subject only to itemized, mutually verified deductions for unpaid utility bills or physical damage "
        "beyond normal wear and tear."
    ),
    "STAMP_DUTY_REGISTRATION": (
        "This instrument shall be executed on appropriate non-judicial stamp paper under The Stamp Act, 1899 and, "
        "where required by Section 17 of The Registration Act, 1908, duly registered before the jurisdictional "
        "Sub-Registry Office."
    ),
    "STANDARD_EXCLUSIONS": (
        "Confidential Information shall exclude information that enters the public domain without breach, was lawfully "
        "known prior to disclosure, is independently developed, or is required to be disclosed by court order or law."
    ),
    "REASONABLE_TERM_SUNSET": (
        "Confidentiality obligations hereunder shall remain binding for a period of three (3) years following "
        "expiration or termination of this Agreement (and indefinitely only with respect to protected trade secrets)."
    ),
    "TERMINATION_RESTORATION": (
        "Either party may terminate for uncured material breach following fifteen (15) days' written cure notice, "
        "whereupon unearned advances for unperformed services shall be refunded within fifteen (15) business days."
    ),
    "DISPUTE_RESOLUTION_FORUM": (
        "This Agreement shall be governed by the laws of Bangladesh. Unresolved disputes shall be referred to binding "
        "arbitration seated in Dhaka under the Arbitration Act, 2001, with Dhaka courts retaining supervisory jurisdiction."
    ),
}


def detect_missing_mandatory_provisions(
    clauses: List[Dict[str, Any]],
    domain: str,
    full_text: str,
    playbook_rules: Optional[List[Dict[str, Any]]] = None,
    language: str = "en",
) -> List[Dict[str, Any]]:
    """
    Compares parsed clauses against mandatory protective provisions for the detected
    Bangladesh contract domain (supporting both English and Bengali keywords).
    """
    lang = "bn" if str(language or "").lower().startswith("bn") else "en"
    mandatory_list = DOMAIN_MANDATORY_PROVISIONS.get(
        domain, DOMAIN_MANDATORY_PROVISIONS["GENERAL_COMMERCIAL"]
    )
    missing: List[Dict[str, Any]] = []

    lower_full = (full_text or "").lower()

    _BN_TITLES = {
        "IP_ASSIGNMENT": "কাজের মেধাস্বত্ব (IP) হস্তান্তর ও ব্যবহার অধিকার",
        "DATA_BREACH_NOTICE": "তথ্য নিরাপত্তা ও ডেটা ব্রিচ অবহিতকরণ ধারা",
        "THIRD_PARTY_OSS_WARRANTY": "তৃতীয় পক্ষের ওপেন-সোর্স লাইসেন্স নিশ্চয়তা",
        "ADVANCE_PAYMENT_REFUND": "চুক্তি বাতিল হলে অগ্রিম অর্থ ফেরত ধারা",
        "ACCEPTANCE_TESTING_CRITERIA": "ডেলিভারেবল গ্রহণযোগ্যতা যাচাই (UAT) মানদণ্ড",
        "MUTUAL_IP_INDEMNIFICATION": "তৃতীয় পক্ষের IP দাবি থেকে ক্ষতিপূরণ সুরক্ষা",
        "STATUTORY_NOTICE_PERIOD": "শ্রম আইন ধারা ২৬ অনুযায়ী নোটিশ ও সেভারেন্স",
        "PROVIDENT_FUND_GRATUITY": "প্রভিডেন্ট ফান্ড ও গ্র্যাচুইটি সুবিধা",
        "RESTRAINT_OF_TRADE_LIMITATION": "চুক্তি-পরবর্তী পেশাগত স্বাধীনতার সীমারেখা (ধারা ২৭)",
        "SECURITY_DEPOSIT_RETURN": "ভাড়াটিয়ার জামানত (Security Deposit) ফেরতের শর্ত",
        "STAMP_DUTY_REGISTRATION": "নন-জুডিশিয়াল স্ট্যাম্প ও বাধ্যতামূলক রেজিস্ট্রেশন",
        "STANDARD_EXCLUSIONS": "গোপনীয় তথ্যের প্রমিত ব্যতিক্রম ধারা",
        "REASONABLE_TERM_SUNSET": "গোপনীয়তা বজায় রাখার যুক্তিসঙ্গত মেয়াদ",
        "TERMINATION_RESTORATION": "চুক্তি বাতিলের নোটিশ ও অর্থ প্রত্যর্পণ ধারা",
        "DISPUTE_RESOLUTION_FORUM": "বাংলাদেশ আইন ও ঢাকা সালিস আদালত নির্ধারণ",
    }

    for item in mandatory_list:
        keywords = item["keywords"]
        found = any(_contains_term(lower_full, kw) for kw in keywords)

        negations = item.get("negations", [])
        is_specifically_negated = any(_contains_term(lower_full, neg) for neg in negations)

        if not found or is_specifically_negated:
            pid = item["provision_id"]
            if lang == "bn":
                title = _BN_TITLES.get(pid, item["title"])
                explanation = (
                    f"চুক্তিতে '{title}' সংক্রান্ত সুস্পষ্ট শর্ত পাওয়া যায়নি ({item['statutory_ref']})। "
                    "স্বাক্ষরের পূর্বে এই সুরক্ষামূলক ধারাটি যুক্ত করা প্রয়োজন।"
                )
            else:
                title = item["title"]
                explanation = item["risk_if_missing"]
            missing.append({
                "provision_id": pid,
                "title": title,
                "statutory_reference": item["statutory_ref"],
                "risk_explanation": explanation,
                "severity": item["severity"],
                "suggested_clause_draft": _PROVISION_DRAFTS.get(pid, ""),
            })

    if playbook_rules:
        seen_titles = {m["title"] for m in missing}
        for rule in playbook_rules:
            category = str(rule.get("category", "")).strip()
            keywords = PLAYBOOK_CATEGORY_PROVISION_KEYWORDS.get(category)
            if not keywords:
                continue
            if any(_contains_term(lower_full, kw) for kw in keywords):
                continue
            rule_id = str(rule.get("rule_id", "")).strip() or "N/A"
            title = (
                f"প্লেবুক নির্ধারিত {category} ধারা ({rule_id})"
                if lang == "bn"
                else f"Playbook-required {category} provision"
            )
            if title in seen_titles:
                continue
            seen_titles.add(title)
            missing.append({
                "provision_id": f"PLAYBOOK_{rule_id}",
                "title": title,
                "statutory_reference": f"Internal Playbook Rule {rule_id}",
                "risk_explanation": (
                    f"আপনার ডিল প্রেফারেন্স/প্লেবুকে {category} ({rule_id}) শর্ত থাকলেও চুক্তিতে সংশ্লিষ্ট ধারা অনুপস্থিত। স্বাক্ষরের পূর্বে ধারাটি যুক্ত করুন।"
                    if lang == "bn"
                    else f"Your company playbook contains a {category} rule ({rule_id}), but the contract "
                    f"contains no {category.lower()} provision at all. The playbook requirement therefore "
                    "cannot be satisfied; add the required clause before signing."
                ),
                "severity": "HIGH" if str(rule.get("severity", "")).upper() in ("CRITICAL", "HIGH") else "MODERATE",
                "suggested_clause_draft": str(rule.get("suggested_redline", "") or "")[:500],
            })

    return missing


_CURRENCY_PREFIX = r"(?:(?<!\w)(?:BDT|Taka|Tk\.?|USD)|৳|\$)"
_SCALE_WORDS = r"(?:lakhs?|lacs?|crores?|thousand|millions?|billions?|লক্ষ|লাখ|কোটি|হাজার)"
_EN_NUM_WORDS = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"
)
_BN_NUM_WORDS = (
    r"(?:এক|দুই|তিন|চার|পাঁচ|ছয়|ছয়|সাত|আট|নয়|নয়|দশ|পনের|পনেরো|বিশ|পঁচিশ|ত্রিশ|চল্লিশ|পঞ্চাশ|ষাট|সত্তর|আশি|নব্বই|শত)"
)
_NUM_WORD_SEQ = rf"(?:(?:{_EN_NUM_WORDS}|{_BN_NUM_WORDS})(?:[\s-]+(?:and\s+)?(?:{_EN_NUM_WORDS}|{_BN_NUM_WORDS}))*)"

_CONTRACT_VALUE_ANCHOR = (
    r"(?:Total\s+(?:Contract\s+)?(?:Value|Price|Consideration)|Contract\s+(?:Value|Price|Consideration)|মোট\s*(?:বিক্রয়)?মূল্য)"
)
_ANCHORED_VALUE_PATTERN = (
    rf"(?:{_CURRENCY_PREFIX}\s*[\d,]+(?:\.\d{{1,2}})?(?:\s*\([^)]+\))?(?:\s*{_SCALE_WORDS})?(?:\s*\([^)]+\))?"
    rf"|{_CURRENCY_PREFIX}\s*{_NUM_WORD_SEQ}\s+{_SCALE_WORDS}"
    rf"|[\d,]+(?:\.\d{{1,2}})?(?:\s*\([^)]+\))?(?:\s*{_SCALE_WORDS})?\s*(?:taka|bdt|tk\.?|টাকা)"
    rf"|[\d,]+(?:\.\d{{1,2}})?(?:\s*\([^)]+\))?\s*{_SCALE_WORDS}"
    rf"|{_NUM_WORD_SEQ}\s+{_SCALE_WORDS}(?:\s*(?:taka|bdt|tk\.?|টাকা))?"
    rf"|[\d,]+(?:\.\d{{1,2}})?)"
)
_FALLBACK_VALUE_PATTERN = (
    rf"(?:{_CURRENCY_PREFIX}\s*[\d,]+(?:\.\d{{1,2}})?(?:\s*\([^)]+\))?(?:\s*{_SCALE_WORDS})?(?:\s*\([^)]+\))?"
    rf"|{_CURRENCY_PREFIX}\s*{_NUM_WORD_SEQ}\s+{_SCALE_WORDS}"
    rf"|[\d,]+(?:\.\d{{1,2}})?(?:\s*\([^)]+\))?(?:\s*{_SCALE_WORDS})?\s*(?:taka|bdt|tk\.?|টাকা)"
    rf"|[\d,]+(?:\.\d{{1,2}})?(?:\s*\([^)]+\))?\s*(?:lakhs?|lacs?|crores?|লক্ষ|লাখ|কোটি))"
)


def _extract_contract_value(norm_text: str) -> Optional[str]:
    """Extracts the primary contract value, preserving scale words (lakh, crore, million) and word-form amounts."""
    total_m = re.search(
        rf"{_CONTRACT_VALUE_ANCHOR}[^.\n\r।]{{0,45}}?({_ANCHORED_VALUE_PATTERN})",
        norm_text,
        re.IGNORECASE,
    )
    if total_m:
        return total_m.group(1).strip()

    val_m = re.search(_FALLBACK_VALUE_PATTERN, norm_text, re.IGNORECASE)
    return val_m.group(0).strip() if val_m else None


def extract_deal_metadata(
    domain: str,
    domain_name: str,
    text: str,
    party_a: str,
    party_b: str,
) -> Dict[str, Any]:
    """Deterministically extracts deal-sheet metadata (total value preferred over deposits, reference, date, tenure, governing law, tax posture)."""
    clean_text = strip_page_markers(text or "")
    norm = _normalize_digits(clean_text)

    ref_m = re.search(
        r"(?:Agreement\s*Ref(?:erence)?|Contract\s*(?:No|ID|Ref)|Deed\s*Ref|দলিল\s*নং)\s*[:\-]\s*([^\n\r,;]+)",
        norm,
        re.IGNORECASE,
    )
    date_m = re.search(
        r"(?:Date\s*of\s*Execution|Effective\s*Date|Dated|Executed\s*on|তারিখ)\s*[:\-]\s*([^\n\r,;]+)",
        norm,
        re.IGNORECASE,
    )
    contract_val = _extract_contract_value(norm)
    tenure_m = re.search(
        r"(?:within\s+\d+\s+(?:calendar|business|working)?\s*days|for\s+a\s+(?:term|period)\s+of\s+\d+\s+(?:years?|months?|days?)|\d+\s*(?:years?|months?)\s+term)",
        norm,
        re.IGNORECASE,
    )
    gov_m = re.search(
        r"governed\s+by\s+(?:and\s+interpreted\s+in\s+accordance\s+with\s+)?(?:the\s+)?(laws\s+of\s+[A-Za-z\s]+)",
        norm,
        re.IGNORECASE,
    )

    worker_classification = None
    if domain == "EMPLOYMENT_SERVICE":
        if re.search(r"\b(?:managing\s+director|ceo|cto|cfo|manager|head\s+of|executive|director|ব্যবস্থাপক|নির্বাহী)\b", norm, re.IGNORECASE):
            worker_classification = "LIKELY_MANAGERIAL_OR_SUPERVISORY (verify BLA 2006 s.2(65) exclusion)"
        else:
            worker_classification = "POTENTIAL_WORKER_UNDER_BLA_2006_S2_65"

    return {
        "domain": domain,
        "domain_name": domain_name,
        "party_a": party_a,
        "party_b": party_b,
        "agreement_reference": ref_m.group(1).strip() if ref_m else None,
        "execution_date": date_m.group(1).strip() if date_m else None,
        "contract_value": contract_val,
        "tenure_or_timeline": tenure_m.group(0).strip() if tenure_m else None,
        "governing_law": gov_m.group(1).strip().rstrip(".") if gov_m else None,
        "has_tax_tds_clause": bool(re.search(r"\b(?:tds|vds|vat|withholding\s+tax|আয়কর|ভ্যাট|উৎসে\s+কর)\b", norm, re.IGNORECASE)),
        "worker_classification": worker_classification,
    }


# ──────────────────────────────────────────────────────────
# STAMP DUTY & FORMAL EXECUTION ADVISORY
# ──────────────────────────────────────────────────────────

def generate_stamp_duty_advisory(domain: str, contract_text: str, language: str = "en") -> str:
    """
    Provides Bangladesh Stamp Act, 1899 and Registration Act, 1908 guidance
    in English or Legal Bengali (`bn`).
    """
    text = contract_text or ""
    lang = "bn" if str(language or "").lower().startswith("bn") else "en"
    norm = _normalize_digits(text)
    contract_value = _extract_contract_value(norm)

    if lang == "bn":
        val_bn = f" ({contract_value} মূল্যের চুক্তির ক্ষেত্রে)" if contract_value else ""
        if domain == "COMMERCIAL_LEASE":
            return (
                "স্ট্যাম্প আইন, ১৮৯৯-এর তফসিল ১, অনুচ্ছেদ ৩৫ অনুযায়ী বাণিজ্যিক ভাড়া চুক্তিতে বার্ষিক গড় ভাড়ার ভিত্তিতে "
                "নির্ধারিত স্ট্যাম্প ডিউটি প্রযোজ্য। এক (১) বছরের বেশি মেয়াদী ভাড়া চুক্তি রেজিস্ট্রেশন আইন, ১৯০৮-এর ধারা ১৭ অনুযায়ী "
                "সাব-রেজিস্ট্রি অফিসে নিবন্ধন করা বাধ্যতামূলক; অন্যথায় ধারা ৪৯ অনুযায়ী তা আদালতে সাক্ষ্য হিসেবে অগ্রহণযোগ্য হবে।"
            )
        if domain == "PROPERTY_SALE_TRANSFER":
            return (
                f"স্থাবর সম্পত্তি বিক্রয় বা বায়নানামা চুক্তিতে{val_bn} স্ট্যাম্প আইন, ১৮৯৯-এর তফসিল ১ (অনুচ্ছেদ ২৩ / অনুচ্ছেদ ৫) অনুযায়ী "
                "নির্ধারিত স্ট্যাম্প শুল্ক প্রযোজ্য এবং রেজিস্ট্রেশন আইন, ১৯০৮-এর ধারা ১৭ ও ১৭এ (বায়নানামা সম্পাদনের ৩০ দিনের মধ্যে) এবং "
                "সম্পত্তি হস্তান্তর আইন, ১৮৮২-এর ধারা ৫৪ অনুযায়ী সাব-রেজিস্ট্রি অফিসে নিবন্ধন করা বাধ্যতামূলক।"
            )
        if domain == "PARTNERSHIP_JV":
            return (
                "স্ট্যাম্প আইন, ১৮৯৯-এর অনুচ্ছেদ ৪৬ অনুযায়ী অংশীদারিত্ব দলিলে মূলধন অনুপাতে স্ট্যাম্প শুল্ক প্রযোজ্য এবং "
                "অংশীদারিত্ব আইন, ১৯৩২ অনুযায়ী RJSC-তে নিবন্ধন সম্পন্ন করা বাঞ্ছনীয়।"
            )
        if domain == "LOAN_FINANCING":
            return (
                f"ঋণ বা বন্ধকী চুক্তিতে{val_bn} স্ট্যাম্প আইন, ১৮৯৯-এর তফসিল ১ (অনুচ্ছেদ ৪০/৪৯/৫) অনুযায়ী স্ট্যাম্প ডিউটি এবং "
                "স্থাবর সম্পত্তি বন্ধকের ক্ষেত্রে রেজিস্ট্রেশন আইন, ১৯০৮-এর ধারা ১৭ অনুযায়ী নিবন্ধন বাধ্যতামূলক।"
            )
        if domain == "EMPLOYMENT_SERVICE":
            return (
                "বাংলাদেশ শ্রম আইন, ২০০৬-এর ধারা ৫ অনুযায়ী লিখিত নিয়োগপত্র ও চাকরির রেকর্ড প্রদান বাধ্যতামূলক। "
                "পৃথক ক্ষতিপূরণ বন্ড বা দ্বিপাক্ষিক অঙ্গীকারনামা হলে প্রচলিত নন-জুডিশিয়াল স্ট্যাম্প প্রযোজ্য হবে।"
            )
        return (
            f"স্ট্যাম্প আইন, ১৮৯৯-এর তফসিল ১, অনুচ্ছেদ ৫ অনুযায়ী বাণিজ্যিক চুক্তিটি{val_bn} কমপক্ষে ৩০০ টাকার নন-জুডিশিয়াল "
            "স্ট্যাম্প কাগজে সম্পাদন করে উভয় পক্ষের স্বাক্ষর ও অন্তত দুই (২) জন স্বাধীন সাক্ষীর স্বাক্ষর নিশ্চিত করতে হবে।"
        )

    val_str = f" for contracts valued at {contract_value}" if contract_value else ""

    if domain == "COMMERCIAL_LEASE":
        return (
            "Under Schedule 1, Article 35 of The Stamp Act, 1899, commercial leases in Bangladesh require "
            "ad valorem stamp duty calculated on average annual rent. Furthermore, leases exceeding one (1) year "
            "must be registered with the relevant Sub-Registry Office under Section 17 of The Registration Act, 1908; "
            "unregistered leases are inadmissible in evidence under Section 49."
        )
    if domain == "PROPERTY_SALE_TRANSFER":
        return (
            f"Immovable property transfer deeds or Bainanama agreements{val_str} require statutory stamp duty under "
            "Article 23 / Article 5 of Schedule 1 of The Stamp Act, 1899, and mandatory registration at the Sub-Registry "
            "Office under Section 17 / 17A of The Registration Act, 1908 and Section 54 of The Transfer of Property Act, 1882."
        )
    if domain == "PARTNERSHIP_JV":
        return (
            "Under Schedule 1, Article 46 of The Stamp Act, 1899, partnership deeds require specific slab stamp duty "
            "based on capital contribution, and optional/recommended firm registration with the RJSC under the Partnership Act, 1932."
        )
    if domain == "LOAN_FINANCING":
        return (
            f"Loan, promissory, or mortgage instruments{val_str} attract specific stamp duty under Schedule 1 "
            "(Articles 40/49/5) of The Stamp Act, 1899; mortgages over immovable property require registration under Section 17 of The Registration Act, 1908."
        )
    if domain == "EMPLOYMENT_SERVICE":
        return (
            "Employment contracts must comply with the mandatory written appointment letter and service record requirements "
            "under Section 5 of the Bangladesh Labour Act, 2006. Standard non-judicial stamp duty applies if executed "
            "as a formal bilateral covenant or indemnity bond."
        )
    if domain in ("TECH_SAAS_VENDOR", "PROCUREMENT_SUPPLY", "CONSTRUCTION_EPC", "GENERAL_COMMERCIAL"):
        return (
            f"Under Schedule 1, Article 5 of The Stamp Act, 1899, standard commercial agreements{val_str} "
            "must be executed on non-judicial stamp paper of appropriate value (typically BDT 300 non-judicial stamp). "
            "To ensure full evidentiary enforceability under Section 35 of The Stamp Act in Bangladesh courts, "
            "both parties must sign each page in the presence of at least two (2) attesting witnesses."
        )
    return (
        "Execute on minimum BDT 300 non-judicial stamp paper pursuant to The Stamp Act, 1899, "
        "signed by authorized signatories and witnessed by two independent witnesses."
    )
