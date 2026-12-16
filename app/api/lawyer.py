import logging
import os        # ✅ NEW
import uuid      # ✅ NEW
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, UploadFile, File # ✅ NEW
from pydantic import BaseModel, Field
from sqlalchemy import select, desc, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import attributes
from supabase import create_client # ✅ NEW

from app.config import settings # ✅ NEW
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.core.uploads import read_upload_limited, validate_and_scan_upload
from app.core.tier_limits import CONTRACT_REVIEW_LIMITS
from app.models.user import (
    User, UserRole, CreditTxType, CreditTransaction,
    WithdrawalRequest, WithdrawalStatus, PayoutMethod,
)
from app.models.lawyer import LawyerProfile, LawyerStatus, LawyerAvailability
from app.models.memo import ContractMemo, Contract, HITLStatus, OfferStatus
from app.models.system_config import SystemConfig
from app.models.chat import ChatSession, ChatMode
from app.services.email_service import (
    send_client_lawyer_assigned_email,
    send_client_verification_complete_email,
)
from app.services.lawyer_assignment import assign_next_offer
from app.services.metrics import track_event

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/lawyer", tags=["Lawyer HITL"])

# ──────────────────────────────────────────────────────────
# GUARDS & HELPERS
# ──────────────────────────────────────────────────────────
async def get_current_lawyer(
    current_user: User = Depends(require_roles([UserRole.LAWYER])),
    db: AsyncSession = Depends(get_db),
) -> LawyerProfile:
    profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.user_id == current_user.id))
    if not profile:
        raise HTTPException(404, "Lawyer profile not found.")
    if profile.status != LawyerStatus.APPROVED:
        raise HTTPException(403, f"Lawyer account is {profile.status.value}.")
    return profile

async def _get_assigned_memo(db: AsyncSession, memo_id: int, lawyer_id: int) -> ContractMemo:
    memo = await db.scalar(select(ContractMemo).where(ContractMemo.id == memo_id, ContractMemo.lawyer_id == lawyer_id))
    if not memo:
        raise HTTPException(404, "Assigned contract not found or claimed by another lawyer.")
    return memo

# ──────────────────────────────────────────────────────────
# SCHEMAS
# ──────────────────────────────────────────────────────────
class DeclineRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=255)

class SubmitReviewRequest(BaseModel):
    updated_clauses: List[dict] = Field(default_factory=list, description="Modified clauses from AI audit")
    lawyer_notes: str = Field(default="", max_length=5000)
    notes: Optional[str] = Field(default=None, max_length=5000)
    risk_override: Optional[str] = Field(default=None, max_length=32)
    signature_url: Optional[str] = Field(default=None, max_length=500, description="Supabase path for signature image or digital seal identifier")
    signed_pdf_url: Optional[str] = Field(default=None, max_length=500, description="Supabase path for final signed PDF")


def _normalize_submitted_clauses(clauses: List[dict]) -> List[dict]:
    """Keep `is_compliant` and `statutory_status` aligned with lawyer-edited `risk_level`."""
    normalized: List[dict] = []
    for raw in clauses:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        lvl = str(item.get("risk_level") or "MODERATE").strip().upper()
        if lvl in ("LOW", "COMPLIANT"):
            item["risk_level"] = "LOW"
            item["is_compliant"] = True
            if not item.get("statutory_status") or item.get("statutory_status") in ("COMMERCIAL_ISSUE", "STATUTORY_VIOLATION"):
                item["statutory_status"] = "FULLY_COMPLIANT"
        elif lvl in ("HIGH", "HIGH RISK", "CRITICAL"):
            item["risk_level"] = "CRITICAL" if lvl == "CRITICAL" else "HIGH"
            item["is_compliant"] = False
            if item.get("statutory_status") == "FULLY_COMPLIANT":
                item["statutory_status"] = "COMMERCIAL_ISSUE"
        else:
            item["risk_level"] = "MODERATE"
            item["is_compliant"] = False
            if item.get("statutory_status") == "FULLY_COMPLIANT":
                item["statutory_status"] = "COMMERCIAL_ISSUE"
        normalized.append(item)
    return normalized

import re
from typing import Optional
from pydantic import model_validator


class WithdrawRequest(BaseModel):
    amount_bdt: Decimal = Field(gt=0, le=100000)
    payout_method: PayoutMethod = PayoutMethod.BKASH
    account_number: Optional[str] = Field(default=None, min_length=4, max_length=60)
    bkash_number: Optional[str] = Field(default=None, min_length=4, max_length=60)
    bank_name: Optional[str] = Field(default=None, max_length=120)
    branch_name: Optional[str] = Field(default=None, max_length=120)
    account_holder_name: str = Field(min_length=2, max_length=255)

    @model_validator(mode="after")
    def validate_payout_details(self) -> "WithdrawRequest":
        raw_account = (self.account_number or self.bkash_number or "").strip()
        if not raw_account:
            raise ValueError("Account number or wallet number is required.")

        if self.payout_method in (PayoutMethod.BKASH, PayoutMethod.NAGAD, PayoutMethod.ROCKET):
            cleaned = re.sub(r"[\s\-()]", "", raw_account)
            if cleaned.startswith("+88"):
                cleaned = cleaned[3:]
            elif cleaned.startswith("88") and len(cleaned) == 13:
                cleaned = cleaned[2:]
            if not re.match(r"^01[3-9]\d{8}$", cleaned):
                raise ValueError(
                    f"Valid Bangladeshi mobile wallet number (01XXXXXXXXX) is required for {self.payout_method.value}."
                )
            self.account_number = cleaned
            self.bkash_number = cleaned
            self.bank_name = None
            self.branch_name = None
        else:
            bank = (self.bank_name or "").strip()
            if len(bank) < 2:
                raise ValueError("Bank name is required for bank transfers.")
            if len(raw_account) < 6:
                raise ValueError("Valid bank account number (at least 6 characters) is required.")
            self.bank_name = bank
            self.branch_name = (self.branch_name or "").strip() or None
            self.account_number = raw_account
            self.bkash_number = raw_account

        return self

# ──────────────────────────────────────────────────────────
# ENDPOINTS
# ──────────────────────────────────────────────────────────
@router.get("/queue")
async def get_my_active_offers(lawyer: LawyerProfile = Depends(get_current_lawyer), db: AsyncSession = Depends(get_db)):
    now = datetime.now(timezone.utc)
    stmt = (
        select(ContractMemo, Contract)
        .join(Contract, ContractMemo.contract_id == Contract.id)
        .where(
            Contract.deleted_at == None,
            or_(
                and_(
                    ContractMemo.hitl_status == HITLStatus.OFFERED,
                    ContractMemo.hitl_current_offer_id == lawyer.id,
                    ContractMemo.hitl_offer_expires_at > now,
                ),
                ContractMemo.hitl_status == HITLStatus.QUEUED_FOR_LAWYER,
            ),
        )
        .order_by(ContractMemo.hitl_offer_expires_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    results = []
    for memo, contract in rows:
        if memo.hitl_status == HITLStatus.QUEUED_FOR_LAWYER:
            ranked = memo.hitl_ranked_lawyers or []
            already_declined = any(
                item.get("lawyer_id") == lawyer.id
                and item.get("status") in (OfferStatus.DECLINED.value, OfferStatus.SKIPPED.value)
                for item in ranked
                if isinstance(item, dict)
            )
            if already_declined:
                continue
        expires_at = memo.hitl_offer_expires_at or memo.hitl_global_deadline
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        time_left = max(0, int((expires_at - now).total_seconds())) if expires_at else 0
        results.append({
            "memo_id": memo.id,
            "contract_id": memo.contract_id,
            "contract_title": contract.title,
            "original_filename": contract.original_filename or contract.title,
            "file_size_mb": float(contract.file_size_mb or 0),
            "file_mime_type": contract.file_mime_type,
            "file_path": contract.file_path,
            "overall_risk": memo.overall_risk.value,
            "risk_score": memo.risk_score,
            "payout_bdt": float(memo.lawyer_payout_bdt),
            "offer_expires_at": expires_at,
            "time_left_seconds": time_left,
            "clauses_analysis": memo.clauses_analysis,
        })
    return results

@router.post("/queue/{memo_id}/accept")
async def accept_offer(
    memo_id: int,
    background_tasks: BackgroundTasks,
    lawyer: LawyerProfile = Depends(get_current_lawyer),
    db: AsyncSession = Depends(get_db),
):
    memo = await db.scalar(select(ContractMemo).where(ContractMemo.id == memo_id).with_for_update())
    if not memo:
        raise HTTPException(404, "Contract memo not found.")
    is_offered_to_me = (
        memo.hitl_status == HITLStatus.OFFERED and memo.hitl_current_offer_id == lawyer.id
    )
    is_broadcast_queued = memo.hitl_status == HITLStatus.QUEUED_FOR_LAWYER
    if not (is_offered_to_me or is_broadcast_queued):
        raise HTTPException(403, "This task is not currently offered to you.")

    now = datetime.now(timezone.utc)
    if is_offered_to_me and memo.hitl_offer_expires_at:
        exp = memo.hitl_offer_expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            memo.hitl_status = HITLStatus.QUEUED_FOR_LAWYER
            memo.hitl_current_offer_id = None
            await db.commit()
            raise HTTPException(400, "Offer expired. Task has been re-queued.")

    sys_cfg = await db.scalar(select(SystemConfig).where(SystemConfig.id == 1))
    is_judge_mode = bool((sys_cfg and sys_cfg.instant_judge_mode) or settings.INSTANT_JUDGE_MODE)

    profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == lawyer.id).with_for_update())
    if profile.active_task_count >= profile.max_concurrent_tasks and not is_judge_mode:
        raise HTTPException(400, "You have reached your maximum concurrent tasks limit.")

    profile.active_task_count += 1
    if profile.active_task_count >= profile.max_concurrent_tasks:
        profile.availability = LawyerAvailability.BUSY

    ranked_list = memo.hitl_ranked_lawyers or []
    for item in ranked_list:
        if isinstance(item, dict) and item.get("lawyer_id") == lawyer.id:
            item["status"] = OfferStatus.ACCEPTED.value
    attributes.flag_modified(memo, "hitl_ranked_lawyers")

    memo.lawyer_id = lawyer.id
    memo.hitl_status = HITLStatus.ASSIGNED
    memo.assigned_at = now
    memo.submit_deadline = now + timedelta(hours=3)
    memo.hitl_current_offer_id = None
    memo.hitl_offer_expires_at = None

    # ✅ METRICS: Track HITL Acceptance
    await track_event(
        db, "hitl_accepted",
        user_id=lawyer.user_id,
        entity_id=memo.id,
        commit=False
    )

    await db.commit()

    # ✅ Queue Client Email
    contract = await db.scalar(select(Contract).where(Contract.id == memo.contract_id))
    if contract:
        client = await db.scalar(select(User).where(User.id == contract.user_id))
        lawyer_user = await db.scalar(select(User).where(User.id == lawyer.user_id))
        if client and lawyer_user:
            background_tasks.add_task(
                send_client_lawyer_assigned_email,
                client.email, lawyer_user.full_name, contract.title
            )

    return {"status": "success", "memo_id": memo.id, "submit_deadline": memo.submit_deadline}

@router.post("/queue/{memo_id}/decline")
async def decline_offer(memo_id: int, payload: DeclineRequest, lawyer: LawyerProfile = Depends(get_current_lawyer), db: AsyncSession = Depends(get_db)):
    memo = await db.scalar(select(ContractMemo).where(ContractMemo.id == memo_id).with_for_update())
    if not memo or memo.hitl_current_offer_id != lawyer.id or memo.hitl_status != HITLStatus.OFFERED:
        raise HTTPException(403, "This task is not currently offered to you.")
    ranked_list = memo.hitl_ranked_lawyers or []
    for item in ranked_list:
        if isinstance(item, dict) and item.get("lawyer_id") == lawyer.id:
            item["status"] = OfferStatus.DECLINED.value
    attributes.flag_modified(memo, "hitl_ranked_lawyers")
    memo.hitl_status = HITLStatus.QUEUED_FOR_LAWYER
    memo.hitl_current_offer_id = None
    memo.hitl_offer_expires_at = None
    rotated = await assign_next_offer(db, memo)
    return {
        "status": "success",
        "reassigned": rotated,
        "message": "Offer declined. Task offered to next available lawyer." if rotated else "Offer declined. Task moved to open queue.",
    }

@router.get("/active")
async def get_my_active_tasks(lawyer: LawyerProfile = Depends(get_current_lawyer), db: AsyncSession = Depends(get_db)):
    stmt = select(ContractMemo, Contract).join(Contract, ContractMemo.contract_id == Contract.id).where(
        ContractMemo.lawyer_id == lawyer.id,
        ContractMemo.hitl_status.in_([HITLStatus.ASSIGNED, HITLStatus.IN_REVIEW]),
    ).order_by(ContractMemo.submit_deadline.asc())
    rows = (await db.execute(stmt)).all()
    return [
        {
            "memo_id": memo.id,
            "contract_id": memo.contract_id,
            "contract_title": contract.title,
            "original_filename": contract.original_filename or contract.title,
            "file_size_mb": float(contract.file_size_mb or 0),
            "file_mime_type": contract.file_mime_type,
            "file_path": contract.file_path,
            "hitl_status": memo.hitl_status.value,
            "payout_bdt": float(memo.lawyer_payout_bdt),
            "submit_deadline": memo.submit_deadline,
            "hours_left": memo.hours_until_submit,
            "clauses_analysis": memo.clauses_analysis,
        }
        for memo, contract in rows
    ]

@router.get("/completed")
async def get_my_completed_tasks(
    limit: int = 50,
    offset: int = 0,
    lawyer: LawyerProfile = Depends(get_current_lawyer),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns all contracts verified, sealed, and completed by this lawyer.
    Stored permanently in the lawyer's archive.
    """
    stmt = (
        select(ContractMemo, Contract, User)
        .join(Contract, ContractMemo.contract_id == Contract.id)
        .join(User, Contract.user_id == User.id)
        .where(
            ContractMemo.lawyer_id == lawyer.id,
            ContractMemo.hitl_status == HITLStatus.COMPLETED,
        )
        .order_by(desc(ContractMemo.completed_at))
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.execute(stmt)).all()
    return [
        {
            "memo_id": memo.id,
            "contract_id": memo.contract_id,
            "contract_title": contract.title,
            "original_filename": contract.original_filename or contract.title,
            "client_name": client.full_name or "Enterprise Client",
            "client_email": client.email,
            "client_phone": client.phone or "+880 1700-000000",
            "file_size_mb": float(contract.file_size_mb or 0),
            "file_mime_type": contract.file_mime_type,
            "file_path": contract.file_path,
            "hitl_status": memo.hitl_status.value,
            "payout_bdt": float(memo.lawyer_payout_bdt),
            "completed_at": memo.completed_at.isoformat() if memo.completed_at else None,
            "verified_date_en": memo.completed_at.strftime("%b %d, %Y") if memo.completed_at else "Recently",
            "verified_date_bn": memo.completed_at.strftime("%d/%m/%Y") if memo.completed_at else "সম্প্রতি",
            "risk_score": memo.risk_score,
            "overall_risk": memo.overall_risk.value,
            "lawyer_notes": memo.lawyer_notes,
            "signature_url": memo.lawyer_signature,
            "signed_contract_path": memo.signed_contract_path,
            "clauses_analysis": memo.clauses_analysis or [],
        }
        for memo, contract, client in rows
    ]

# ✅ NEW: Upload proof endpoint
@router.post("/upload-proof")
async def upload_lawyer_proof(
    file: UploadFile = File(...),
    lawyer: LawyerProfile = Depends(get_current_lawyer),
):
    """
    Uploads a signature image or signed PDF to Supabase.
    Returns the storage path to be used in submit_review.
    """
    SUPABASE_URL = getattr(settings, "SUPABASE_URL", "")
    SUPABASE_KEY = getattr(settings, "SUPABASE_SERVICE_KEY", "")
    BUCKET_NAME = "contracts"

    # SEC-INJ-01: strict extension whitelist + magic-byte content check.
    # Input validation runs BEFORE the storage-config check so untrusted files are
    # always rejected with 400 regardless of whether storage is configured.
    ALLOWED_PROOF_TYPES = [".pdf", ".jpg", ".jpeg", ".png"]
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_PROOF_TYPES:
        raise HTTPException(400, f"Unsupported proof format. Allowed: {', '.join(ALLOWED_PROOF_TYPES)}")

    # SEC-DOS-01 + SEC-INJ-01 + SEC-UPLOAD-01: chunked read, magic bytes, safety & AV scan
    file_bytes = await read_upload_limited(file, settings.MAX_PROOF_UPLOAD_MB * 1024 * 1024)
    safe_content_type = await validate_and_scan_upload(
        file_bytes,
        ext,
        empty_detail="The uploaded proof file is empty.",
        mismatch_detail="File content does not match its extension. Upload rejected.",
    )

    if not SUPABASE_URL or not SUPABASE_KEY:
        raise HTTPException(500, "Storage not configured")
    
    # Save as: proof/lawyer_{id}_{uuid}.ext
    safe_name = f"proof/lawyer_{lawyer.id}_{uuid.uuid4().hex[:8]}{ext}"

    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
        supabase.storage.from_(BUCKET_NAME).upload(
            path=safe_name,
            file=file_bytes,
            file_options={"content-type": safe_content_type}
        )
        return {"status": "success", "file_path": safe_name}
    except Exception as e:
        logger.error(f"[Supabase] Proof upload failed: {e}")
        raise HTTPException(500, "Failed to upload proof file")

@router.post("/active/{memo_id}/submit")
async def submit_review(
    memo_id: int,
    payload: SubmitReviewRequest,
    background_tasks: BackgroundTasks,
    lawyer: LawyerProfile = Depends(get_current_lawyer),
    db: AsyncSession = Depends(get_db),
):
    memo = await db.scalar(select(ContractMemo).where(ContractMemo.id == memo_id).with_for_update())
    if not memo or memo.lawyer_id != lawyer.id:
        raise HTTPException(404, "Not your assigned task.")
    if memo.hitl_status not in [HITLStatus.ASSIGNED, HITLStatus.IN_REVIEW]:
        raise HTTPException(400, f"Cannot submit. Status is {memo.hitl_status.value}.")

    now = datetime.now(timezone.utc)
    if memo.submit_deadline:
        dl = memo.submit_deadline
        if dl.tzinfo is None:
            dl = dl.replace(tzinfo=timezone.utc)
        if now > dl:
            raise HTTPException(400, "Submission deadline has passed. Task is being re-queued.")

    contract = await db.scalar(select(Contract).where(Contract.id == memo.contract_id))
    final_clauses = (
        _normalize_submitted_clauses(payload.updated_clauses)
        if payload.updated_clauses
        else (memo.clauses_analysis or [])
    )
    effective_notes = (
        (payload.lawyer_notes or "").strip()
        or (payload.notes or "").strip()
        or "Statutory audit and verification completed by advocate."
    )

    from app.api.contract import _calculate_metrics
    counts, risk_score, risk_enum, _, risk_factors = _calculate_metrics(
        final_clauses, memo.missing_provisions or []
    )

    memo.hitl_status = HITLStatus.COMPLETED
    memo.completed_at = now
    memo.clauses_analysis = final_clauses
    memo.high_risk_count = counts.get("high_risk", 0)
    memo.moderate_risk_count = counts.get("review_needed", 0)
    memo.compliant_count = counts.get("compliant", 0)
    memo.risk_score = risk_score
    memo.overall_risk = risk_enum
    memo.risk_factors = risk_factors
    effective_signed_pdf_url: Optional[str] = None
    if payload.signed_pdf_url:
        candidate = payload.signed_pdf_url.strip()
        expected_prefix = f"proof/lawyer_{lawyer.id}_"
        if ".." in candidate or not candidate.startswith(expected_prefix):
            raise HTTPException(400, "Invalid signed_pdf_url path for this advocate.")
        effective_signed_pdf_url = candidate

    memo.lawyer_notes = effective_notes
    memo.lawyer_signature = payload.signature_url or f"digital_seal_{lawyer.id}_{now.strftime('%Y%m%d%H%M%S')}"
    memo.signed_contract_path = effective_signed_pdf_url or (contract.file_path if contract else None)
    memo.lawyer_verified_at = now

    profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == lawyer.id).with_for_update())
    payout = memo.lawyer_payout_bdt
    profile.wallet_balance += payout
    profile.total_earned += payout
    profile.completed_reviews_count += 1
    profile.active_task_count = max(0, profile.active_task_count - 1)
    profile.availability = LawyerAvailability.AVAILABLE
    profile.last_active_at = now

    db.add(CreditTransaction(
        user_id=profile.user_id, amount=0, balance_after=0,
        tx_type=CreditTxType.LAWYER_REVIEW_FEE,
        description=f"Earned ৳{payout} for verifying Memo #{memo.id}", reference_id=str(memo.id),
    ))

    # ✅ METRICS: Track HITL Completion
    await track_event(
        db, "hitl_completed",
        user_id=lawyer.user_id,
        entity_id=memo.id,
        event_data={"earned_bdt": float(payout)},
        commit=False
    )

    await db.commit()

    # ✅ Queue Client Email
    if contract:
        client = await db.scalar(select(User).where(User.id == contract.user_id))
        lawyer_user = await db.scalar(select(User).where(User.id == lawyer.user_id))
        if client and lawyer_user:
            background_tasks.add_task(
                send_client_verification_complete_email,
                client.email, lawyer_user.full_name, contract.title
            )

    return {"status": "success", "memo_id": memo.id, "earned_bdt": float(payout), "new_wallet_balance": float(profile.wallet_balance)}

@router.post("/active/{memo_id}/chat-session")
async def start_contract_review_chat(memo_id: int, lawyer: LawyerProfile = Depends(get_current_lawyer), db: AsyncSession = Depends(get_db)):
    memo = await db.scalar(select(ContractMemo).where(ContractMemo.id == memo_id, ContractMemo.lawyer_id == lawyer.id, ContractMemo.hitl_status.in_([HITLStatus.ASSIGNED, HITLStatus.IN_REVIEW])))
    if not memo:
        raise HTTPException(404, "Task not found or not assigned to you.")

    total_count = (await db.execute(
        select(func.count(ChatSession.id)).where(
            ChatSession.user_id == lawyer.user_id,
            ChatSession.session_mode == ChatMode.CONTRACT_REVIEW.value,
            ChatSession.scoped_contract_id == memo.contract_id,
        )
    )).scalar_one() or 0

    if total_count >= CONTRACT_REVIEW_LIMITS["max_sessions_per_contract"]:
        latest = await db.scalar(
            select(ChatSession).where(
                ChatSession.user_id == lawyer.user_id,
                ChatSession.session_mode == ChatMode.CONTRACT_REVIEW.value,
                ChatSession.scoped_contract_id == memo.contract_id,
                ChatSession.is_closed == False,
            ).order_by(desc(ChatSession.updated_at))
        )
        if latest:
            return {
                "status": "success",
                "session_id": latest.id,
                "scoped_contract_id": latest.scoped_contract_id,
                "reused": True,
                "message": f"Resuming existing review chat session. Limit: {latest.session_limit} messages.",
            }
        raise HTTPException(
            400,
            f"Max {CONTRACT_REVIEW_LIMITS['max_sessions_per_contract']} chat sessions per contract reached.",
        )

    session = ChatSession(
        user_id=lawyer.user_id, title=f"Contract Review: {memo.contract_id}",
        session_mode=ChatMode.CONTRACT_REVIEW.value, scoped_contract_id=memo.contract_id,
        tier_at_creation="LAWYER", session_limit=CONTRACT_REVIEW_LIMITS["messages_per_session"],
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return {"status": "success", "session_id": session.id, "scoped_contract_id": session.scoped_contract_id, "message": f"Chat session started. Limit: {session.session_limit} messages."}

@router.get("/earnings")
async def get_earnings_dashboard(lawyer: LawyerProfile = Depends(get_current_lawyer), db: AsyncSession = Depends(get_db)):
    pending_w = (await db.execute(select(func.coalesce(func.sum(WithdrawalRequest.amount_bdt), 0)).where(
        WithdrawalRequest.lawyer_id == lawyer.id, WithdrawalRequest.status == WithdrawalStatus.PENDING
    ))).scalar_one() or Decimal("0.00")
    return {
        "wallet_balance_bdt": float(lawyer.wallet_balance), "total_earned_bdt": float(lawyer.total_earned),
        "total_withdrawn_bdt": float(lawyer.total_withdrawn), "pending_withdrawals_bdt": float(pending_w),
        "completed_reviews": lawyer.completed_reviews_count, "rating": lawyer.rating_average, "active_tasks": lawyer.active_task_count,
    }

@router.post("/withdrawals/request")
async def request_withdrawal(payload: WithdrawRequest, lawyer: LawyerProfile = Depends(get_current_lawyer), db: AsyncSession = Depends(get_db)):
    profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == lawyer.id).with_for_update())
    if payload.amount_bdt < Decimal("500.00"):
        raise HTTPException(400, "Minimum withdrawal is ৳500.")
    if profile.wallet_balance < payload.amount_bdt:
        raise HTTPException(400, f"Insufficient balance. Available: ৳{profile.wallet_balance}")

    existing = await db.scalar(select(WithdrawalRequest).where(WithdrawalRequest.lawyer_id == profile.id, WithdrawalRequest.status == WithdrawalStatus.PENDING))
    if existing:
        raise HTTPException(400, "You already have a pending withdrawal request.")

    req = WithdrawalRequest(
        lawyer_id=profile.id,
        amount_bdt=payload.amount_bdt,
        payout_method=payload.payout_method.value,
        account_number=payload.account_number or "",
        bkash_number=payload.bkash_number or payload.account_number or "",
        bank_name=payload.bank_name,
        branch_name=payload.branch_name,
        account_holder_name=payload.account_holder_name.strip(), status=WithdrawalStatus.PENDING,
    )
    db.add(req)
    await db.commit()
    await db.refresh(req)
    return {
        "status": "success",
        "withdrawal_id": req.id,
        "amount_bdt": float(req.amount_bdt),
        "payout_method": req.payout_method,
        "account_number": req.account_number,
        "bank_name": req.bank_name,
        "branch_name": req.branch_name,
        "message": "Withdrawal requested. Admin will process within 2 business days.",
    }

@router.get("/withdrawals")
async def list_my_withdrawals(lawyer: LawyerProfile = Depends(get_current_lawyer), db: AsyncSession = Depends(get_db)):
    stmt = select(WithdrawalRequest).where(WithdrawalRequest.lawyer_id == lawyer.id).order_by(desc(WithdrawalRequest.requested_at)).limit(20)
    rows = (await db.execute(stmt)).scalars().all()
    
    # Serialize withdrawal history records
    result = []
    for w in rows:
        result.append({
            "id": w.id, 
            "amount_bdt": float(w.amount_bdt), 
            "status": w.status.value,
            "bkash_number": w.bkash_number, 
            "requested_at": w.requested_at,
            "processed_at": w.processed_at, 
            "admin_note": w.admin_note, 
            "payout_method": getattr(w, "payout_method", None) or "BKASH",
            "account_number": getattr(w, "account_number", None) or w.bkash_number,
            "bank_name": getattr(w, "bank_name", None),
            "branch_name": getattr(w, "branch_name", None),
            "account_holder_name": w.account_holder_name,
            "payout_trx_id": w.payout_trx_id,
        })
    return result