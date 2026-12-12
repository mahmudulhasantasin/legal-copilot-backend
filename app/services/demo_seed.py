"""Presentation/demo account seeding (opt-in via env, called at startup).

Model:
- Demo accounts are REAL users in the DB. When DEMO_PASSWORD is set they are
  seeded/rotated with that password (hashed), so judges can sign in manually
  with email + password at any time.
- Passwordless "instant" issuance only happens through /api/auth/demo-login,
  only for non-admin demo roles, and only while demo login is enabled
  server-side (ENABLE_DEMO_LOGIN=true and/or a DEMO_ACCESS_CODE configured —
  when a code is configured it is required). Turning the env off disables
  instant entry immediately; the button in the UI cannot self-enable it.
- The judge-admin (superadmin@contractmind.ai) is seeded from
  ADMIN_DEMO_PASSWORD and is NEVER issuable via demo-login.
"""
import logging
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.security import get_password_hash
from app.models.lawyer import LawyerAvailability, LawyerProfile, LawyerStatus
from app.models.playbook import Enterprise, EnterpriseStatus
from app.models.user import SubscriptionTier, User, UserRole

logger = logging.getLogger(__name__)


def _sealed_hash() -> str:
    return f"DEMO_SEALED${get_password_hash(secrets.token_urlsafe(32))}"


async def _upsert_user(
    db: AsyncSession,
    *,
    email: str,
    full_name: str,
    role: UserRole,
    tier: SubscriptionTier,
    credit_balance: int,
    hashed_password: str,
    enterprise_id: int | None = None,
) -> User:
    user = await db.scalar(select(User).where(User.email == email))
    if not user:
        user = User(
            email=email,
            hashed_password=hashed_password,
            full_name=full_name,
            role=role,
            subscription_tier=tier,
            credit_balance=credit_balance,
            enterprise_id=enterprise_id,
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        await db.flush()
    else:
        user.hashed_password = hashed_password
        user.full_name = full_name
        user.role = role
        user.is_active = True
        user.is_verified = True
        if enterprise_id is not None:
            user.enterprise_id = enterprise_id
    return user


async def _ensure_demo_lawyer_profile(db: AsyncSession, lawyer_user: User) -> None:
    profile = await db.scalar(
        select(LawyerProfile).where(LawyerProfile.user_id == lawyer_user.id)
    )
    if not profile:
        db.add(
            LawyerProfile(
                user_id=lawyer_user.id,
                bar_council_id="BC-48291/2019",
                experience_years=8,
                specializations=["Corporate & Labour Law", "Commercial Contracts", "Arbitration"],
                status=LawyerStatus.APPROVED,
            )
        )
        await db.flush()
    else:
        if profile.status != LawyerStatus.APPROVED:
            profile.status = LawyerStatus.APPROVED
        if profile.availability == LawyerAvailability.ON_LEAVE:
            profile.availability = LawyerAvailability.AVAILABLE


async def seed_presentation_accounts(db: AsyncSession) -> bool:
    """Seed/rotate presentation accounts from env. Caller commits.

    Returns True when any seeding was configured/performed.
    """
    did_anything = False

    if settings.ADMIN_DEMO_PASSWORD:
        did_anything = True
        await _upsert_user(
            db,
            email="superadmin@contractmind.ai",
            full_name="System Administrator",
            role=UserRole.ADMIN,
            tier=SubscriptionTier.ENTERPRISE,
            credit_balance=99999,
            hashed_password=get_password_hash(settings.ADMIN_DEMO_PASSWORD),
        )

    demo_hash = get_password_hash(settings.DEMO_PASSWORD) if settings.DEMO_PASSWORD else None

    if demo_hash:
        did_anything = True
        await _upsert_user(
            db,
            email="demo.general@contractmind.ai",
            full_name="Tariqul Islam (Demo Citizen/SME)",
            role=UserRole.GENERAL,
            tier=SubscriptionTier.PRO,
            credit_balance=500,
            hashed_password=demo_hash,
        )
        lawyer_user = await _upsert_user(
            db,
            email="advocate.tanvir@supremecourt.bd",
            full_name="Advocate Tanvir Ahmed (Demo Lawyer)",
            role=UserRole.LAWYER,
            tier=SubscriptionTier.PRO,
            credit_balance=100,
            hashed_password=demo_hash,
        )
        await _ensure_demo_lawyer_profile(db, lawyer_user)

        # Enterprise seeding is isolated in a savepoint: a failure here (e.g. a
        # column-length surprise on the live schema) must NOT roll back the
        # admin/general/lawyer accounts seeded above.
        try:
            async with db.begin_nested():
                ent = await db.scalar(
                    select(Enterprise).where(Enterprise.name == "Grameenphone Ltd (Demo)")
                )
                if not ent:
                    ent = Enterprise(
                        name="Grameenphone Ltd (Demo)",
                        domain="grameenphone.com",
                        company_type="Public Limited",
                        registration_no="C-148920/2021",
                        tin_no="582910482912",
                        status=EnterpriseStatus.ACTIVE,
                        credit_balance=5000,
                        referral_code="GP-LEGAL-26",  # enterprises.referral_code is String(12)
                    )
                    db.add(ent)
                    await db.flush()
                await _upsert_user(
                    db,
                    email="legal.director@grameenphone.com",
                    full_name="Kazi Farhan (Demo Enterprise Admin)",
                    role=UserRole.ENTERPRISE_ADMIN,
                    tier=SubscriptionTier.ENTERPRISE,
                    credit_balance=0,
                    hashed_password=demo_hash,
                    enterprise_id=ent.id,
                )
        except Exception as ent_err:
            logger.warning(f"Demo enterprise seeding skipped (other accounts unaffected): {ent_err}")

    if settings.demo_login_enabled:
        # Guarantee the fixed demo-lawyer target exists even before the first
        # lawyer demo-login (sealed password unless DEMO_PASSWORD seeding ran).
        did_anything = True
        lawyer_user = await db.scalar(
            select(User).where(User.email == "advocate.tanvir@supremecourt.bd")
        )
        if not lawyer_user:
            lawyer_user = await _upsert_user(
                db,
                email="advocate.tanvir@supremecourt.bd",
                full_name="Advocate Tanvir Ahmed (Demo Lawyer)",
                role=UserRole.LAWYER,
                tier=SubscriptionTier.PRO,
                credit_balance=100,
                hashed_password=demo_hash or _sealed_hash(),
            )
        await _ensure_demo_lawyer_profile(db, lawyer_user)

    if did_anything:
        logger.info("Presentation demo accounts seeded/verified (no secrets logged).")
    return did_anything
