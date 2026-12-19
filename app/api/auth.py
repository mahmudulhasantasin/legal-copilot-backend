import secrets

import logging

from datetime import datetime, timedelta, timezone

from typing import Optional, List



from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, Request

from sqlalchemy import select, func

from sqlalchemy.ext.asyncio import AsyncSession

from pydantic import BaseModel, EmailStr, Field, field_validator, ValidationInfo, ConfigDict

from google.oauth2 import id_token

from google.auth.transport import requests as google_requests



from app.core.database import get_db
from app.core.phone import clean_display_phone, validate_optional_bd_phone
from app.core.rate_limit import check_rate_limit, client_ip

from app.core.security import (

    verify_password, get_password_hash, create_access_token,

    build_token_payload, get_current_user, update_last_login,

)

from app.config import settings

from app.models.user import (

    User, UserRole, SubscriptionTier, CreditTransaction, 

    CreditTxType, MemberApprovalStatus, CompanyRole,

)

from app.models.playbook import Enterprise, EnterpriseStatus, generate_referral_code

from app.models.lawyer import LawyerProfile, LawyerStatus

from app.services.email_service import send_otp_email, send_password_reset_email  # ✅ UPDATED



logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])



SIGNUP_BONUS_CREDITS = 100

OTP_EXPIRY_MINUTES = 5



# ✅ BUG B FIX: backend LawyerStatus → frontend verification_status

_LAWYER_STATUS_MAP = {

    "PENDING_VERIFICATION": "pending",

    "APPROVED": "verified",

    "REJECTED": "rejected",

    "SUSPENDED": "suspended",

    "INACTIVE": "suspended",

}



# ──────────────────────────────────────────────────────────

# SCHEMAS

# ──────────────────────────────────────────────────────────

class EmailRegisterRequest(BaseModel):

    email: EmailStr

    password: str = Field(min_length=6, max_length=128)

    confirm_password: str

    full_name: str = Field(min_length=2, max_length=255)

    phone: Optional[str] = Field(default=None, max_length=25, examples=["01712345678"])

    date_of_birth: Optional[datetime] = None

    gender: Optional[str] = None

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v: Optional[str]) -> Optional[str]:
        return validate_optional_bd_phone(v)



    @field_validator("confirm_password")

    @classmethod

    def passwords_match(cls, v: str, info: ValidationInfo) -> str:

        if "password" in info.data and v != info.data["password"]:

            raise ValueError("Passwords do not match.")

        return v



class RegisterResponse(BaseModel):

    message: str

    email: str



class EnterpriseMemberRegisterRequest(BaseModel):

    email: EmailStr

    password: str = Field(min_length=6, max_length=128)

    confirm_password: str

    full_name: str = Field(min_length=2, max_length=255)

    phone: Optional[str] = Field(default=None, max_length=25, examples=["01712345678"])

    referral_code: str = Field(min_length=4, max_length=20)

    date_of_birth: Optional[datetime] = None

    gender: Optional[str] = None

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v: Optional[str]) -> Optional[str]:
        return validate_optional_bd_phone(v)



    @field_validator("confirm_password")

    @classmethod

    def passwords_match(cls, v: str, info: ValidationInfo) -> str:

        if "password" in info.data and v != info.data["password"]:

            raise ValueError("Passwords do not match.")

        return v



class VerifyOtpRequest(BaseModel):

    email: EmailStr

    otp_code: str = Field(min_length=6, max_length=6)



class ResendOtpRequest(BaseModel):

    email: EmailStr



class LoginRequest(BaseModel):

    email: EmailStr

    password: str



class GoogleLoginRequest(BaseModel):

    token: str



class GoogleRegisterRequest(BaseModel):

    token: str

    password: Optional[str] = None

    confirm_password: Optional[str] = None



# ✅ NEW — forgot-password schemas

class ForgotPasswordRequest(BaseModel):

    email: EmailStr



class ResetPasswordRequest(BaseModel):

    email: EmailStr

    otp_code: str = Field(min_length=6, max_length=6)

    new_password: str = Field(min_length=6, max_length=128)



class DemoLoginRequest(BaseModel):

    role: str = Field(..., description="general | lawyer | enterprise_admin (admin is credential-only, never demo-issued)")
    # Required when the deployment sets DEMO_ACCESS_CODE; ignored otherwise.
    access_code: Optional[str] = Field(default=None, description="Judge/presentation demo access code")



class Token(BaseModel):

    access_token: str

    token_type: str = "bearer"

    role: str

    credit_balance: int

    is_verified: bool
    has_usable_password: bool = True

    # ✅ NEW — must match _issue_token() response (fixes undefined user on frontend)
    user_id: str
    email: str
    full_name: str
    is_phone_verified: bool




class LawyerInfoResponse(BaseModel):

    bar_council_id: Optional[str] = None

    experience_years: Optional[int] = None

    specializations: List[str] = Field(default_factory=list)

    verification_status: str = "pending"



# ✅ NEW — nested enterprise info for frontend company name display

class EnterpriseProfileResponse(BaseModel):
    company_name: str
    company_type: Optional[str] = None
    registration_no: Optional[str] = None
    tin_no: Optional[str] = None
    refer_code: Optional[str] = None
    member_limit: Optional[int] = None
    verification_status: str = "pending"  # "verified" | "pending" | "rejected"
    is_team_member: bool = False
    member_approval_status: Optional[str] = None



class UserResponse(BaseModel):

    id: int

    email: str

    full_name: str

    phone: Optional[str] = None

    role: UserRole

    subscription_tier: SubscriptionTier

    credit_balance: int

    enterprise_credit_balance: Optional[int] = None 

    

    # ✅ NEW: Member Quota & Approval Details
    member_credit_quota: Optional[int] = None
    member_credit_used: Optional[int] = None
    member_approval_status: Optional[str] = None

    

    is_active: bool

    is_verified: bool
    has_usable_password: bool = True


    enterprise_id: Optional[int] = None

    profile_photo_url: Optional[str] = None

    lawyer_profile: Optional[LawyerInfoResponse] = None

    # ✅ NEW — populated for enterprise users (admin + member)

    enterprise_profile: Optional[EnterpriseProfileResponse] = None



    model_config = ConfigDict(from_attributes=True)



class OnboardLawyerRequest(BaseModel):

    bar_council_id: str = Field(min_length=3, max_length=100)

    experience_years: int = Field(ge=0, le=60)

    specializations: list[str] = []



class OnboardEnterpriseRequest(BaseModel):

    company_name: str = Field(min_length=2, max_length=255)

    company_type: Optional[str] = None

    registration_no: Optional[str] = None

    tin_no: Optional[str] = None

    member_limit: int = Field(default=5, ge=1, le=50)

    billing_email: Optional[EmailStr] = None

    billing_phone: Optional[str] = None





# ──────────────────────────────────────────────────────────

# HELPERS

# ──────────────────────────────────────────────────────────

def _verify_google_token(token: str) -> dict:
    try:
        aud = settings.GOOGLE_CLIENT_ID.strip() if settings.GOOGLE_CLIENT_ID else None
        id_info = id_token.verify_oauth2_token(token, google_requests.Request(), aud)
        email_verified = id_info.get("email_verified")
        if email_verified is False or str(email_verified).lower() == "false":
            raise HTTPException(400, "Google account email is not verified.")
        return id_info
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Google token verification failed: {e}")
        raise HTTPException(401, f"Invalid or expired Google credential: {e}")



def _generate_otp() -> str:

    return f"{secrets.randbelow(1_000_000):06d}"



def _issue_token(user: User) -> dict:

    expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    token = create_access_token(data=build_token_payload(user), expires_delta=expires)

    has_usable = not (user.hashed_password or "").startswith(("GOOGLE_UNSET$", "DEMO_SEALED$"))

    return {

        "access_token": token, "token_type": "bearer", "role": user.role.value,

        "credit_balance": user.credit_balance, "is_verified": user.is_verified,

        "has_usable_password": has_usable,

        # ✅ NEW — required by frontend TokenResponse

        "user_id": str(user.id),

        "email": user.email,

        "full_name": user.full_name,

        "is_phone_verified": user.is_verified,  # no dedicated column yet

    }



async def _get_user_by_email(db: AsyncSession, email: str, for_update: bool = False) -> Optional[User]:

    stmt = select(User).where(User.email == email.lower().strip(), User.is_deleted == False)

    if for_update:

        stmt = stmt.with_for_update()

    return (await db.execute(stmt)).scalar_one_or_none()


def _ensure_not_otp_locked(user: User) -> None:
    """Reject OTP resend/reset while an active brute-force lockout window is in effect."""
    locked_until = user.otp_locked_until
    if not locked_until:
        return
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if locked_until > now:
        mins_left = max(1, int((locked_until - now).total_seconds() // 60) + 1)
        raise HTTPException(
            423,
            f"Too many failed OTP attempts. Verification is locked. Try again in {mins_left} minute(s).",
        )



async def _check_otp_with_lockout(db: AsyncSession, user: User, otp_code: str) -> None:

    """OTP verification with brute-force protection (SEC-AUTH-01).

    Counts failed attempts; after settings.OTP_MAX_ATTEMPTS failures the OTP is
    invalidated and verification locks for settings.OTP_LOCKOUT_MINUTES minutes.
    """

    now = datetime.now(timezone.utc)

    # Lockout window active?
    locked_until = user.otp_locked_until

    if locked_until:

        if locked_until.tzinfo is None:

            locked_until = locked_until.replace(tzinfo=timezone.utc)

        if locked_until > now:

            mins_left = max(1, int((locked_until - now).total_seconds() // 60) + 1)

            raise HTTPException(

                423,

                f"Too many failed OTP attempts. Verification is locked. Try again in {mins_left} minute(s).",

            )

        # Lock expired — clear it and let the user try again

        user.otp_locked_until = None

    code_ok = user.otp_code is not None and user.otp_code == otp_code.strip()

    exp_ok = False

    if user.otp_expires_at:

        exp = user.otp_expires_at

        if exp.tzinfo is None:

            exp = exp.replace(tzinfo=timezone.utc)

        exp_ok = exp >= now

    if not code_ok:

        user.otp_failed_attempts = (user.otp_failed_attempts or 0) + 1

        return await _register_otp_failure(db, user)

    if not exp_ok:

        user.otp_failed_attempts = (user.otp_failed_attempts or 0) + 1

        return await _register_otp_failure(db, user, expired=True)

    # Success — reset the attempt counter

    user.otp_failed_attempts = 0


async def _register_otp_failure(db: AsyncSession, user: User, expired: bool = False) -> None:

    if user.otp_failed_attempts >= settings.OTP_MAX_ATTEMPTS:

        user.otp_code = None

        user.otp_expires_at = None

        user.otp_locked_until = datetime.now(timezone.utc) + timedelta(minutes=settings.OTP_LOCKOUT_MINUTES)

        await db.commit()

        raise HTTPException(

            423,

            f"Too many failed OTP attempts. Verification is locked for {settings.OTP_LOCKOUT_MINUTES} minutes. Request a new OTP afterwards.",

        )

    await db.commit()

    remaining = settings.OTP_MAX_ATTEMPTS - user.otp_failed_attempts

    message = "OTP expired. Request a new one." if expired else "Invalid OTP code."

    raise HTTPException(400, f"{message} {remaining} attempt(s) remaining before lockout.")



async def _send_and_store_otp(db: AsyncSession, user: User, background_tasks: BackgroundTasks) -> None:

    otp = _generate_otp()

    user.otp_code = otp

    user.otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=OTP_EXPIRY_MINUTES)

    # New OTP → fresh attempt counter and no lock

    user.otp_failed_attempts = 0

    user.otp_locked_until = None

    await db.commit()

    background_tasks.add_task(send_otp_email, user.email, otp)





# ──────────────────────────────────────────────────────────

# ENDPOINTS

# ──────────────────────────────────────────────────────────

@router.post("/register/email", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)

async def register_with_email(

    payload: EmailRegisterRequest,

    background_tasks: BackgroundTasks,

    request: Request,

    db: AsyncSession = Depends(get_db),

):

    check_rate_limit(

        f"register:{client_ip(request)}",

        max_requests=5,

        window_seconds=60,

        detail="Too many registration attempts. Please try again in a minute.",

    )

    email = payload.email.lower().strip()

    existing = await _get_user_by_email(db, email)

    if existing:

        if not existing.is_verified:

            _ensure_not_otp_locked(existing)

            await _send_and_store_otp(db, existing, background_tasks)

            return RegisterResponse(message="Account exists but not verified. New OTP sent.", email=email)

        raise HTTPException(400, "Email already registered. Please log in.")



    user = User(

        email=email, hashed_password=get_password_hash(payload.password),

        full_name=payload.full_name.strip(), phone=payload.phone,

        date_of_birth=payload.date_of_birth, gender=payload.gender,

        role=UserRole.GENERAL, subscription_tier=SubscriptionTier.FREE,

        credit_balance=0, is_active=True, is_verified=False,

    )

    db.add(user)

        

    try:

        await db.flush()

    except Exception as e:

        await db.rollback()

        if "duplicate key" in str(e).lower():

            raise HTTPException(status_code=400, detail="Email or Phone number already registered.")

        logger.error(f"DB Error on registration: {e}")

        raise HTTPException(status_code=500, detail="Internal server error during registration.")



    await _send_and_store_otp(db, user, background_tasks)

    return RegisterResponse(message="OTP sent to your email.", email=email)



@router.post("/verify-otp", response_model=Token)

async def verify_otp(payload: VerifyOtpRequest, request: Request, db: AsyncSession = Depends(get_db)):

    check_rate_limit(

        f"verify-otp:{client_ip(request)}:{payload.email.lower().strip()}",

        max_requests=10,

        window_seconds=60,

        detail="Too many OTP verification attempts. Please try again in a minute.",

    )

    user = await _get_user_by_email(db, payload.email, for_update=True)

    if not user:

        raise HTTPException(404, "No account found for this email.")



    await _check_otp_with_lockout(db, user, payload.otp_code)

    user.otp_code = None

    user.otp_expires_at = None

    user.otp_locked_until = None



    if not user.is_verified:

        user.is_verified = True

        user.credit_balance += SIGNUP_BONUS_CREDITS

        db.add(CreditTransaction(

            user_id=user.id, amount=SIGNUP_BONUS_CREDITS, balance_after=user.credit_balance,

            tx_type=CreditTxType.SIGNUP_BONUS, description="Email signup welcome bonus",

        ))



    await db.commit()

    await db.refresh(user)

    await update_last_login(db, user)

    return _issue_token(user)



@router.post("/resend-otp")

async def resend_otp(payload: ResendOtpRequest, background_tasks: BackgroundTasks, request: Request, db: AsyncSession = Depends(get_db)):

    check_rate_limit(

        f"otp-resend:{client_ip(request)}:{payload.email.lower().strip()}",

        max_requests=5,

        window_seconds=60,

        detail="Too many OTP resend requests. Please try again in a minute.",

    )

    user = await _get_user_by_email(db, payload.email)

    if not user:

        raise HTTPException(404, "No account found.")

    if user.is_verified:

        raise HTTPException(400, "Account already verified.")

    _ensure_not_otp_locked(user)

    await _send_and_store_otp(db, user, background_tasks)

    return {"message": "New OTP sent."}





# ✅ NEW — forgot password endpoints

@router.post("/forgot-password")

async def forgot_password(

    payload: ForgotPasswordRequest,

    background_tasks: BackgroundTasks,

    request: Request,

    db: AsyncSession = Depends(get_db),

):

    """

    Sends a password-reset OTP to the user's email.

    Returns 200 even if email doesn't exist (prevents account enumeration).

    """

    check_rate_limit(

        f"forgot-password:{client_ip(request)}:{payload.email.lower().strip()}",

        max_requests=5,

        window_seconds=60,

        detail="Too many password reset requests. Please try again in a minute.",

    )

    user = await _get_user_by_email(db, payload.email)



    # Don't leak whether the email exists

    if not user:

        return {"message": "If this email exists, a reset code has been sent."}



    # Unverified users can't reset — they need to finish signup first

    if not user.is_verified:

        raise HTTPException(

            400,

            "Email not verified. Please complete signup verification first."

        )



    if not user.is_active:

        raise HTTPException(403, "Account disabled.")

    _ensure_not_otp_locked(user)

    otp = _generate_otp()

    user.otp_code = otp

    user.otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=OTP_EXPIRY_MINUTES)

    # New OTP → fresh attempt counter and no lock (SEC-AUTH-01)

    user.otp_failed_attempts = 0

    user.otp_locked_until = None

    await db.commit()



    background_tasks.add_task(send_password_reset_email, user.email, otp)



    return {"message": "If this email exists, a reset code has been sent."}





@router.post("/reset-password", response_model=Token)

async def reset_password(

    payload: ResetPasswordRequest,

    request: Request,

    db: AsyncSession = Depends(get_db),

):

    """

    Verifies the reset OTP and sets a new password.

    Returns a fresh token so the user is logged in immediately.

    """

    check_rate_limit(

        f"reset-password:{client_ip(request)}:{payload.email.lower().strip()}",

        max_requests=10,

        window_seconds=60,

        detail="Too many password reset attempts. Please try again in a minute.",

    )

    user = await _get_user_by_email(db, payload.email, for_update=True)

    if not user:

        raise HTTPException(404, "No account found for this email.")

    if not user.is_verified:

        raise HTTPException(400, "Email not verified. Please complete signup first.")



    await _check_otp_with_lockout(db, user, payload.otp_code)



    user.otp_code = None

    user.otp_expires_at = None

    user.otp_locked_until = None

    user.hashed_password = get_password_hash(payload.new_password)

    # ✅ SEC-AUTH-03: revoke every token issued before this password reset
    user.token_version = int(getattr(user, "token_version", 1) or 1) + 1



    await db.commit()

    await db.refresh(user)

    await update_last_login(db, user)



    return _issue_token(user)





@router.post("/register/enterprise-member", status_code=status.HTTP_201_CREATED)

async def register_enterprise_member(payload: EnterpriseMemberRegisterRequest, background_tasks: BackgroundTasks, request: Request, db: AsyncSession = Depends(get_db)):

    check_rate_limit(

        f"register-ent-member:{client_ip(request)}",

        max_requests=5,

        window_seconds=60,

        detail="Too many registration attempts. Please try again in a minute.",

    )

    email = payload.email.lower().strip()

    code = payload.referral_code.strip().upper()



    ent_stmt = select(Enterprise).where(Enterprise.referral_code == code, Enterprise.status == EnterpriseStatus.ACTIVE).with_for_update()

    enterprise = (await db.execute(ent_stmt)).scalar_one_or_none()

    if not enterprise:

        raise HTTPException(400, "Invalid or inactive company referral code.")



    member_count = await db.scalar(

        select(func.count(User.id)).where(User.enterprise_id == enterprise.id, User.role == UserRole.ENTERPRISE_MEMBER)

    )

    if member_count >= enterprise.member_limit:

        raise HTTPException(400, f"Company member limit reached ({enterprise.member_limit}). Contact your admin.")



    existing = await _get_user_by_email(db, email)

    if existing:

        if not existing.is_verified:

            _ensure_not_otp_locked(existing)

            await _send_and_store_otp(db, existing, background_tasks)

            return {"message": "Account exists but not verified. New OTP sent.", "email": email}

        raise HTTPException(400, "Email already registered.")



    user = User(

        email=email, hashed_password=get_password_hash(payload.password),

        full_name=payload.full_name.strip(), phone=payload.phone,

        date_of_birth=payload.date_of_birth, gender=payload.gender,

        role=UserRole.ENTERPRISE_MEMBER, subscription_tier=SubscriptionTier.ENTERPRISE,

        credit_balance=0, is_active=True, is_verified=False,

        enterprise_id=enterprise.id, company_role=CompanyRole.MEMBER, member_approval_status=MemberApprovalStatus.PENDING,

    )

    db.add(user)

    await db.flush()

    await _send_and_store_otp(db, user, background_tasks)

    return {"message": "OTP sent. After verifying, your company admin must approve your account.", "email": email, "company": enterprise.name}



@router.post("/register/google", response_model=Token, status_code=status.HTTP_201_CREATED)

async def register_with_google(payload: GoogleRegisterRequest, db: AsyncSession = Depends(get_db)):

    return await login_with_google(GoogleLoginRequest(token=payload.token), db)



@router.post("/login", response_model=Token)

async def login(payload: LoginRequest, request: Request = None, db: AsyncSession = Depends(get_db)):

    # Brute-force guard: per IP+account sliding window (direct test calls pass no request).
    if request is not None:
        check_rate_limit(
            f"login:{client_ip(request)}:{(payload.email or '').strip().lower()}",
            max_requests=10,
            window_seconds=60,
            detail="Too many login attempts. Please wait a minute and try again.",
        )

    user = await _get_user_by_email(db, payload.email)

    if not user or not verify_password(payload.password, user.hashed_password):

        raise HTTPException(401, "Incorrect email or password.")

    # ✅ Block unverified users — must finish OTP before issuing a token

    if not user.is_verified:

        raise HTTPException(

            403,

            "Email not verified. Please complete OTP verification before signing in.",

        )

    if not user.is_active:

        raise HTTPException(403, "Account disabled.")

    await update_last_login(db, user)

    return _issue_token(user)



@router.post("/demo-login", response_model=Token)
async def demo_login(payload: DemoLoginRequest, request: Request = None, db: AsyncSession = Depends(get_db)):
    """Fast-access demo authentication for hackathon judges and evaluators.

    Safety model (presentation deployments):
    - Disabled by default. Enabled only when ENABLE_DEMO_LOGIN=true and/or a
      DEMO_ACCESS_CODE is configured on the server.
    - When DEMO_ACCESS_CODE is set, a correct access_code is required
      (timing-safe compare) — issue the code only in the private judge pack.
    - ADMIN is never issued here. The seeded judge-admin account signs in
      with a real password (see ADMIN_DEMO_PASSWORD in the deployment runbook).
    - Per-IP rate limited; demo profiles are fictitious seeded accounts.
    """
    if request is not None:
        check_rate_limit(
            f"demo-login:{client_ip(request)}",
            max_requests=10,
            window_seconds=60,
            detail="Too many demo login attempts. Please wait a minute and try again.",
        )

    if not settings.demo_login_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is disabled in this environment.",
        )

    if settings.DEMO_ACCESS_CODE:
        provided = (payload.access_code or "").strip()
        if not provided or not secrets.compare_digest(provided, settings.DEMO_ACCESS_CODE):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing demo access code.",
            )

    role_key = (payload.role or "").strip().lower()

    if role_key in ("admin", "superadmin", "super_admin", "system_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Admin demo login is disabled. Super-admin access is credential-only: "
                "sign in with the judge-admin account (credentials are provided in the "
                "private submission pack, never via one-click demo login)."
            ),
        )

    if role_key in ("general", "client", "freelancer", "sme"):
        target_role = UserRole.GENERAL
        target_email = "demo.general@contractmind.ai"
        target_name = "Tariqul Islam (Demo Citizen/SME)"
        target_credits = 500
        target_tier = SubscriptionTier.PRO
    elif role_key in ("lawyer", "advocate"):
        target_role = UserRole.LAWYER
        target_email = "advocate.tanvir@supremecourt.bd"
        target_name = "Advocate Tanvir Ahmed (Demo Lawyer)"
        target_credits = 100
        target_tier = SubscriptionTier.PRO
    elif role_key in ("enterprise_admin", "company", "enterprise", "enterprise-admin"):
        target_role = UserRole.ENTERPRISE_ADMIN
        target_email = "legal.director@grameenphone.com"
        target_name = "Kazi Farhan (Demo Enterprise Admin)"
        target_credits = 0
        target_tier = SubscriptionTier.ENTERPRISE
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported demo role: '{payload.role}'. Supported roles: general, lawyer, enterprise_admin."
        )

    user = await _get_user_by_email(db, target_email)
    if not user:
        user = User(
            email=target_email,
            hashed_password=f"DEMO_SEALED${get_password_hash(secrets.token_urlsafe(32))}",
            full_name=target_name,
            role=target_role,
            subscription_tier=target_tier,
            credit_balance=target_credits,
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        await db.flush()

        if target_role == UserRole.LAWYER:
            lp_stmt = select(LawyerProfile).where(LawyerProfile.user_id == user.id)
            existing_lp = (await db.execute(lp_stmt)).scalar_one_or_none()
            if not existing_lp:
                lp = LawyerProfile(
                    user_id=user.id,
                    bar_council_id="BC-48291/2019",
                    experience_years=8,
                    specializations=["Corporate & Labour Law", "Commercial Contracts", "Arbitration"],
                    status=LawyerStatus.APPROVED,
                )
                db.add(lp)
        elif target_role == UserRole.ENTERPRISE_ADMIN:
            ent_stmt = select(Enterprise).where(Enterprise.name == "Grameenphone Ltd (Demo)")
            existing_ent = (await db.execute(ent_stmt)).scalar_one_or_none()
            if not existing_ent:
                ent = Enterprise(
                    name="Grameenphone Ltd (Demo)",
                    domain="grameenphone.com",
                    company_type="Public Limited",
                    registration_no="C-148920/2021",
                    tin_no="582910482912",
                    status=EnterpriseStatus.ACTIVE,
                    credit_balance=5000,
                    referral_code="GP-LEGAL-26",
                )
                db.add(ent)
                await db.flush()
                user.enterprise_id = ent.id
            else:
                user.enterprise_id = existing_ent.id

        await db.commit()
        await db.refresh(user)
        logger.info(f"[AUTH] Auto-provisioned demo user {user.email} with role {user.role.value}")
    else:
        user.is_active = True
        user.is_verified = True
        user.role = target_role
        if target_role == UserRole.GENERAL and user.credit_balance < 500:
            user.credit_balance = 500

        if target_role == UserRole.LAWYER:
            lp_stmt = select(LawyerProfile).where(LawyerProfile.user_id == user.id)
            existing_lp = (await db.execute(lp_stmt)).scalar_one_or_none()
            if not existing_lp:
                lp = LawyerProfile(
                    user_id=user.id,
                    bar_council_id="BC-48291/2019",
                    experience_years=8,
                    specializations=["Corporate & Labour Law", "Commercial Contracts"],
                    status=LawyerStatus.APPROVED,
                )
                db.add(lp)
            elif existing_lp.status != LawyerStatus.APPROVED:
                existing_lp.status = LawyerStatus.APPROVED

        elif target_role == UserRole.ENTERPRISE_ADMIN and not user.enterprise_id:
            ent_stmt = select(Enterprise).where(Enterprise.name == "Grameenphone Ltd (Demo)")
            existing_ent = (await db.execute(ent_stmt)).scalar_one_or_none()
            if not existing_ent:
                ent = Enterprise(
                    name="Grameenphone Ltd (Demo)",
                    domain="grameenphone.com",
                    status=EnterpriseStatus.ACTIVE,
                    credit_balance=5000,
                    referral_code="GP-LEGAL-26",
                )
                db.add(ent)
                await db.flush()
                user.enterprise_id = ent.id
            else:
                user.enterprise_id = existing_ent.id

        await db.commit()
        await db.refresh(user)

    await update_last_login(db, user)
    return _issue_token(user)




@router.post("/login/google", response_model=Token)

@router.post("/google", response_model=Token)

async def login_with_google(payload: GoogleLoginRequest, request: Request, db: AsyncSession = Depends(get_db)):

    check_rate_limit(

        f"google-login:{client_ip(request)}",

        max_requests=20,

        window_seconds=60,

        detail="Too many Google login attempts. Please try again in a minute.",

    )

    id_info = _verify_google_token(payload.token)

    email = (id_info.get("email") or "").lower().strip()

    if not email:

        raise HTTPException(400, "Google account has no email.")



    user = await _get_user_by_email(db, email)

    if not user:

        # ✅ Auto-register new Google user (ChatGPT/Gemini style seamless signup)

        full_name = (id_info.get("name") or id_info.get("given_name") or "Google User").strip()

        picture = id_info.get("picture")

        user = User(

            email=email,

            hashed_password=f"GOOGLE_UNSET${get_password_hash(secrets.token_urlsafe(32))}",

            full_name=full_name,

            profile_photo_url=picture,

            role=UserRole.GENERAL,

            subscription_tier=SubscriptionTier.FREE,

            credit_balance=SIGNUP_BONUS_CREDITS,

            is_active=True,

            is_verified=True,

        )

        db.add(user)

        await db.flush()

        db.add(CreditTransaction(

            user_id=user.id,

            amount=SIGNUP_BONUS_CREDITS,

            balance_after=SIGNUP_BONUS_CREDITS,

            tx_type=CreditTxType.SIGNUP_BONUS,

            description="Google signup welcome bonus",

        ))

        await db.commit()

        await db.refresh(user)

        logger.info(f"[AUTH] Auto-registered Google user: {user.email}")

    elif not user.is_active:

        raise HTTPException(403, "Account disabled.")

    else:

        # If user existed but wasn't verified via email OTP, Google confirms their email.
        # Clear any pre-registered unverified password & OTP so a pre-hijack attacker cannot log in.
        if not user.is_verified:

            user.is_verified = True
            user.hashed_password = f"GOOGLE_UNSET${get_password_hash(secrets.token_urlsafe(32))}"
            user.otp_code = None
            user.otp_expires_at = None
            user.otp_failed_attempts = 0
            user.otp_locked_until = None

            if user.credit_balance == 0:

                user.credit_balance = SIGNUP_BONUS_CREDITS

                db.add(CreditTransaction(

                    user_id=user.id,

                    amount=SIGNUP_BONUS_CREDITS,

                    balance_after=SIGNUP_BONUS_CREDITS,

                    tx_type=CreditTxType.SIGNUP_BONUS,

                    description="Google signup welcome bonus",

                ))

            await db.commit()

            await db.refresh(user)

        # Update picture if available and not set

        picture = id_info.get("picture")

        if not user.profile_photo_url and picture:

            user.profile_photo_url = picture

            await db.commit()

            await db.refresh(user)



    await update_last_login(db, user)

    return _issue_token(user)



@router.post("/onboard/lawyer")

async def onboard_as_lawyer(payload: OnboardLawyerRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):

    if current_user.role != UserRole.GENERAL:

        raise HTTPException(400, "You already have an active role. You cannot apply as a lawyer.")



    pending_ent = await db.scalar(select(Enterprise).where(Enterprise.pending_admin_user_id == current_user.id))

    if pending_ent:

        raise HTTPException(400, "You have a pending enterprise application. You cannot apply as a lawyer.")



    existing_profile = await db.scalar(select(LawyerProfile).where(LawyerProfile.user_id == current_user.id))

    if existing_profile:

        if existing_profile.status == LawyerStatus.APPROVED:

            raise HTTPException(400, "You are already an approved lawyer.")

        if existing_profile.status == LawyerStatus.PENDING_VERIFICATION:

            raise HTTPException(400, "You already have a pending lawyer application.")

        if existing_profile.status == LawyerStatus.REJECTED:

            raise HTTPException(400, "Your lawyer application was rejected. You cannot apply again.")

        raise HTTPException(400, "You already have a lawyer profile.")



    db.add(LawyerProfile(

        user_id=current_user.id, bar_council_id=payload.bar_council_id.strip(),

        experience_years=payload.experience_years, specializations=payload.specializations,

        status=LawyerStatus.PENDING_VERIFICATION,

    ))

    await db.commit()

    return {"status": "success", "message": "Application submitted. Awaiting admin verification."}



@router.post("/onboard/enterprise")

async def onboard_as_enterprise(payload: OnboardEnterpriseRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):

    if current_user.role != UserRole.GENERAL:

        raise HTTPException(400, "You already have an active role. You cannot register an enterprise.")



    existing_lawyer = await db.scalar(select(LawyerProfile.id).where(LawyerProfile.user_id == current_user.id))

    if existing_lawyer:

        raise HTTPException(400, "You already have a lawyer application. You cannot apply for an enterprise.")



    existing_ent = await db.scalar(
        select(Enterprise.id).where(
            (Enterprise.pending_admin_user_id == current_user.id) |
            (Enterprise.id == current_user.enterprise_id)
        )
    )

    if existing_ent:

        raise HTTPException(400, "You already have a pending enterprise application.")



    if await db.scalar(select(Enterprise).where(Enterprise.name == payload.company_name.strip())):

        raise HTTPException(400, "Company name already registered.")



    for _ in range(5):

        code = generate_referral_code(payload.company_name)

        if not await db.scalar(select(Enterprise).where(Enterprise.referral_code == code)):

            break

    else:

        raise HTTPException(500, "Could not generate unique referral code.")



    enterprise = Enterprise(

        name=payload.company_name.strip(), 

        company_type=payload.company_type,

        registration_no=payload.registration_no,

        tin_no=payload.tin_no,

        referral_code=code,

        status=EnterpriseStatus.PENDING_APPROVAL, 

        member_limit=payload.member_limit,

        credit_balance=0, 

        billing_email=payload.billing_email or current_user.email,

        billing_phone=payload.billing_phone or current_user.phone,

        pending_admin_user_id=current_user.id,

    )

    db.add(enterprise)
    await db.flush()
    current_user.enterprise_id = enterprise.id
    current_user.company_role = CompanyRole.ADMIN
    current_user.member_approval_status = MemberApprovalStatus.PENDING
    await db.commit()
    await db.refresh(enterprise)

    return {"status": "success", "message": "Enterprise registered. Awaiting system admin approval.", "referral_code": enterprise.referral_code, "enterprise_id": enterprise.id}





@router.get("/me", response_model=UserResponse)

async def get_me(

    current_user: User = Depends(get_current_user),

    db: AsyncSession = Depends(get_db),

):

    """

    Returns the authenticated user with nested lawyer_profile (for lawyers),

    enterprise_credit_balance (for enterprise admins/members), and

    enterprise_profile (company name, RJSC, TIN, referral code, etc.).

    """

    if current_user.role == UserRole.ENTERPRISE_ADMIN:
        if current_user.member_approval_status != MemberApprovalStatus.APPROVED or current_user.company_role != CompanyRole.ADMIN:
            current_user.member_approval_status = MemberApprovalStatus.APPROVED
            current_user.company_role = CompanyRole.ADMIN
            await db.commit()

    response = UserResponse(

        id=current_user.id,

        email=current_user.email,

        full_name=current_user.full_name,

        phone=clean_display_phone(current_user.phone),

        role=current_user.role,

        subscription_tier=current_user.subscription_tier,

        credit_balance=current_user.credit_balance,

        enterprise_credit_balance=None,

        member_credit_quota=None,

        member_credit_used=None,

        is_active=current_user.is_active,

        is_verified=current_user.is_verified,
        has_usable_password=not (current_user.hashed_password or "").startswith("GOOGLE_UNSET$"),


        enterprise_id=current_user.enterprise_id,

        profile_photo_url=current_user.profile_photo_url,
        lawyer_profile=None,
        enterprise_profile=None,   # ✅ NEW default
        member_approval_status=current_user.member_approval_status.value if current_user.member_approval_status else None,
    )



    # ✅ Fetch Company Pool Balance + Enterprise Profile for Enterprise Roles
    if current_user.role in (UserRole.ENTERPRISE_ADMIN, UserRole.ENTERPRISE_MEMBER) and current_user.enterprise_id:
        enterprise = await db.scalar(
            select(Enterprise).where(Enterprise.id == current_user.enterprise_id)
        )
        if enterprise:
            response.enterprise_credit_balance = enterprise.credit_balance
            # ✅ NEW — populate nested enterprise profile for frontend
            response.enterprise_profile = EnterpriseProfileResponse(
                company_name=enterprise.name,
                company_type=enterprise.company_type,
                registration_no=enterprise.registration_no,
                tin_no=enterprise.tin_no,
                refer_code=enterprise.referral_code,
                member_limit=enterprise.member_limit,
                verification_status="verified" if enterprise.status == EnterpriseStatus.ACTIVE else "pending",
                is_team_member=(current_user.role == UserRole.ENTERPRISE_MEMBER),
                member_approval_status=current_user.member_approval_status.value if current_user.member_approval_status else None,
            )

    # ✅ Check if user has an enterprise application awaiting admin approval
    if not response.enterprise_profile:
        pending_enterprise = await db.scalar(
            select(Enterprise).where(
                (Enterprise.pending_admin_user_id == current_user.id) |
                (Enterprise.id == current_user.enterprise_id)
            ).order_by(Enterprise.id.desc())
        )
        if pending_enterprise:
            status_str = "pending"
            if pending_enterprise.status == EnterpriseStatus.ACTIVE:
                status_str = "verified"
            elif pending_enterprise.status == EnterpriseStatus.SUSPENDED:
                status_str = "rejected"

            response.enterprise_profile = EnterpriseProfileResponse(
                company_name=pending_enterprise.name,
                company_type=pending_enterprise.company_type,
                registration_no=pending_enterprise.registration_no,
                tin_no=pending_enterprise.tin_no,
                refer_code=pending_enterprise.referral_code,
                member_limit=pending_enterprise.member_limit,
                verification_status=status_str,
                is_team_member=False,
            )



    # ✅ NEW: Populate Member Quota Details (Only for ENTERPRISE_MEMBER)

    if current_user.role == UserRole.ENTERPRISE_MEMBER:

        response.member_credit_quota = current_user.member_credit_quota

        response.member_credit_used = current_user.member_credit_used



    # ✅ Fetch Lawyer Profile (for approved lawyers or pending applicants)
    profile = await db.scalar(
        select(LawyerProfile).where(LawyerProfile.user_id == current_user.id)
    )
    if profile:
        response.lawyer_profile = LawyerInfoResponse(
            bar_council_id=profile.bar_council_id,
            experience_years=profile.experience_years,
            specializations=profile.specializations or [],
            verification_status=_LAWYER_STATUS_MAP.get(
                profile.status.value, "pending"
            ),
        )
    elif current_user.role == UserRole.LAWYER:
        logger.warning(
            f"[get_me] LAWYER role user {current_user.id} has no LawyerProfile row"
        )



    return response





@router.delete("/me")

async def delete_my_account(

    db: AsyncSession = Depends(get_db),

    current_user: User = Depends(get_current_user)

):

    """

    Soft deletes the current user's account and anonymizes their PII data.

    """

    if current_user.is_deleted:

        raise HTTPException(400, "Account is already deleted.")



    current_user.is_deleted = True

    current_user.is_active = False

    current_user.full_name = "Deleted User"

    current_user.email = f"deleted_{current_user.id}_{current_user.email}"

    current_user.phone = None

    current_user.profile_photo_url = None

    current_user.hashed_password = "DELETED_ACCOUNT"

    current_user.otp_code = None

    current_user.otp_expires_at = None



    if current_user.member_credit_quota:

        current_user.member_credit_quota = 0

        current_user.member_credit_used = 0



    await db.commit()

    return {"status": "success", "message": "Your account and personal data have been permanently deleted."}


@router.post("/logout")

async def logout(

    db: AsyncSession = Depends(get_db),

    current_user: User = Depends(get_current_user)

):

    """

    ✅ SEC-AUTH-03: Server-side logout — bumps the user's token_version so every

    JWT issued before this call is instantly rejected by get_current_user.

    Login does NOT bump the counter (multiple devices stay logged in); only

    logout / password change / password reset / admin suspension revoke sessions.

    """

    current_user.token_version = int(getattr(current_user, "token_version", 1) or 1) + 1

    await db.commit()

    return {"status": "success", "message": "Logged out successfully. All sessions have been revoked."}