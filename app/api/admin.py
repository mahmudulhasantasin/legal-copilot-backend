import asyncio
import csv
import io
import logging
import time
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, Query, status, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func, desc, and_, or_, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.database import get_db
from app.core.security import (
    get_current_user,
    require_roles,
    refund_credits,
)
from app.core.pricing import (
    SERVICE_PRICING,
    get_lawyer_verification_split,
)
from app.models.user import (
    User, UserRole, CompanyRole, MemberApprovalStatus,
    CreditTransaction, CreditTxType,
    WithdrawalRequest, WithdrawalStatus,
)
from app.models.lawyer import LawyerProfile, LawyerStatus
from app.models.memo import Contract, ContractMemo, HITLStatus, OfferStatus
from app.models.system_config import SystemConfig
from app.models.playbook import Enterprise, EnterpriseStatus, CreditPackage
from app.models.audit import (
    Payment, PaymentMethod, PaymentStatus,
    AuditLog, AuditAction, AuditSeverity,
)
from app.services.cron import get_cron_status
from app.services.lawyer_assignment import generate_initial_offer
from app.services.payment_fulfillment import (
    fulfill_approved_payment,
    verify_sslcommerz_and_fulfill,
)
from app.services.sslcommerz import SSLCommerzGatewayError, sslcommerz_service
from app.services.vector_store import vector_manager

from app.services.email_service import (
    send_lawyer_approved_email,
    send_lawyer_rejected_email,
    send_enterprise_approved_email,
    send_enterprise_rejected_email,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["System Admin"])


# ──────────────────────────────────────────────────────────
# GUARD
# ──────────────────────────────────────────────────────────

def check_is_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(403, "System Admin privileges required.")
    return current_user


# ──────────────────────────────────────────────────────────
# AUDIT LOG HELPER
# ──────────────────────────────────────────────────────────

async def log_action(
    db: AsyncSession,
    actor: User,
    action: AuditAction,
    *,
    target_entity: Optional[str] = None,
    target_id: Optional[int] = None,
    description: Optional[str] = None,
    before: Optional[dict] = None,
    after: Optional[dict] = None,
    severity: AuditSeverity = AuditSeverity.INFO,
) -> None:
    """Write an immutable audit entry. Never commit here — caller commits."""
    db.add(AuditLog(
        actor_id=actor.id,
        actor_role=actor.role.value,
        actor_email=actor.email,
        action=action,
        severity=severity,
        target_entity=target_entity,
        target_id=target_id,
        description=description,
        before_state=before,
        after_state=after,
    ))


# ──────────────────────────────────────────────────────────
# SCHEMAS
# ──────────────────────────────────────────────────────────

class RejectRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class AdjustCreditsRequest(BaseModel):
    amount: int = Field(description="Signed: +50 grants, -20 deducts")
    reason: str = Field(min_length=3, max_length=255)


class ApprovePaymentRequest(BaseModel):
    admin_note: Optional[str] = None


class RejectPaymentRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class MarkPaidWithdrawalRequest(BaseModel):
    payout_trx_id: str = Field(min_length=4, max_length=100)
    admin_note: Optional[str] = None


class RejectWithdrawalRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


# ──────────────────────────────────────────────────────────
# DASHBOARD STATS
# ──────────────────────────────────────────────────────────

@router.get("/dashboard")
async def dashboard_stats(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Overview stats for System Admin home."""
    async def _count(model, *where):
        stmt = select(func.count()).select_from(model)
        if where:
            stmt = stmt.where(*where)
        return (await db.execute(stmt)).scalar_one() or 0

    return {
        "users": {
            "total": await _count(User, User.is_deleted == False),
            "general": await _count(User, User.role == UserRole.GENERAL),
            "lawyers": await _count(User, User.role == UserRole.LAWYER),
            "enterprise_admins": await _count(User, User.role == UserRole.ENTERPRISE_ADMIN),
            "enterprise_members": await _count(User, User.role == UserRole.ENTERPRISE_MEMBER),
        },
        "pending": {
            "lawyers": await _count(
                LawyerProfile, LawyerProfile.status == LawyerStatus.PENDING_VERIFICATION
            ),
            "enterprises": await _count(
                Enterprise, Enterprise.status == EnterpriseStatus.PENDING_APPROVAL
            ),
            "payments": await _count(
                Payment, Payment.status == PaymentStatus.PENDING_VERIFICATION
            ),
            "withdrawals": await _count(
                WithdrawalRequest, WithdrawalRequest.status == WithdrawalStatus.PENDING
            ),
        },
    }


# ──────────────────────────────────────────────────────────
# LAWYER MANAGEMENT
# ──────────────────────────────────────────────────────────

@router.get("/lawyers/pending")
async def list_pending_lawyers(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(LawyerProfile, User)
        .join(User, LawyerProfile.user_id == User.id)
        .where(LawyerProfile.status == LawyerStatus.PENDING_VERIFICATION)
        .order_by(LawyerProfile.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        {
            "lawyer_id": p.id,
            "user_id": u.id,
            "full_name": u.full_name,
            "email": u.email,
            "phone": u.phone,
            "bar_council_id": p.bar_council_id,
            "experience_years": p.experience_years,
            "specializations": p.specializations,
            "bar_certificate_url": p.bar_certificate_url,
            "applied_at": p.created_at,
        }
        for p, u in rows
    ]


@router.post("/lawyers/{lawyer_id}/approve")
async def approve_lawyer(
    lawyer_id: int,
    background_tasks: BackgroundTasks,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Approves lawyer AND upgrades the associated user's role."""
    profile = await db.scalar(
        select(LawyerProfile).where(LawyerProfile.id == lawyer_id).with_for_update()
    )
    if not profile:
        raise HTTPException(404, "Lawyer profile not found.")
    if profile.status != LawyerStatus.PENDING_VERIFICATION:
        raise HTTPException(400, f"Cannot approve. Current status: {profile.status.value}")

    user = await db.scalar(select(User).where(User.id == profile.user_id))
    if not user:
        raise HTTPException(404, "Associated user not found.")

    before = {"status": profile.status.value, "user_role": user.role.value}

    profile.status = LawyerStatus.APPROVED
    profile.approved_at = datetime.now(timezone.utc)
    profile.approved_by_id = admin.id
    profile.rejection_reason = None

    # ⚠️ THE critical role upgrade — only here
    user.role = UserRole.LAWYER
    user.is_verified = True

    # Dispatch approval notification email via background task
    background_tasks.add_task(
        send_lawyer_approved_email,
        user.email,
        user.full_name
    )

    await log_action(
        db, admin, AuditAction.LAWYER_APPROVED,
        target_entity="lawyer_profile", target_id=profile.id,
        description=f"Approved lawyer {user.email}",
        before=before,
        after={"status": profile.status.value, "user_role": user.role.value},
    )
    await db.commit()
    return {"status": "success", "lawyer_id": profile.id}


@router.post("/lawyers/{lawyer_id}/reject")
async def reject_lawyer(
    lawyer_id: int,
    payload: RejectRequest,
    background_tasks: BackgroundTasks,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == lawyer_id))
    if not profile:
        raise HTTPException(404, "Lawyer profile not found.")

    profile.status = LawyerStatus.REJECTED
    profile.rejection_reason = payload.reason

    user = await db.scalar(select(User).where(User.id == profile.user_id))
    if user:
        background_tasks.add_task(
            send_lawyer_rejected_email,
            user.email,
            user.full_name or "Counsel",
            payload.reason
        )

    await log_action(
        db, admin, AuditAction.LAWYER_REJECTED,
        target_entity="lawyer_profile", target_id=profile.id,
        description=f"Rejected: {payload.reason}",
        severity=AuditSeverity.WARNING,
    )
    await db.commit()
    return {"status": "success"}


@router.post("/lawyers/{lawyer_id}/suspend")
async def suspend_lawyer(
    lawyer_id: int,
    payload: RejectRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == lawyer_id))
    if not profile:
        raise HTTPException(404, "Not found.")

    profile.status = LawyerStatus.SUSPENDED
    profile.rejection_reason = payload.reason

    await log_action(
        db, admin, AuditAction.LAWYER_REJECTED,
        target_entity="lawyer_profile", target_id=profile.id,
        description=f"Suspended: {payload.reason}",
        severity=AuditSeverity.CRITICAL,
    )
    await db.commit()
    return {"status": "success"}


# ──────────────────────────────────────────────────────────
# ENTERPRISE MANAGEMENT
# ──────────────────────────────────────────────────────────

@router.get("/enterprises/pending")
async def list_pending_enterprises(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Enterprise)
        .where(Enterprise.status == EnterpriseStatus.PENDING_APPROVAL)
        .order_by(Enterprise.created_at.asc())
    )
    enterprises = (await db.execute(stmt)).scalars().all()

    out = []
    for e in enterprises:
        admin_user = None
        if e.pending_admin_user_id:
            u = await db.scalar(select(User).where(User.id == e.pending_admin_user_id))
            if u:
                admin_user = {"id": u.id, "email": u.email, "full_name": u.full_name}
        out.append({
            "enterprise_id": e.id,
            "name": e.name,
            "domain": e.domain,
            "referral_code": e.referral_code,
            "member_limit": e.member_limit,
            "billing_email": e.billing_email,
            "requested_admin": admin_user,
            "created_at": e.created_at,
        })
    return out


@router.post("/enterprises/{enterprise_id}/approve")
async def approve_enterprise(
    enterprise_id: int,
    background_tasks: BackgroundTasks,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Activates enterprise AND upgrades its admin's user role."""
    ent = await db.scalar(
        select(Enterprise).where(Enterprise.id == enterprise_id).with_for_update()
    )
    if not ent:
        raise HTTPException(404, "Enterprise not found.")
    if ent.status != EnterpriseStatus.PENDING_APPROVAL:
        raise HTTPException(400, f"Cannot approve. Status: {ent.status.value}")
    if not ent.pending_admin_user_id:
        raise HTTPException(400, "No pending admin user linked to this enterprise.")

    user = await db.scalar(select(User).where(User.id == ent.pending_admin_user_id))
    if not user:
        raise HTTPException(404, "Pending admin user not found.")

    before = {"status": ent.status.value, "user_role": user.role.value}

    ent.status = EnterpriseStatus.ACTIVE
    ent.approved_at = datetime.now(timezone.utc)
    ent.approved_by_id = admin.id

    # ⚠️ Upgrade user
    user.role = UserRole.ENTERPRISE_ADMIN
    user.enterprise_id = ent.id
    user.company_role = CompanyRole.ADMIN
    user.member_approval_status = MemberApprovalStatus.APPROVED
    user.company_joined_at = datetime.now(timezone.utc)
    user.is_verified = True

    # Send approval email with team referral code
    background_tasks.add_task(
        send_enterprise_approved_email,
        user.email,
        user.full_name or "Admin",
        ent.name,
        ent.referral_code,
    )

    await log_action(
        db, admin, AuditAction.ENTERPRISE_APPROVED,
        target_entity="enterprise", target_id=ent.id,
        description=f"Approved enterprise {ent.name}; admin user={user.email}",
        before=before,
        after={"status": ent.status.value, "user_role": user.role.value},
    )
    await db.commit()
    return {
        "status": "success",
        "enterprise_id": ent.id,
        "referral_code": ent.referral_code,
    }


@router.post("/enterprises/{enterprise_id}/reject")
async def reject_enterprise(
    enterprise_id: int,
    payload: RejectRequest,
    background_tasks: BackgroundTasks,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    ent = await db.scalar(select(Enterprise).where(Enterprise.id == enterprise_id))
    if not ent:
        raise HTTPException(404, "Not found.")

    ent.status = EnterpriseStatus.SUSPENDED
    ent.rejection_reason = payload.reason

    if ent.pending_admin_user_id:
        user = await db.scalar(select(User).where(User.id == ent.pending_admin_user_id))
        if user:
            background_tasks.add_task(
                send_enterprise_rejected_email,
                user.email,
                user.full_name or "Admin",
                ent.name,
                payload.reason,
            )

    await log_action(
        db, admin, AuditAction.ENTERPRISE_REJECTED,
        target_entity="enterprise", target_id=ent.id,
        description=f"Rejected: {payload.reason}",
        severity=AuditSeverity.WARNING,
    )
    await db.commit()
    return {"status": "success"}


# ──────────────────────────────────────────────────────────
# ──────────────────────────────────────────────────────────
# PAYMENTS & GATEWAY LEDGER (SSLCommerz + Legacy)
# ──────────────────────────────────────────────────────────

@router.get("/payments")
async def list_all_payments(
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    limit: int = Query(100, le=300),
    offset: int = Query(0, ge=0),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Full gateway payment ledger with SSLCommerz telemetry (val_id, bank_tran_id, card_type)."""
    stmt = (
        select(Payment, User, Enterprise, CreditPackage.name)
        .outerjoin(User, Payment.user_id == User.id)
        .outerjoin(Enterprise, Payment.enterprise_id == Enterprise.id)
        .outerjoin(CreditPackage, Payment.package_id == CreditPackage.id)
    )

    if status_filter:
        try:
            st = PaymentStatus(status_filter.upper())
            stmt = stmt.where(Payment.status == st)
        except ValueError:
            raise HTTPException(400, f"Invalid payment status: {status_filter}")

    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            func.lower(Payment.reference_code).like(like)
            | func.lower(func.coalesce(Payment.val_id, "")).like(like)
            | func.lower(func.coalesce(Payment.bank_tran_id, "")).like(like)
            | func.lower(func.coalesce(Payment.trx_id, "")).like(like)
            | func.lower(func.coalesce(User.email, "")).like(like)
            | func.lower(func.coalesce(User.full_name, "")).like(like)
        )

    stmt = stmt.order_by(desc(Payment.created_at)).limit(limit).offset(offset)
    rows = (await db.execute(stmt)).all()

    return [
        {
            "payment_id": p.id,
            "reference_code": p.reference_code,
            "method": p.method.value,
            "purpose": p.purpose.value,
            "status": p.status.value,
            "amount_bdt": float(p.amount_bdt),
            "store_amount_bdt": float(p.store_amount_bdt) if p.store_amount_bdt is not None else None,
            "total_credits": p.total_credits,
            "package_name": pkg_name,
            "payer_type": "enterprise" if p.enterprise_id else "user",
            "user_id": p.user_id,
            "user_name": u.full_name if u else None,
            "user_email": u.email if u else None,
            "enterprise_id": p.enterprise_id,
            "enterprise_name": ent.name if ent else None,
            "sender_number": p.sender_number,
            "trx_id": p.trx_id,
            "gateway_session_key": p.gateway_session_key,
            "val_id": p.val_id,
            "bank_tran_id": p.bank_tran_id,
            "card_type": p.card_type,
            "card_issuer": p.card_issuer,
            "card_brand": p.card_brand,
            "gateway_status": p.gateway_status,
            "admin_note": p.admin_note,
            "created_at": p.created_at,
            "gateway_validated_at": p.gateway_validated_at,
            "reviewed_at": p.reviewed_at,
        }
        for p, u, ent, pkg_name in rows
    ]


@router.post("/payments/{payment_id}/reconcile")
async def reconcile_sslcommerz_payment(
    payment_id: int,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Queries SSLCommerz directly for a pending payment and grants credits if VALID."""
    p = await db.scalar(select(Payment).where(Payment.id == payment_id))
    if not p:
        raise HTTPException(404, "Payment not found.")
    if p.status == PaymentStatus.APPROVED:
        return {"status": "APPROVED", "credits_granted": p.total_credits, "message": "Already approved."}
    if not sslcommerz_service.is_configured():
        raise HTTPException(503, "SSLCommerz credentials are not configured on the server.")

    try:
        success, updated, code = await verify_sslcommerz_and_fulfill(
            db,
            tran_id=p.reference_code,
            val_id=p.val_id,
            verify_signature=False,
        )
    except SSLCommerzGatewayError as exc:
        raise HTTPException(502, str(exc))

    if success and updated:
        return {
            "status": "APPROVED",
            "credits_granted": updated.total_credits,
            "message": f"Reconciled via SSLCommerz ({code}).",
        }
    return {
        "status": updated.status.value if updated else p.status.value,
        "credits_granted": 0,
        "code": code,
        "message": f"Payment not validated at SSLCommerz ({code}).",
    }


@router.get("/payments/pending")
async def list_pending_payments(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Payment)
        .where(Payment.status == PaymentStatus.PENDING_VERIFICATION)
        .order_by(Payment.trx_submitted_at.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "payment_id": p.id,
            "reference_code": p.reference_code,
            "amount_bdt": float(p.amount_bdt),
            "total_credits": p.total_credits,
            "payer_type": "enterprise" if p.enterprise_id else "user",
            "user_id": p.user_id,
            "enterprise_id": p.enterprise_id,
            "trx_id": p.trx_id,
            "sender_number": p.sender_number,
            "trx_submitted_at": p.trx_submitted_at,
        }
        for p in rows
    ]


@router.post("/payments/{payment_id}/approve")
async def approve_payment(
    payment_id: int,
    payload: ApprovePaymentRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Grants credits to user or enterprise wallet (delegates to shared atomic service)."""
    result = await fulfill_approved_payment(
        db,
        payment_id,
        actor=admin,
        admin_note=payload.admin_note,
        allowed_statuses=(PaymentStatus.PENDING_VERIFICATION,),
    )
    await db.commit()
    return {"status": "success", "credits_granted": result["credits_granted"]}


@router.post("/payments/{payment_id}/reject")
async def reject_payment(
    payment_id: int,
    payload: RejectPaymentRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    p = await db.scalar(select(Payment).where(Payment.id == payment_id))
    if not p:
        raise HTTPException(404, "Not found.")
    if p.status not in (PaymentStatus.PENDING, PaymentStatus.PENDING_VERIFICATION):
        raise HTTPException(400, f"Cannot reject. Status: {p.status.value}")

    p.status = PaymentStatus.REJECTED
    p.reviewed_at = datetime.now(timezone.utc)
    p.reviewed_by_id = admin.id
    p.admin_note = payload.reason

    await log_action(
        db, admin, AuditAction.PAYMENT_REJECTED,
        target_entity="payment", target_id=p.id,
        description=f"Rejected {p.reference_code}: {payload.reason}",
        severity=AuditSeverity.WARNING,
    )
    await db.commit()
    return {"status": "success"}


# ──────────────────────────────────────────────────────────
# WITHDRAWAL PROCESSING (Lawyer Payouts)
# ──────────────────────────────────────────────────────────

@router.get("/withdrawals/pending")
async def list_pending_withdrawals(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(WithdrawalRequest, LawyerProfile, User)
        .join(LawyerProfile, WithdrawalRequest.lawyer_id == LawyerProfile.id)
        .join(User, LawyerProfile.user_id == User.id)
        .where(
            WithdrawalRequest.status.in_(
                [WithdrawalStatus.PENDING, WithdrawalStatus.APPROVED]
            )
        )
        .order_by(WithdrawalRequest.requested_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        {
            "withdrawal_id": w.id,
            "lawyer_id": w.lawyer_id,
            "lawyer_name": u.full_name,
            "lawyer_email": u.email,
            "amount_bdt": float(w.amount_bdt),
            "payout_method": w.payout_method or "BKASH",
            "account_number": w.account_number or w.bkash_number,
            "bkash_number": w.bkash_number,
            "bank_name": w.bank_name,
            "branch_name": w.branch_name,
            "account_holder_name": w.account_holder_name,
            "status": w.status.value,
            "requested_at": w.requested_at,
        }
        for w, _, u in rows
    ]


@router.post("/withdrawals/{withdrawal_id}/approve")
async def approve_withdrawal(
    withdrawal_id: int,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Marks withdrawal as APPROVED. Admin then sends bKash manually."""
    w = await db.scalar(
        select(WithdrawalRequest)
        .where(WithdrawalRequest.id == withdrawal_id)
        .with_for_update()
    )
    if not w:
        raise HTTPException(404, "Not found.")
    if w.status != WithdrawalStatus.PENDING:
        raise HTTPException(400, f"Cannot approve. Status: {w.status.value}")

    # Check lawyer still has the balance
    profile = await db.scalar(
        select(LawyerProfile).where(LawyerProfile.id == w.lawyer_id).with_for_update()
    )
    if not profile:
        raise HTTPException(404, "Lawyer not found.")
    if profile.wallet_balance < w.amount_bdt:
        raise HTTPException(400, "Lawyer wallet balance insufficient.")

    # Deduct from wallet immediately (hold)
    profile.wallet_balance -= w.amount_bdt

    w.status = WithdrawalStatus.APPROVED
    w.processed_at = datetime.now(timezone.utc)
    w.processed_by_id = admin.id

    await log_action(
        db, admin, AuditAction.WITHDRAWAL_APPROVED,
        target_entity="withdrawal", target_id=w.id,
        description=f"Approved ৳{w.amount_bdt} for lawyer {profile.id}",
    )
    await db.commit()
    return {"status": "success"}


@router.post("/withdrawals/{withdrawal_id}/mark-paid")
async def mark_withdrawal_paid(
    withdrawal_id: int,
    payload: MarkPaidWithdrawalRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin confirms bKash sent. Records TrxID for audit."""
    w = await db.scalar(
        select(WithdrawalRequest)
        .where(WithdrawalRequest.id == withdrawal_id)
        .with_for_update()
    )
    if not w:
        raise HTTPException(404, "Not found.")
    if w.status != WithdrawalStatus.APPROVED:
        raise HTTPException(400, f"Must be APPROVED first. Current: {w.status.value}")

    w.status = WithdrawalStatus.PAID
    w.payout_trx_id = payload.payout_trx_id
    w.admin_note = payload.admin_note
    w.processed_at = datetime.now(timezone.utc)
    w.processed_by_id = admin.id

    # Track lifetime withdrawn
    profile = await db.scalar(
        select(LawyerProfile)
        .where(LawyerProfile.id == w.lawyer_id)
        .with_for_update()
    )
    if profile:
        profile.total_withdrawn += w.amount_bdt

    await log_action(
        db, admin, AuditAction.WITHDRAWAL_PAID,
        target_entity="withdrawal", target_id=w.id,
        description=f"Paid ৳{w.amount_bdt} via {w.payout_method or 'BKASH'} ({payload.payout_trx_id})",
    )
    await db.commit()
    return {"status": "success", "payout_trx_id": payload.payout_trx_id}


@router.post("/withdrawals/{withdrawal_id}/reject")
async def reject_withdrawal(
    withdrawal_id: int,
    payload: RejectWithdrawalRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    w = await db.scalar(
        select(WithdrawalRequest)
        .where(WithdrawalRequest.id == withdrawal_id)
        .with_for_update()
    )
    if not w:
        raise HTTPException(404, "Not found.")
    if w.status not in (WithdrawalStatus.PENDING, WithdrawalStatus.APPROVED):
        raise HTTPException(400, f"Cannot reject. Status: {w.status.value}")

    # If already approved, refund the held amount back to lawyer wallet
    if w.status == WithdrawalStatus.APPROVED:
        profile = await db.scalar(
            select(LawyerProfile)
            .where(LawyerProfile.id == w.lawyer_id)
            .with_for_update()
        )
        if profile:
            profile.wallet_balance += w.amount_bdt

    w.status = WithdrawalStatus.REJECTED
    w.admin_note = payload.reason
    w.processed_at = datetime.now(timezone.utc)
    w.processed_by_id = admin.id

    await log_action(
        db, admin, AuditAction.WITHDRAWAL_REJECTED,
        target_entity="withdrawal", target_id=w.id,
        description=f"Rejected: {payload.reason}",
        severity=AuditSeverity.WARNING,
    )
    await db.commit()
    return {"status": "success"}


# ──────────────────────────────────────────────────────────
# MANUAL CREDIT ADJUSTMENTS
# ──────────────────────────────────────────────────────────

@router.post("/users/{user_id}/adjust-credits")
async def adjust_user_credits(
    user_id: int,
    payload: AdjustCreditsRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await db.scalar(
        select(User).where(User.id == user_id).with_for_update()
    )
    if not user:
        raise HTTPException(404, "User not found.")

    before_balance = user.credit_balance
    user.credit_balance += payload.amount
    if user.credit_balance < 0:
        raise HTTPException(400, "Adjustment would make balance negative.")

    db.add(CreditTransaction(
        user_id=user.id,
        amount=payload.amount,
        balance_after=user.credit_balance,
        tx_type=CreditTxType.ADMIN_ADJUST,
        description=f"Admin adjust: {payload.reason}",
        performed_by_id=admin.id,
    ))

    await log_action(
        db, admin, AuditAction.CREDITS_ADJUSTED,
        target_entity="user", target_id=user.id,
        description=f"{payload.amount:+d}: {payload.reason}",
        before={"credit_balance": before_balance},
        after={"credit_balance": user.credit_balance},
    )
    await db.commit()
    return {"status": "success", "new_balance": user.credit_balance}


@router.post("/enterprises/{enterprise_id}/adjust-credits")
async def adjust_enterprise_credits(
    enterprise_id: int,
    payload: AdjustCreditsRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    ent = await db.scalar(
        select(Enterprise).where(Enterprise.id == enterprise_id).with_for_update()
    )
    if not ent:
        raise HTTPException(404, "Enterprise not found.")

    before = ent.credit_balance
    ent.credit_balance += payload.amount
    if ent.credit_balance < 0:
        raise HTTPException(400, "Adjustment would make balance negative.")

    db.add(CreditTransaction(
        enterprise_id=ent.id,
        amount=payload.amount,
        balance_after=ent.credit_balance,
        tx_type=CreditTxType.ADMIN_ADJUST,
        description=f"Admin adjust: {payload.reason}",
        performed_by_id=admin.id,
    ))

    await log_action(
        db, admin, AuditAction.CREDITS_ADJUSTED,
        target_entity="enterprise", target_id=ent.id,
        description=f"{payload.amount:+d}: {payload.reason}",
        before={"credit_balance": before},
        after={"credit_balance": ent.credit_balance},
    )
    await db.commit()
    return {"status": "success", "new_balance": ent.credit_balance}


# ──────────────────────────────────────────────────────────
# USER MANAGEMENT
# ──────────────────────────────────────────────────────────

def _apply_user_filters(stmt, role: Optional[str], is_active: Optional[bool], search: Optional[str]):
    if role:
        try:
            stmt = stmt.where(User.role == UserRole(role.upper()))
        except ValueError:
            raise HTTPException(400, f"Invalid role filter: {role}")
    if is_active is not None:
        stmt = stmt.where(User.is_active == is_active)
    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            (func.lower(User.email).like(like)) |
            (func.lower(User.full_name).like(like))
        )
    return stmt


def _serialize_user_row(u: User) -> dict:
    return {
        "id": u.id,
        "email": u.email,
        "full_name": u.full_name,
        "role": u.role.value,
        "credit_balance": u.credit_balance,
        "is_active": u.is_active,
        "is_verified": u.is_verified,
        "enterprise_id": u.enterprise_id,
        "created_at": u.created_at,
        "profile_photo_url": u.profile_photo_url,
        "phone": u.phone,
    }


@router.get("/users")
async def list_users(
    role: Optional[str] = Query(None),
    is_active: Optional[bool] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0, ge=0),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = _apply_user_filters(select(User).where(User.is_deleted == False), role, is_active, search)
    stmt = stmt.order_by(desc(User.created_at)).limit(limit).offset(offset)
    users = (await db.execute(stmt)).scalars().all()
    return [_serialize_user_row(u) for u in users]


@router.get("/users/paged")
async def list_users_paged(
    role: Optional[str] = Query(None),
    is_active: Optional[bool] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(15, ge=1, le=200),
    offset: int = Query(0, ge=0),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Server-paginated user directory returning total count alongside page items."""
    base_where = [User.is_deleted == False]
    count_stmt = _apply_user_filters(select(func.count(User.id)).where(*base_where), role, is_active, search)
    total = (await db.execute(count_stmt)).scalar_one() or 0

    rows_stmt = _apply_user_filters(select(User).where(*base_where), role, is_active, search)
    rows_stmt = rows_stmt.order_by(desc(User.created_at)).limit(limit).offset(offset)
    users = (await db.execute(rows_stmt)).scalars().all()
    return {
        "items": [_serialize_user_row(u) for u in users],
        "total": int(total),
        "limit": limit,
        "offset": offset,
    }


# ✅ NEW: Get specific user details for Admin Profile Modal
@router.get("/users/{user_id}")
async def get_user_detail(
    user_id: int,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await db.scalar(select(User).where(User.id == user_id, User.is_deleted == False))
    if not user:
        raise HTTPException(404, "User not found")

    response = {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "phone": user.phone,
        "role": user.role.value,
        "credit_balance": user.credit_balance,
        "member_credit_quota": user.member_credit_quota or 0,
        "member_credit_used": user.member_credit_used or 0,
        "is_active": user.is_active,
        "is_verified": user.is_verified,
        "created_at": user.created_at,
        "profile_photo_url": user.profile_photo_url,
        "lawyer_profile": None,
        "enterprise_id": user.enterprise_id,
        "enterprise_details": None,
    }

    if user.enterprise_id:
        ent = await db.scalar(select(Enterprise).where(Enterprise.id == user.enterprise_id))
        if ent:
            response["enterprise_details"] = {
                "id": ent.id,
                "name": ent.name,
                "pool_balance": ent.credit_balance,
                "member_limit": ent.member_limit,
            }

    if user.role == UserRole.LAWYER:
        profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.user_id == user.id))
        if profile:
            response["lawyer_profile"] = {
                "bar_council_id": profile.bar_council_id,
                "experience_years": profile.experience_years,
                "specializations": profile.specializations,
                "status": profile.status.value,
                "wallet_balance": float(profile.wallet_balance)
            }
    
    return response


@router.post("/users/{user_id}/suspend")
async def suspend_user(
    user_id: int,
    payload: RejectRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await db.scalar(select(User).where(User.id == user_id))
    if not user:
        raise HTTPException(404, "Not found.")
    if user.id == admin.id:
        raise HTTPException(400, "You cannot suspend yourself.")

    user.is_active = False
    # ✅ SEC-AUTH-03: instantly revoke all sessions of the suspended user
    user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
    await log_action(
        db, admin, AuditAction.MEMBER_SUSPENDED,
        target_entity="user", target_id=user.id,
        description=f"Suspended: {payload.reason}",
        severity=AuditSeverity.CRITICAL,
    )
    await db.commit()
    return {"status": "success"}


@router.post("/users/{user_id}/activate")
async def activate_user(
    user_id: int,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await db.scalar(select(User).where(User.id == user_id))
    if not user:
        raise HTTPException(404, "Not found.")
    user.is_active = True
    await log_action(
        db, admin, AuditAction.CREDITS_ADJUSTED,
        target_entity="user", target_id=user.id,
        description="Reactivated account",
    )
    await db.commit()
    return {"status": "success"}


# ──────────────────────────────────────────────────────────
# AUDIT LOGS
# ──────────────────────────────────────────────────────────

@router.get("/audit-logs")
async def list_audit_logs(
    severity: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    target_entity: Optional[str] = Query(None),
    target_id: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(100, le=500),
    offset: int = Query(0, ge=0),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AuditLog)
    if severity:
        try:
            stmt = stmt.where(AuditLog.severity == AuditSeverity(severity.upper()))
        except ValueError:
            raise HTTPException(400, f"Invalid severity: {severity}")
    if action:
        try:
            stmt = stmt.where(AuditLog.action == AuditAction(action.upper()))
        except ValueError:
            raise HTTPException(400, f"Invalid action: {action}")
    if target_entity:
        stmt = stmt.where(AuditLog.target_entity == target_entity)
    if target_id is not None:
        stmt = stmt.where(AuditLog.target_id == target_id)
    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            func.lower(func.coalesce(AuditLog.actor_email, "")).like(like)
            | func.lower(func.coalesce(AuditLog.description, "")).like(like)
            | func.lower(func.coalesce(AuditLog.target_entity, "")).like(like)
        )

    stmt = stmt.order_by(desc(AuditLog.timestamp)).limit(limit).offset(offset)
    logs = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": l.id,
            "actor_email": l.actor_email,
            "actor_role": l.actor_role,
            "action": l.action.value,
            "severity": l.severity.value,
            "target_entity": l.target_entity,
            "target_id": l.target_id,
            "description": l.description,
            "before": l.before_state,
            "after": l.after_state,
            "timestamp": l.timestamp,
        }
        for l in logs
    ]


# ──────────────────────────────────────────────────────────
# FINANCIALS (ADMIN ONLY)
# ──────────────────────────────────────────────────────────

@router.get("/financials")
async def financials_dashboard(
    days: int = Query(30, ge=1, le=365),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    ADMIN ONLY. Real ৳ valuation, time-series trends, credit liability, and funnel.
    NEVER expose this endpoint to non-admin users.
    """
    split = get_lawyer_verification_split()
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)

    # Total approved revenue
    total_revenue_bdt = (await db.execute(
        select(func.coalesce(func.sum(Payment.amount_bdt), 0)).where(
            Payment.status == PaymentStatus.APPROVED,
        )
    )).scalar_one() or Decimal("0.00")

    # Total credits sold
    total_credits_sold = (await db.execute(
        select(func.coalesce(
            func.sum(Payment.credits_to_grant + Payment.bonus_credits), 0
        )).where(
            Payment.status == PaymentStatus.APPROVED,
        )
    )).scalar_one() or 0

    # Pending payouts (pending or approved but not yet paid withdrawals)
    pending_payouts_bdt = (await db.execute(
        select(func.coalesce(func.sum(WithdrawalRequest.amount_bdt), 0)).where(
            WithdrawalRequest.status.in_([
                WithdrawalStatus.PENDING,
                WithdrawalStatus.APPROVED,
            ]),
        )
    )).scalar_one() or Decimal("0.00")

    # Lifetime lawyer payouts already sent
    paid_payouts_bdt = (await db.execute(
        select(func.coalesce(func.sum(WithdrawalRequest.amount_bdt), 0)).where(
            WithdrawalRequest.status == WithdrawalStatus.PAID,
        )
    )).scalar_one() or Decimal("0.00")

    # Credit liability (unspent credits circulating in user wallets & enterprise pools)
    user_wallet_credits = (await db.execute(
        select(func.coalesce(func.sum(User.credit_balance), 0)).where(User.is_deleted == False)
    )).scalar_one() or 0
    enterprise_pool_credits = (await db.execute(
        select(func.coalesce(func.sum(Enterprise.credit_balance), 0)).where(
            Enterprise.status == EnterpriseStatus.ACTIVE
        )
    )).scalar_one() or 0

    # Checkout funnel by payment status
    funnel_rows = (await db.execute(
        select(Payment.status, func.count(Payment.id)).group_by(Payment.status)
    )).all()
    checkout_funnel = {st.value: int(cnt) for st, cnt in funnel_rows}

    # Daily time-series over window_days (Python aggregation for cross-DB portability)
    day_keys = [(now - timedelta(days=i)).date().isoformat() for i in range(days - 1, -1, -1)]
    series_map = {d: {"date": d, "revenue_bdt": 0.0, "payouts_bdt": 0.0} for d in day_keys}

    win_payments = (await db.execute(
        select(Payment.amount_bdt, Payment.created_at).where(
            Payment.status == PaymentStatus.APPROVED,
            Payment.created_at >= since,
        )
    )).all()
    window_revenue_bdt = Decimal("0.00")
    for amt, ts in win_payments:
        window_revenue_bdt += Decimal(amt or 0)
        if ts:
            d_key = ts.date().isoformat()
            if d_key in series_map:
                series_map[d_key]["revenue_bdt"] += float(amt or 0)

    win_payouts = (await db.execute(
        select(WithdrawalRequest.amount_bdt, WithdrawalRequest.processed_at, WithdrawalRequest.requested_at).where(
            WithdrawalRequest.status == WithdrawalStatus.PAID,
            func.coalesce(WithdrawalRequest.processed_at, WithdrawalRequest.requested_at) >= since,
        )
    )).all()
    window_payouts_bdt = Decimal("0.00")
    for amt, proc_ts, req_ts in win_payouts:
        window_payouts_bdt += Decimal(amt or 0)
        ts = proc_ts or req_ts
        if ts:
            d_key = ts.date().isoformat()
            if d_key in series_map:
                series_map[d_key]["payouts_bdt"] += float(amt or 0)

    return {
        "window_days": days,
        "internal_service_costs_bdt": {
            key: float(cfg["internal_bdt_value"])
            for key, cfg in SERVICE_PRICING.items()
        },
        "lawyer_verification_split_bdt": {
            "lawyer_payout": float(split["lawyer_payout_bdt"]),
            "platform_fee": float(split["platform_fee_bdt"]),
        },
        "aggregates": {
            "total_revenue_bdt": float(total_revenue_bdt),
            "total_credits_sold": int(total_credits_sold),
            "pending_payouts_bdt": float(pending_payouts_bdt),
            "paid_payouts_bdt": float(paid_payouts_bdt),
            "net_platform_position_bdt": float(
                total_revenue_bdt - paid_payouts_bdt
            ),
            "window_revenue_bdt": float(window_revenue_bdt),
            "window_payouts_bdt": float(window_payouts_bdt),
        },
        "credit_liability": {
            "user_wallets_credits": int(user_wallet_credits),
            "enterprise_pools_credits": int(enterprise_pool_credits),
            "total_outstanding_credits": int(user_wallet_credits) + int(enterprise_pool_credits),
        },
        "checkout_funnel": checkout_funnel,
        "daily_series": [series_map[d] for d in day_keys],
    }


# ──────────────────────────────────────────────────────────
# SYSTEM CONFIG (INSTANT JUDGE MODE)
# ──────────────────────────────────────────────────────────

class UpdateSystemConfigRequest(BaseModel):
    instant_judge_mode: Optional[bool] = None
    fixed_judge_lawyer_id: Optional[int] = None


@router.get("/system-config")
async def get_admin_system_config(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns platform settings including Instant Judge Mode status,
    the currently fixed judge lawyer, and all approved lawyers to choose from.
    """
    sys_cfg = await db.scalar(select(SystemConfig).where(SystemConfig.id == 1))
    if not sys_cfg:
        sys_cfg = SystemConfig(id=1, instant_judge_mode=False)
        db.add(sys_cfg)
        await db.commit()
        await db.refresh(sys_cfg)

    # Fetch all approved lawyers
    stmt = (
        select(LawyerProfile, User)
        .join(User, LawyerProfile.user_id == User.id)
        .where(LawyerProfile.status == LawyerStatus.APPROVED)
        .order_by(User.full_name.asc())
    )
    lawyers_rows = (await db.execute(stmt)).all()
    approved_lawyers = [
        {
            "lawyer_id": lp.id,
            "user_id": u.id,
            "name": u.full_name,
            "email": u.email,
            "bar_council_id": lp.bar_council_id,
            "experience_years": lp.experience_years,
        }
        for lp, u in lawyers_rows
    ]

    fixed_name = None
    fixed_email = None
    if sys_cfg.fixed_judge_lawyer_id:
        fixed_match = next((l for l in approved_lawyers if l["lawyer_id"] == sys_cfg.fixed_judge_lawyer_id), None)
        if fixed_match:
            fixed_name = fixed_match["name"]
            fixed_email = fixed_match["email"]

    return {
        "instant_judge_mode": bool(sys_cfg.instant_judge_mode),
        "fixed_judge_lawyer_id": sys_cfg.fixed_judge_lawyer_id,
        "fixed_judge_lawyer_name": fixed_name,
        "fixed_judge_lawyer_email": fixed_email,
        "updated_at": sys_cfg.updated_at.isoformat() if sys_cfg.updated_at else None,
        "updated_by": sys_cfg.updated_by,
        "approved_lawyers": approved_lawyers,
    }


@router.patch("/system-config")
async def update_admin_system_config(
    payload: UpdateSystemConfigRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Toggles Instant Judge Mode (ON/OFF) and sets the target fixed lawyer.
    """
    sys_cfg = await db.scalar(select(SystemConfig).where(SystemConfig.id == 1))
    if not sys_cfg:
        sys_cfg = SystemConfig(id=1)
        db.add(sys_cfg)

    if payload.instant_judge_mode is not None:
        sys_cfg.instant_judge_mode = payload.instant_judge_mode

    if payload.fixed_judge_lawyer_id is not None:
        if payload.fixed_judge_lawyer_id > 0:
            lp = await db.scalar(
                select(LawyerProfile).where(
                    LawyerProfile.id == payload.fixed_judge_lawyer_id,
                    LawyerProfile.status == LawyerStatus.APPROVED,
                )
            )
            if not lp:
                raise HTTPException(400, "Selected lawyer does not exist or is not approved.")
            sys_cfg.fixed_judge_lawyer_id = payload.fixed_judge_lawyer_id
        else:
            sys_cfg.fixed_judge_lawyer_id = None

    sys_cfg.updated_by = admin.email

    logger.info(
        f"[ADMIN] Updated Instant Judge Mode: {sys_cfg.instant_judge_mode}, "
        f"Fixed Lawyer: {sys_cfg.fixed_judge_lawyer_id} by {admin.email}"
    )
    await db.commit()
    await db.refresh(sys_cfg)

    return {
        "status": "success",
        "message": f"Instant Judge Mode is now {'ON' if sys_cfg.instant_judge_mode else 'OFF'}",
        "instant_judge_mode": sys_cfg.instant_judge_mode,
        "fixed_judge_lawyer_id": sys_cfg.fixed_judge_lawyer_id,
    }


# ──────────────────────────────────────────────────────────
# FULL DIRECTORIES: LAWYERS & ENTERPRISES
# ──────────────────────────────────────────────────────────

@router.get("/lawyers")
async def list_all_lawyers(
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Full lawyer directory with reputation, workload, and wallet metrics."""
    stmt = select(LawyerProfile, User).join(User, LawyerProfile.user_id == User.id)
    if status_filter and status_filter.upper() != "ALL":
        try:
            stmt = stmt.where(LawyerProfile.status == LawyerStatus(status_filter.upper()))
        except ValueError:
            raise HTTPException(400, f"Invalid lawyer status: {status_filter}")
    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            func.lower(User.full_name).like(like)
            | func.lower(User.email).like(like)
            | func.lower(LawyerProfile.bar_council_id).like(like)
        )
    stmt = stmt.order_by(desc(LawyerProfile.completed_reviews_count), desc(LawyerProfile.id)).limit(limit).offset(offset)
    rows = (await db.execute(stmt)).all()
    return [
        {
            "lawyer_id": lp.id,
            "user_id": u.id,
            "full_name": u.full_name,
            "email": u.email,
            "phone": u.phone,
            "bar_council_id": lp.bar_council_id,
            "experience_years": lp.experience_years,
            "specializations": lp.specializations or [],
            "status": lp.status.value,
            "availability": lp.availability.value,
            "active_task_count": lp.active_task_count,
            "max_concurrent_tasks": lp.max_concurrent_tasks,
            "completed_reviews_count": lp.completed_reviews_count,
            "disputed_reviews_count": lp.disputed_reviews_count,
            "rating_average": round(float(lp.rating_average or 0), 2),
            "wallet_balance": float(lp.wallet_balance or 0),
            "total_earned": float(lp.total_earned or 0),
            "created_at": u.created_at,
        }
        for lp, u in rows
    ]


@router.post("/lawyers/{lawyer_id}/reactivate")
async def reactivate_lawyer(
    lawyer_id: int,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == lawyer_id))
    if not profile:
        raise HTTPException(404, "Lawyer profile not found.")
    before = {"status": profile.status.value}
    profile.status = LawyerStatus.APPROVED
    profile.rejection_reason = None
    await log_action(
        db, admin, AuditAction.LAWYER_APPROVED,
        target_entity="lawyer_profile", target_id=profile.id,
        description="Reactivated lawyer profile",
        before=before,
        after={"status": profile.status.value},
    )
    await db.commit()
    return {"status": "success"}


@router.get("/enterprises")
async def list_all_enterprises(
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Full corporate tenant directory with member usage and credit pool."""
    stmt = select(Enterprise)
    if status_filter and status_filter.upper() != "ALL":
        try:
            stmt = stmt.where(Enterprise.status == EnterpriseStatus(status_filter.upper()))
        except ValueError:
            raise HTTPException(400, f"Invalid enterprise status: {status_filter}")
    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            func.lower(Enterprise.name).like(like)
            | func.lower(func.coalesce(Enterprise.domain, "")).like(like)
            | func.lower(Enterprise.referral_code).like(like)
        )
    stmt = stmt.order_by(desc(Enterprise.created_at)).limit(limit).offset(offset)
    enterprises = (await db.execute(stmt)).scalars().all()

    out = []
    for ent in enterprises:
        member_count = (await db.execute(
            select(func.count(User.id)).where(User.enterprise_id == ent.id, User.is_deleted == False)
        )).scalar_one() or 0
        out.append({
            "enterprise_id": ent.id,
            "name": ent.name,
            "domain": ent.domain,
            "referral_code": ent.referral_code,
            "status": ent.status.value,
            "credit_balance": ent.credit_balance,
            "member_count": int(member_count),
            "member_limit": ent.member_limit,
            "contract_quota_monthly": ent.contract_quota_monthly,
            "billing_email": ent.billing_email,
            "created_at": ent.created_at,
        })
    return out


@router.post("/enterprises/{enterprise_id}/reactivate")
async def reactivate_enterprise(
    enterprise_id: int,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    ent = await db.scalar(select(Enterprise).where(Enterprise.id == enterprise_id))
    if not ent:
        raise HTTPException(404, "Enterprise not found.")
    before = {"status": ent.status.value}
    ent.status = EnterpriseStatus.ACTIVE
    ent.rejection_reason = None
    await log_action(
        db, admin, AuditAction.ENTERPRISE_APPROVED,
        target_entity="enterprise", target_id=ent.id,
        description=f"Reactivated enterprise {ent.name}",
        before=before,
        after={"status": ent.status.value},
    )
    await db.commit()
    return {"status": "success"}


# ──────────────────────────────────────────────────────────
# HITL MARKETPLACE & SLA OPERATIONS
# ──────────────────────────────────────────────────────────

class ReassignHitlRequest(BaseModel):
    lawyer_id: Optional[int] = Field(None, description="Target approved lawyer ID; null to auto-requeue")
    reason: str = Field(default="Admin manual reassignment", min_length=3, max_length=300)


class RefundHitlRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@router.get("/hitl/queue")
async def list_hitl_queue(
    status_filter: Optional[str] = Query("ACTIVE", alias="status"),
    limit: int = Query(100, ge=1, le=200),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Inspect active, stuck, disputed, or breached HITL lawyer verification tasks."""
    stmt = (
        select(ContractMemo, Contract, User)
        .join(Contract, ContractMemo.contract_id == Contract.id)
        .join(User, Contract.user_id == User.id)
        .where(Contract.deleted_at == None)
    )
    filt = (status_filter or "ACTIVE").upper()
    if filt == "ACTIVE":
        stmt = stmt.where(
            ContractMemo.hitl_status.in_([
                HITLStatus.QUEUED_FOR_LAWYER,
                HITLStatus.OFFERED,
                HITLStatus.ASSIGNED,
                HITLStatus.IN_REVIEW,
                HITLStatus.DISPUTED,
                HITLStatus.REJECTED_BY_LAWYER,
            ])
        )
    elif filt != "ALL":
        try:
            stmt = stmt.where(ContractMemo.hitl_status == HITLStatus(filt))
        except ValueError:
            raise HTTPException(400, f"Invalid HITL status: {status_filter}")

    stmt = stmt.order_by(desc(ContractMemo.hitl_requested_at), desc(ContractMemo.id)).limit(limit)
    rows = (await db.execute(stmt)).all()

    # Load lawyer display names once to avoid N+1 queries
    lawyer_ids = {
        lid
        for memo, _, _ in rows
        for lid in (memo.lawyer_id, memo.hitl_current_offer_id)
        if lid is not None
    }
    lawyer_map: dict[int, dict] = {}
    if lawyer_ids:
        l_rows = (await db.execute(
            select(LawyerProfile.id, User.full_name, User.email)
            .join(User, LawyerProfile.user_id == User.id)
            .where(LawyerProfile.id.in_(lawyer_ids))
        )).all()
        lawyer_map = {lid: {"name": name, "email": email} for lid, name, email in l_rows}

    out = []
    for memo, contract, client in rows:
        assigned = lawyer_map.get(memo.lawyer_id) if memo.lawyer_id else None
        offered = lawyer_map.get(memo.hitl_current_offer_id) if memo.hitl_current_offer_id else None
        out.append({
            "memo_id": memo.id,
            "contract_id": contract.id,
            "contract_title": contract.title,
            "overall_risk": memo.overall_risk.value,
            "risk_score": memo.risk_score,
            "hitl_status": memo.hitl_status.value,
            "client_name": client.full_name,
            "client_email": client.email,
            "assigned_lawyer_id": memo.lawyer_id,
            "assigned_lawyer_name": assigned["name"] if assigned else None,
            "current_offer_lawyer_id": memo.hitl_current_offer_id,
            "current_offer_lawyer_name": offered["name"] if offered else None,
            "hitl_credits_paid": memo.hitl_credits_paid,
            "hitl_requested_at": memo.hitl_requested_at,
            "hitl_offer_expires_at": memo.hitl_offer_expires_at,
            "submit_deadline": memo.submit_deadline,
            "hitl_global_deadline": memo.hitl_global_deadline,
            "days_until_deadline": memo.days_until_deadline,
            "hours_until_submit": memo.hours_until_submit,
            "dispute_reason": memo.dispute_reason,
        })
    return out


@router.post("/hitl/{memo_id}/reassign")
async def reassign_hitl_task(
    memo_id: int,
    payload: ReassignHitlRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Assign a stuck/disputed HITL review to a specific approved lawyer or auto-requeue."""
    memo = await db.scalar(select(ContractMemo).where(ContractMemo.id == memo_id).with_for_update())
    if not memo:
        raise HTTPException(404, "Contract memo not found.")
    if memo.hitl_status in (HITLStatus.COMPLETED, HITLStatus.REFUNDED):
        raise HTTPException(400, f"Cannot reassign task in status {memo.hitl_status.value}.")

    before = {"hitl_status": memo.hitl_status.value, "lawyer_id": memo.lawyer_id}

    # Release previous lawyer's active slot if assigned
    if memo.lawyer_id:
        prev_lp = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == memo.lawyer_id).with_for_update())
        if prev_lp and prev_lp.active_task_count > 0:
            prev_lp.active_task_count -= 1

    now = datetime.now(timezone.utc)
    if payload.lawyer_id:
        target_lp = await db.scalar(
            select(LawyerProfile).where(
                LawyerProfile.id == payload.lawyer_id,
                LawyerProfile.status == LawyerStatus.APPROVED,
            ).with_for_update()
        )
        if not target_lp:
            raise HTTPException(400, "Target lawyer not found or not approved.")
        memo.lawyer_id = target_lp.id
        memo.hitl_current_offer_id = None
        memo.hitl_offer_expires_at = None
        memo.hitl_status = HITLStatus.ASSIGNED
        memo.assigned_at = now
        memo.submit_deadline = now + timedelta(hours=3)
        target_lp.active_task_count += 1
        desc_text = f"Assigned memo #{memo.id} directly to lawyer #{target_lp.id}: {payload.reason}"
    else:
        memo.lawyer_id = None
        memo.hitl_current_offer_id = None
        memo.hitl_offer_expires_at = None
        memo.assigned_at = None
        memo.submit_deadline = None
        memo.hitl_status = HITLStatus.QUEUED_FOR_LAWYER
        await generate_initial_offer(db, memo)
        desc_text = f"Auto-requeued memo #{memo.id}: {payload.reason}"

    await log_action(
        db, admin, AuditAction.HITL_OFFERED,
        target_entity="contract_memo", target_id=memo.id,
        description=desc_text,
        before=before,
        after={"hitl_status": memo.hitl_status.value, "lawyer_id": memo.lawyer_id},
        severity=AuditSeverity.WARNING,
    )
    await db.commit()
    return {"status": "success", "hitl_status": memo.hitl_status.value, "lawyer_id": memo.lawyer_id}


@router.post("/hitl/{memo_id}/refund")
async def refund_hitl_task(
    memo_id: int,
    payload: RefundHitlRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Force-refund a stuck/disputed HITL task and return credits to the client."""
    memo = await db.scalar(select(ContractMemo).where(ContractMemo.id == memo_id).with_for_update())
    if not memo:
        raise HTTPException(404, "Contract memo not found.")
    if memo.hitl_status in (HITLStatus.COMPLETED, HITLStatus.REFUNDED):
        raise HTTPException(400, f"Cannot refund task in status {memo.hitl_status.value}.")

    contract = await db.scalar(select(Contract).where(Contract.id == memo.contract_id))
    if not contract:
        raise HTTPException(404, "Parent contract not found.")
    client = await db.scalar(select(User).where(User.id == contract.user_id).with_for_update())
    if not client:
        raise HTTPException(404, "Client user not found.")

    before = {"hitl_status": memo.hitl_status.value, "credits_paid": memo.hitl_credits_paid}

    if memo.lawyer_id:
        prev_lp = await db.scalar(select(LawyerProfile).where(LawyerProfile.id == memo.lawyer_id).with_for_update())
        if prev_lp and prev_lp.active_task_count > 0:
            prev_lp.active_task_count -= 1

    refunded_amount = 0
    if memo.hitl_credits_paid and memo.hitl_credits_paid > 0:
        await refund_credits(
            db=db,
            user=client,
            amount=int(memo.hitl_credits_paid),
            reason=f"Admin HITL refund for memo #{memo.id}: {payload.reason}",
            reference_id=f"hitl_memo_{memo.id}",
            enterprise_id=contract.enterprise_id,
            commit=False,
        )
        refunded_amount = int(memo.hitl_credits_paid)

    memo.hitl_status = HITLStatus.REFUNDED
    memo.refunded_at = datetime.now(timezone.utc)
    memo.refund_reason = payload.reason

    await log_action(
        db, admin, AuditAction.HITL_REFUNDED,
        target_entity="contract_memo", target_id=memo.id,
        description=f"Refunded {refunded_amount} cr: {payload.reason}",
        before=before,
        after={"hitl_status": memo.hitl_status.value, "refunded_credits": refunded_amount},
        severity=AuditSeverity.CRITICAL,
    )
    await db.commit()
    return {"status": "success", "refunded_credits": refunded_amount}


# ──────────────────────────────────────────────────────────
# CREDIT PACKAGES MANAGEMENT
# ──────────────────────────────────────────────────────────

class UpdatePackageRequest(BaseModel):
    price_bdt: Optional[float] = Field(None, gt=0)
    base_credits: Optional[int] = Field(None, ge=1)
    bonus_credits: Optional[int] = Field(None, ge=0)
    is_active: Optional[bool] = None
    badge_text: Optional[str] = Field(None, max_length=50)
    description: Optional[str] = Field(None, max_length=255)


@router.get("/packages")
async def list_admin_packages(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(select(CreditPackage).order_by(CreditPackage.display_order.asc(), CreditPackage.id.asc()))).scalars().all()
    return [
        {
            "id": p.id,
            "name": p.name,
            "tier": p.tier.value,
            "description": p.description,
            "price_bdt": float(p.price_bdt),
            "base_credits": p.base_credits,
            "bonus_credits": p.bonus_credits,
            "applies_to": p.applies_to,
            "is_active": p.is_active,
            "display_order": p.display_order,
            "badge_text": p.badge_text,
        }
        for p in rows
    ]


@router.patch("/packages/{package_id}")
async def update_admin_package(
    package_id: int,
    payload: UpdatePackageRequest,
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    pkg = await db.scalar(select(CreditPackage).where(CreditPackage.id == package_id))
    if not pkg:
        raise HTTPException(404, "Credit package not found.")

    before = {
        "price_bdt": float(pkg.price_bdt),
        "base_credits": pkg.base_credits,
        "bonus_credits": pkg.bonus_credits,
        "is_active": pkg.is_active,
        "badge_text": pkg.badge_text,
    }
    for field in ("price_bdt", "base_credits", "bonus_credits", "is_active", "badge_text", "description"):
        val = getattr(payload, field)
        if val is not None:
            setattr(pkg, field, val)

    after = {
        "price_bdt": float(pkg.price_bdt),
        "base_credits": pkg.base_credits,
        "bonus_credits": pkg.bonus_credits,
        "is_active": pkg.is_active,
        "badge_text": pkg.badge_text,
    }
    await log_action(
        db, admin, AuditAction.CREDITS_ADJUSTED,
        target_entity="credit_package", target_id=pkg.id,
        description=f"Updated package '{pkg.name}'",
        before=before,
        after=after,
    )
    await db.commit()
    return {"status": "success", "package_id": pkg.id, **after}


# ──────────────────────────────────────────────────────────
# SYSTEM HEALTH & SECURITY WATCHLIST
# ──────────────────────────────────────────────────────────

@router.get("/system-health")
async def admin_system_health(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    """Live dependency probes, upload-security posture, cron heartbeats, and security watchlist."""
    now = datetime.now(timezone.utc)
    seven_days_ago = now - timedelta(days=7)

    # 1. Database ping
    db_ok = True
    db_latency_ms = None
    db_error = None
    t0 = time.perf_counter()
    try:
        await db.execute(text("SELECT 1"))
        db_latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    except Exception as exc:
        db_ok = False
        db_error = str(exc)

    # 2. Qdrant check (QdrantClient is synchronous — run off the event loop)
    qdrant_ok = bool(getattr(settings, "QDRANT_URL", ""))
    qdrant_error = None
    if vector_manager and getattr(vector_manager, "client", None):
        try:
            collections = await asyncio.wait_for(
                asyncio.to_thread(vector_manager.client.get_collections),
                timeout=5.0,
            )
            qdrant_ok = collections is not None
        except Exception as exc:
            qdrant_ok = False
            qdrant_error = str(exc)

    # 3. Security Watchlist aggregates
    otp_locked_count = (await db.execute(
        select(func.count(User.id)).where(
            User.is_deleted == False,
            User.otp_locked_until != None,
            User.otp_locked_until > now,
        )
    )).scalar_one() or 0

    suspended_users_count = (await db.execute(
        select(func.count(User.id)).where(User.is_deleted == False, User.is_active == False)
    )).scalar_one() or 0

    critical_events_7d = (await db.execute(
        select(func.count(AuditLog.id)).where(
            AuditLog.severity == AuditSeverity.CRITICAL,
            AuditLog.timestamp >= seven_days_ago,
        )
    )).scalar_one() or 0

    recent_sec_rows = (await db.execute(
        select(AuditLog)
        .where(AuditLog.severity.in_([AuditSeverity.WARNING, AuditSeverity.CRITICAL]))
        .order_by(desc(AuditLog.timestamp))
        .limit(10)
    )).scalars().all()

    return {
        "checked_at": now.isoformat(),
        "environment": settings.ENVIRONMENT,
        "dependencies": {
            "database": {"ok": db_ok, "latency_ms": db_latency_ms, "error": db_error},
            "qdrant": {"ok": qdrant_ok, "collection": settings.QDRANT_COLLECTION_NAME, "error": qdrant_error},
            "supabase_storage": {"configured": bool(settings.SUPABASE_URL and settings.SUPABASE_SERVICE_KEY)},
            "mcp_server": {"url": settings.MCP_SERVER_URL},
            "sslcommerz": {"configured": sslcommerz_service.is_configured(), "sandbox": sslcommerz_service.is_sandbox},
            "llm_providers": {
                "primary": settings.PRIMARY_LLM,
                "gemini_configured": bool(settings.GEMINI_API_KEY),
                "zai_configured": bool(settings.ZAI_API_KEY),
                "groq_configured": bool(settings.GROQ_API_KEY),
            },
        },
        "upload_security": {
            "sandbox_parser_enabled": bool(settings.SANDBOX_PARSER_ENABLED),
            "sandbox_timeout_s": int(settings.SANDBOX_PARSER_TIMEOUT_S),
            "clamav_enabled": bool(settings.CLAMAV_ENABLED),
            "clamav_required": bool(settings.CLAMAV_REQUIRED),
        },
        "cron": get_cron_status(),
        "security_watchlist": {
            "otp_locked_users": int(otp_locked_count),
            "suspended_users": int(suspended_users_count),
            "critical_audit_events_7d": int(critical_events_7d),
            "recent_alerts": [
                {
                    "id": log.id,
                    "action": log.action.value,
                    "severity": log.severity.value,
                    "actor_email": log.actor_email,
                    "description": log.description,
                    "timestamp": log.timestamp.isoformat() if log.timestamp else None,
                }
                for log in recent_sec_rows
            ],
        },
    }


# ──────────────────────────────────────────────────────────
# CSV FINANCIAL EXPORTS
# ──────────────────────────────────────────────────────────

def _csv_safe_cell(val) -> str:
    """Neutralize spreadsheet formula-injection prefixes (=, +, -, @, tab, cr)."""
    text = "" if val is None else str(val)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _csv_stream_response(filename: str, headers: List[str], rows: List[List]) -> StreamingResponse:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_csv_safe_cell(cell) for cell in row])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export/payments.csv")
async def export_payments_csv(
    status_filter: Optional[str] = Query(None, alias="status"),
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Payment, User, Enterprise)
        .outerjoin(User, Payment.user_id == User.id)
        .outerjoin(Enterprise, Payment.enterprise_id == Enterprise.id)
        .order_by(desc(Payment.created_at))
        .limit(2000)
    )
    if status_filter and status_filter.upper() != "ALL":
        try:
            stmt = stmt.where(Payment.status == PaymentStatus(status_filter.upper()))
        except ValueError:
            raise HTTPException(400, f"Invalid payment status: {status_filter}")

    rows = (await db.execute(stmt)).all()
    csv_rows = [
        [
            p.id,
            p.reference_code,
            p.created_at.isoformat() if p.created_at else "",
            p.status.value,
            p.method.value,
            float(p.amount_bdt),
            float(p.store_amount_bdt) if p.store_amount_bdt is not None else "",
            p.total_credits,
            "enterprise" if p.enterprise_id else "user",
            u.email if u else "",
            ent.name if ent else "",
            p.val_id or "",
            p.bank_tran_id or p.trx_id or "",
            p.card_type or "",
            p.admin_note or "",
        ]
        for p, u, ent in rows
    ]
    return _csv_stream_response(
        "contractmind_payments.csv",
        [
            "payment_id", "reference_code", "created_at", "status", "method",
            "amount_bdt", "store_amount_bdt", "total_credits", "payer_type",
            "user_email", "enterprise_name", "val_id", "bank_tran_id", "card_type", "admin_note",
        ],
        csv_rows,
    )


@router.get("/export/payouts.csv")
async def export_payouts_csv(
    admin: User = Depends(check_is_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(WithdrawalRequest, LawyerProfile, User)
        .join(LawyerProfile, WithdrawalRequest.lawyer_id == LawyerProfile.id)
        .join(User, LawyerProfile.user_id == User.id)
        .order_by(desc(WithdrawalRequest.requested_at))
        .limit(2000)
    )
    rows = (await db.execute(stmt)).all()
    csv_rows = [
        [
            w.id,
            w.requested_at.isoformat() if w.requested_at else "",
            w.processed_at.isoformat() if w.processed_at else "",
            w.status.value,
            float(w.amount_bdt),
            w.payout_method.value if hasattr(w.payout_method, "value") else w.payout_method,
            w.account_holder_name,
            w.account_number or w.bkash_number or "",
            w.bank_name or "",
            w.branch_name or "",
            w.payout_trx_id or "",
            u.full_name,
            u.email,
            w.admin_note or "",
        ]
        for w, lp, u in rows
    ]
    return _csv_stream_response(
        "contractmind_payouts.csv",
        [
            "withdrawal_id", "requested_at", "processed_at", "status", "amount_bdt",
            "payout_method", "account_holder_name", "account_number", "bank_name",
            "branch_name", "payout_trx_id", "lawyer_name", "lawyer_email", "admin_note",
        ],
        csv_rows,
    )
