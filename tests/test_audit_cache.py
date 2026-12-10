"""Tests for SHA-256 content-addressed contract audit cache (`_execute_contract_audit`)."""

import hashlib
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.api import contract as contract_api
from app.core.database import Base
from app.models.playbook import Enterprise
from app.models.user import User, UserRole
from app.models.memo import HITLStatus


@pytest.fixture
async def async_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _fake_upload(file_bytes, filename, user_id, content_type):
        return f"u_{user_id}_{filename}"

    monkeypatch.setattr(contract_api, "_upload_to_supabase", _fake_upload)

    async with session_factory() as session:
        yield session

    await engine.dispose()


def _make_bundle(content: bytes = b"Agreement between A and B. Indemnity clause.", supporting: list | None = None):
    return {
        "ext": ".pdf",
        "filename": "agreement.pdf",
        "file_bytes": content,
        "safe_content_type": "application/pdf",
        "raw_text": content.decode("utf-8"),
        "supporting_docs": supporting or [],
        "document_sha256": hashlib.sha256(content).hexdigest(),
    }


def _fake_agent_output(degraded: bool = False):
    return {
        "engine_version": "3.0.0",
        "llm_degraded": degraded,
        "domain": "COMMERCIAL",
        "domain_name": "Commercial Agreement",
        "party_a": "Party A",
        "party_b": "Party B",
        "executive_summary": "Summary of commercial risks.",
        "risks": [
            {
                "clause_number": "1",
                "clause_title": "Indemnity",
                "severity": "HIGH",
                "flagged_text": "Indemnity clause.",
                "violated_law": "Contract Act 1872 s.124",
                "explanation": "Uncapped liability.",
                "recommendation": "Cap liability.",
            }
        ],
        "missing_provisions": [],
        "stamp_duty_advisory": "BDT 300",
        "deal_metadata": {},
        "executive_decision": {"bottom_line": "Negotiate cap."},
        "total_parsed_clauses": 1,
        "verified_citations_count": 1,
    }


async def test_audit_cache_hit_and_composite_key_isolation(async_db: AsyncSession, monkeypatch):
    u1 = User(
        full_name="User 1", email="u1@cache.bd", phone="01740000001",
        hashed_password="x", role=UserRole.GENERAL, is_active=True, is_verified=True,
    )
    u2 = User(
        full_name="User 2", email="u2@cache.bd", phone="01740000002",
        hashed_password="x", role=UserRole.GENERAL, is_active=True, is_verified=True,
    )
    async_db.add_all([u1, u2])
    await async_db.commit()
    await async_db.refresh(u1)
    await async_db.refresh(u2)

    calls = 0

    async def _fake_analyze(**kwargs):
        nonlocal calls
        calls += 1
        return _fake_agent_output(degraded=False)

    monkeypatch.setattr(contract_api, "analyze_contract_risk_async", _fake_analyze)

    bundle = _make_bundle()

    # 1. First audit for u1 -> cache miss (calls = 1)
    res1 = await contract_api._execute_contract_audit(
        db=async_db, current_user=u1, bundle=bundle,
        title="NDA", audited_for="CLIENT", language="en", deal_preferences=None,
    )
    assert calls == 1
    assert res1.audit_metadata["cache_hit"] is False

    # 2. Second identical audit for u1 -> cache hit (calls stays 1!)
    res2 = await contract_api._execute_contract_audit(
        db=async_db, current_user=u1, bundle=bundle,
        title="NDA Copy", audited_for="CLIENT", language="en", deal_preferences=None,
    )
    assert calls == 1
    assert res2.audit_metadata["cache_hit"] is True
    assert res2.audit_metadata["cached_from_memo_id"] == res1.memo_id
    assert res2.hitl_status == HITLStatus.NOT_REQUESTED
    assert res2.contract_id != res1.contract_id

    # 3. Different perspective (COUNTERPARTY) -> cache miss (calls = 2)
    res_cp = await contract_api._execute_contract_audit(
        db=async_db, current_user=u1, bundle=bundle,
        title="NDA CP", audited_for="COUNTERPARTY", language="en", deal_preferences=None,
    )
    assert calls == 2
    assert res_cp.audit_metadata["cache_hit"] is False

    # 4. Different deal_preferences -> cache miss (calls = 3)
    res_pref = await contract_api._execute_contract_audit(
        db=async_db, current_user=u1, bundle=bundle,
        title="NDA Pref", audited_for="CLIENT", language="en", deal_preferences='{"payment_days": 30}',
    )
    assert calls == 3
    assert res_pref.audit_metadata["cache_hit"] is False

    # 5. Different supporting_docs -> cache miss (calls = 4)
    bundle_sup = _make_bundle(supporting=[{"filename": "annex.pdf", "text": "Side letter text"}])
    res_sup = await contract_api._execute_contract_audit(
        db=async_db, current_user=u1, bundle=bundle_sup,
        title="NDA Sup", audited_for="CLIENT", language="en", deal_preferences=None,
    )
    assert calls == 4
    assert res_sup.audit_metadata["cache_hit"] is False

    # 6. Different user_id (u2) with exact same file -> must NOT hit u1's cache (calls = 5)
    res_u2 = await contract_api._execute_contract_audit(
        db=async_db, current_user=u2, bundle=bundle,
        title="NDA U2", audited_for="CLIENT", language="en", deal_preferences=None,
    )
    assert calls == 5
    assert res_u2.audit_metadata["cache_hit"] is False


async def test_audit_cache_enterprise_shared_and_skips_degraded(async_db: AsyncSession, monkeypatch):
    ent = Enterprise(name="Acme BD Ltd", referral_code="ACME-001")
    async_db.add(ent)
    await async_db.flush()

    m1 = User(
        full_name="Member 1", email="m1@acme.bd", phone="01740000011",
        hashed_password="x", role=UserRole.ENTERPRISE_MEMBER, enterprise_id=ent.id,
        is_active=True, is_verified=True,
    )
    m2 = User(
        full_name="Member 2", email="m2@acme.bd", phone="01740000012",
        hashed_password="x", role=UserRole.ENTERPRISE_MEMBER, enterprise_id=ent.id,
        is_active=True, is_verified=True,
    )
    async_db.add_all([m1, m2])
    await async_db.commit()
    await async_db.refresh(m1)
    await async_db.refresh(m2)

    degraded_flag = True
    calls = 0

    async def _fake_analyze(**kwargs):
        nonlocal calls
        calls += 1
        return _fake_agent_output(degraded=degraded_flag)

    monkeypatch.setattr(contract_api, "analyze_contract_risk_async", _fake_analyze)
    bundle = _make_bundle(b"Enterprise MSA between Acme and Supplier.")

    # 1. Degraded run -> must NOT be served from cache
    r1 = await contract_api._execute_contract_audit(
        db=async_db, current_user=m1, bundle=bundle,
        title="MSA", audited_for="CLIENT", language="en", deal_preferences=None,
    )
    assert calls == 1
    assert r1.audit_metadata["llm_degraded"] is True

    # 2. m2 runs same file while degraded=False -> must re-run (not reuse degraded r1!)
    degraded_flag = False
    r2 = await contract_api._execute_contract_audit(
        db=async_db, current_user=m2, bundle=bundle,
        title="MSA", audited_for="CLIENT", language="en", deal_preferences=None,
    )
    assert calls == 2
    assert r2.audit_metadata["cache_hit"] is False

    # 3. m1 runs same file again -> now hits m2's non-degraded enterprise cache! (calls stays 2)
    r3 = await contract_api._execute_contract_audit(
        db=async_db, current_user=m1, bundle=bundle,
        title="MSA", audited_for="CLIENT", language="en", deal_preferences=None,
    )
    assert calls == 2
    assert r3.audit_metadata["cache_hit"] is True
    assert r3.audit_metadata["cached_from_memo_id"] == r2.memo_id
