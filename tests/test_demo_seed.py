"""Tests for presentation demo seeding (app/services/demo_seed.py).

Verifies: demo accounts get REAL passwords in DB (password login works),
judge-admin is seeded credential-only, seeding is idempotent/rotating, and
nothing is seeded when no presentation env is configured.
"""
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models.lawyer  # noqa: F401
import app.models.playbook  # noqa: F401
import app.models.user  # noqa: F401

from app.core.database import Base
from app.core.security import verify_password
from app.models.lawyer import LawyerProfile
from app.models.user import User, UserRole
from app.services import demo_seed


@pytest.fixture
async def async_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    tables = [User.__table__, LawyerProfile.__table__, app.models.playbook.Enterprise.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def _presentation_env(monkeypatch):
    monkeypatch.setattr(demo_seed.settings, "ENABLE_DEMO_LOGIN", True)
    monkeypatch.setattr(demo_seed.settings, "DEMO_ACCESS_CODE", "")
    monkeypatch.setattr(demo_seed.settings, "DEMO_PASSWORD", "DemoPass-2026!")
    monkeypatch.setattr(demo_seed.settings, "ADMIN_DEMO_PASSWORD", "AdminPass-2026!")


async def test_seed_creates_real_password_demo_accounts(async_db):
    assert await demo_seed.seed_presentation_accounts(async_db) is True
    await async_db.commit()

    general = await async_db.scalar(
        select(User).where(User.email == "demo.general@contractmind.ai")
    )
    assert general is not None
    assert general.role == UserRole.GENERAL
    assert verify_password("DemoPass-2026!", general.hashed_password)

    lawyer = await async_db.scalar(
        select(User).where(User.email == "advocate.tanvir@supremecourt.bd")
    )
    assert lawyer is not None and lawyer.role == UserRole.LAWYER
    assert verify_password("DemoPass-2026!", lawyer.hashed_password)
    profile = await async_db.scalar(
        select(LawyerProfile).where(LawyerProfile.user_id == lawyer.id)
    )
    assert profile is not None and profile.status.value == "APPROVED"

    ent_admin = await async_db.scalar(
        select(User).where(User.email == "legal.director@grameenphone.com")
    )
    assert ent_admin is not None and ent_admin.role == UserRole.ENTERPRISE_ADMIN
    assert verify_password("DemoPass-2026!", ent_admin.hashed_password)
    assert ent_admin.enterprise_id is not None

    from app.models.playbook import Enterprise

    ent = await async_db.get(Enterprise, ent_admin.enterprise_id)
    assert ent is not None
    assert len(ent.referral_code) <= 12  # enterprises.referral_code is String(12) on Postgres

    admin = await async_db.scalar(
        select(User).where(User.email == "superadmin@contractmind.ai")
    )
    assert admin is not None and admin.role == UserRole.ADMIN
    assert verify_password("AdminPass-2026!", admin.hashed_password)
    assert not verify_password("DemoPass-2026!", admin.hashed_password)


async def test_seed_is_idempotent_and_rotates_passwords(async_db, monkeypatch):
    await demo_seed.seed_presentation_accounts(async_db)
    await async_db.commit()

    monkeypatch.setattr(demo_seed.settings, "DEMO_PASSWORD", "Rotated-2027!")
    await demo_seed.seed_presentation_accounts(async_db)
    await async_db.commit()

    count = await async_db.scalar(select(func.count(User.id)))
    assert count == 4  # general, lawyer, enterprise_admin, superadmin — no dupes

    general = await async_db.scalar(
        select(User).where(User.email == "demo.general@contractmind.ai")
    )
    assert verify_password("Rotated-2027!", general.hashed_password)
    assert not verify_password("DemoPass-2026!", general.hashed_password)


async def test_seed_noop_without_presentation_env(async_db, monkeypatch):
    monkeypatch.setattr(demo_seed.settings, "ENABLE_DEMO_LOGIN", False)
    monkeypatch.setattr(demo_seed.settings, "DEMO_ACCESS_CODE", "")
    monkeypatch.setattr(demo_seed.settings, "DEMO_PASSWORD", "")
    monkeypatch.setattr(demo_seed.settings, "ADMIN_DEMO_PASSWORD", "")

    assert await demo_seed.seed_presentation_accounts(async_db) is False
    count = await async_db.scalar(select(func.count(User.id)))
    assert count == 0
