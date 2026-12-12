from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models.audit  # noqa: F401
import app.models.chat  # noqa: F401
import app.models.lawyer  # noqa: F401
import app.models.memo  # noqa: F401
import app.models.metrics  # noqa: F401
import app.models.playbook  # noqa: F401
import app.models.user  # noqa: F401

from app.api.auth import DemoLoginRequest, demo_login
from app.api.chat import (
    CreateSessionRequest,
    QueryRequest,
    create_session,
    get_session_history,
    list_sessions,
    process_chat_query,
)
from app.core.database import Base
from app.core.security import check_and_deduct_credits
from app.core.tier_limits import (
    get_chat_limits,
    get_max_active_sessions,
    get_monthly_chat_cap,
    get_session_limit,
    get_tier_key,
    is_unlimited_demo_user,
)
from app.models.chat import ChatMode, ChatSession
from app.models.user import CreditTransaction, CreditTxType, SubscriptionTier, User, UserRole


@pytest.fixture
async def async_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    tables = [
        User.__table__,
        ChatSession.__table__,
        app.models.chat.ChatMessage.__table__,
        CreditTransaction.__table__,
        app.models.metrics.MetricEvent.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


def test_demo_general_has_unlimited_chat_limits_and_regular_users_unchanged():
    demo_user = User(
        email="demo.general@contractmind.ai",
        hashed_password="DEMO_SEALED$x",
        full_name="Demo Citizen",
        role=UserRole.GENERAL,
        subscription_tier=SubscriptionTier.PRO,
        credit_balance=99999,
        is_active=True,
        is_verified=True,
    )
    assert is_unlimited_demo_user(demo_user) is True
    assert get_tier_key(demo_user) == "PRO"
    assert get_max_active_sessions(demo_user) == -1
    assert get_session_limit(demo_user) == 200000
    assert get_monthly_chat_cap(demo_user) is None
    assert get_chat_limits(demo_user)["rolling_summary"] is True

    normal_user = User(
        email="citizen@example.com",
        hashed_password="x",
        full_name="Regular Citizen",
        role=UserRole.GENERAL,
        subscription_tier=SubscriptionTier.PRO,
        credit_balance=100,
        is_active=True,
        is_verified=True,
    )
    assert is_unlimited_demo_user(normal_user) is False
    assert get_max_active_sessions(normal_user) == 15
    assert get_session_limit(normal_user) == 25
    assert get_monthly_chat_cap(normal_user) == 150

    # DB-granted ENTERPRISE tier on a GENERAL tester account is unlimited (no hardcoded email backdoor)
    db_granted_tester = User(
        email="mowesin210@backyr.com",
        hashed_password="x",
        full_name="Tester",
        role=UserRole.GENERAL,
        subscription_tier=SubscriptionTier.ENTERPRISE,
        credit_balance=99999,
        is_active=True,
        is_verified=True,
    )
    assert is_unlimited_demo_user(db_granted_tester) is True
    assert get_max_active_sessions(db_granted_tester) == -1
    assert get_session_limit(db_granted_tester) == 200000
    assert get_monthly_chat_cap(db_granted_tester) is None

    # Same email with FREE tier gets NO backdoor bypass (SEC-AUTH-04 preserved)
    free_user = User(
        email="mowesin210@backyr.com",
        hashed_password="x",
        full_name="Tester",
        role=UserRole.GENERAL,
        subscription_tier=SubscriptionTier.FREE,
        credit_balance=0,
        is_active=True,
        is_verified=True,
    )
    assert is_unlimited_demo_user(free_user) is False
    assert get_tier_key(free_user) == "FREE"
    assert get_max_active_sessions(free_user) == 5


async def test_demo_login_provisions_and_replenishes_demo_credits(async_db, monkeypatch):
    from app.api import auth as _auth

    monkeypatch.setattr(_auth.settings, "ENABLE_DEMO_LOGIN", True)
    monkeypatch.setattr(_auth.settings, "DEMO_ACCESS_CODE", "")

    token = await demo_login(DemoLoginRequest(role="general"), db=async_db)
    assert token["access_token"]

    from sqlalchemy import select
    user = await async_db.scalar(select(User).where(User.email == "demo.general@contractmind.ai"))
    assert user is not None
    assert user.credit_balance == 500

    # Simulate low balance -> re-login replenishes to the demo grant (500)
    user.credit_balance = 10
    await async_db.commit()
    await demo_login(DemoLoginRequest(role="general"), db=async_db)
    await async_db.refresh(user)
    assert user.credit_balance == 500


async def test_demo_login_never_issues_admin(async_db, monkeypatch):
    from fastapi import HTTPException

    from app.api import auth as _auth

    monkeypatch.setattr(_auth.settings, "ENABLE_DEMO_LOGIN", True)
    monkeypatch.setattr(_auth.settings, "DEMO_ACCESS_CODE", "")

    with pytest.raises(HTTPException) as exc:
        await demo_login(DemoLoginRequest(role="admin"), db=async_db)
    assert exc.value.status_code == 403


async def test_demo_login_requires_access_code_when_configured(async_db, monkeypatch):
    from fastapi import HTTPException

    from app.api import auth as _auth

    monkeypatch.setattr(_auth.settings, "ENABLE_DEMO_LOGIN", False)
    monkeypatch.setattr(_auth.settings, "DEMO_ACCESS_CODE", "judge-secret-123")

    # No code -> rejected even though a code enables demo mode.
    with pytest.raises(HTTPException) as exc:
        await demo_login(DemoLoginRequest(role="general"), db=async_db)
    assert exc.value.status_code == 401

    # Wrong code -> rejected.
    with pytest.raises(HTTPException) as exc:
        await demo_login(DemoLoginRequest(role="lawyer", access_code="wrong"), db=async_db)
    assert exc.value.status_code == 401

    # Correct code -> token issued. (general: lawyer provisioning needs the
    # lawyer_profiles table, which this fixture intentionally does not create.)
    token = await demo_login(
        DemoLoginRequest(role="general", access_code="judge-secret-123"), db=async_db
    )
    assert token["access_token"]


async def test_demo_login_disabled_by_default(async_db, monkeypatch):
    from fastapi import HTTPException

    from app.api import auth as _auth

    monkeypatch.setattr(_auth.settings, "ENABLE_DEMO_LOGIN", False)
    monkeypatch.setattr(_auth.settings, "DEMO_ACCESS_CODE", "")

    with pytest.raises(HTTPException) as exc:
        await demo_login(DemoLoginRequest(role="general"), db=async_db)
    assert exc.value.status_code == 403


async def test_demo_general_bypasses_session_message_and_credit_limits(async_db, monkeypatch):
    demo_user = User(
        email="demo.general@contractmind.ai",
        hashed_password="DEMO_SEALED$x",
        full_name="Demo Citizen",
        role=UserRole.GENERAL,
        subscription_tier=SubscriptionTier.PRO,
        credit_balance=0,
        is_active=True,
        is_verified=True,
    )
    async_db.add(demo_user)
    await async_db.commit()
    await async_db.refresh(demo_user)

    # Create >15 sessions (PRO cap is 15) — must succeed without 403
    for i in range(18):
        created = await create_session(
            CreateSessionRequest(title=f"Session {i}", mode="GENERAL"),
            current_user=demo_user,
            db=async_db,
        )
        assert created["message_limit"] == 200000

    # Create a legacy session that had frozen session_limit=25 and message_count=25 (is_full=True)
    legacy_session = ChatSession(
        user_id=demo_user.id,
        title="Legacy Full Session",
        session_mode=ChatMode.GENERAL.value,
        tier_at_creation="PRO",
        session_limit=25,
        message_count=25,
    )
    async_db.add(legacy_session)
    await async_db.commit()
    await async_db.refresh(legacy_session)
    assert legacy_session.is_full is True

    # list_sessions and get_session_history expose 200000 for demo user
    listed = await list_sessions(current_user=demo_user, db=async_db)
    assert all(item["message_limit"] == 200000 for item in listed)
    history = await get_session_history(legacy_session.id, current_user=demo_user, db=async_db)
    assert history["message_limit"] == 200000

    # Mock qa_graph and verifier for process_chat_query on the legacy full session + 0 credits
    async def fake_ainvoke(state):
        return {
            "final_answer": "Verified answer under Bangladesh Labour Act, 2006.",
            "structured_response": {
                "detailed_answer": "Verified answer under Bangladesh Labour Act, 2006.",
                "cited_sections": [],
                "cited_cases": [],
                "suggested_next_steps": [],
                "suggested_follow_ups": [],
                "needs_clarification": False,
            },
            "retrieved_docs": [],
            "language": "en",
        }

    async def fake_verify(*args, **kwargs):
        return {"verified_sections": [], "all_valid": True}

    monkeypatch.setattr("app.api.chat.qa_graph", SimpleNamespace(ainvoke=fake_ainvoke))
    monkeypatch.setattr("app.api.chat.verifier", SimpleNamespace(verify_structured_response=fake_verify))

    res = await process_chat_query(
        QueryRequest(session_id=legacy_session.id, query="Test query beyond 25 limit"),
        current_user=demo_user,
        db=async_db,
    )
    assert res.session_id == legacy_session.id
    assert res.credits_remaining >= 99998

    # Direct credit deduction also auto-replenishes if exhausted
    demo_user.credit_balance = 0
    await async_db.commit()
    ded = await check_and_deduct_credits(demo_user, async_db, 5, CreditTxType.CHAT_QUERY, "audit test")
    assert ded["remaining"] == 99994
