import asyncio
import logging
import re
from typing import TypedDict, List, Dict, Any, Optional, Callable, Awaitable

from app.agents.nodes import (
    retrieve_statutes_node,
    analyze_risk_node,
    analyze_cross_clause_node,
    synthesize_summary_node,
    MAX_CONTRACT_CHARS,
)
from app.services.clause_segmenter import (
    detect_document_language,
    extract_clauses_from_text,
    classify_contract_domain,
    detect_missing_mandatory_provisions,
    generate_stamp_duty_advisory,
    extract_deal_metadata,
    strip_page_markers,
)
from app.services.contract_checks import (
    resolve_bdlaws_act_url,
    run_deterministic_bd_checks,
)
from app.services.contract_enhancements import (
    extract_deadlines_timeline,
    run_deal_preference_checks,
)
from app.services.verifier import verifier
from app.services.legal_normalizer import check_repealed_citation

logger = logging.getLogger(__name__)

CONTRACT_TEXT_LIMIT = MAX_CONTRACT_CHARS
ENGINE_VERSION = "3.0.0"


# ── LangGraph State Definition ─────────────────────────────
class ContractState(TypedDict):
    contract_text: str
    audited_for: str
    domain: str
    domain_name: str
    structured_clauses: List[Dict[str, Any]]
    playbook_rules: List[Dict[str, Any]]
    retrieved_statutes: List[Dict[str, Any]]
    analysis: Dict[str, Any]


_RISK_PRIORITY = {"LOW": 1, "MEDIUM": 2, "MODERATE": 2, "HIGH": 3, "CRITICAL": 4}

# Pure boilerplate headings that never carry audit-relevant obligations
_BOILERPLATE_TITLES = {"signatures", "signature page", "witness", "witnesses", "execution"}


def _normalize_for_match(s: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace for verbatim quote matching."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\u0980-\u09ff]+", " ", (s or "").lower())).strip()


def _ground_flagged_quotes(
    risks: List[Dict[str, Any]],
    clauses_ast: List[Dict[str, Any]],
    full_text: str,
    language: str = "en",
) -> List[Dict[str, Any]]:
    """
    Anti-hallucination grounding: verifies each finding's `flagged_text` quote
    verbatim (whitespace/punctuation-insensitive) against the source contract.
    Unverifiable quotes on non-compliant findings suppress fabricated redlines and
    downgrade confidence to LOW instead of presenting ungrounded amendments.
    """
    clause_map: Dict[str, str] = {}
    page_map: Dict[str, Optional[int]] = {}
    for c in clauses_ast:
        num = str(c.get("source_clause_number") or "").strip()
        if num:
            if c.get("clause_text"):
                clause_map[num] = c["clause_text"]
            if c.get("page_number") is not None:
                page_map[num] = c.get("page_number")

    full_norm = _normalize_for_match(full_text)

    for risk in risks:
        quote = str(risk.get("flagged_text") or "").strip()
        cnum = str(risk.get("source_clause_number") or risk.get("clause_number") or "").strip()
        if risk.get("page_number") is None and cnum in page_map:
            risk["page_number"] = page_map[cnum]

        quote_norm = _normalize_for_match(quote)
        is_compliant = bool(risk.get("is_compliant")) or str(risk.get("severity", "")).upper() == "COMPLIANT"

        grounded = False
        if len(quote_norm) >= 16:
            candidates = [full_norm]
            target_norm = _normalize_for_match(clause_map.get(cnum) or "")
            if target_norm:
                candidates.insert(0, target_norm)
            for cand in candidates:
                if quote_norm in cand:
                    grounded = True
                    break
                q_tokens = quote_norm.split()
                if len(q_tokens) > 10 and " ".join(q_tokens[:10]) in cand:
                    grounded = True
                    break

        if grounded:
            risk["is_quote_grounded"] = True
        else:
            risk["is_quote_grounded"] = False
            real_text = (clause_map.get(cnum) or "").strip()
            if real_text:
                risk["flagged_text"] = real_text[:500]
            if not is_compliant and str(risk.get("severity", "")).upper() != "NOT_ANALYZED":
                # Do not expose an AI redline based on an ungrounded quote
                risk["confidence"] = "LOW"
                if risk.get("recommendation"):
                    risk["recommendation"] = ""
                if risk.get("fallback_position"):
                    risk["fallback_position"] = ""
                missing_note = (
                    "উদ্ধৃত অংশটি মূল নথির সাথে হুবহু মিলানো যায়নি; সতর্কতা হিসেবে স্বয়ংক্রিয় সংশোধনী স্থগিত রাখা হয়েছে।"
                    if str(language or "").lower().startswith("bn")
                    else "Exact clause wording could not be verified verbatim against extracted text; "
                    "automated redline withheld pending manual clause verification."
                )
                prev_missing = str(risk.get("missing_information") or "").strip()
                if missing_note not in prev_missing:
                    risk["missing_information"] = f"{prev_missing} {missing_note}".strip()

        # Never leave redlines on compliant clauses
        if is_compliant:
            risk["recommendation"] = ""
            risk["fallback_position"] = ""
            risk["negotiation_guidance"] = ""
            risk["counterparty_pushback"] = ""
            risk["redline_mode"] = "NONE"

    return risks


def _fill_clause_coverage(
    risks: List[Dict[str, Any]],
    clauses_ast: List[Dict[str, Any]],
    degraded: bool = False,
    language: str = "en",
) -> List[Dict[str, Any]]:
    """
    Guarantees every parsed clause appears in the audit matrix.
    Removes contradictory LLM-emitted COMPLIANT rows on clauses that already carry
    a non-compliant finding, and appends missing parsed clauses cleanly.
    """
    is_bn = str(language or "").lower().startswith("bn")

    def _first_int(num_str: str) -> Optional[int]:
        m = re.search(r"\d+", num_str)
        return int(m.group()) if m else None

    flagged_nums = set()
    for r in risks:
        is_c = bool(r.get("is_compliant")) or str(r.get("severity", "")).upper() == "COMPLIANT"
        if not is_c:
            n = _first_int(str(r.get("source_clause_number") or r.get("clause_number") or "").strip())
            if n is not None:
                flagged_nums.add(n)

    # Drop contradictory LLM COMPLIANT rows for clauses already flagged with risks
    cleaned_risks: List[Dict[str, Any]] = []
    for r in risks:
        is_c = bool(r.get("is_compliant")) or str(r.get("severity", "")).upper() == "COMPLIANT"
        if is_c:
            n = _first_int(str(r.get("source_clause_number") or r.get("clause_number") or "").strip())
            if n is not None and n in flagged_nums:
                continue
        cleaned_risks.append(r)

    covered = set(flagged_nums)
    for r in cleaned_risks:
        raw = str(r.get("source_clause_number") or r.get("clause_number") or "").strip()
        n = _first_int(raw)
        if n is not None:
            covered.add(n)

    for c in clauses_ast:
        cnum_raw = str(c.get("source_clause_number") or "").strip()
        n = _first_int(cnum_raw)
        title = str(c.get("clause_title") or "").strip()
        if n is not None and n in covered:
            continue
        if title.lower().rstrip(":.- ") in _BOILERPLATE_TITLES:
            continue
        body = (c.get("clause_text") or "").strip()
        page_num = c.get("page_number")
        default_title = f"ধারা {n}" if is_bn else f"Clause {n}"
        if degraded:
            cleaned_risks.append({
                "source_clause_number": cnum_raw or (str(n) if n is not None else ""),
                "clause_title": title or default_title,
                "page_number": page_num,
                "clause_type": "OTHER",
                "finding_category": "MISSING_INFO",
                "severity": "NOT_ANALYZED",
                "priority": "MUST_FIX",
                "confidence": "LOW",
                "statutory_status": "REVIEW_REQUIRED",
                "flagged_text": body[:400],
                "violated_law": "",
                "issue_headline": (
                    "স্বয়ংক্রিয় বিশ্লেষণ পাওয়া যায়নি — ম্যানুয়াল পর্যালোচনা প্রয়োজন"
                    if is_bn
                    else "Automated analysis unavailable — manual legal review required"
                ),
                "explanation": (
                    "স্বয়ংক্রিয় বিশ্লেষণ ইঞ্জিন সাময়িকভাবে অপ্রাপ্য থাকায় এই ধারাটি যাচাই করা যায়নি; স্বাক্ষরের পূর্বে আইনজীবীর মাধ্যমে যাচাই করুন।"
                    if is_bn
                    else "The automated AI analysis engine was temporarily unavailable, so this provision could not be audited. Manual legal review is required before relying on this report."
                ),
                "commercial_impact": "",
                "missing_information": (
                    "ম্যানুয়াল আইনি যাচাইয়ের অপেক্ষায়।" if is_bn else "Full automated analysis pending retry."
                ),
                "negotiation_guidance": "",
                "redline_mode": "NONE",
                "recommendation": "",
                "fallback_position": "",
                "is_compliant": False,
                "is_statute_verified": False,
                "statute_verified_label": "যাচাইকৃত নয়" if is_bn else "Not Verified",
                "verification_status": "UNVERIFIED",
                "is_quote_grounded": True,
            })
        else:
            cleaned_risks.append({
                "source_clause_number": cnum_raw or (str(n) if n is not None else ""),
                "clause_title": title or default_title,
                "page_number": page_num,
                "clause_type": "BOILERPLATE",
                "finding_category": "COMPLIANT",
                "severity": "COMPLIANT",
                "priority": "NONE",
                "confidence": "HIGH",
                "statutory_status": "FULLY_COMPLIANT",
                "flagged_text": body[:400],
                "violated_law": "বাণিজ্যিক মানদণ্ড" if is_bn else "Commercial Standard",
                "issue_headline": (
                    "কোনো উল্লেখযোগ্য আইনি বা বাণিজ্যিক ঝুঁকি পাওয়া যায়নি"
                    if is_bn
                    else "No material legal or commercial issue identified"
                ),
                "explanation": (
                    "বাংলাদেশ আইন ও প্রচলিত বাণিজ্যিক মানদণ্ড অনুযায়ী পর্যালোচিত; বড় কোনো ত্রুটি পাওয়া যায়নি।"
                    if is_bn
                    else "Reviewed against applicable Bangladesh statutory baselines and commercial standards; no material issue identified."
                ),
                "commercial_impact": "",
                "missing_information": "",
                "negotiation_guidance": "",
                "redline_mode": "NONE",
                "recommendation": "",
                "fallback_position": "",
                "is_compliant": True,
                "is_statute_verified": False,
                "statute_verified_label": "বাণিজ্যিক মানদণ্ড" if is_bn else "Commercial Standard",
                "verification_status": "COMMERCIAL_STANDARD",
                "is_quote_grounded": True,
            })

    return cleaned_risks


def _ensure_playbook_coverage(
    risks: List[Dict[str, Any]],
    playbook_rules: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Deterministic playbook coverage check: any active rule whose ID or description
    never appears in audit output surfaces as an explicit REVIEW_REQUIRED finding.
    """
    if not playbook_rules:
        return risks

    output_blob = "\n".join(
        " ".join(
            str(r.get(k, "") or "")
            for k in ("violated_law", "explanation", "recommendation", "clause_title")
        ).lower()
        for r in risks
    )

    for rule in playbook_rules:
        rule_id = str(rule.get("rule_id", "")).strip()
        desc = str(rule.get("rule_description", "")).strip()
        matched = False
        if rule_id and rule_id.lower() in output_blob:
            matched = True
        elif desc:
            probe = re.sub(r"\s+", " ", desc.lower())[:40].strip()
            matched = bool(probe) and probe in output_blob
        if matched:
            continue

        category = str(rule.get("category", "")).strip()
        risks.append({
            "source_clause_number": "",
            "clause_title": f"Playbook Rule {rule_id or 'N/A'}" + (f" ({category})" if category else ""),
            "clause_type": "OTHER",
            "finding_category": "MISSING_INFO",
            "severity": "MODERATE",
            "priority": "SHOULD_FIX",
            "confidence": "MEDIUM",
            "statutory_status": "REVIEW_REQUIRED",
            "flagged_text": desc[:300],
            "violated_law": f"Internal Playbook {rule_id}" if rule_id else "Internal Playbook Rule",
            "issue_headline": f"Verify compliance with company playbook rule {rule_id or 'N/A'}",
            "explanation": (
                "This company playbook rule was not explicitly confirmed in the automated findings. "
                "Verify manually against the contract before execution."
            ),
            "commercial_impact": "Potential deviation from internal corporate compliance standards.",
            "missing_information": "Confirm whether an existing clause satisfies this internal policy requirement.",
            "negotiation_guidance": "",
            "redline_mode": "PROTECTIVE_AMENDMENT" if rule.get("suggested_redline") else "NONE",
            "recommendation": str(rule.get("suggested_redline", "") or "")[:400],
            "fallback_position": "",
            "is_compliant": False,
            "is_statute_verified": True,
            "statute_verified_label": "Company Playbook Rule",
            "verification_status": "PLAYBOOK_RULE",
            "is_quote_grounded": False,
        })

    return risks


def _deduplicate_findings(
    llm_risks: List[Dict[str, Any]],
    det_risks: List[Dict[str, Any]],
    cross_risks: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Combines LLM, cross-clause, and deterministic findings WITHOUT collapsing multiple
    distinct risks inside the same clause. Deduplicates only when two items point to
    the same clause AND share the same rule/statute/topic or overlapping quote.
    """
    merged: List[Dict[str, Any]] = []
    seen_sigs: set[str] = set()

    def _sig_for(item: Dict[str, Any]) -> str:
        cnum = str(item.get("source_clause_number") or item.get("clause_number") or "").strip()
        law = _normalize_for_match(str(item.get("violated_law") or ""))
        q_prefix = _normalize_for_match(str(item.get("flagged_text") or ""))[:60]
        ctype = str(item.get("clause_type") or "").upper()
        headline = _normalize_for_match(str(item.get("issue_headline") or ""))[:45]
        # Deterministic rule tags match on clause + law/type so they cleanly supplement LLM
        if item.get("rule_tag") == "DET_SEC_27_NON_COMPETE" and "27" in law:
            return f"{cnum}::sec27"
        if item.get("rule_tag") == "DET_SEC_74_PENALTY" and "74" in law:
            return f"{cnum}::sec74"
        return f"{cnum}::{ctype}::{law[:35]}::{q_prefix[:40] or headline}"

    # Deterministic and cross-clause findings first so grounded statutory rules take precedence
    for source_list in (det_risks, cross_risks, llm_risks):
        for r in source_list:
            if not isinstance(r, dict):
                continue
            cnum = str(r.get("source_clause_number") or r.get("clause_number") or "").strip()
            r["source_clause_number"] = cnum
            law = _normalize_for_match(str(r.get("violated_law") or ""))

            # Avoid duplicating Sec 74 / Sec 27 if already captured on same clause
            if cnum and "74" in law and f"{cnum}::sec74" in seen_sigs:
                continue
            if cnum and "27" in law and f"{cnum}::sec27" in seen_sigs:
                continue

            sig = _sig_for(r)
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            if cnum and "74" in law:
                seen_sigs.add(f"{cnum}::sec74")
            if cnum and "27" in law:
                seen_sigs.add(f"{cnum}::sec27")
            merged.append(r)

    return merged


_BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_YEAR_TOKEN_RE = re.compile(r"\b(?:1[7-9]\d{2}|20[0-4]\d)\b")
_SECTION_TOKEN_RE = re.compile(r"\b(\d{1,3}[A-Za-z]?)\b")

_ACT_HINTS = [
    ("contract", "The Contract Act, 1872"),
    ("চুক্তি আইন", "The Contract Act, 1872"),
    ("labour", "Bangladesh Labour Act, 2006"),
    ("শ্রম আইন", "Bangladesh Labour Act, 2006"),
    ("copyright", "Copyright Act, 2023"),
    ("কপিরাইট", "Copyright Act, 2023"),
    ("cyber", "Cyber Security Act, 2026"),
    ("সাইবার", "Cyber Security Act, 2026"),
    ("data protection", "Personal Data Protection Act, 2026"),
    ("ict", "ICT Act, 2006"),
    ("arbitration", "Arbitration Act, 2001"),
    ("সালিস আইন", "Arbitration Act, 2001"),
    ("transfer of property", "The Transfer of Property Act, 1882"),
    ("সম্পত্তি হস্তান্তর", "The Transfer of Property Act, 1882"),
    ("registration", "The Registration Act, 1908"),
    ("রেজিস্ট্রেশন আইন", "The Registration Act, 1908"),
    ("নিবন্ধন আইন", "The Registration Act, 1908"),
    ("partnership", "The Partnership Act, 1932"),
    ("sale of goods", "The Sale of Goods Act, 1930"),
    ("specific relief", "The Specific Relief Act, 1877"),
    ("সুনির্দিষ্ট প্রতিকার", "The Specific Relief Act, 1877"),
    ("stamp", "The Stamp Act, 1899"),
    ("স্ট্যাম্প আইন", "The Stamp Act, 1899"),
    ("negotiable instruments", "The Negotiable Instruments Act, 1881"),
    ("premises rent", "Premises Rent Control Act, 1991"),
    ("বাড়ি ভাড়া নিয়ন্ত্রণ", "Premises Rent Control Act, 1991"),
    ("income tax", "Income Tax Act, 2023"),
    ("আয়কর আইন", "Income Tax Act, 2023"),
    ("vat", "VAT and Supplementary Duty Act, 2012"),
    ("মূল্য সংযোজন কর", "VAT and Supplementary Duty Act, 2012"),
]


def _extract_cited_sections(law_str: str) -> List[str]:
    """Extracts genuine section numbers from a `violated_law` string (stripping enactment years)."""
    normalized = _YEAR_TOKEN_RE.sub(" ", law_str.translate(_BN_TO_EN_DIGITS))
    sections: List[str] = []
    for token in _SECTION_TOKEN_RE.findall(normalized):
        if token not in sections:
            sections.append(token)
        if len(sections) >= 4:
            break
    return sections


def _resolve_act_hint(law_str: str) -> str:
    law_lower = law_str.lower()
    for keyword, canonical in _ACT_HINTS:
        if keyword in law_lower:
            return canonical
    return law_str.strip() or "Bangladesh Statute"


def _normalize_labour_maternity_section_citation(risk: Dict[str, Any]) -> None:
    """
    Corrects the common LLM confusion between Bangladesh Labour Act, 2006
    Section 47 (procedure for payment of maternity benefit) and Section 50
    (restriction on termination of employment of a woman during pregnancy/maternity).
    """
    law_str = str(risk.get("violated_law") or "")
    law_norm = law_str.translate(_BN_TO_EN_DIGITS).lower()
    if not ("labour" in law_norm or "শ্রম আইন" in law_str):
        return
    if not re.search(r"\b47\b", law_norm):
        return

    body = " ".join([
        str(risk.get("issue_headline") or ""),
        str(risk.get("explanation") or ""),
    ])
    body_low = body.lower()
    has_maternity = any(
        kw in body_low
        for kw in ("maternity", "pregnant", "pregnancy", "মাতৃত্ব", "গর্ভকালীন", "অন্তঃসত্ত্বা", "প্রসূতি", "সন্তান প্রসব")
    )
    has_termination = any(
        kw in body_low
        for kw in ("terminat", "dismiss", "discharge", "remov", "অবসান", "বরখাস্ত", "অপসারণ", "ডিসচার্জ", "চাকরিচ্যুত")
    )
    is_payment_procedure = any(
        kw in body_low
        for kw in ("payment procedure", "notice of pregnancy", "পরিশোধ সংক্রান্ত পদ্ধতি", "সুবিধা পরিশোধ")
    )
    if has_maternity and has_termination and not is_payment_procedure:
        logger.warning(
            "[contract_graph] Correcting mis-cited Bangladesh Labour Act Section 47 -> Section 50 "
            "for maternity termination restriction."
        )
        for field in ("violated_law", "issue_headline", "explanation"):
            val = risk.get(field)
            if isinstance(val, str) and val:
                val = re.sub(r"\b47\b", "50", val)
                val = re.sub(r"(?<![০-৯])৪৭(?![০-৯])", "৫০", val)
                risk[field] = val


def _find_retrieved_statute_text(
    act_hint: str,
    sections: List[str],
    retrieved_docs: List[Dict[str, Any]],
) -> str:
    """Matches retrieved Qdrant statute docs to return verbatim statutory text for all cited sections."""
    act_kw = act_hint.lower().replace("the ", "").split(",")[0].strip()
    sec_list = [s.lower() for s in sections]
    matched_texts: List[str] = []
    seen_texts = set()

    if sec_list:
        for target_sec in sec_list:
            for doc in retrieved_docs or []:
                doc_act = str(doc.get("act") or "").lower()
                doc_sec = str(doc.get("section") or "").translate(_BN_TO_EN_DIGITS).lower()
                doc_text = str(doc.get("text") or doc.get("content") or "").strip()
                if not doc_text or doc_text in seen_texts:
                    continue
                if act_kw and act_kw in doc_act and re.search(rf"\b{re.escape(target_sec)}\b", doc_sec):
                    seen_texts.add(doc_text)
                    matched_texts.append(doc_text)
                    break
    else:
        for doc in retrieved_docs or []:
            doc_act = str(doc.get("act") or "").lower()
            doc_text = str(doc.get("text") or doc.get("content") or "").strip()
            if doc_text and act_kw and act_kw in doc_act:
                matched_texts.append(doc_text)
                break

    if not matched_texts:
        return ""

    combined = "\n\n".join(matched_texts)
    max_len = 6000
    if len(combined) <= max_len:
        return combined
    clipped = combined[:max_len]
    last_break = max(clipped.rfind("।"), clipped.rfind("."), clipped.rfind("\n"))
    if last_break > max_len // 2:
        return clipped[: last_break + 1].strip()
    last_space = clipped.rfind(" ")
    return (clipped[:last_space].strip() if last_space > 0 else clipped.strip()) + "…"


async def _verify_detected_statutes(
    detected_risks: List[Dict[str, Any]],
    retrieved_docs: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Verifies cited statutes against retrieved bdlaws documents and the MCP server.
    Attaches `is_statute_verified`, `verification_status`, `statute_text` (verbatim),
    and `statute_url` (valid bdlaws Act page) deterministically in Python.
    """
    unique_pairs: List[tuple] = []
    risk_pairs: List[List[tuple]] = []

    for risk in detected_risks:
        _normalize_labour_maternity_section_citation(risk)
        law_str = str(risk.get("violated_law", ""))
        law_lower = law_str.lower()

        if "playbook" in law_lower or re.search(r"\brule-[a-z0-9\-]+\b", law_lower):
            risk["is_statute_verified"] = True
            risk["statute_verified_label"] = "Company Playbook Rule"
            risk["verification_status"] = "PLAYBOOK_RULE"
            risk["statute_text"] = ""
            risk["statute_url"] = None
            risk_pairs.append([])
            continue

        if not law_str.strip() or "commercial standard" in law_lower or "general contract" in law_lower:
            risk["is_statute_verified"] = False
            risk["statute_verified_label"] = "Commercial Standard"
            risk["verification_status"] = "COMMERCIAL_STANDARD"
            risk["statute_text"] = ""
            risk["statute_url"] = None
            risk_pairs.append([])
            continue

        act_hint = _resolve_act_hint(law_str)
        sections = _extract_cited_sections(law_str)
        # Deterministic anti-repeal currency gate (skip MCP call for repealed laws/sections)
        repeal_info = check_repealed_citation(law_str, sections[0] if len(sections) == 1 else None)
        if not repeal_info and sections:
            for sec in sections:
                repeal_info = check_repealed_citation(act_hint, sec) or check_repealed_citation(law_str, sec)
                if repeal_info:
                    break
        if not repeal_info:
            repeal_info = check_repealed_citation(act_hint)
        if repeal_info:
            risk["is_statute_verified"] = False
            risk["verification_status"] = "REPEALED"
            risk["currency_status"] = "repealed"
            risk["replaced_by"] = repeal_info["replaced_by"]
            risk["repeal_note"] = repeal_info["note"]
            risk["statute_verified_label"] = f"Repealed — Use {repeal_info['replaced_by']}"
            risk["statute_text"] = ""
            risk["statute_url"] = resolve_bdlaws_act_url(repeal_info["replaced_by"]) or resolve_bdlaws_act_url(act_hint)
            if not risk.get("rule_tag") and risk.get("finding_category") == "STATUTORY_VIOLATION":
                risk["finding_category"] = "COMMERCIAL_EXPOSURE"
            risk_pairs.append([])
            continue

        pairs = [(act_hint, sec) for sec in sections]
        for p in pairs:
            if p not in unique_pairs:
                unique_pairs.append(p)
        risk_pairs.append(pairs)

    verification_results: Dict[tuple, bool] = {}
    sem = asyncio.Semaphore(4)

    async def _verify_pair(act: str, section: str) -> None:
        key = (act, section)
        if key in verification_results:
            return
        async with sem:
            try:
                verif_res = await asyncio.wait_for(
                    verifier.verify_structured_response(
                        {
                            "cited_sections": [{"act": act, "section": section}],
                            "cited_cases": [],
                        },
                        retrieved_docs,
                    ),
                    timeout=20.0,
                )
                is_valid = verif_res.get("all_valid", False) or any(
                    s.get("valid") for s in verif_res.get("verified_sections", [])
                )
            except Exception as exc:
                logger.warning(f"[contract_graph] MCP verify failed for {act} §{section}: {exc}")
                is_valid = False
        verification_results[key] = is_valid

    if unique_pairs:
        await asyncio.gather(*[_verify_pair(act, sec) for act, sec in unique_pairs])

    for risk, pairs in zip(detected_risks, risk_pairs):
        if not pairs:
            if risk.get("verification_status") in ("PLAYBOOK_RULE", "COMMERCIAL_STANDARD", "REPEALED"):
                continue
            # Handle statute name without section number (e.g., "Arbitration Act, 2001")
            law_str = str(risk.get("violated_law", ""))
            act_hint = _resolve_act_hint(law_str)
            act_url = resolve_bdlaws_act_url(act_hint)
            if act_url:
                risk["statute_url"] = act_url
                risk["is_statute_verified"] = False
                risk["statute_verified_label"] = "Act Referenced (Section Unspecified)"
                risk["verification_status"] = "UNVERIFIED"
            continue

        act_hint = pairs[0][0]
        sections = [p[1] for p in pairs]
        statute_text = _find_retrieved_statute_text(act_hint, sections, retrieved_docs)
        st_norm = statute_text.translate(_BN_TO_EN_DIGITS) if statute_text else ""
        is_valid = all(
            verification_results.get(p, False)
            or (bool(st_norm) and bool(re.search(rf"\b{re.escape(p[1])}\b", st_norm, re.IGNORECASE)))
            for p in pairs
        )
        act_url = resolve_bdlaws_act_url(act_hint)

        risk["is_statute_verified"] = is_valid
        risk["statute_text"] = statute_text
        risk["statute_url"] = act_url
        if is_valid:
            risk["statute_verified_label"] = "Verified against bdlaws"
            risk["verification_status"] = "VERIFIED"
        else:
            risk["statute_verified_label"] = "Unverified Statutory Reference"
            risk["verification_status"] = "UNVERIFIED"
            # Downgrade unverified LLM statutory assertions to COMMERCIAL_EXPOSURE unless deterministic
            if not risk.get("rule_tag") and risk.get("finding_category") == "STATUTORY_VIOLATION":
                risk["finding_category"] = "COMMERCIAL_EXPOSURE"

    return detected_risks


# ── Main Async Entry Point ───────────────────────────────────

async def analyze_contract_risk_async(
    contract_text: str,
    playbook_rules: Optional[List[Dict[str, Any]]] = None,
    audited_for: str = "CLIENT",
    language: str = "en",
    deal_preferences: Optional[Dict[str, Any]] = None,
    supporting_docs: Optional[List[Dict[str, str]]] = None,
    progress_cb: Optional[Callable[[str, int, str], Awaitable[None]]] = None,
) -> Dict[str, Any]:
    """
    Evidence-first contract audit pipeline:
      1. Structural AST clause extraction (retaining clause #, title, and PDF page #)
      2. Domain classification, Deal Metadata + Deadline Timeline, & Mandatory Gap analysis
      3. Multi-domain + dynamic statutory RAG retrieval from Qdrant
      4. Deterministic Bangladesh statutory, tax & deal-preference rule checks
      5. Perspective-aware multi-finding LLM audit + multi-document cross-clause pass
      6. Real-time citation verification + verbatim statute_text & bdlaws Act link attachment
      7. Quote grounding (withholding redlines on unverified quotes) & clause coverage
      8. Structured Executive Decision synthesis + Stamp Duty advisory
    """
    async def _report(stage: str, pct: int, detail: str) -> None:
        if progress_cb is not None:
            try:
                await progress_cb(stage, pct, detail)
            except Exception:
                pass

    rules = playbook_rules or []
    prefs = deal_preferences or {}
    raw_limited = contract_text[:MAX_CONTRACT_CHARS]
    clean_text = strip_page_markers(raw_limited)
    audited_for_clean = audited_for.upper() if audited_for else "CLIENT"
    lang_clean = detect_document_language(clean_text, fallback=language)

    # Step 1: Structural AST, Domain Classification & Deal Context
    await _report("PARSING_CLAUSES", 35, "Segmenting contract clauses and extracting deal metadata...")
    classification = classify_contract_domain(clean_text)
    domain = classification["domain"]
    domain_name = classification["domain_name"]
    deal_metadata = extract_deal_metadata(
        domain=domain,
        domain_name=domain_name,
        text=raw_limited,
        party_a=classification["party_a"],
        party_b=classification["party_b"],
    )

    clauses_ast = extract_clauses_from_text(raw_limited)
    for c in clauses_ast:
        c.setdefault("source_doc", "Primary Contract")

    # Append supporting bundle documents (SOW / Addendum / Offer Letter) as labelled clauses
    bundle_names: List[str] = []
    if supporting_docs:
        remaining_budget = max(0, 12000)
        for doc_item in supporting_docs[:3]:
            doc_name = str(doc_item.get("filename") or "Supporting Document").strip()
            doc_raw = str(doc_item.get("text") or "")[:remaining_budget]
            if not doc_raw.strip():
                continue
            bundle_names.append(doc_name)
            doc_clauses = extract_clauses_from_text(doc_raw)
            for idx_s, sc in enumerate(doc_clauses, start=1):
                orig_num = str(sc.get("source_clause_number") or idx_s).strip()
                sc["source_clause_number"] = f"{doc_name} §{orig_num}"
                sc["clause_title"] = f"[{doc_name}] {sc.get('clause_title') or f'Section {orig_num}'}"
                sc["source_doc"] = doc_name
                clauses_ast.append(sc)
            remaining_budget = max(0, remaining_budget - len(doc_raw))

    deadlines_timeline = extract_deadlines_timeline(clauses_ast, deal_metadata, language=lang_clean)
    deal_metadata["deadlines_timeline"] = deadlines_timeline
    if bundle_names:
        deal_metadata["supporting_documents"] = bundle_names

    logger.info(f"[contract_graph] Parsed {len(clauses_ast)} clause(s). Domain: {domain_name} | Lang: {lang_clean}")

    # Step 2: Missing Mandatory Clause Gap Analysis & Stamp Duty Advisory
    missing_provisions = detect_missing_mandatory_provisions(
        clauses_ast, domain, clean_text, playbook_rules=rules, language=lang_clean
    )
    stamp_duty_advisory = generate_stamp_duty_advisory(domain, clean_text, language=lang_clean)

    # Step 3: Targeted Multi-Domain + Dynamic Statutory Retrieval
    await _report("RETRIEVING_STATUTES", 50, "Matching clauses against Bangladesh statutory corpus...")
    try:
        statute_state = await retrieve_statutes_node({
            "contract_text": clean_text,
            "domain": domain,
            "playbook_rules": rules,
        })
        retrieved_statutes = statute_state.get("retrieved_statutes", [])
    except Exception as exc:
        logger.error(f"[contract_graph] Statute retrieval failed: {exc}")
        retrieved_statutes = []

    # Step 4a: Deterministic Bangladesh Statutory, Tax & Deal-Preference Checks
    det_findings = run_deterministic_bd_checks(
        clauses_ast=clauses_ast,
        domain=domain,
        full_text=clean_text,
        audited_for=audited_for_clean,
        language=lang_clean,
    )
    pref_findings = run_deal_preference_checks(
        clauses_ast=clauses_ast,
        full_text=clean_text,
        prefs=prefs,
        language=lang_clean,
    )
    det_findings.extend(pref_findings)

    # Step 4b: Perspective-Aware Multi-Finding LLM Audit
    await _report("ANALYZING_CLAUSES", 68, f"Analyzing {len(clauses_ast)} clauses and cross-clause conflicts...")
    all_detected_risks: List[Dict[str, Any]] = []
    overall_best_score = "LOW"
    llm_degraded = False

    AUDIT_BATCH_SIZE = 4

    if len(clauses_ast) <= AUDIT_BATCH_SIZE:
        node_res = await analyze_risk_node({
            "contract_text": clean_text,
            "structured_clauses": clauses_ast,
            "retrieved_statutes": retrieved_statutes,
            "playbook_rules": rules,
            "audited_for": audited_for_clean,
            "domain_name": domain_name,
            "deal_metadata": deal_metadata,
            "language": lang_clean,
        })
        analysis = node_res.get("analysis", {})
        all_detected_risks = analysis.get("detected_risks", [])
        overall_best_score = str(analysis.get("overall_risk_score", "MODERATE")).upper()
        if analysis.get("llm_failed"):
            llm_degraded = True
    else:
        clause_batches = [
            clauses_ast[i:i + AUDIT_BATCH_SIZE]
            for i in range(0, len(clauses_ast), AUDIT_BATCH_SIZE)
        ]
        logger.info(
            f"[contract_graph] Auditing {len(clauses_ast)} clauses across "
            f"{len(clause_batches)} batches (max {AUDIT_BATCH_SIZE} clauses/batch)."
        )

        audit_sem = asyncio.Semaphore(2)

        async def _audit_batch(batch: List[Dict[str, Any]]) -> Dict[str, Any]:
            async with audit_sem:
                batch_text = "\n\n".join([
                    f"Clause {c.get('source_clause_number', idx)}: {c.get('clause_text', '')}"
                    for idx, c in enumerate(batch, 1)
                ])
                res = await analyze_risk_node({
                    "contract_text": batch_text,
                    "structured_clauses": batch,
                    "retrieved_statutes": retrieved_statutes,
                    "playbook_rules": rules,
                    "audited_for": audited_for_clean,
                    "domain_name": domain_name,
                    "deal_metadata": deal_metadata,
                    "language": lang_clean,
                })
                return res.get("analysis", {})

        batch_results = await asyncio.gather(*[_audit_batch(b) for b in clause_batches])
        for b_res in batch_results:
            all_detected_risks.extend(b_res.get("detected_risks", []))
            if b_res.get("llm_failed"):
                llm_degraded = True
            b_score = str(b_res.get("overall_risk_score", "LOW")).upper()
            if _RISK_PRIORITY.get(b_score, 0) > _RISK_PRIORITY.get(overall_best_score, 0):
                overall_best_score = b_score

    # Step 4c: Whole-Contract Cross-Clause Conflict Pass
    cross_findings: List[Dict[str, Any]] = []
    if not llm_degraded and len(clauses_ast) >= 2:
        cross_findings = await analyze_cross_clause_node(
            clauses_ast=clauses_ast,
            deal_metadata=deal_metadata,
            audited_for=audited_for_clean,
            language=lang_clean,
        )

    # Step 5: Merge Multi-Findings Without Dropping Distinct Risks Inside Same Clause
    unique_risks = _deduplicate_findings(
        llm_risks=all_detected_risks,
        det_risks=det_findings,
        cross_risks=cross_findings,
    )

    # Step 6: Real-time Statutory Citation Verification + Statute Text & URL Attachment
    await _report("VERIFYING_CITATIONS", 84, "Verifying statutory citations and grounding verbatim quotes...")
    verified_risks = await _verify_detected_statutes(unique_risks, retrieved_statutes)

    # Step 6b: Anti-hallucination quote grounding (withholds redline if quote unverified)
    verified_risks = _ground_flagged_quotes(verified_risks, clauses_ast, clean_text, language=lang_clean)

    # Step 6c: Deterministic playbook coverage
    verified_risks = _ensure_playbook_coverage(verified_risks, rules)

    # Step 6d: Coverage fill — ensure every parsed clause is represented
    verified_risks = _fill_clause_coverage(verified_risks, clauses_ast, degraded=llm_degraded, language=lang_clean)

    if llm_degraded:
        logger.error("[contract_graph] LLM audit degraded — unanalyzed clauses marked NOT_ANALYZED.")
        overall_best_score = "MODERATE" if overall_best_score == "LOW" else overall_best_score

    # Sort verified risks by natural clause number, then non-compliant severity first
    def _clause_sort_key(r: Dict[str, Any]) -> tuple:
        raw = str(r.get("source_clause_number") or r.get("clause_number") or "").strip()
        m = re.search(r"\d+", raw)
        num = int(m.group()) if m else 999
        sev = str(r.get("severity", "")).upper()
        sev_rank = 0 if sev == "CRITICAL" else (1 if sev == "HIGH" else (2 if sev in ("MODERATE", "MEDIUM") else 3))
        return (num, sev_rank)

    verified_risks.sort(key=_clause_sort_key)

    # Assign stable sequential finding IDs (F-01, F-02, ...) to non-compliant findings
    f_counter = 1
    for r in verified_risks:
        if not r.get("is_compliant") and str(r.get("severity", "")).upper() != "COMPLIANT":
            r["finding_id"] = f"F-{f_counter:02d}"
            f_counter += 1
        else:
            r["finding_id"] = ""

    # Step 7: Structured Executive Decision Synthesis
    await _report("SYNTHESIZING_MEMO", 94, "Synthesizing executive decision and legal memorandum...")
    synth_res = await synthesize_summary_node(
        detected_risks=verified_risks,
        missing_provisions=missing_provisions,
        audited_for=audited_for_clean,
        domain_name=domain_name,
        contract_title=classification.get("party_a", "Contract"),
        deal_metadata=deal_metadata,
        language=lang_clean,
    )
    if isinstance(synth_res, dict):
        memo_summary = synth_res.get("memo_summary", "")
        executive_decision = synth_res.get("executive_decision", {})
    else:
        # Backward compatibility for tests monkeypatching synthesize_summary_node -> str
        memo_summary = str(synth_res)
        executive_decision = {}

    if llm_degraded:
        memo_summary = (
            "INCOMPLETE AUDIT: The automated analysis engine was unavailable for part of this review; "
            "provisions marked NOT_ANALYZED require manual legal review before relying on this memorandum.\n\n"
            + str(memo_summary)
        )

    verified_citations_count = sum(1 for r in verified_risks if r.get("is_statute_verified"))

    return {
        "overall_risk_score": overall_best_score,
        "memo_summary": memo_summary,
        "executive_decision": executive_decision,
        "detected_risks": verified_risks,
        "missing_provisions": missing_provisions,
        "domain": domain,
        "domain_name": domain_name,
        "party_a": classification["party_a"],
        "party_b": classification["party_b"],
        "deal_metadata": deal_metadata,
        "stamp_duty_advisory": stamp_duty_advisory,
        "audited_for": audited_for_clean,
        "total_parsed_clauses": len(clauses_ast),
        "verified_citations_count": verified_citations_count,
        "engine_version": ENGINE_VERSION,
        "language": lang_clean,
        "llm_degraded": llm_degraded,
    }


def analyze_contract_risk(
    contract_text: str,
    playbook_rules: Optional[List[Dict[str, Any]]] = None,
    audited_for: str = "CLIENT",
    language: str = "en",
) -> Dict[str, Any]:
    """Synchronous fallback (scripts / testing use only)."""
    return asyncio.run(
        analyze_contract_risk_async(contract_text, playbook_rules, audited_for, language)
    )
