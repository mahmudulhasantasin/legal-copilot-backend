import asyncio
import hashlib
import json
import os
import re
import time
import uuid
import logging
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Dict, Any, Callable, Awaitable
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, desc, or_
from sqlalchemy.ext.asyncio import AsyncSession
from supabase import create_client, Client

from app.config import settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.uploads import read_upload_limited, validate_and_scan_upload
from app.core.security import get_current_user, check_and_deduct_credits, refund_credits
from app.core.pricing import get_audit_cost, get_service_cost, get_lawyer_verification_split
from app.models.user import User, UserRole, CreditTxType, MemberApprovalStatus
from app.models.lawyer import LawyerProfile           # ✅ NEW — for GET /{id}
from app.models.memo import Contract, ContractMemo, RiskLevel, HITLStatus
from app.models.playbook import CompanyPlaybook
from app.services.clause_segmenter import detect_document_language
from app.services.ingestion import extract_text_from_file, sanitize_pii_reversible
from app.services.contract_enhancements import (
    create_share_token,
    deal_preferences_to_playbook_rules,
    extract_source_pages,
    parse_deal_preferences,
    verify_share_token,
)
from app.services.sandbox_parser import extract_text_sandboxed
from app.agents.contract_graph import analyze_contract_risk_async
from app.services.lawyer_assignment import generate_initial_offer
from app.services.metrics import track_event, timed_event
from app.services.redline_generator import build_redlined_docx

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/contracts", tags=["Contract Audit & HITL"])

# ──────────────────────────────────────────────────────────
# SUPABASE SETUP
# ──────────────────────────────────────────────────────────
SUPABASE_URL = getattr(settings, "SUPABASE_URL", "")
SUPABASE_KEY = getattr(settings, "SUPABASE_SERVICE_KEY", "")
BUCKET_NAME = "contracts"


def get_supabase() -> Client:
    if not SUPABASE_URL or not SUPABASE_KEY:
        logger.warning("Supabase credentials missing. File uploads will fail.")
        return None
    return create_client(SUPABASE_URL, SUPABASE_KEY)


# ──────────────────────────────────────────────────────────
# SCHEMAS
# ──────────────────────────────────────────────────────────

class ClauseAnalysisItem(BaseModel):
    finding_id: Optional[str] = None
    clause_number: Optional[str] = ""
    clause_title: Optional[str] = ""
    page_number: Optional[int] = None
    clause_type: Optional[str] = "OTHER"
    finding_category: Optional[str] = None
    risk_level: Optional[str] = "MODERATE"
    priority: Optional[str] = "CONSIDER"
    confidence: Optional[str] = "HIGH"
    original_text: Optional[str] = ""
    is_quote_grounded: Optional[bool] = True
    statute_reference: Optional[str] = None
    statute_text: Optional[str] = None
    statute_url: Optional[str] = None
    verification_status: Optional[str] = None
    issue_headline: Optional[str] = None
    legal_explanation: Optional[str] = None
    commercial_impact: Optional[str] = None
    missing_information: Optional[str] = None
    proposed_safe_redline: Optional[str] = None
    fallback_position: Optional[str] = None
    redline_mode: Optional[str] = None
    is_compliant: Optional[bool] = False
    statutory_status: Optional[str] = None
    is_statute_verified: Optional[bool] = False
    statute_verified_label: Optional[str] = None
    commercial_risk: Optional[str] = None
    negotiation_guidance: Optional[str] = None
    counterparty_pushback: Optional[str] = None


class ContractMemoResponse(BaseModel):
    memo_id: int
    contract_id: int
    title: str
    overall_risk: RiskLevel
    risk_grade: str = "MODERATE"
    risk_score: int
    executive_summary: str
    executive_decision: Optional[Dict[str, Any]] = None
    risk_factors: Optional[List[Dict[str, Any]]] = None
    counts: Dict[str, int]
    clauses: List[ClauseAnalysisItem]
    missing_provisions: Optional[List[Dict[str, Any]]] = None
    domain: Optional[str] = None
    domain_name: Optional[str] = None
    party_a: Optional[str] = None
    party_b: Optional[str] = None
    deal_metadata: Optional[Dict[str, Any]] = None
    audit_metadata: Optional[Dict[str, Any]] = None
    audited_for: Optional[str] = "CLIENT"
    stamp_duty_advisory: Optional[str] = None
    hitl_status: HITLStatus
    lawyer_name: Optional[str] = None
    lawyer_notes: Optional[str] = None
    lawyer_signature: Optional[str] = None
    lawyer_verified_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    pii_redactions_count: Optional[int] = 0
    language: Optional[str] = "en"
    document_sha256: Optional[str] = None
    source_pages: Optional[List[Dict[str, Any]]] = None
    deadlines_timeline: Optional[List[Dict[str, Any]]] = None
    supporting_documents: Optional[List[str]] = None


class RequestVerificationResponse(BaseModel):
    status: str
    memo_id: int
    message: str
    credits_deducted: int
    assigned_lawyer_id: Optional[int] = None
    assigned_lawyer_name: Optional[str] = None


# ──────────────────────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────────────────────

_CLAUSE_TYPE_WEIGHTS: Dict[str, float] = {
    "LIABILITY_CAP": 3.0,
    "INDEMNITY": 3.0,
    "TITLE_OWNERSHIP": 2.8,
    "ENCUMBRANCE_MORTGAGE": 2.6,
    "TERMINATION": 2.5,
    "PAYMENT_PENALTY": 2.5,
    "IP": 2.5,
    "DATA_PROTECTION": 2.5,
    "NON_COMPETE": 2.5,
    "REGISTRATION_STAMP": 2.5,
    "POSSESSION_DELIVERY": 2.2,
    "DISPUTE": 2.0,
    "TAX_TDS_VDS": 2.0,
    "AMENDMENT": 1.8,
    "TIMELINE_DELIVERY": 1.8,
    "CONFIDENTIALITY": 1.8,
    "WARRANTY": 1.5,
    "FORCE_MAJEURE": 1.5,
    "SCOPE": 1.5,
    "GOVERNING_LAW": 1.5,
    "PARTIES": 1.0,
    "BOILERPLATE": 0.8,
    "OTHER": 1.2,
}

_CLAUSE_TYPE_LABELS: Dict[str, str] = {
    "LIABILITY_CAP": "Liability & Damages Cap",
    "INDEMNITY": "Indemnification Exposure",
    "TITLE_OWNERSHIP": "Title & Ownership Verification",
    "ENCUMBRANCE_MORTGAGE": "Encumbrance & Lien Risk",
    "TERMINATION": "Termination & Restitution",
    "PAYMENT_PENALTY": "Payment Terms & Penalties",
    "IP": "Intellectual Property Rights",
    "DATA_PROTECTION": "Data Privacy & Security",
    "NON_COMPETE": "Restraint of Trade / Non-Compete",
    "REGISTRATION_STAMP": "Registration & Stamp Compliance",
    "POSSESSION_DELIVERY": "Possession & Handover",
    "DISPUTE": "Dispute Forum & Arbitration",
    "TAX_TDS_VDS": "Tax / TDS & VAT Allocation",
    "AMENDMENT": "Amendment & Variation Controls",
    "TIMELINE_DELIVERY": "Timelines & Deadlines",
    "CONFIDENTIALITY": "Confidentiality & Vicarious Liability",
    "WARRANTY": "Warranties & Maintenance",
    "FORCE_MAJEURE": "Force Majeure & Frustration",
    "SCOPE": "Scope & Change Control",
    "GOVERNING_LAW": "Governing Law & Jurisdiction",
    "PARTIES": "Party Authority & Identification",
    "BOILERPLATE": "General Boilerplate",
    "REMAINING_DOMAINS": "Other Risk Domains",
    "OTHER": "Other Contractual Terms",
}

_DOMAIN_INFER_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("REGISTRATION_STAMP", ("registration", "sub-registrar", "stamp", "17a", "17(1)", "specific relief", "নিবন্ধন", "রেজিস্ট্রেশন", "সাব-রেজিস্ট্রার", "স্ট্যাম্প", "বায়না")),
    ("TITLE_OWNERSHIP", ("title", "ownership", "khatian", "porcha", "mutation", "chain of title", "মালিকানা", "স্বত্ব", "খতিয়ান", "পর্চা", "নামজারি", "দাগ")),
    ("ENCUMBRANCE_MORTGAGE", ("encumbrance", "mortgage", "lien", "charge", "pledge", "দায়বদ্ধ", "বন্ধক", "দায়মুক্ত", "তৃতীয় পক্ষের দাবি")),
    ("POSSESSION_DELIVERY", ("possession", "handover", "vacant possession", "দখল", "হস্তান্তর")),
    ("PAYMENT_PENALTY", ("payment", "earnest", "forfeit", "installment", "penalty", "liquidated", "interest", "consideration", "sec 74", "section 74", "মূল্য", "অর্থ", "পরিশোধ", "কিস্তি", "বাজেয়াপ্ত", "সুদ", "জরিমানা")),
    ("TERMINATION", ("terminat", "rescind", "rescission", "cancel", "refund", "restitution", "বাতিল", "রদ", "ফেরত")),
    ("TAX_TDS_VDS", ("tax", "tds", "vat", "vds", "revenue", "khajna", "কর", "ভ্যাট", "খাজনা", "ভূমি উন্নয়ন")),
    ("INDEMNITY", ("indemnif", "hold harmless", "ক্ষতিপূরণ", "দায়মুক্তি")),
    ("LIABILITY_CAP", ("liability", "cap", "consequential", "damages", "সীমিত দায়")),
    ("TIMELINE_DELIVERY", ("timeline", "deadline", "milestone", "completion", "extension", "সময়সীমা", "তারিখ", "মেয়াদ")),
    ("WARRANTY", ("warrant", "defect", "maintenance", "defect liability", "রক্ষণাবেক্ষণ", "ত্রুটি")),
    ("DISPUTE", ("arbitrat", "dispute", "litigation", "tribunal", "jurisdiction", "সালিশ", "বিরোধ", "আদালত")),
    ("FORCE_MAJEURE", ("force majeure", "act of god", "frustration", "দৈব", "প্রাকৃতিক দুর্যোগ")),
    ("PARTIES", ("party", "authority", "schedule", "description of property", "তফসিল", "প্রথম পক্ষ", "দ্বিতীয় পক্ষ", "পরিচয়")),
)


def _infer_clause_type(clause: dict) -> str:
    raw = str(clause.get("clause_type") or "").strip().upper()
    if raw and raw != "OTHER" and raw in _CLAUSE_TYPE_WEIGHTS:
        return raw
    blob = " ".join([
        str(clause.get("clause_title") or ""),
        str(clause.get("issue_headline") or ""),
        str(clause.get("violated_law") or ""),
        str(clause.get("original_text") or clause.get("flagged_text") or "")[:300],
    ]).lower()
    for domain, keywords in _DOMAIN_INFER_RULES:
        if any(kw in blob for kw in keywords):
            return domain
    return raw if raw in _CLAUSE_TYPE_WEIGHTS else "OTHER"


def _reconcile_risk_factors(
    bucket_points: Dict[str, Dict[str, Any]],
    total_weighted_points: float,
    target_score: int,
) -> List[Dict[str, Any]]:
    """
    Partitions target_score across top risk domains (+ a Remaining Domains bucket
    if > 6 domains exist) using Largest Remainder apportionment so contributions
    ALWAYS sum exactly to target_score.
    """
    if total_weighted_points <= 0 or target_score <= 0 or not bucket_points:
        return []

    sorted_buckets = sorted(bucket_points.values(), key=lambda x: x["raw_points"], reverse=True)
    if len(sorted_buckets) > 6:
        displayed = list(sorted_buckets[:5])
        tail = sorted_buckets[5:]
        displayed.append({
            "key": "REMAINING_DOMAINS",
            "label": _CLAUSE_TYPE_LABELS["REMAINING_DOMAINS"],
            "count": sum(int(b["count"]) for b in tail),
            "weight": 1.0,
            "raw_points": sum(float(b["raw_points"]) for b in tail),
        })
    else:
        displayed = list(sorted_buckets)

    exact_shares = [(float(b["raw_points"]) / total_weighted_points) * target_score for b in displayed]
    floors = [int(x) for x in exact_shares]
    remainder = target_score - sum(floors)
    if remainder > 0:
        order = sorted(range(len(displayed)), key=lambda i: (exact_shares[i] - floors[i], exact_shares[i]), reverse=True)
        for i in order[:remainder]:
            floors[i] += 1

    return [
        {
            "key": b["key"],
            "label": b["label"],
            "count": b["count"],
            "weight": b["weight"],
            "contribution": floors[idx],
        }
        for idx, b in enumerate(displayed)
        if floors[idx] > 0
    ]


def _calculate_metrics(
    clauses: List[dict],
    missing_provisions: Optional[List[dict]] = None,
    target_score: Optional[int] = None,
) -> tuple[Dict[str, int], int, RiskLevel, str, List[Dict[str, Any]]]:
    """
    Explainable weighted risk scoring model:
    Computes normalized score (0-100) from clause-type materiality weights x severity
    plus mandatory missing-provision gaps, without inflating compliant counts.
    """
    critical = 0
    high = 0
    review = 0
    low = 0
    compliant = 0
    not_analyzed = 0

    bucket_points: Dict[str, Dict[str, Any]] = {}
    total_weighted_points = 0.0

    for c in clauses:
        sev = str(c.get("risk_level") or c.get("severity") or "").upper()
        raw_sev = str(c.get("severity") or sev).upper()
        status = str(c.get("statutory_status") or "").upper()
        is_comp = bool(c.get("is_compliant"))

        if raw_sev == "NOT_ANALYZED" or status == "REVIEW_REQUIRED" and sev == "NOT_ANALYZED":
            not_analyzed += 1
            sev_mult = 0.35
        elif is_comp or sev in ("COMPLIANT",):
            compliant += 1
            sev_mult = 0.0
        elif raw_sev == "CRITICAL" or sev == "CRITICAL":
            critical += 1
            high += 1
            sev_mult = 1.0
        elif sev in ("HIGH", "HIGH RISK"):
            high += 1
            sev_mult = 0.85
        elif sev in ("MODERATE", "MEDIUM", "REVIEW NEEDED"):
            review += 1
            sev_mult = 0.45
        elif sev == "LOW":
            if status == "FULLY_COMPLIANT":
                compliant += 1
                sev_mult = 0.0
            else:
                low += 1
                sev_mult = 0.15
        else:
            compliant += 1
            sev_mult = 0.0

        if sev_mult > 0:
            ctype = _infer_clause_type(c)
            weight = _CLAUSE_TYPE_WEIGHTS.get(ctype, 1.2)
            pts = weight * sev_mult * 7.5
            total_weighted_points += pts
            if ctype not in bucket_points:
                bucket_points[ctype] = {
                    "key": ctype,
                    "label": _CLAUSE_TYPE_LABELS.get(ctype, ctype.replace("_", " ").title()),
                    "count": 0,
                    "weight": weight,
                    "raw_points": 0.0,
                }
            bucket_points[ctype]["count"] += 1
            bucket_points[ctype]["raw_points"] += pts

    missing_list = missing_provisions or []
    missing_count = len(missing_list)
    if missing_count > 0:
        missing_pts = 0.0
        for m in missing_list:
            m_sev = str(m.get("severity") or "MODERATE").upper()
            missing_pts += 9.0 if m_sev in ("CRITICAL", "HIGH") else 5.0
        total_weighted_points += missing_pts
        bucket_points["MISSING_PROVISIONS"] = {
            "key": "MISSING_PROVISIONS",
            "label": "Missing Protective Provisions",
            "count": missing_count,
            "weight": 2.0,
            "raw_points": missing_pts,
        }

    # Bounded smooth saturation onto 0-100 so 3 findings don't artificially max out at 100/100
    if total_weighted_points <= 0:
        score = 0
    else:
        raw_norm = round(100.0 * (1.0 - (2.718281828 ** (-total_weighted_points / 55.0))))
        score = min(98 if (critical + high) < 6 else 100, max(12, raw_norm))

    effective_score = target_score if target_score is not None else score
    risk_factors = _reconcile_risk_factors(bucket_points, total_weighted_points, effective_score)

    if critical > 0 or high >= 2 or score >= 60:
        overall = RiskLevel.HIGH
        risk_grade = "HIGH"
    elif high == 1 or review > 0 or missing_count > 0 or not_analyzed > 0 or score >= 30:
        overall = RiskLevel.MODERATE
        risk_grade = "MODERATE"
    else:
        overall = RiskLevel.LOW
        risk_grade = "LOW"

    counts = {
        "critical": critical,
        "high_risk": high,
        "review_needed": review,
        "low_risk": low,
        "compliant": compliant,
        "not_analyzed": not_analyzed,
        "missing_count": missing_count,
    }
    return counts, score, overall, risk_grade, risk_factors


async def _upload_to_supabase(file_bytes: bytes, filename: str, user_id: int, content_type: str) -> str:
    """Uploads file to Supabase and returns the storage path."""
    supabase = get_supabase()
    if not supabase:
        raise HTTPException(500, "Storage service is not configured.")

    safe_filename = re.sub(r'[^a-zA-Z0-9.\-]', '_', filename)
    safe_name = f"u_{user_id}_{uuid.uuid4().hex[:8]}_{safe_filename}"
    file_path = safe_name

    try:
        res = supabase.storage.from_(BUCKET_NAME).upload(
            path=file_path,
            file=file_bytes,
            file_options={"content-type": content_type or "application/octet-stream"}
        )
        return file_path
    except Exception as e:
        logger.error(f"[Supabase] Upload failed: {e}")
        raise HTTPException(500, "Failed to upload document to secure storage.")


# ──────────────────────────────────────────────────────────
# EPHEMERAL PII CACHE & ASYNC AUDIT JOB REGISTRY
# ──────────────────────────────────────────────────────────

_PII_CACHE_TTL_S = 7200  # 2 hours in memory only (never persisted to DB)
_PII_RESTORE_CACHE: Dict[tuple, Dict[str, Any]] = {}

_AUDIT_JOB_TTL_S = 3600
_AUDIT_JOBS: Dict[str, Dict[str, Any]] = {}

_STAGE_LABELS = {
    "EXTRACTING_TEXT": "Extracting text & running OCR",
    "SCRUBBING_PII": "Scrubbing sensitive PII locally",
    "PARSING_CLAUSES": "Segmenting clauses & deal metadata",
    "RETRIEVING_STATUTES": "Matching Bangladesh statutory corpus",
    "ANALYZING_CLAUSES": "Auditing clauses & cross-document risks",
    "VERIFYING_CITATIONS": "Verifying statutory citations & quotes",
    "SYNTHESIZING_MEMO": "Synthesizing executive decision & redlines",
    "COMPLETED": "Audit completed",
    "FAILED": "Audit failed",
}


def _store_ephemeral_pii_map(user_id: int, contract_id: int, token_map: Dict[str, str]) -> None:
    if not token_map:
        return
    now = time.time()
    for k in [key for key, v in _PII_RESTORE_CACHE.items() if v.get("expires_at", 0) < now]:
        _PII_RESTORE_CACHE.pop(k, None)
    if len(_PII_RESTORE_CACHE) >= 300:
        oldest_key = min(_PII_RESTORE_CACHE, key=lambda k: _PII_RESTORE_CACHE[k].get("expires_at", 0))
        _PII_RESTORE_CACHE.pop(oldest_key, None)
    _PII_RESTORE_CACHE[(user_id, contract_id)] = {
        "expires_at": now + _PII_CACHE_TTL_S,
        "token_map": token_map,
    }


def _get_ephemeral_pii_map(user_id: int, contract_id: int) -> Optional[Dict[str, str]]:
    entry = _PII_RESTORE_CACHE.get((user_id, contract_id))
    if not entry:
        return None
    if entry.get("expires_at", 0) < time.time():
        _PII_RESTORE_CACHE.pop((user_id, contract_id), None)
        return None
    return entry.get("token_map")


def _prune_audit_jobs() -> None:
    now = time.time()
    for jid in [k for k, v in _AUDIT_JOBS.items() if v.get("expires_at", 0) < now]:
        _AUDIT_JOBS.pop(jid, None)


def _coerce_clause_item(c: Dict[str, Any]) -> ClauseAnalysisItem:
    return ClauseAnalysisItem(
        **{
            **c,
            "clause_number": str(c.get("clause_number") or ""),
            "clause_title": str(c.get("clause_title") or c.get("title") or "Clause"),
            "risk_level": str(c.get("risk_level") or "MODERATE"),
            "original_text": str(c.get("original_text") or ""),
            "is_compliant": bool(c.get("is_compliant", False)),
        }
    )


def _is_assigned_lawyer_for_memo(current_user: User, memo: Optional[ContractMemo]) -> bool:
    if current_user.role != UserRole.LAWYER or not memo:
        return False
    lp = getattr(current_user, "lawyer_profile", None)
    if not lp:
        return False
    return memo.lawyer_id == lp.id or memo.hitl_current_offer_id == lp.id


def _build_memo_response(
    *,
    contract: Contract,
    memo: ContractMemo,
    counts: Dict[str, int],
    risk_grade_str: str,
    risk_factors: List[Dict[str, Any]],
    lawyer_name: Optional[str] = None,
    include_lawyer_notes: bool = True,
) -> ContractMemoResponse:
    deal_meta = memo.deal_metadata or {}
    audit_meta = memo.audit_metadata or {}
    source_pages = audit_meta.get("source_pages") if isinstance(audit_meta.get("source_pages"), list) else None
    clean_audit_meta = {k: v for k, v in audit_meta.items() if k != "source_pages"}
    return ContractMemoResponse(
        memo_id=memo.id,
        contract_id=contract.id,
        title=contract.title,
        overall_risk=memo.overall_risk,
        risk_grade=risk_grade_str,
        risk_score=memo.risk_score,
        executive_summary=memo.executive_summary or "",
        executive_decision=memo.executive_decision or {},
        risk_factors=risk_factors,
        counts=counts,
        clauses=[_coerce_clause_item(c) for c in (memo.clauses_analysis or []) if isinstance(c, dict)],
        missing_provisions=memo.missing_provisions or [],
        domain=memo.domain,
        domain_name=memo.domain_name,
        party_a=memo.party_a,
        party_b=memo.party_b,
        deal_metadata=deal_meta,
        audit_metadata=clean_audit_meta,
        audited_for=memo.audited_for or "CLIENT",
        stamp_duty_advisory=memo.stamp_duty_advisory,
        hitl_status=memo.hitl_status,
        lawyer_name=lawyer_name,
        lawyer_notes=memo.lawyer_notes if include_lawyer_notes else None,
        lawyer_signature=memo.lawyer_signature,
        lawyer_verified_at=memo.lawyer_verified_at,
        completed_at=memo.completed_at,
        pii_redactions_count=memo.pii_redactions_count or 0,
        language=clean_audit_meta.get("language", "en"),
        document_sha256=getattr(contract, "document_sha256", None) or clean_audit_meta.get("document_sha256"),
        source_pages=source_pages,
        deadlines_timeline=deal_meta.get("deadlines_timeline") or [],
        supporting_documents=deal_meta.get("supporting_documents") or [],
    )


async def _prepare_upload_bundle(
    file: UploadFile,
    supporting_files: List[UploadFile],
) -> Dict[str, Any]:
    allowed_types = [".pdf", ".docx", ".doc", ".png", ".jpg", ".jpeg", ".txt"]
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in allowed_types:
        raise HTTPException(400, f"Unsupported file format. Allowed: {', '.join(allowed_types)}")

    max_file_bytes = settings.MAX_CONTRACT_UPLOAD_MB * 1024 * 1024
    file_bytes = await read_upload_limited(file, max_file_bytes)
    safe_content_type = await validate_and_scan_upload(file_bytes, ext)

    try:
        raw_text = await extract_text_sandboxed(file.filename or f"upload{ext}", file_bytes, include_page_markers=True)
    except json.JSONDecodeError as je:
        logger.error(f"[Ingestion] Parser returned malformed JSON: {je}")
        raise HTTPException(400, "Could not read text from the uploaded file.")
    except ValueError as ve:
        raise HTTPException(400, str(ve))
    except Exception as e:
        logger.error(f"[Ingestion] Extraction failed: {e}")
        raise HTTPException(400, "Could not read text from the uploaded file.")

    if not raw_text.strip():
        raise HTTPException(400, "The uploaded document contains no readable text.")

    supporting_docs: List[Dict[str, str]] = []
    for sup_file in (supporting_files or [])[:3]:
        if not sup_file or not sup_file.filename:
            continue
        sup_ext = os.path.splitext(sup_file.filename)[1].lower()
        if sup_ext not in allowed_types:
            raise HTTPException(400, f"Unsupported supporting file format: {sup_file.filename}")
        sup_bytes = await read_upload_limited(sup_file, max_file_bytes)
        await validate_and_scan_upload(sup_bytes, sup_ext)
        try:
            sup_text = await extract_text_sandboxed(sup_file.filename, sup_bytes, include_page_markers=False)
        except Exception as exc:
            raise HTTPException(400, f"Could not read supporting file {sup_file.filename}: {exc}")
        if sup_text.strip():
            supporting_docs.append({"filename": sup_file.filename, "text": sup_text})

    return {
        "ext": ext,
        "filename": file.filename or f"contract{ext}",
        "file_bytes": file_bytes,
        "safe_content_type": safe_content_type,
        "raw_text": raw_text,
        "supporting_docs": supporting_docs,
        "document_sha256": hashlib.sha256(file_bytes).hexdigest(),
    }


_AUDIT_ENGINE_VERSION = "3.0.1"


def _compute_audit_cache_key(
    *,
    document_sha256: str,
    audited_for: str,
    language: str,
    enterprise_id: Optional[int],
    playbook_rules: List[Dict[str, Any]],
    supporting_docs: List[Dict[str, str]],
    engine_version: str = _AUDIT_ENGINE_VERSION,
) -> str:
    """Compute a deterministic composite cache key scoped to audit parameters."""
    sup_sig = [
        {
            "filename": d.get("filename", ""),
            "sha256": hashlib.sha256((d.get("text") or "").encode("utf-8")).hexdigest(),
        }
        for d in (supporting_docs or [])
    ]
    payload = {
        "document_sha256": document_sha256,
        "audited_for": audited_for,
        "language": language,
        "enterprise_id": enterprise_id,
        "playbook_rules": playbook_rules or [],
        "supporting_docs": sup_sig,
        "engine_version": engine_version,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def _find_cached_audit_memo(
    *,
    db: AsyncSession,
    current_user: User,
    document_sha256: str,
    audited_for_clean: str,
    cache_key: str,
) -> Optional[tuple[Contract, ContractMemo]]:
    """
    Look up a prior non-degraded ContractMemo matching the exact composite key
    within the same user (or same enterprise workspace) to prevent cross-tenant leaks.
    """
    stmt = (
        select(Contract, ContractMemo)
        .join(ContractMemo, Contract.id == ContractMemo.contract_id)
        .where(
            Contract.document_sha256 == document_sha256,
            Contract.deleted_at == None,
            ContractMemo.audited_for == audited_for_clean,
        )
    )
    if current_user.is_enterprise_user and current_user.enterprise_id:
        stmt = stmt.where(Contract.enterprise_id == current_user.enterprise_id)
    else:
        stmt = stmt.where(
            Contract.user_id == current_user.id,
            Contract.enterprise_id == None,
        )
    stmt = stmt.order_by(Contract.created_at.desc(), Contract.id.desc()).limit(10)
    rows = (await db.execute(stmt)).all()
    for prev_contract, prev_memo in rows:
        meta = prev_memo.audit_metadata or {}
        if meta.get("llm_degraded"):
            continue
        if meta.get("cache_key") == cache_key:
            return prev_contract, prev_memo
    return None


async def _execute_contract_audit(
    *,
    db: AsyncSession,
    current_user: User,
    bundle: Dict[str, Any],
    title: Optional[str],
    audited_for: Optional[str],
    language: Optional[str],
    deal_preferences: Optional[str],
    progress_cb: Optional[Callable[[str, int, str], Awaitable[None]]] = None,
) -> ContractMemoResponse:
    async def _emit(stage: str, pct: int, detail: str) -> None:
        if progress_cb is not None:
            try:
                await progress_cb(stage, pct, detail)
            except Exception:
                pass

    await _emit("SCRUBBING_PII", 25, "Masking personal identifiers prior to analysis...")
    raw_text = bundle["raw_text"]
    sanitized_text, pii_stats, token_map = sanitize_pii_reversible(raw_text)
    if pii_stats.get("total", 0) > 0:
        logger.info(f"[PII Redactor] Sanitized {pii_stats['total']} PII items from contract {bundle['filename']}")

    sanitized_supporting: List[Dict[str, str]] = []
    for sdoc in bundle.get("supporting_docs") or []:
        s_clean, s_stats, s_map = sanitize_pii_reversible(sdoc["text"])
        token_map.update(s_map)
        pii_stats["total"] = int(pii_stats.get("total", 0)) + int(s_stats.get("total", 0))
        sanitized_supporting.append({"filename": sdoc["filename"], "text": s_clean})

    storage_path = await _upload_to_supabase(
        bundle["file_bytes"], bundle["filename"], current_user.id, bundle["safe_content_type"]
    )

    playbook_rules: List[Dict[str, Any]] = []
    if current_user.is_enterprise_user and current_user.enterprise_id:
        pb = await db.scalar(
            select(CompanyPlaybook)
            .where(
                CompanyPlaybook.enterprise_id == current_user.enterprise_id,
                CompanyPlaybook.is_active == True,
            )
            .order_by(CompanyPlaybook.created_at.desc(), CompanyPlaybook.id.desc())
        )
        if pb and pb.rules_json:
            playbook_rules = list(pb.rules_json)

    parsed_prefs = parse_deal_preferences(deal_preferences)
    if parsed_prefs:
        playbook_rules.extend(deal_preferences_to_playbook_rules(parsed_prefs))

    lang_clean = detect_document_language(raw_text, fallback=language or "en")
    audited_for_clean = (audited_for or "CLIENT").upper()
    doc_sha256 = bundle["document_sha256"]
    ent_scope_id = current_user.enterprise_id if current_user.is_enterprise_user else None
    cache_key = _compute_audit_cache_key(
        document_sha256=doc_sha256,
        audited_for=audited_for_clean,
        language=lang_clean,
        enterprise_id=ent_scope_id,
        playbook_rules=playbook_rules,
        supporting_docs=bundle.get("supporting_docs") or [],
    )

    cached_hit = await _find_cached_audit_memo(
        db=db,
        current_user=current_user,
        document_sha256=doc_sha256,
        audited_for_clean=audited_for_clean,
        cache_key=cache_key,
    )
    if cached_hit is not None:
        _, cached_memo = cached_hit
        await _emit("COMPLETED", 95, "Matched verified SHA-256 audit cache (0 LLM tokens used).")
        cached_clauses = list(cached_memo.clauses_analysis or [])
        cached_missing = list(cached_memo.missing_provisions or [])
        counts, risk_score, risk_enum, risk_grade_str, risk_factors = _calculate_metrics(
            cached_clauses, cached_missing, target_score=cached_memo.risk_score
        )
        prev_meta = dict(cached_memo.audit_metadata or {})
        prev_meta.update({
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "cache_hit": True,
            "cache_key": cache_key,
            "cached_from_memo_id": cached_memo.id,
        })
        contract = Contract(
            user_id=current_user.id,
            enterprise_id=ent_scope_id,
            title=title or bundle["filename"],
            original_filename=bundle["filename"],
            file_path=storage_path,
            file_size_mb=round(len(bundle["file_bytes"]) / (1024 * 1024), 2),
            file_mime_type=bundle["safe_content_type"],
            document_sha256=doc_sha256,
            is_workspace_shared=bool(current_user.is_enterprise_user and current_user.enterprise_id),
        )
        db.add(contract)
        await db.flush()

        memo = ContractMemo(
            contract_id=contract.id,
            overall_risk=risk_enum,
            risk_score=risk_score,
            executive_summary=cached_memo.executive_summary,
            clauses_analysis=cached_clauses,
            domain=cached_memo.domain,
            domain_name=cached_memo.domain_name,
            audited_for=audited_for_clean,
            party_a=cached_memo.party_a,
            party_b=cached_memo.party_b,
            missing_provisions=cached_missing,
            stamp_duty_advisory=cached_memo.stamp_duty_advisory,
            deal_metadata=dict(cached_memo.deal_metadata or {}),
            executive_decision=dict(cached_memo.executive_decision or {}),
            risk_factors=risk_factors,
            audit_metadata=prev_meta,
            pii_redactions_count=int(pii_stats.get("total", 0)),
            high_risk_count=counts["high_risk"],
            moderate_risk_count=counts["review_needed"],
            compliant_count=counts["compliant"],
            hitl_status=HITLStatus.NOT_REQUESTED,
        )
        db.add(memo)
        await track_event(
            db, "audit_cache_hit",
            user_id=current_user.id,
            event_data={"document_sha256": doc_sha256, "cached_from_memo_id": cached_memo.id},
            commit=False,
        )
        await db.commit()
        await db.refresh(contract)
        await db.refresh(memo)
        _store_ephemeral_pii_map(current_user.id, contract.id, token_map)
        return _build_memo_response(
            contract=contract,
            memo=memo,
            counts=counts,
            risk_grade_str=risk_grade_str,
            risk_factors=risk_factors,
        )

    async with timed_event(
        db, "audit_completed",
        user_id=current_user.id,
        event_data={
            "file_ext": bundle["ext"],
            "has_playbook": bool(playbook_rules),
            "audited_for": audited_for_clean,
            "pii_redacted_count": pii_stats.get("total", 0),
            "supporting_docs_count": len(sanitized_supporting),
        },
        commit=False,
    ):
        agent_output = await analyze_contract_risk_async(
            contract_text=sanitized_text,
            playbook_rules=playbook_rules,
            audited_for=audited_for_clean,
            language=lang_clean,
            deal_preferences=parsed_prefs,
            supporting_docs=sanitized_supporting,
            progress_cb=progress_cb,
        )

    detected_risks = agent_output.get("detected_risks", [])
    missing_provisions = agent_output.get("missing_provisions", [])
    stamp_duty_advisory = agent_output.get("stamp_duty_advisory", "")
    memo_summary = agent_output.get("memo_summary", "Contract analyzed successfully.")
    executive_decision = agent_output.get("executive_decision") or {}
    deal_metadata = agent_output.get("deal_metadata") or {}

    lang_clean = str(agent_output.get("language") or lang_clean)
    ui_clauses = []
    for idx, risk in enumerate(detected_risks, start=1):
        severity = str(risk.get("severity", "MODERATE")).upper()
        is_comp = severity in ["COMPLIANT"] or bool(risk.get("is_compliant", False))

        if severity == "CRITICAL":
            risk_label = "CRITICAL"
        elif severity == "HIGH":
            risk_label = "HIGH"
        elif severity in ("MODERATE", "MEDIUM"):
            risk_label = "MODERATE"
        elif severity == "NOT_ANALYZED":
            risk_label = "NOT_ANALYZED"
            is_comp = False
        elif severity == "LOW" and not is_comp:
            risk_label = "LOW"
        else:
            risk_label = "LOW"
            is_comp = True

        raw_c_num = str(risk.get("source_clause_number") or risk.get("clause_number") or idx).strip()
        if not raw_c_num.startswith("§") and not raw_c_num.lower().startswith("clause") and not raw_c_num.startswith("ধারা") and "§" not in raw_c_num:
            clause_num_str = f"ধারা {raw_c_num}" if lang_clean == "bn" else f"Clause {raw_c_num}"
        else:
            clause_num_str = raw_c_num

        ui_clauses.append({
            "finding_id": risk.get("finding_id") or "",
            "clause_number": clause_num_str,
            "clause_title": risk.get("clause_title", f"Clause {idx}"),
            "page_number": risk.get("page_number"),
            "clause_type": _infer_clause_type(risk),
            "finding_category": risk.get("finding_category", "COMPLIANT" if is_comp else "COMMERCIAL_EXPOSURE"),
            "risk_level": risk_label,
            "priority": risk.get("priority", "NONE" if is_comp else "SHOULD_FIX"),
            "confidence": risk.get("confidence", "HIGH"),
            "original_text": risk.get("flagged_text", ""),
            "is_quote_grounded": risk.get("is_quote_grounded", True),
            "statute_reference": risk.get("violated_law", "Commercial Standard"),
            "statute_text": risk.get("statute_text", ""),
            "statute_url": risk.get("statute_url"),
            "verification_status": risk.get("verification_status", "COMMERCIAL_STANDARD"),
            "issue_headline": risk.get("issue_headline", ""),
            "legal_explanation": risk.get("explanation", "Review required."),
            "commercial_impact": risk.get("commercial_impact", ""),
            "missing_information": risk.get("missing_information", ""),
            "proposed_safe_redline": "" if is_comp else (risk.get("recommendation") or ""),
            "fallback_position": "" if is_comp else (risk.get("fallback_position") or ""),
            "redline_mode": "NONE" if is_comp else (risk.get("redline_mode") or "MINIMAL_AMENDMENT"),
            "is_compliant": is_comp,
            "statutory_status": risk.get("statutory_status", "COMMERCIAL_ISSUE" if not is_comp else "FULLY_COMPLIANT"),
            "is_statute_verified": risk.get("is_statute_verified", False),
            "statute_verified_label": risk.get("statute_verified_label", ""),
            "commercial_risk": risk_label,
            "negotiation_guidance": "" if is_comp else (risk.get("negotiation_guidance") or ""),
            "counterparty_pushback": "" if is_comp else (risk.get("counterparty_pushback") or ""),
        })

    if not ui_clauses:
        ui_clauses.append({
            "finding_id": "",
            "clause_number": "Clause 1",
            "clause_title": "General Compliance",
            "clause_type": "OTHER",
            "finding_category": "COMPLIANT",
            "risk_level": "LOW",
            "priority": "NONE",
            "confidence": "HIGH",
            "original_text": "Document scanned.",
            "is_quote_grounded": True,
            "statute_reference": "Commercial Standard",
            "verification_status": "COMMERCIAL_STANDARD",
            "issue_headline": "No material risks detected",
            "legal_explanation": "No material risks detected.",
            "is_compliant": True,
            "statutory_status": "FULLY_COMPLIANT",
            "is_statute_verified": False,
            "commercial_risk": "LOW",
            "negotiation_guidance": "",
            "counterparty_pushback": "",
        })

    counts, risk_score, risk_enum, risk_grade_str, risk_factors = _calculate_metrics(ui_clauses, missing_provisions)
    pii_total = int(pii_stats.get("total", 0))
    source_pages = extract_source_pages(sanitized_text)
    doc_sha256 = bundle["document_sha256"]

    audit_metadata = {
        "engine_version": agent_output.get("engine_version", _AUDIT_ENGINE_VERSION),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_parsed_clauses": agent_output.get("total_parsed_clauses", len(ui_clauses)),
        "verified_citations_count": agent_output.get("verified_citations_count", 0),
        "llm_degraded": bool(agent_output.get("llm_degraded", False)),
        "language": lang_clean,
        "document_sha256": doc_sha256,
        "cache_key": cache_key,
        "cache_hit": False,
        "source_pages": source_pages,
    }

    contract = Contract(
        user_id=current_user.id,
        enterprise_id=current_user.enterprise_id if current_user.is_enterprise_user else None,
        title=title or bundle["filename"],
        original_filename=bundle["filename"],
        file_path=storage_path,
        file_size_mb=round(len(bundle["file_bytes"]) / (1024 * 1024), 2),
        file_mime_type=bundle["safe_content_type"],
        document_sha256=doc_sha256,
        is_workspace_shared=bool(current_user.is_enterprise_user and current_user.enterprise_id),
    )
    db.add(contract)
    await db.flush()

    memo = ContractMemo(
        contract_id=contract.id,
        overall_risk=risk_enum,
        risk_score=risk_score,
        executive_summary=memo_summary,
        clauses_analysis=ui_clauses,
        domain=agent_output.get("domain"),
        domain_name=agent_output.get("domain_name"),
        audited_for=audited_for_clean,
        party_a=agent_output.get("party_a"),
        party_b=agent_output.get("party_b"),
        missing_provisions=missing_provisions,
        stamp_duty_advisory=stamp_duty_advisory,
        deal_metadata=deal_metadata,
        executive_decision=executive_decision,
        risk_factors=risk_factors,
        audit_metadata=audit_metadata,
        pii_redactions_count=pii_total,
        high_risk_count=counts["high_risk"],
        moderate_risk_count=counts["review_needed"],
        compliant_count=counts["compliant"],
        hitl_status=HITLStatus.NOT_REQUESTED,
    )
    db.add(memo)

    await track_event(
        db, "audit_quality",
        user_id=current_user.id,
        event_data={
            "risk_score": risk_score,
            "high_risk_count": counts["high_risk"],
            "overall_risk": risk_enum.value,
        },
        commit=False,
    )

    await db.commit()
    await db.refresh(contract)
    await db.refresh(memo)

    _store_ephemeral_pii_map(current_user.id, contract.id, token_map)

    return _build_memo_response(
        contract=contract,
        memo=memo,
        counts=counts,
        risk_grade_str=risk_grade_str,
        risk_factors=risk_factors,
    )


# ──────────────────────────────────────────────────────────
# ENDPOINTS
# ──────────────────────────────────────────────────────────

@router.post("/upload", response_model=ContractMemoResponse)
async def upload_and_audit(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    audited_for: Optional[str] = Form("CLIENT"),
    language: Optional[str] = Form("en"),
    deal_preferences: Optional[str] = Form(None),
    supporting_files: List[UploadFile] = File(default=[]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    bundle = await _prepare_upload_bundle(file, supporting_files)

    cost = get_audit_cost(current_user.role)
    await check_and_deduct_credits(
        user=current_user,
        db=db,
        cost=cost,
        tx_type=CreditTxType.CONTRACT_AUDIT,
        description=f"AI Audit: {bundle['filename'][:30]}",
        commit=False,
    )

    return await _execute_contract_audit(
        db=db,
        current_user=current_user,
        bundle=bundle,
        title=title,
        audited_for=audited_for,
        language=language,
        deal_preferences=deal_preferences,
    )


@router.post("/upload-async", status_code=status.HTTP_202_ACCEPTED)
async def upload_and_audit_async(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    audited_for: Optional[str] = Form("CLIENT"),
    language: Optional[str] = Form("en"),
    deal_preferences: Optional[str] = Form(None),
    supporting_files: List[UploadFile] = File(default=[]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Non-blocking contract audit endpoint for heavy PDFs / OCR scans.
    Returns a `job_id` immediately and streams real-time stages via `/jobs/{job_id}` or `/jobs/{job_id}/stream`.
    """
    _prune_audit_jobs()
    bundle = await _prepare_upload_bundle(file, supporting_files)

    cost = get_audit_cost(current_user.role)
    await check_and_deduct_credits(
        user=current_user,
        db=db,
        cost=cost,
        tx_type=CreditTxType.CONTRACT_AUDIT,
        description=f"AI Audit: {bundle['filename'][:30]}",
        commit=True,
    )

    job_id = uuid.uuid4().hex
    _AUDIT_JOBS[job_id] = {
        "job_id": job_id,
        "user_id": current_user.id,
        "status": "PROCESSING",
        "stage": "EXTRACTING_TEXT",
        "stage_label": _STAGE_LABELS["EXTRACTING_TEXT"],
        "progress_pct": 15,
        "detail": f"Extracted {len(bundle['raw_text']):,} characters from {bundle['filename']}",
        "contract_id": None,
        "result": None,
        "error": None,
        "expires_at": time.time() + _AUDIT_JOB_TTL_S,
    }

    async def _progress_cb(stage: str, pct: int, detail: str) -> None:
        job = _AUDIT_JOBS.get(job_id)
        if job:
            job["stage"] = stage
            job["stage_label"] = _STAGE_LABELS.get(stage, stage)
            job["progress_pct"] = pct
            job["detail"] = detail

    user_id_val = current_user.id
    enterprise_id_val = current_user.enterprise_id if current_user.is_enterprise_user else None

    async def _worker() -> None:
        try:
            async with AsyncSessionLocal() as bg_db:
                bg_user = await bg_db.scalar(select(User).where(User.id == user_id_val))
                if not bg_user:
                    raise RuntimeError("User session no longer exists.")
                res = await _execute_contract_audit(
                    db=bg_db,
                    current_user=bg_user,
                    bundle=bundle,
                    title=title,
                    audited_for=audited_for,
                    language=language,
                    deal_preferences=deal_preferences,
                    progress_cb=_progress_cb,
                )
                job = _AUDIT_JOBS.get(job_id)
                if job:
                    job["status"] = "COMPLETED"
                    job["stage"] = "COMPLETED"
                    job["stage_label"] = _STAGE_LABELS["COMPLETED"]
                    job["progress_pct"] = 100
                    job["detail"] = "Audit report ready."
                    job["contract_id"] = res.contract_id
                    job["result"] = res.model_dump(mode="json")
        except Exception as exc:
            logger.error(f"[ContractJob {job_id}] Background audit failed: {exc}", exc_info=True)
            try:
                async with AsyncSessionLocal() as ref_db:
                    bg_user = await ref_db.scalar(select(User).where(User.id == user_id_val))
                    if bg_user and cost > 0:
                        await refund_credits(
                            db=ref_db,
                            user=bg_user,
                            amount=cost,
                            reason=f"Refund for failed async audit job {job_id[:8]}",
                            reference_id=job_id,
                            enterprise_id=enterprise_id_val,
                            commit=True,
                        )
            except Exception as ref_exc:
                logger.error(f"[ContractJob {job_id}] Auto-refund error: {ref_exc}")

            job = _AUDIT_JOBS.get(job_id)
            if job:
                job["status"] = "FAILED"
                job["stage"] = "FAILED"
                job["stage_label"] = _STAGE_LABELS["FAILED"]
                job["error"] = str(exc)[:300]

    asyncio.create_task(_worker())

    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "job_id": job_id,
            "status": "PROCESSING",
            "stage": "EXTRACTING_TEXT",
            "stage_label": _STAGE_LABELS["EXTRACTING_TEXT"],
            "progress_pct": 15,
        },
    )


@router.get("/jobs/{job_id}")
async def get_audit_job_status(
    job_id: str,
    current_user: User = Depends(get_current_user),
):
    job = _AUDIT_JOBS.get(job_id)
    if not job or job.get("user_id") != current_user.id:
        raise HTTPException(404, "Audit job not found or expired.")
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "stage": job["stage"],
        "stage_label": job["stage_label"],
        "progress_pct": job["progress_pct"],
        "detail": job["detail"],
        "contract_id": job["contract_id"],
        "result": job["result"],
        "error": job["error"],
    }


@router.get("/jobs/{job_id}/stream")
async def stream_audit_job_status(
    job_id: str,
    current_user: User = Depends(get_current_user),
):
    job = _AUDIT_JOBS.get(job_id)
    if not job or job.get("user_id") != current_user.id:
        raise HTTPException(404, "Audit job not found or expired.")

    async def _event_gen():
        last_payload = None
        for _ in range(360):  # up to 180s at 0.5s intervals
            cur = _AUDIT_JOBS.get(job_id)
            if not cur:
                yield f"event: failed\ndata: {json.dumps({'error': 'Job expired'})}\n\n"
                return
            snapshot = {
                "job_id": cur["job_id"],
                "status": cur["status"],
                "stage": cur["stage"],
                "stage_label": cur["stage_label"],
                "progress_pct": cur["progress_pct"],
                "detail": cur["detail"],
                "contract_id": cur["contract_id"],
                "error": cur["error"],
            }
            if snapshot != last_payload:
                last_payload = snapshot
                yield f"event: progress\ndata: {json.dumps(snapshot)}\n\n"
            if cur["status"] == "COMPLETED":
                yield f"event: completed\ndata: {json.dumps({'contract_id': cur['contract_id'], 'result': cur['result']})}\n\n"
                return
            if cur["status"] == "FAILED":
                yield f"event: failed\ndata: {json.dumps({'error': cur['error'] or 'Audit failed'})}\n\n"
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@router.get("/shared/{token}", response_model=ContractMemoResponse)
async def get_shared_contract_report(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Read-only expiring verification report endpoint.
    Returns sanitized audit findings, citations, and SHA-256 integrity hash without user-private notes.
    """
    contract_id = verify_share_token(token)
    if not contract_id:
        raise HTTPException(404, "Shared report link is invalid or has expired.")

    row = (
        await db.execute(
            select(Contract, ContractMemo)
            .join(ContractMemo, Contract.id == ContractMemo.contract_id)
            .where(Contract.id == contract_id, Contract.deleted_at == None)
        )
    ).first()
    if not row:
        raise HTTPException(404, "Shared contract report not found.")

    contract, memo = row
    lawyer_name: Optional[str] = None
    if memo.lawyer_id:
        lp = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == memo.lawyer_id))
        if lp:
            lu = await db.scalar(select(User).where(User.id == lp.user_id))
            if lu:
                lawyer_name = lu.full_name

    saved_clauses = memo.clauses_analysis or []
    counts, _, _, _, fallback_factors = _calculate_metrics(
        saved_clauses, memo.missing_provisions or [], target_score=memo.risk_score
    )
    stored_factors = memo.risk_factors or []
    factors_reconciled = (
        bool(stored_factors)
        and sum(int(f.get("contribution", 0)) for f in stored_factors) == (memo.risk_score or 0)
        and all(f.get("key") != "OTHER" for f in stored_factors)
    )
    return _build_memo_response(
        contract=contract,
        memo=memo,
        counts=counts,
        risk_grade_str=memo.overall_risk.value,
        risk_factors=stored_factors if factors_reconciled else fallback_factors,
        lawyer_name=lawyer_name,
        include_lawyer_notes=False,
    )


@router.post("/{contract_id}/request-verification", response_model=RequestVerificationResponse)
async def request_lawyer_verification(
    contract_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    memo = await db.scalar(
        select(ContractMemo)
        .join(Contract, ContractMemo.contract_id == Contract.id)
        .where(
            Contract.id == contract_id,
            Contract.user_id == current_user.id,
            Contract.deleted_at == None
        )
    )
    if not memo:
        raise HTTPException(404, "Contract analysis not found.")
    if memo.hitl_status != HITLStatus.NOT_REQUESTED:
        raise HTTPException(400, f"Verification already requested. Status: {memo.hitl_status.value}")

    split = get_lawyer_verification_split()
    cost_credits = int(split["credits_to_deduct"])

    await check_and_deduct_credits(
        user=current_user,
        db=db,
        cost=cost_credits,
        tx_type=CreditTxType.LAWYER_REVIEW_FEE,
        description=f"Lawyer Verification for Contract #{contract_id}",
        reference_id=str(memo.id),
        commit=False
    )

    now = datetime.now(timezone.utc)
    memo.hitl_status = HITLStatus.QUEUED_FOR_LAWYER
    memo.hitl_requested_at = now
    memo.hitl_global_deadline = now + timedelta(hours=72)
    memo.hitl_credits_paid = cost_credits
    memo.fee_bdt = split["internal_bdt_value"]
    memo.lawyer_payout_bdt = split["lawyer_payout_bdt"]
    memo.platform_fee_bdt = split["platform_fee_bdt"]

    await db.flush()
    success = await generate_initial_offer(db, memo)

    if not success:
        # ✅ Refund to the SAME pool that was charged (enterprise pool or personal wallet)
        refund_enterprise_id = (
            current_user.enterprise_id if current_user.is_enterprise_user else None
        )
        await refund_credits(
            db=db,
            user=current_user,
            amount=cost_credits,
            reason="No eligible lawyers available at this time.",
            reference_id=str(memo.id),
            enterprise_id=refund_enterprise_id,
            commit=False,
        )

        memo.hitl_status = HITLStatus.REFUNDED
        memo.refunded_at = now
        memo.refund_reason = "No eligible lawyers available at this time."
        await db.commit()
        raise HTTPException(503, "No lawyers are currently available. Your credits have been refunded.")

    # ✅ METRICS: Track HITL Request
    await track_event(
        db, "hitl_requested",
        user_id=current_user.id,
        entity_id=memo.id,
        event_data={"credits_paid": cost_credits},
        commit=False
    )

    await db.commit()

    assigned_name = None
    if memo.hitl_current_offer_id:
        lp = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == memo.hitl_current_offer_id))
        if lp:
            lu = await db.scalar(select(User).where(User.id == lp.user_id))
            if lu:
                assigned_name = lu.full_name

    return RequestVerificationResponse(
        status="success",
        memo_id=memo.id,
        message=f"Verification requested. Assigned to {assigned_name}." if assigned_name else "Verification requested. A lawyer has been notified.",
        credits_deducted=cost_credits,
        assigned_lawyer_id=memo.hitl_current_offer_id,
        assigned_lawyer_name=assigned_name,
    )


def _is_approved_enterprise_colleague(current_user: User, contract_enterprise_id: Optional[int]) -> bool:
    """True only for an ENTERPRISE_ADMIN or an APPROVED ENTERPRISE_MEMBER in the same enterprise."""
    if current_user.enterprise_id is None or contract_enterprise_id != current_user.enterprise_id:
        return False
    if current_user.role == UserRole.ENTERPRISE_ADMIN:
        return True
    if current_user.role == UserRole.ENTERPRISE_MEMBER:
        return current_user.member_approval_status == MemberApprovalStatus.APPROVED
    return False


@router.get("/history", response_model=List[dict])
async def get_my_contracts(
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Contract, ContractMemo).join(ContractMemo).where(
        Contract.user_id == current_user.id,
        Contract.deleted_at == None
    )

    if current_user.enterprise_id and (
        current_user.role == UserRole.ENTERPRISE_ADMIN
        or (
            current_user.role == UserRole.ENTERPRISE_MEMBER
            and current_user.member_approval_status == MemberApprovalStatus.APPROVED
        )
    ):
        stmt = select(Contract, ContractMemo).join(ContractMemo).where(
            or_(
                Contract.user_id == current_user.id,
                Contract.enterprise_id == current_user.enterprise_id
            ),
            Contract.deleted_at == None
        )

    stmt = stmt.order_by(desc(Contract.created_at)).limit(limit).offset(offset)
    rows = (await db.execute(stmt)).all()

    return [
        {
            "contract_id": c.id,
            "memo_id": m.id,
            "title": c.title,
            "overall_risk": m.overall_risk.value,
            "risk_score": m.risk_score,
            "hitl_status": m.hitl_status.value,
            "high_risk_count": m.high_risk_count,
            "moderate_risk_count": m.moderate_risk_count,
            "medium_risk_count": m.moderate_risk_count,
            "compliant_count": m.compliant_count,
            "missing_count": len(m.missing_provisions or []),
            "domain": m.domain,
            "domain_name": m.domain_name,
            "party_a": m.party_a,
            "party_b": m.party_b,
            "audited_for": m.audited_for or "CLIENT",
            "executive_summary": m.executive_summary,
            "summary": m.executive_summary,
            "executive_decision": m.executive_decision or {},
            "created_at": c.created_at,
            "is_workspace_shared": c.is_workspace_shared,
            "is_lawyer_verified": m.hitl_status == HITLStatus.COMPLETED,
            "lawyer_notes": m.lawyer_notes,
            "lawyer_verified_at": m.lawyer_verified_at.isoformat() if m.lawyer_verified_at else None,
            "lawyer_signature": m.lawyer_signature,
            "signed_contract_path": m.signed_contract_path,
        }
        for c, m in rows
    ]


@router.delete("/{contract_id}")
async def delete_contract(
    contract_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Soft deletes a contract so it disappears from the user's archive.
    """
    contract = await db.scalar(
        select(Contract).where(
            Contract.id == contract_id,
            Contract.user_id == current_user.id,
            Contract.deleted_at == None
        )
    )
    if not contract:
        raise HTTPException(404, "Contract not found or already deleted.")

    contract.deleted_at = datetime.now(timezone.utc)
    await db.commit()

    return {"status": "success", "message": "Contract deleted successfully."}


@router.get("/{contract_id}/download")
async def get_download_url(
    contract_id: int,
    original: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    result = await db.execute(
        select(Contract, ContractMemo)
        .outerjoin(ContractMemo, Contract.id == ContractMemo.contract_id)
        .where(
            Contract.id == contract_id,
            Contract.deleted_at == None
        )
    )
    row = result.first()
    if not row:
        raise HTTPException(404, "Contract not found.")

    contract, memo = row

    # ✅ SEC-BOLA-01: explicit access check: owner, approved enterprise colleague, assigned lawyer, or admin
    is_owner = contract.user_id == current_user.id
    is_same_enterprise = _is_approved_enterprise_colleague(current_user, contract.enterprise_id)
    is_assigned_lawyer = _is_assigned_lawyer_for_memo(current_user, memo)
    is_admin = current_user.role == UserRole.ADMIN

    if not (is_owner or is_same_enterprise or is_assigned_lawyer or is_admin):
        raise HTTPException(403, "Access denied.")

    file_to_download = contract.file_path
    if not original and memo and memo.signed_contract_path:
        file_to_download = memo.signed_contract_path

    supabase = get_supabase()
    try:
        res = supabase.storage.from_(BUCKET_NAME).create_signed_url(file_to_download, 3600)
        return {
            "download_url": res.get("signedURL") or res.get("signedUrl"),
            "is_lawyer_verified": bool(memo and memo.signed_contract_path),
            "original_filename": contract.original_filename or contract.title,
        }
    except Exception as e:
        logger.error(f"[Supabase] Signed URL failed: {e}")
        raise HTTPException(500, "Could not generate download link.")


# ──────────────────────────────────────────────────────────
# NEW: GET single contract + memo (archive / detail view)
# ⚠️  MUST be registered AFTER `/history` — otherwise Starlette
#     would try to parse "history" as `contract_id: int`.
# ──────────────────────────────────────────────────────────

@router.get("/{contract_id}", response_model=ContractMemoResponse)
async def get_contract_detail(
    contract_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Fetch a single contract + memo for the archive / audit detail view.
    Accessible to the owner OR any user in the same enterprise.
    """
    result = await db.execute(
        select(Contract, ContractMemo)
        .join(ContractMemo, Contract.id == ContractMemo.contract_id)
        .where(
            Contract.id == contract_id,
            Contract.deleted_at == None,
        )
    )
    row = result.first()
    if not row:
        raise HTTPException(404, "Contract not found.")

    contract, memo = row

    # ── Access check: owner, approved same-enterprise user, assigned lawyer, or admin ──
    is_owner = contract.user_id == current_user.id
    is_same_enterprise = _is_approved_enterprise_colleague(current_user, contract.enterprise_id)
    is_assigned_lawyer = _is_assigned_lawyer_for_memo(current_user, memo)
    is_admin = current_user.role == UserRole.ADMIN
    if not (is_owner or is_same_enterprise or is_assigned_lawyer or is_admin):
        raise HTTPException(403, "Access denied.")

    # ── Lawyer name (if HITL was assigned/completed) ──
    lawyer_name: Optional[str] = None
    if memo.lawyer_id:
        lawyer_profile = await db.scalar(
            select(LawyerProfile).where(LawyerProfile.id == memo.lawyer_id)
        )
        if lawyer_profile:
            lawyer_user = await db.scalar(
                select(User).where(User.id == lawyer_profile.user_id)
            )
            if lawyer_user:
                lawyer_name = lawyer_user.full_name

    saved_clauses = memo.clauses_analysis or []
    counts, _, _, _, fallback_factors = _calculate_metrics(
        saved_clauses, memo.missing_provisions or [], target_score=memo.risk_score
    )
    stored_factors = memo.risk_factors or []
    factors_reconciled = (
        bool(stored_factors)
        and sum(int(f.get("contribution", 0)) for f in stored_factors) == (memo.risk_score or 0)
        and all(f.get("key") != "OTHER" for f in stored_factors)
    )

    return _build_memo_response(
        contract=contract,
        memo=memo,
        counts=counts,
        risk_grade_str=memo.overall_risk.value,
        risk_factors=stored_factors if factors_reconciled else fallback_factors,
        lawyer_name=lawyer_name,
    )


@router.post("/{contract_id}/share")
async def create_contract_share_link(
    contract_id: int,
    expires_hours: int = 168,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Creates an expiring read-only verification link for a contract audit."""
    row = (
        await db.execute(
            select(Contract, ContractMemo)
            .join(ContractMemo, Contract.id == ContractMemo.contract_id)
            .where(Contract.id == contract_id, Contract.deleted_at == None)
        )
    ).first()
    if not row:
        raise HTTPException(404, "Contract not found.")
    contract, _ = row

    is_owner = contract.user_id == current_user.id
    is_same_enterprise = _is_approved_enterprise_colleague(current_user, contract.enterprise_id)
    if not (is_owner or is_same_enterprise or current_user.role == UserRole.ADMIN):
        raise HTTPException(403, "Access denied.")

    share_info = create_share_token(contract.id, expires_hours=expires_hours)
    return {
        "contract_id": contract.id,
        "token": share_info["token"],
        "share_path": f"/shared/{share_info['token']}",
        "expires_at": datetime.fromtimestamp(share_info["expires_at"], tz=timezone.utc).isoformat(),
    }


# ──────────────────────────────────────────────────────────
# DOWNLOAD REDLINED DOCX (JusticeSphere AIBC Requirement)
# ──────────────────────────────────────────────────────────

@router.get("/{contract_id}/download-redline")
async def download_contract_redline_docx(
    contract_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Generate and stream an enterprise-grade Redlined Word Document (.docx)
    containing strikethrough original text, highlighted green statutory draft,
    and statutory legal rationale commentary under Bangladesh law.
    """
    result = await db.execute(
        select(Contract, ContractMemo)
        .join(ContractMemo, Contract.id == ContractMemo.contract_id)
        .where(
            Contract.id == contract_id,
            Contract.deleted_at == None,
        )
    )
    row = result.first()
    if not row:
        raise HTTPException(404, "Contract or audit memo not found.")

    contract, memo = row

    # Access check: owner, approved same-enterprise, assigned lawyer, or admin
    is_owner = contract.user_id == current_user.id
    is_same_enterprise = _is_approved_enterprise_colleague(current_user, contract.enterprise_id)
    is_assigned_lawyer = _is_assigned_lawyer_for_memo(current_user, memo)
    is_admin = current_user.role == UserRole.ADMIN

    if not (is_owner or is_same_enterprise or is_assigned_lawyer or is_admin):
        raise HTTPException(403, "Access denied.")

    lawyer_name: Optional[str] = None
    if memo.lawyer_id:
        lawyer_profile = await db.scalar(
            select(LawyerProfile).where(LawyerProfile.id == memo.lawyer_id)
        )
        if lawyer_profile:
            lawyer_user = await db.scalar(
                select(User).where(User.id == lawyer_profile.user_id)
            )
            if lawyer_user:
                lawyer_name = lawyer_user.full_name

    token_map = _get_ephemeral_pii_map(current_user.id, contract.id) if is_owner else None
    audit_meta = memo.audit_metadata or {}
    doc_sha256 = getattr(contract, "document_sha256", None) or audit_meta.get("document_sha256")

    docx_buffer = build_redlined_docx(
        title=contract.title or "Contract",
        overall_risk=memo.overall_risk.value if hasattr(memo.overall_risk, "value") else str(memo.overall_risk),
        risk_score=memo.risk_score or 0,
        executive_summary=memo.executive_summary or "",
        clauses=memo.clauses_analysis or [],
        missing_provisions=memo.missing_provisions or [],
        stamp_duty_advisory=memo.stamp_duty_advisory,
        deal_metadata=memo.deal_metadata or {},
        executive_decision=memo.executive_decision or {},
        audited_for=memo.audited_for or "CLIENT",
        lawyer_name=lawyer_name,
        lawyer_notes=memo.lawyer_notes,
        is_lawyer_verified=bool(memo.hitl_status == HITLStatus.COMPLETED or memo.signed_contract_path),
        document_sha256=doc_sha256,
        token_map=token_map,
    )

    clean_filename = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', contract.title or "contract")
    filename = f"Redlined_{clean_filename}.docx"

    return StreamingResponse(
        docx_buffer,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        }
    )
