from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Ensure all SQLAlchemy relationships resolve cleanly
import app.models.audit  # noqa: F401
import app.models.chat  # noqa: F401
import app.models.lawyer  # noqa: F401
import app.models.memo  # noqa: F401
import app.models.playbook  # noqa: F401
import app.models.user  # noqa: F401

from app.api.payments import (
    InitiatePaymentRequest,
    _is_valid_bd_phone,
    _normalize_bd_phone,
    initiate_payment,
    list_available_packages,
    sslcommerz_fail_callback,
    sslcommerz_success_callback,
)
from app.core.database import Base
from app.core.tier_limits import LAWYER_MONTHLY_FREE_CHAT_CREDITS
from app.core.security import CreditError, check_and_deduct_credits
from app.models.audit import AuditLog, Payment, PaymentMethod, PaymentPurpose, PaymentStatus
from app.models.lawyer import LawyerProfile, LawyerStatus
from app.models.playbook import (
    CreditPackage,
    CreditPackageTier,
    Enterprise,
    EnterpriseStatus,
)
from app.models.user import CreditTransaction, User, UserRole
from app.services.payment_fulfillment import verify_sslcommerz_and_fulfill
from app.services.sslcommerz import (
    SSLCommerzGatewayError,
    _sanitize_ssl_email,
    _sanitize_ssl_phone,
    _sanitize_ssl_text,
    sslcommerz_service,
)


@pytest.fixture
async def async_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    tables = [
        Enterprise.__table__,
        User.__table__,
        CreditTransaction.__table__,
        LawyerProfile.__table__,
        CreditPackage.__table__,
        Payment.__table__,
        AuditLog.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


def test_bd_phone_normalization_and_validation():
    assert _normalize_bd_phone("+8801712345678") == "01712345678"
    assert _normalize_bd_phone("00880 1812-345678") == "01812345678"
    assert _normalize_bd_phone("880 (19) 1234-5678") == "01912345678"
    assert _normalize_bd_phone("1712345678") == "01712345678"
    assert _normalize_bd_phone("  ") is None

    assert _is_valid_bd_phone(_normalize_bd_phone("+8801712345678")) is True
    assert _is_valid_bd_phone(_normalize_bd_phone("1812345678")) is True
    assert _is_valid_bd_phone("01212345678") is False
    assert _is_valid_bd_phone("12345") is False

    from app.core.phone import clean_display_phone, validate_optional_bd_phone

    assert clean_display_phone("string") is None
    assert clean_display_phone("+8801712345678") == "01712345678"
    assert validate_optional_bd_phone("  ") is None
    assert validate_optional_bd_phone("+8801812345678") == "01812345678"
    with pytest.raises(ValueError):
        validate_optional_bd_phone("string")


async def test_checkout_overwrites_legacy_invalid_profile_phone(
    async_db: AsyncSession, monkeypatch
):
    user = User(
        full_name="Legacy Swagger User",
        email="legacy.phone@example.com",
        phone="string",
        hashed_password="x",
        role=UserRole.GENERAL,
        is_active=True,
        is_verified=True,
    )
    pkg = CreditPackage(
        name="Starter Pack",
        tier=CreditPackageTier.STARTER,
        price_bdt=299.00,
        base_credits=100,
        bonus_credits=10,
        applies_to="ALL",
        is_active=True,
    )
    async_db.add_all([user, pkg])
    await async_db.commit()

    async def fake_session(**kwargs):
        return {
            "gateway_url": f"https://sandbox.sslcommerz.com/EasyCheckOut/{kwargs['tran_id']}",
            "session_key": f"SESS_{kwargs['tran_id']}",
        }

    monkeypatch.setattr(sslcommerz_service, "is_configured", lambda: True)
    monkeypatch.setattr(sslcommerz_service, "create_session", fake_session)

    await initiate_payment(
        InitiatePaymentRequest(package_id=pkg.id, customer_phone="+8801799999999"),
        current_user=user,
        db=async_db,
    )
    await async_db.refresh(user)
    assert user.phone == "01799999999"


def test_sslcommerz_payload_sanitizers():
    # Non-ASCII names fall back cleanly without sending garbled bytes
    assert _sanitize_ssl_text("রহিম উদ্দিন", "Customer", 50) == "Customer"
    assert _sanitize_ssl_text("  A.   Karim (Adv.)  ", "Customer", 50) == "A. Karim (Adv.)"
    assert len(_sanitize_ssl_text("X" * 80, "Customer", 50)) == 50

    # Long email (>50 chars) does not slice mid-domain; falls back cleanly
    long_email = "very.long.legal.department.username.exceeding.limit@organization.example.com"
    assert len(long_email) > 50
    assert _sanitize_ssl_email(long_email) == "billing@contractmind.ai"
    assert _sanitize_ssl_email("user@example.com") == "user@example.com"
    assert _sanitize_ssl_email("not-an-email") == "billing@contractmind.ai"

    # Phone normalizes country prefixes and rejects malformed short strings
    assert _sanitize_ssl_phone("+880 1712-345678") == "01712345678"
    assert _sanitize_ssl_phone("008801912345678") == "01912345678"
    assert _sanitize_ssl_phone("8801812345678") == "01812345678"
    assert _sanitize_ssl_phone("abc") == "01700000000"


async def test_initiate_payment_roles_and_packages(async_db: AsyncSession, monkeypatch):
    ent = Enterprise(
        name="Acme Legal Ltd",
        status=EnterpriseStatus.ACTIVE,
        referral_code="ACME-1234",
        credit_balance=100,
    )
    async_db.add(ent)
    await async_db.flush()

    general_user = User(
        full_name="General User",
        email="general@example.com",
        phone="01711111111",
        hashed_password="x",
        role=UserRole.GENERAL,
        is_active=True,
        is_verified=True,
    )
    lawyer_user = User(
        full_name="Verified Lawyer",
        email="lawyer@example.com",
        phone="+8801811111111",
        hashed_password="x",
        role=UserRole.LAWYER,
        is_active=True,
        is_verified=True,
    )
    ent_admin = User(
        full_name="Enterprise Admin",
        email="admin@acme.example.com",
        phone="01911111111",
        hashed_password="x",
        role=UserRole.ENTERPRISE_ADMIN,
        enterprise_id=ent.id,
        is_active=True,
        is_verified=True,
    )
    ent_member = User(
        full_name="Enterprise Member",
        email="member@acme.example.com",
        phone="01611111111",
        hashed_password="x",
        role=UserRole.ENTERPRISE_MEMBER,
        enterprise_id=ent.id,
        is_active=True,
        is_verified=True,
    )
    async_db.add_all([general_user, lawyer_user, ent_admin, ent_member])

    pkg_general = CreditPackage(
        name="Starter Pack",
        tier=CreditPackageTier.STARTER,
        price_bdt=299.00,
        base_credits=100,
        bonus_credits=10,
        applies_to="ALL",
        is_active=True,
    )
    pkg_general_only = CreditPackage(
        name="Personal Plus",
        tier=CreditPackageTier.STANDARD,
        price_bdt=499.00,
        base_credits=200,
        bonus_credits=20,
        applies_to="GENERAL",
        is_active=True,
    )
    pkg_enterprise = CreditPackage(
        name="Corporate Pack",
        tier=CreditPackageTier.ENTERPRISE,
        price_bdt=1999.00,
        base_credits=1000,
        bonus_credits=100,
        applies_to="ENTERPRISE",
        is_active=True,
    )
    async_db.add_all([pkg_general, pkg_general_only, pkg_enterprise])
    await async_db.commit()

    captured_calls = []

    async def fake_create_session(**kwargs):
        captured_calls.append(kwargs)
        return {
            "gateway_url": f"https://sandbox.sslcommerz.com/EasyCheckOut/{kwargs['tran_id']}",
            "session_key": f"SESS_{kwargs['tran_id']}",
        }

    monkeypatch.setattr(sslcommerz_service, "is_configured", lambda: True)
    monkeypatch.setattr(sslcommerz_service, "create_session", fake_create_session)

    # GENERAL sees ALL + GENERAL and can initiate ALL checkout
    gen_pkgs = await list_available_packages(current_user=general_user, db=async_db)
    assert {p.name for p in gen_pkgs} == {"Starter Pack", "Personal Plus"}
    gen_res = await initiate_payment(
        InitiatePaymentRequest(package_id=pkg_general.id),
        current_user=general_user,
        db=async_db,
    )
    assert gen_res["gateway_url"].startswith("https://sandbox.sslcommerz.com/")
    assert captured_calls[-1]["value_c"] == PaymentPurpose.CREDIT_TOPUP.value

    # LAWYER sees ALL + GENERAL and can initiate personal CREDIT_TOPUP
    law_pkgs = await list_available_packages(current_user=lawyer_user, db=async_db)
    assert {p.name for p in law_pkgs} == {"Starter Pack", "Personal Plus"}
    law_res = await initiate_payment(
        InitiatePaymentRequest(package_id=pkg_general_only.id),
        current_user=lawyer_user,
        db=async_db,
    )
    assert law_res["gateway_url"].startswith("https://sandbox.sslcommerz.com/")
    assert captured_calls[-1]["customer_phone"] == "01811111111"
    assert captured_calls[-1]["value_c"] == PaymentPurpose.CREDIT_TOPUP.value

    # ENTERPRISE_ADMIN sees ALL + ENTERPRISE and initiates ENTERPRISE_TOPUP
    adm_pkgs = await list_available_packages(current_user=ent_admin, db=async_db)
    assert {p.name for p in adm_pkgs} == {"Starter Pack", "Corporate Pack"}
    adm_res = await initiate_payment(
        InitiatePaymentRequest(package_id=pkg_enterprise.id),
        current_user=ent_admin,
        db=async_db,
    )
    assert adm_res["gateway_url"].startswith("https://sandbox.sslcommerz.com/")
    assert captured_calls[-1]["value_c"] == PaymentPurpose.ENTERPRISE_TOPUP.value

    # ENTERPRISE_MEMBER cannot purchase credits
    with pytest.raises(HTTPException) as member_exc:
        await initiate_payment(
            InitiatePaymentRequest(package_id=pkg_general.id),
            current_user=ent_member,
            db=async_db,
        )
    assert member_exc.value.status_code == 403

    # GENERAL and LAWYER cannot purchase ENTERPRISE-only package
    for user in (general_user, lawyer_user):
        with pytest.raises(HTTPException) as pkg_exc:
            await initiate_payment(
                InitiatePaymentRequest(package_id=pkg_enterprise.id),
                current_user=user,
                db=async_db,
            )
        assert pkg_exc.value.status_code == 400


async def test_lawyer_credit_deduction_priority(async_db: AsyncSession):
    now = datetime.now(timezone.utc)
    lawyer = User(
        full_name="Priority Lawyer",
        email="priority.lawyer@example.com",
        phone="01722222222",
        hashed_password="x",
        role=UserRole.LAWYER,
        credit_balance=3,
        monthly_free_chat_used=LAWYER_MONTHLY_FREE_CHAT_CREDITS - 2,
        monthly_free_chat_reset_at=now,
        is_active=True,
        is_verified=True,
    )
    async_db.add(lawyer)
    await async_db.flush()

    profile = LawyerProfile(
        user_id=lawyer.id,
        bar_council_id="BAR-TEST-001",
        status=LawyerStatus.APPROVED,
        wallet_balance=Decimal("10.00"),
    )
    async_db.add(profile)
    await async_db.commit()

    # 1. Free monthly pool covers cost=2
    r1 = await check_and_deduct_credits(lawyer, async_db, cost=2, tx_type="CHAT_QUERY")
    assert r1["source"] == "monthly_pool"
    await async_db.refresh(lawyer)
    assert lawyer.monthly_free_chat_used == LAWYER_MONTHLY_FREE_CHAT_CREDITS
    assert lawyer.credit_balance == 3

    # 2. Monthly pool exhausted -> deducts purchased credit_balance before wallet_balance
    r2 = await check_and_deduct_credits(lawyer, async_db, cost=2, tx_type="CHAT_QUERY")
    assert r2["source"] == "credit_balance"
    await async_db.refresh(lawyer)
    await async_db.refresh(profile)
    assert lawyer.credit_balance == 1
    assert profile.wallet_balance == Decimal("10.00")

    # 3. Remaining credit_balance (1) + wallet_balance (10) covers cost=4
    r3 = await check_and_deduct_credits(lawyer, async_db, cost=4, tx_type="CHAT_QUERY")
    assert r3["source"] == "monthly_pool+wallet"
    await async_db.refresh(lawyer)
    await async_db.refresh(profile)
    assert lawyer.credit_balance == 0
    assert profile.wallet_balance == Decimal("7.00")

    # 4. Over total available -> CreditError
    with pytest.raises(CreditError):
        await check_and_deduct_credits(lawyer, async_db, cost=10, tx_type="CHAT_QUERY")


async def test_verify_sslcommerz_query_error_returns_unreachable(async_db: AsyncSession, monkeypatch):
    user = User(
        full_name="Callback User",
        email="cb@example.com",
        phone="01733333333",
        hashed_password="x",
        role=UserRole.GENERAL,
        is_active=True,
        is_verified=True,
    )
    async_db.add(user)
    await async_db.flush()

    payment = Payment(
        user_id=user.id,
        amount_bdt=Decimal("299.00"),
        credits_to_grant=100,
        bonus_credits=10,
        method=PaymentMethod.SSLCOMMERZ,
        purpose=PaymentPurpose.CREDIT_TOPUP,
        reference_code="PAY-ERR00001",
        status=PaymentStatus.PENDING,
    )
    async_db.add(payment)
    await async_db.commit()

    async def boom_query(_tran_id: str):
        raise SSLCommerzGatewayError("timeout")

    monkeypatch.setattr(sslcommerz_service, "query_by_tran_id", boom_query)

    ok, found, code = await verify_sslcommerz_and_fulfill(
        async_db,
        tran_id="PAY-ERR00001",
        val_id="",
        verify_signature=False,
    )
    assert ok is False
    assert found is not None and found.id == payment.id
    assert code == "validation_unreachable"


async def test_sslcommerz_callbacks_redirect_cleanly_on_errors(monkeypatch):
    from starlette.requests import Request
    import app.api.payments as payments_api

    def make_request(path: str, query: str) -> Request:
        return Request(
            {
                "type": "http",
                "method": "GET",
                "path": path,
                "query_string": query.encode("utf-8"),
                "headers": [],
            }
        )

    class DummyDB:
        async def rollback(self):
            return None

    async def raise_gateway(*args, **kwargs):
        raise SSLCommerzGatewayError("gateway down")

    monkeypatch.setattr(payments_api, "verify_sslcommerz_and_fulfill", raise_gateway)
    resp1 = await sslcommerz_success_callback(
        make_request("/api/payments/sslcommerz/success", "tran_id=PAY-123&val_id=V1"),
        db=DummyDB(),
    )
    assert resp1.status_code == 303
    assert "payment=failed" in resp1.headers["location"]
    assert "reason=validation_unreachable" in resp1.headers["location"]

    async def raise_conflict(*args, **kwargs):
        raise HTTPException(409, "val_id conflict")

    monkeypatch.setattr(payments_api, "verify_sslcommerz_and_fulfill", raise_conflict)
    resp2 = await sslcommerz_success_callback(
        make_request("/api/payments/sslcommerz/success", "tran_id=PAY-123&val_id=V1"),
        db=DummyDB(),
    )
    assert resp2.status_code == 303
    assert "payment=failed" in resp2.headers["location"]
    assert "reason=callback_rejected" in resp2.headers["location"]

    async def raise_db(*args, **kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(payments_api, "mark_payment_terminal_state", raise_db)
    resp3 = await sslcommerz_fail_callback(
        make_request("/api/payments/sslcommerz/fail", "tran_id=PAY-123"),
        db=DummyDB(),
    )
    assert resp3.status_code == 303
    assert "payment=failed" in resp3.headers["location"]


async def test_mock_checkout_fallback_strictly_gated_and_end_to_end(
    async_db: AsyncSession, monkeypatch
):
    from urllib.parse import parse_qs, urlencode, urlparse
    from starlette.requests import Request
    from app.api.payments import mock_checkout_complete, mock_checkout_page
    from app.config import settings
    from app.services.mock_checkout import sign_mock_checkout_token

    def make_form_request(path: str, payload: dict) -> Request:
        body = urlencode(payload).encode("utf-8")

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": path,
                "query_string": b"",
                "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
            },
            receive=receive,
        )

    user = User(
        full_name="Demo Buyer",
        email="demo.buyer@example.com",
        phone="01755555555",
        hashed_password="x",
        role=UserRole.GENERAL,
        credit_balance=0,
        is_active=True,
        is_verified=True,
    )
    pkg = CreditPackage(
        name="Demo <Script> Pack",
        tier=CreditPackageTier.STARTER,
        price_bdt=299.00,
        base_credits=100,
        bonus_credits=10,
        applies_to="ALL",
        is_active=True,
    )
    async_db.add_all([user, pkg])
    await async_db.commit()

    async def timeout_session(**kwargs):
        raise SSLCommerzGatewayError("Unable to reach SSLCommerz payment gateway.")

    monkeypatch.setattr(sslcommerz_service, "is_configured", lambda: True)
    monkeypatch.setattr(sslcommerz_service, "create_session", timeout_session)

    # 1. Default (allow_mock=False) -> still raises 502 Bad Gateway
    monkeypatch.setattr(settings, "SSLCOMMERZ_IS_SANDBOX", True)
    monkeypatch.setattr(settings, "SSLCOMMERZ_ALLOW_MOCK_CHECKOUT", False)
    with pytest.raises(HTTPException) as exc_502:
        await initiate_payment(
            InitiatePaymentRequest(package_id=pkg.id),
            current_user=user,
            db=async_db,
        )
    assert exc_502.value.status_code == 502

    # 2. Live mode (IS_SANDBOX=False) ignores ALLOW_MOCK_CHECKOUT=True
    monkeypatch.setattr(settings, "SSLCOMMERZ_IS_SANDBOX", False)
    monkeypatch.setattr(settings, "SSLCOMMERZ_ALLOW_MOCK_CHECKOUT", True)
    assert sslcommerz_service.allow_mock_checkout is False
    with pytest.raises(HTTPException) as exc_404:
        await mock_checkout_page(ref="PAY-LIVE0001", token="x" * 32, db=async_db)
    assert exc_404.value.status_code == 404

    # 3. Sandbox + Opt-in enabled -> falls back cleanly to mock checkout URL
    monkeypatch.setattr(settings, "SSLCOMMERZ_IS_SANDBOX", True)
    monkeypatch.setattr(settings, "SSLCOMMERZ_ALLOW_MOCK_CHECKOUT", True)
    assert sslcommerz_service.allow_mock_checkout is True

    res = await initiate_payment(
        InitiatePaymentRequest(package_id=pkg.id),
        current_user=user,
        db=async_db,
    )
    assert res["is_mock_fallback"] is True
    parsed = urlparse(res["gateway_url"])
    qs = parse_qs(parsed.query)
    ref = qs["ref"][0]
    token = qs["token"][0]
    assert parsed.path == "/api/payments/mock-checkout"

    # 4. Bad token rejected with 403
    with pytest.raises(HTTPException) as exc_tok:
        await mock_checkout_page(ref=ref, token="0" * 64, db=async_db)
    assert exc_tok.value.status_code == 403

    # 5. HTML page renders safely (escapes package name) and is clearly labeled
    page_resp = await mock_checkout_page(ref=ref, token=token, db=async_db)
    assert page_resp.status_code == 200
    assert page_resp.headers["cache-control"] == "no-store"
    html_body = page_resp.body.decode("utf-8")
    assert "Simulated Sandbox Checkout" in html_body
    assert "Demo &lt;Script&gt; Pack" in html_body
    assert "<Script>" not in html_body

    # 6. Simulate success -> approves payment, grants credits atomically, redirects
    ok_resp = await mock_checkout_complete(
        make_form_request(
            "/api/payments/mock-checkout/complete",
            {"ref": ref, "token": token, "action": "success", "channel": "bKash"},
        ),
        db=async_db,
    )
    assert ok_resp.status_code == 303
    assert f"payment=success&ref={ref}&credits=110" in ok_resp.headers["location"]
    await async_db.refresh(user)
    assert user.credit_balance == 110

    # 7. Replaying the same success POST is idempotent (no double-credit)
    replay_resp = await mock_checkout_complete(
        make_form_request(
            "/api/payments/mock-checkout/complete",
            {"ref": ref, "token": token, "action": "success", "channel": "VISA"},
        ),
        db=async_db,
    )
    assert replay_resp.status_code == 303
    await async_db.refresh(user)
    assert user.credit_balance == 110

    # 8. Real SSLCommerz session cannot be completed through mock endpoint
    real_payment = Payment(
        user_id=user.id,
        amount_bdt=Decimal("299.00"),
        credits_to_grant=100,
        bonus_credits=10,
        method=PaymentMethod.SSLCOMMERZ,
        purpose=PaymentPurpose.CREDIT_TOPUP,
        reference_code="PAY-REAL0001",
        gateway_session_key="REAL_SSL_SESSION_KEY",
        status=PaymentStatus.PENDING,
    )
    async_db.add(real_payment)
    await async_db.commit()
    real_tok = sign_mock_checkout_token("PAY-REAL0001", settings.SECRET_KEY)
    with pytest.raises(HTTPException) as exc_real:
        await mock_checkout_complete(
            make_form_request(
                "/api/payments/mock-checkout/complete",
                {"ref": "PAY-REAL0001", "token": real_tok, "action": "success"},
            ),
            db=async_db,
        )
    assert exc_real.value.status_code == 403

    # 9. Simulate cancel flow marks payment CANCELLED
    cancel_res = await initiate_payment(
        InitiatePaymentRequest(package_id=pkg.id),
        current_user=user,
        db=async_db,
    )
    c_qs = parse_qs(urlparse(cancel_res["gateway_url"]).query)
    cancel_resp = await mock_checkout_complete(
        make_form_request(
            "/api/payments/mock-checkout/complete",
            {"ref": c_qs["ref"][0], "token": c_qs["token"][0], "action": "cancel"},
        ),
        db=async_db,
    )
    assert cancel_resp.status_code == 303
    assert "payment=cancelled" in cancel_resp.headers["location"]
