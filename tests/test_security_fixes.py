"""
Security fix regression tests (SEC-AUTH-01, SEC-AUTH-04, SEC-DOS-01, SEC-INJ-01).

Follows the test_payments_roles.py pattern: in-memory sqlite, direct endpoint
function calls, no HTTP layer.
"""

import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.background import BackgroundTasks
from starlette.datastructures import UploadFile

import app.models.audit  # noqa: F401
import app.models.chat  # noqa: F401
import app.models.lawyer  # noqa: F401
import app.models.memo  # noqa: F401
import app.models.playbook  # noqa: F401
import app.models.user  # noqa: F401

from app.api.auth import _check_otp_with_lockout, _send_and_store_otp
from app.api.lawyer import upload_lawyer_proof
from app.config import settings
from app.core.database import Base
from app.core.rate_limit import check_rate_limit
from app.core.tier_limits import get_tier_key
from app.core.uploads import read_upload_limited, verify_magic_bytes
from app.models.user import User, UserRole, SubscriptionTier


@pytest.fixture
async def async_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    tables = [User.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


def _make_user(**overrides) -> User:
    defaults = dict(
        email="sec-test@example.com",
        hashed_password="x",
        full_name="Sec Test",
        role=UserRole.GENERAL,
        subscription_tier=SubscriptionTier.FREE,
        is_active=True,
        is_verified=False,
    )
    defaults.update(overrides)
    return User(**defaults)


async def _seed_otp_user(db: AsyncSession, otp="123456") -> User:
    user = _make_user()
    user.otp_code = otp
    user.otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


# ── SEC-AUTH-01: OTP brute-force lockout ────────────────────────────────────

async def test_otp_lockout_after_max_attempts(async_db):
    user = await _seed_otp_user(async_db)
    max_attempts = settings.OTP_MAX_ATTEMPTS

    for attempt in range(1, max_attempts):
        with pytest.raises(HTTPException) as exc:
            await _check_otp_with_lockout(async_db, user, "000000")
        assert exc.value.status_code == 400
        assert "remaining" in exc.value.detail

    with pytest.raises(HTTPException) as exc:
        await _check_otp_with_lockout(async_db, user, "000000")
    assert exc.value.status_code == 423

    await async_db.refresh(user)
    assert user.otp_code is None
    assert user.otp_expires_at is None
    assert user.otp_locked_until is not None
    locked_until = user.otp_locked_until
    if locked_until.tzinfo is None:  # sqlite drops tzinfo; app code normalizes the same way
        locked_until = locked_until.replace(tzinfo=timezone.utc)
    assert locked_until > datetime.now(timezone.utc)


async def test_otp_lockout_blocks_correct_otp(async_db):
    user = await _seed_otp_user(async_db, otp="654321")
    user.otp_failed_attempts = settings.OTP_MAX_ATTEMPTS - 1

    # Final wrong attempt triggers the lock
    with pytest.raises(HTTPException) as exc:
        await _check_otp_with_lockout(async_db, user, "000000")
    assert exc.value.status_code == 423

    # Even the CORRECT code is rejected while locked
    with pytest.raises(HTTPException) as exc:
        await _check_otp_with_lockout(async_db, user, "654321")
    assert exc.value.status_code == 423


async def test_correct_otp_resets_attempt_counter(async_db):
    user = await _seed_otp_user(async_db)
    user.otp_failed_attempts = 3
    await async_db.commit()

    await _check_otp_with_lockout(async_db, user, "123456")

    assert user.otp_failed_attempts == 0
    assert user.otp_locked_until is None


async def test_new_otp_send_resets_counter_and_lock(async_db):
    user = await _seed_otp_user(async_db)
    user.otp_failed_attempts = 4
    user.otp_locked_until = datetime.now(timezone.utc) + timedelta(minutes=10)
    await async_db.commit()

    tasks = BackgroundTasks()
    await _send_and_store_otp(async_db, user, tasks)

    assert user.otp_failed_attempts == 0
    assert user.otp_locked_until is None
    assert user.otp_code is not None and len(user.otp_code) == 6


# ── SEC-AUTH-01: in-memory rate limiter ─────────────────────────────────────

def test_rate_limiter_blocks_after_max_requests():
    key = "unittest-window-a"
    check_rate_limit(key, max_requests=3, window_seconds=60)
    check_rate_limit(key, max_requests=3, window_seconds=60)
    check_rate_limit(key, max_requests=3, window_seconds=60)
    with pytest.raises(HTTPException) as exc:
        check_rate_limit(key, max_requests=3, window_seconds=60)
    assert exc.value.status_code == 429


def test_rate_limiter_keys_are_independent():
    check_rate_limit("unittest-window-b", max_requests=1, window_seconds=60)
    # Different key is not affected
    check_rate_limit("unittest-window-c", max_requests=1, window_seconds=60)


# ── SEC-DOS-01: bounded upload reads ────────────────────────────────────────

class _FakeUpload:
    """Minimal UploadFile stand-in with chunked async read."""

    def __init__(self, data: bytes, chunk: int = 1024 * 1024):
        self._data = data
        self._chunk = chunk
        self.size = len(data)
        self.filename = "fake.bin"

    async def read(self, n: int = -1) -> bytes:
        if n == -1 or n >= len(self._data):
            out, self._data = self._data, b""
            return out
        out, self._data = self._data[:n], self._data[n:]
        return out


async def test_read_upload_limited_rejects_oversize():
    big = _FakeUpload(b"x" * (1 * 1024 * 1024 + 10), chunk=1024 * 1024)
    with pytest.raises(HTTPException) as exc:
        await read_upload_limited(big, 1 * 1024 * 1024)
    assert exc.value.status_code == 413


async def test_read_upload_limited_rejects_declared_oversize_without_reading():
    huge = _FakeUpload(b"", chunk=1024)  # payload never read
    huge.size = 999 * 1024 * 1024
    with pytest.raises(HTTPException) as exc:
        await read_upload_limited(huge, 1 * 1024 * 1024)
    assert exc.value.status_code == 413


async def test_read_upload_limited_accepts_under_cap():
    small = _FakeUpload(b"hello contract", chunk=1024 * 1024)
    out = await read_upload_limited(small, 1 * 1024 * 1024)
    assert out == b"hello contract"


# ── SEC-INJ-01: magic bytes ─────────────────────────────────────────────────

def test_verify_magic_bytes_accepts_real_signatures():
    assert verify_magic_bytes(b"%PDF-1.7 fake pdf", ".pdf")
    assert verify_magic_bytes(b"\xFF\xD8\xFF\xE0 jpeg", ".jpg")
    assert verify_magic_bytes(b"\x89PNG\r\n\x1a\n rest", ".png")
    assert verify_magic_bytes(b"PK\x03\x04 docx zip", ".docx")
    assert verify_magic_bytes(b"plain text is fine", ".txt")  # no signature ext


def test_verify_magic_bytes_rejects_spoofed_files():
    assert not verify_magic_bytes(b"MZ\x90\x00 exe disguised as pdf", ".pdf")
    assert not verify_magic_bytes(b"#!/bin/sh\nrm -rf", ".png")
    assert not verify_magic_bytes(b"<html>not an image</html>", ".jpg")


# ── SEC-INJ-01: lawyer proof endpoint validation ────────────────────────────

class _FakeLawyer:
    id = 123


async def test_lawyer_proof_rejects_disallowed_extension():
    fake = UploadFile(filename="proof.exe", file=io.BytesIO(b"MZ\x90\x00"))
    with pytest.raises(HTTPException) as exc:
        await upload_lawyer_proof(file=fake, lawyer=_FakeLawyer())
    assert exc.value.status_code == 400
    assert "Unsupported proof format" in exc.value.detail


async def test_lawyer_proof_rejects_extension_spoofing():
    # .pdf name but exe content — must be rejected before any storage call
    fake = UploadFile(filename="proof.pdf", file=io.BytesIO(b"MZ\x90\x00 not a pdf"))
    with pytest.raises(HTTPException) as exc:
        await upload_lawyer_proof(file=fake, lawyer=_FakeLawyer())
    assert exc.value.status_code == 400
    assert "does not match" in exc.value.detail


# ── SEC-AUTH-04: hardcoded email backdoor removed ───────────────────────────

def test_demo_email_backdoor_removed():
    impostor = _make_user(email="mowesin210@backyr.com", role=UserRole.GENERAL)
    impostor.subscription_tier = SubscriptionTier.FREE
    assert get_tier_key(impostor) == "FREE"  # NOT "ADMIN"


# ── SEC-AUTH-05: set-password prevents overwrite without current password ───

async def test_set_password_rejects_existing_password(async_db):
    user = _make_user(email="pw-test@example.com", hashed_password="existing_bcrypt_hash")
    async_db.add(user)
    await async_db.commit()

    from app.api.settings import set_password_for_oauth, SetPasswordPayload
    with pytest.raises(HTTPException) as exc:
        await set_password_for_oauth(
            payload=SetPasswordPayload(new_password="BrandNewPassword123!"),
            db=async_db,
            current_user=user,
        )
    assert exc.value.status_code == 400
    assert "already configured" in exc.value.detail


async def test_set_password_allows_oauth_user_and_increments_token_version(async_db):
    user = _make_user(email="oauth-test@example.com", hashed_password="GOOGLE_UNSET$random")
    user.token_version = 1
    async_db.add(user)
    await async_db.commit()

    from app.api.settings import set_password_for_oauth, SetPasswordPayload
    res = await set_password_for_oauth(
        payload=SetPasswordPayload(new_password="BrandNewPassword123!"),
        db=async_db,
        current_user=user,
    )
    assert res["status"] == "success"
    assert user.token_version == 2
    assert not user.hashed_password.startswith("GOOGLE_UNSET$")


# ── SEC-DOS-02: rate limiter bounded memory eviction ────────────────────────

def test_rate_limiter_stale_key_eviction():
    import time as _time

    from app.core.rate_limit import _WINDOWS

    # Isolate from earlier tests and clean up afterwards (module-level global)
    _WINDOWS.clear()
    try:
        # Seed 1005 definitely-stale keys. time.monotonic() starts near 0 on a
        # freshly booted machine (CI runners reboot per job), so a hardcoded 0.0
        # timestamp is NOT guaranteed to be old — derive staleness from the
        # current monotonic clock instead.
        stale_ts = _time.monotonic() - 10_000.0  # ~2.8h in the past, any uptime
        for i in range(1005):
            _WINDOWS[f"stale_test_key_{i}"].append(stale_ts)

        # Calling check_rate_limit should trigger the purge
        check_rate_limit("fresh_active_key", max_requests=10, window_seconds=60)

        assert "stale_test_key_0" not in _WINDOWS  # stale keys evicted
        assert "fresh_active_key" in _WINDOWS  # active key retained
        assert len(_WINDOWS) <= 1000
    finally:
        _WINDOWS.clear()


# ── SEC-UPLOAD-01: upload safety, ClamAV INSTREAM, sandbox parser & endpoints ─

def test_webp_and_txt_magic_byte_hardening():
    assert verify_magic_bytes(b"RIFF\x00\x00\x00\x00WEBPdata", ".webp")
    assert not verify_magic_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ", ".webp")
    assert not verify_magic_bytes(b"hello\x00binary", ".txt")


def test_docx_macro_and_zip_bomb_rejected():
    import zipfile
    from app.core.uploads import inspect_upload_safety

    # Macro-enabled DOCX containing vbaProject.bin
    macro_buf = io.BytesIO()
    with zipfile.ZipFile(macro_buf, "w") as zf:
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/vbaProject.bin", b"MZ-macro")
    with pytest.raises(HTTPException) as exc:
        inspect_upload_safety(macro_buf.getvalue(), ".docx")
    assert exc.value.status_code == 400
    assert "Macros" in exc.value.detail

    # Zip bomb (> 100x compression ratio)
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "A" * (2 * 1024 * 1024))
    with pytest.raises(HTTPException) as exc:
        inspect_upload_safety(bomb_buf.getvalue(), ".docx")
    assert exc.value.status_code == 400


def test_pdf_active_content_rejected():
    from app.core.uploads import inspect_upload_safety

    evil_pdf = b"%PDF-1.7\n1 0 obj << /Type /Action /S /JavaScript /JS (app.alert(1)) >> endobj"
    with pytest.raises(HTTPException) as exc:
        inspect_upload_safety(evil_pdf, ".pdf")
    assert exc.value.status_code == 400

    # Harmless contract text mentioning "JavaScript" without PDF /JavaScript key must pass
    clean_pdf = b"%PDF-1.7\n(This agreement covers JavaScript software development.)"
    inspect_upload_safety(clean_pdf, ".pdf")


async def test_clamav_instream_detects_malware_and_allows_clean(monkeypatch):
    import asyncio
    from app.core.uploads import scan_bytes_with_clamav

    async def _start_mock_clamd(reply: bytes):
        async def _handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            cmd = await reader.readuntil(b"\x00")
            assert cmd == b"zINSTREAM\0"
            while True:
                hdr = await reader.readexactly(4)
                size = int.from_bytes(hdr, "big")
                if size == 0:
                    break
                await reader.readexactly(size)
            writer.write(reply)
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(_handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        return server, port

    server, port = await _start_mock_clamd(b"stream: Eicar-Signature FOUND\0")
    try:
        monkeypatch.setattr(settings, "CLAMAV_ENABLED", True)
        monkeypatch.setattr(settings, "CLAMAV_HOST", "127.0.0.1")
        monkeypatch.setattr(settings, "CLAMAV_PORT", port)
        with pytest.raises(HTTPException) as exc:
            await scan_bytes_with_clamav(b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR")
        assert exc.value.status_code == 400
        assert "malware" in exc.value.detail.lower()
    finally:
        server.close()
        await server.wait_closed()

    server_ok, port_ok = await _start_mock_clamd(b"stream: OK\0")
    try:
        monkeypatch.setattr(settings, "CLAMAV_PORT", port_ok)
        await scan_bytes_with_clamav(b"clean contract bytes")
    finally:
        server_ok.close()
        await server_ok.wait_closed()


async def test_sandbox_parser_extracts_txt_with_stripped_env(monkeypatch):
    from app.services.sandbox_parser import extract_text_sandboxed, _build_stripped_env

    monkeypatch.setenv("SECRET_KEY", "super-secret-must-not-leak")
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    stripped = _build_stripped_env()
    assert "SECRET_KEY" not in stripped
    assert "DATABASE_URL" not in stripped

    monkeypatch.setattr(settings, "SANDBOX_PARSER_ENABLED", True)
    extracted = await extract_text_sandboxed("contract.txt", b"Clause 1: Payment within 15 days.")
    assert "Clause 1: Payment within 15 days." in extracted


async def test_contract_upload_rejects_spoofed_pdf_before_storage(async_db, monkeypatch):
    from app.api.contract import upload_and_audit

    called_storage = False

    async def _fail_if_called(*args, **kwargs):
        nonlocal called_storage
        called_storage = True
        raise AssertionError("Storage must not be called for spoofed file")

    monkeypatch.setattr("app.api.contract._upload_to_supabase", _fail_if_called)

    user = _make_user(email="contract-spoof@example.com", credit_balance=500)
    fake = UploadFile(filename="malicious.pdf", file=io.BytesIO(b"MZ\x90\x00 fake exe"))
    with pytest.raises(HTTPException) as exc:
        await upload_and_audit(file=fake, db=async_db, current_user=user)
    assert exc.value.status_code == 400
    assert not called_storage


async def test_playbook_upload_enforces_extension_and_size(async_db):
    from app.api.company import upload_company_playbook
    from app.models.playbook import Enterprise

    ent = Enterprise(id=1, name="Test Corp", referral_code="TEST-1234", credit_balance=100)
    admin = _make_user(email="ent-admin@example.com", role=UserRole.ENTERPRISE_ADMIN)
    bad = UploadFile(filename="payload.exe", file=io.BytesIO(b"MZ\x90\x00"))
    with pytest.raises(HTTPException) as exc:
        await upload_company_playbook(title="Policy", file=bad, ent=ent, admin=admin, db=async_db)
    assert exc.value.status_code == 400
    assert "Unsupported playbook format" in exc.value.detail


async def test_docs_admin_routes_accept_admin_role():
    """Regression: docs.py must pass [UserRole.ADMIN] (list) to require_roles, not UserRole.ADMIN (str)."""
    from fastapi.testclient import TestClient
    from app.api import docs as docs_api
    from app.main import app
    from app.core.security import get_current_user

    admin = _make_user(email="docs-admin@example.com", role=UserRole.ADMIN)
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        # Check all admin-protected routes in docs router resolve role_checker without iterating 'ADMIN'
        for route in docs_api.router.routes:
            for dep in getattr(route, "dependant", None).dependencies if getattr(route, "dependant", None) else []:
                if dep.call and getattr(dep.call, "__name__", "") == "role_checker":
                    res = await dep.call(current_user=admin)
                    assert res.role == UserRole.ADMIN
    finally:
        app.dependency_overrides.clear()


def test_sslcommerz_ipn_rejects_store_passwd_overwrite(monkeypatch):
    import hashlib
    from app.services.sslcommerz import SSLCommerzService

    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", "real_secret_password")
    svc = SSLCommerzService()
    forged_hash = hashlib.md5(b"store_passwd=attacker&tran_id=TX1").hexdigest()
    assert svc.verify_ipn_signature({
        "verify_key": "store_passwd,tran_id",
        "verify_sign": forged_hash,
        "store_passwd": "attacker",
        "tran_id": "TX1",
    }) is False


def test_mcp_readonly_sql_blocks_comma_join_and_system_schemas():
    from app.services.mcp_server import _validate_readonly_sql

    ok_comma, err_comma = _validate_readonly_sql("SELECT * FROM contracts c, users u")
    assert ok_comma is False
    assert "users" in err_comma.lower()

    ok_pg, _ = _validate_readonly_sql("SELECT * FROM pg_catalog.pg_tables")
    assert ok_pg is False

    ok_valid, _ = _validate_readonly_sql("SELECT id, title FROM contracts LIMIT 5")
    assert ok_valid is True


def test_unapproved_enterprise_member_blocked_from_enterprise_contracts():
    from app.api.contract import _is_approved_enterprise_colleague
    from app.models.user import MemberApprovalStatus

    pending_member = _make_user(
        email="pending@corp.bd",
        role=UserRole.ENTERPRISE_MEMBER,
        enterprise_id=10,
        member_approval_status=MemberApprovalStatus.PENDING,
    )
    approved_member = _make_user(
        email="approved@corp.bd",
        role=UserRole.ENTERPRISE_MEMBER,
        enterprise_id=10,
        member_approval_status=MemberApprovalStatus.APPROVED,
    )
    ent_admin = _make_user(
        email="admin@corp.bd",
        role=UserRole.ENTERPRISE_ADMIN,
        enterprise_id=10,
    )

    assert _is_approved_enterprise_colleague(pending_member, 10) is False
    assert _is_approved_enterprise_colleague(approved_member, 10) is True
    assert _is_approved_enterprise_colleague(ent_admin, 10) is True
    assert _is_approved_enterprise_colleague(approved_member, 99) is False



