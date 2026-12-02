"""Tests for new production System Admin endpoints (app/api/admin.py)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models.audit  # noqa: F401
import app.models.chat  # noqa: F401
import app.models.lawyer  # noqa: F401
import app.models.memo  # noqa: F401
import app.models.playbook  # noqa: F401
import app.models.user  # noqa: F401

from app.api.admin import (
    RefundHitlRequest,
    ReassignHitlRequest,
    UpdatePackageRequest,
    _csv_safe_cell,
    admin_system_health,
    export_payments_csv,
    financials_dashboard,
    list_admin_packages,
    list_all_enterprises,
    list_all_lawyers,
    list_hitl_queue,
    list_users_paged,
    reactivate_enterprise,
    reactivate_lawyer,
    reassign_hitl_task,
    refund_hitl_task,
    update_admin_package,
)
from app.core.database import Base
from app.models.audit import AuditLog, AuditSeverity, AuditAction, Payment, PaymentMethod, PaymentPurpose, PaymentStatus
from app.models.lawyer import LawyerProfile, LawyerStatus
from app.models.memo import Contract, ContractMemo, HITLStatus, RiskLevel
from app.models.playbook import CreditPackage, CreditPackageTier, Enterprise, EnterpriseStatus
from app.models.user import CreditTransaction, SubscriptionTier, User, UserRole, WithdrawalRequest, WithdrawalStatus


@pytest.fixture
async def admin_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    tables = [
        User.__table__,
        Enterprise.__table__,
        LawyerProfile.__table__,
        Contract.__table__,
        ContractMemo.__table__,
        CreditPackage.__table__,
        CreditTransaction.__table__,
        Payment.__table__,
        WithdrawalRequest.__table__,
        AuditLog.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session

    await engine.dispose()


async def _seed_admin_world(db: AsyncSession):
    admin = User(
        email="admin@contractmind.test",
        hashed_password="x",
        full_name="Super Admin",
        role=UserRole.ADMIN,
        subscription_tier=SubscriptionTier.FREE,
        is_active=True,
        is_verified=True,
    )
    client = User(
        email="client@example.com",
        hashed_password="x",
        full_name="Client One",
        role=UserRole.GENERAL,
        credit_balance=120,
        subscription_tier=SubscriptionTier.FREE,
        is_active=True,
        is_verified=True,
    )
    lawyer_user = User(
        email="advocate@example.com",
        hashed_password="x",
        full_name="Adv. Rahman",
        role=UserRole.LAWYER,
        credit_balance=0,
        subscription_tier=SubscriptionTier.FREE,
        is_active=True,
        is_verified=True,
    )
    locked_user = User(
        email="locked@example.com",
        hashed_password="x",
        full_name="Locked User",
        role=UserRole.GENERAL,
        credit_balance=30,
        subscription_tier=SubscriptionTier.FREE,
        is_active=False,
        otp_locked_until=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    db.add_all([admin, client, lawyer_user, locked_user])
    await db.flush()

    ent = Enterprise(
        name="Acme Legal Ltd",
        referral_code="ACME-1001",
        status=EnterpriseStatus.ACTIVE,
        credit_balance=400,
        member_limit=10,
    )
    db.add(ent)
    await db.flush()

    lp = LawyerProfile(
        user_id=lawyer_user.id,
        bar_council_id="BD-BAR-9001",
        experience_years=7,
        status=LawyerStatus.APPROVED,
        completed_reviews_count=12,
        wallet_balance=Decimal("2500.00"),
    )
    db.add(lp)
    await db.flush()

    pkg = CreditPackage(
        name="Starter Pack",
        tier=CreditPackageTier.STARTER,
        price_bdt=500,
        base_credits=500,
        bonus_credits=50,
        is_active=True,
    )
    db.add(pkg)
    await db.flush()

    contract = Contract(
        user_id=client.id,
        title="MSA Service Contract",
        file_path="u_1_abc.pdf",
    )
    db.add(contract)
    await db.flush()

    memo = ContractMemo(
        contract_id=contract.id,
        overall_risk=RiskLevel.HIGH,
        risk_score=78,
        hitl_status=HITLStatus.DISPUTED,
        hitl_credits_paid=250,
        hitl_requested_at=datetime.now(timezone.utc) - timedelta(hours=20),
        hitl_global_deadline=datetime.now(timezone.utc) + timedelta(hours=52),
        dispute_reason="Incomplete clause review",
    )
    db.add(memo)

    pay = Payment(
        user_id=client.id,
        package_id=pkg.id,
        amount_bdt=Decimal("500.00"),
        credits_to_grant=500,
        bonus_credits=50,
        method=PaymentMethod.SSLCOMMERZ,
        purpose=PaymentPurpose.CREDIT_TOPUP,
        reference_code="REF-TEST-01",
        status=PaymentStatus.APPROVED,
        admin_note="=CMD|' /C calc'!A0",
    )
    db.add(pay)
    await db.commit()
    return admin, client, lp, ent, memo, pkg


async def test_users_paged_lawyers_and_enterprises(admin_db):
    admin, _, lp, ent, _, _ = await _seed_admin_world(admin_db)

    paged = await list_users_paged(role="GENERAL", is_active=None, search=None, limit=1, offset=0, admin=admin, db=admin_db)
    assert paged["total"] == 2
    assert len(paged["items"]) == 1

    lawyers = await list_all_lawyers(status_filter="ALL", search="Rahman", limit=50, offset=0, admin=admin, db=admin_db)
    assert len(lawyers) == 1
    assert lawyers[0]["bar_council_id"] == "BD-BAR-9001"

    lp.status = LawyerStatus.SUSPENDED
    await admin_db.commit()
    await reactivate_lawyer(lp.id, admin=admin, db=admin_db)
    await admin_db.refresh(lp)
    assert lp.status == LawyerStatus.APPROVED

    ents = await list_all_enterprises(status_filter="ACTIVE", search="Acme", limit=50, offset=0, admin=admin, db=admin_db)
    assert len(ents) == 1
    assert ents[0]["credit_balance"] == 400

    ent.status = EnterpriseStatus.SUSPENDED
    await admin_db.commit()
    await reactivate_enterprise(ent.id, admin=admin, db=admin_db)
    await admin_db.refresh(ent)
    assert ent.status == EnterpriseStatus.ACTIVE


async def test_hitl_queue_reassign_and_refund(admin_db):
    admin, client, lp, _, memo, _ = await _seed_admin_world(admin_db)

    q = await list_hitl_queue(status_filter="ACTIVE", limit=50, admin=admin, db=admin_db)
    assert len(q) == 1
    assert q[0]["memo_id"] == memo.id

    res_assign = await reassign_hitl_task(
        memo.id,
        ReassignHitlRequest(lawyer_id=lp.id, reason="Assign senior advocate"),
        admin=admin,
        db=admin_db,
    )
    assert res_assign["hitl_status"] == "ASSIGNED"
    assert res_assign["lawyer_id"] == lp.id
    await admin_db.refresh(lp)
    assert lp.active_task_count == 1

    res_refund = await refund_hitl_task(
        memo.id,
        RefundHitlRequest(reason="Client SLA refund"),
        admin=admin,
        db=admin_db,
    )
    assert res_refund["refunded_credits"] == 250
    await admin_db.refresh(client)
    await admin_db.refresh(lp)
    assert client.credit_balance == 370
    assert lp.active_task_count == 0


async def test_packages_financials_health_and_csv_export(admin_db):
    admin, _, _, _, _, pkg = await _seed_admin_world(admin_db)

    pkgs = await list_admin_packages(admin=admin, db=admin_db)
    assert len(pkgs) == 1
    upd = await update_admin_package(
        pkg.id,
        UpdatePackageRequest(price_bdt=650, bonus_credits=100, is_active=False),
        admin=admin,
        db=admin_db,
    )
    assert upd["price_bdt"] == 650.0
    assert upd["is_active"] is False

    fin = await financials_dashboard(days=30, admin=admin, db=admin_db)
    assert fin["aggregates"]["total_revenue_bdt"] == 500.0
    assert fin["credit_liability"]["total_outstanding_credits"] == 550
    assert len(fin["daily_series"]) == 30
    assert fin["checkout_funnel"]["APPROVED"] == 1

    health = await admin_system_health(admin=admin, db=admin_db)
    assert health["dependencies"]["database"]["ok"] is True
    assert health["security_watchlist"]["otp_locked_users"] == 1
    assert health["security_watchlist"]["suspended_users"] == 1

    assert _csv_safe_cell("=SUM(A1)") == "'=SUM(A1)"
    resp = await export_payments_csv(status_filter="ALL", admin=admin, db=admin_db)
    body = b"".join([chunk if isinstance(chunk, bytes) else chunk.encode() async for chunk in resp.body_iterator])
    assert b"'=CMD|" in body
