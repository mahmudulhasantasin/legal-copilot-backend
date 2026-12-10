"""
End-to-end tests for the HITL Lawyer Verification workflow:
  - Client request-verification -> Lawyer offer queue
  - Offer decline rotation + broadcast queue fallback
  - Lawyer access via real JWT auth (get_current_user with selectinload) to:
      * GET /api/contracts/{id} (Review & Seal / View Sealed Report)
      * GET /api/contracts/{id}/download (Original contract download)
      * GET /api/contracts/{id}/download-redline (Redline DOCX)
  - Lawyer AI Research (CONTRACT_REVIEW chat session + _prepare_chat_turn context)
  - Lawyer edit clauses + 1-click digital seal submit (no MissingGreenlet, recalculated metrics)
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.core.database import Base, get_db
from app.core.security import build_token_payload, create_access_token
from app.main import app
from app.models.lawyer import LawyerAvailability, LawyerProfile, LawyerStatus
from app.models.memo import Contract, ContractMemo, HITLStatus, RiskLevel
from app.models.user import User, UserRole
from app.api import contract as contract_api
from app.api import chat as chat_api
from app.api import lawyer as lawyer_api
from app.services import lawyer_assignment as la


@pytest.fixture
async def db_session(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db

    async def _noop_email(*args, **kwargs):
        return None

    monkeypatch.setattr(la, "send_lawyer_offer_email", _noop_email)
    monkeypatch.setattr(lawyer_api, "send_client_lawyer_assigned_email", _noop_email)
    monkeypatch.setattr(lawyer_api, "send_client_verification_complete_email", _noop_email)

    fake_bucket = MagicMock()
    fake_bucket.create_signed_url.return_value = {"signedURL": "https://storage.example.com/signed/contract.pdf"}
    fake_supa = MagicMock()
    fake_supa.storage.from_.return_value = fake_bucket
    monkeypatch.setattr(contract_api, "get_supabase", lambda: fake_supa)

    async with session_factory() as session:
        yield session

    app.dependency_overrides.clear()
    await engine.dispose()


async def _create_user_and_token(
    db: AsyncSession,
    *,
    email: str,
    name: str,
    phone: str,
    role: UserRole,
    credits: int = 0,
    make_lawyer: bool = False,
    experience_years: int = 5,
) -> tuple[User, Optional[LawyerProfile], str]:
    user = User(
        full_name=name,
        email=email,
        phone=phone,
        hashed_password="x",
        role=role,
        is_active=True,
        is_verified=True,
        credit_balance=credits,
    )
    db.add(user)
    await db.flush()

    lp = None
    if make_lawyer:
        lp = LawyerProfile(
            user_id=user.id,
            bar_council_id=f"SC-{user.id}",
            status=LawyerStatus.APPROVED,
            availability=LawyerAvailability.AVAILABLE,
            experience_years=experience_years,
            rating_average=4.9,
        )
        db.add(lp)
        await db.flush()

    await db.commit()
    token = create_access_token(build_token_payload(user))
    return user, lp, token


async def test_hitl_lawyer_full_review_edit_ai_research_and_archive_flow(db_session: AsyncSession):
    client, _, client_token = await _create_user_and_token(
        db_session, email="client@test.bd", name="Client User", phone="01710000001", role=UserRole.GENERAL, credits=5000
    )
    l1_user, l1_prof, l1_token = await _create_user_and_token(
        db_session, email="l1@test.bd", name="Adv. One", phone="01710000002", role=UserRole.LAWYER, make_lawyer=True, experience_years=8
    )
    l2_user, l2_prof, l2_token = await _create_user_and_token(
        db_session, email="l2@test.bd", name="Adv. Two", phone="01710000003", role=UserRole.LAWYER, make_lawyer=True, experience_years=6
    )
    l3_user, l3_prof, l3_token = await _create_user_and_token(
        db_session, email="l3@test.bd", name="Adv. Three", phone="01710000004", role=UserRole.LAWYER, make_lawyer=True, experience_years=4
    )

    contract = Contract(
        user_id=client.id,
        title="Service Agreement BD",
        original_filename="service_agreement.pdf",
        file_path="u_1_service_agreement.pdf",
        file_size_mb=1.2,
        file_mime_type="application/pdf",
    )
    db_session.add(contract)
    await db_session.flush()

    memo = ContractMemo(
        contract_id=contract.id,
        overall_risk=RiskLevel.HIGH,
        risk_score=70,
        executive_summary="High indemnity and non-compete risk under Contract Act 1872.",
        clauses_analysis=[
            {
                "clause_number": "Clause 1",
                "clause_title": "Indemnity",
                "risk_level": "HIGH",
                "original_text": "Vendor indemnifies client without cap.",
                "statute_reference": "Contract Act 1872 s.124",
                "legal_explanation": "Uncapped indemnity exposure.",
                "proposed_safe_redline": "Cap indemnity at total fees paid.",
                "is_compliant": False,
                "statutory_status": "COMMERCIAL_ISSUE",
            },
            {
                "clause_number": "Clause 2",
                "clause_title": "Governing Law",
                "risk_level": "LOW",
                "original_text": "Governed by laws of Bangladesh.",
                "statute_reference": "Bangladesh Law",
                "legal_explanation": "Standard clause.",
                "proposed_safe_redline": "",
                "is_compliant": True,
                "statutory_status": "FULLY_COMPLIANT",
            },
        ],
        high_risk_count=1,
        moderate_risk_count=0,
        compliant_count=1,
        audit_metadata={"language": "en", "source_pages": [{"page": 1, "text": "Vendor indemnifies client without cap."}]},
        stamp_duty_advisory="Non-judicial stamp of BDT 300 required.",
    )
    db_session.add(memo)
    await db_session.commit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        # 1. Client requests lawyer verification
        req_res = await ac.post(
            f"/api/contracts/{contract.id}/request-verification",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert req_res.status_code == 200, req_res.text
        req_data = req_res.json()
        memo_id = req_data["memo_id"]
        first_lawyer_id = req_data["assigned_lawyer_id"]
        assert first_lawyer_id in {l1_prof.id, l2_prof.id, l3_prof.id}

        token_by_id = {l1_prof.id: l1_token, l2_prof.id: l2_token, l3_prof.id: l3_token}
        remaining_ids = [lid for lid in (l1_prof.id, l2_prof.id, l3_prof.id) if lid != first_lawyer_id]

        # 2. First lawyer sees queue and declines -> rotates to next lawyer
        q1 = await ac.get("/api/lawyer/queue", headers={"Authorization": f"Bearer {token_by_id[first_lawyer_id]}"})
        assert q1.status_code == 200
        assert len(q1.json()) == 1

        dec1 = await ac.post(
            f"/api/lawyer/queue/{memo_id}/decline",
            json={"reason": "Conflict of interest"},
            headers={"Authorization": f"Bearer {token_by_id[first_lawyer_id]}"},
        )
        assert dec1.status_code == 200, dec1.text
        assert dec1.json()["reassigned"] is True

        # Find who got offered next
        next_lawyer_id = None
        for lid in remaining_ids:
            q = await ac.get("/api/lawyer/queue", headers={"Authorization": f"Bearer {token_by_id[lid]}"})
            assert q.status_code == 200
            if len(q.json()) == 1:
                next_lawyer_id = lid
                break
        assert next_lawyer_id is not None

        # 3. Offered lawyer opens Review detail & downloads original contract + redline BEFORE accepting
        det_offered = await ac.get(
            f"/api/contracts/{contract.id}",
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert det_offered.status_code == 200, det_offered.text
        assert len(det_offered.json()["source_pages"]) == 1

        # 4. Offered lawyer accepts offer
        acc = await ac.post(
            f"/api/lawyer/queue/{memo_id}/accept",
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert acc.status_code == 200, acc.text

        # 5. Active lawyer opens Review & Seal (/lawyer/review/[id]), Original File, Redline DOCX
        active_list = await ac.get("/api/lawyer/active", headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"})
        assert active_list.status_code == 200
        assert len(active_list.json()) == 1

        detail_res = await ac.get(
            f"/api/contracts/{contract.id}",
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert detail_res.status_code == 200, detail_res.text

        orig_res = await ac.get(
            f"/api/contracts/{contract.id}/download?original=true",
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert orig_res.status_code == 200, orig_res.text
        assert "signed" in orig_res.json()["download_url"]

        docx_res = await ac.get(
            f"/api/contracts/{contract.id}/download-redline",
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert docx_res.status_code == 200, docx_res.text
        assert docx_res.content[:2] == b"PK"  # valid DOCX zip header

        # 6. AI Research: start chat-session (even >3 times reuses cleanly) + verify _prepare_chat_turn context
        for i in range(4):
            chat_start = await ac.post(
                f"/api/lawyer/active/{memo_id}/chat-session",
                headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
            )
            assert chat_start.status_code == 200, chat_start.text
        session_id = chat_start.json()["session_id"]

        # Verify _prepare_chat_turn loads lawyer_profile and populates contract_context
        from sqlalchemy.orm import selectinload
        from sqlalchemy import select
        lawyer_user_obj = await db_session.scalar(
            select(User)
            .options(selectinload(User.lawyer_profile))
            .where(User.id == (await db_session.get(LawyerProfile, next_lawyer_id)).user_id)
        )
        turn_prep = await chat_api._prepare_chat_turn(
            chat_api.QueryRequest(session_id=session_id, query="What is the indemnity risk?", contract_id=contract.id),
            lawyer_user_obj,
            db_session,
        )
        assert "Vendor indemnifies client without cap" in turn_prep["initial_state"]["contract_context"]
        assert "Non-judicial stamp of BDT 300 required" in turn_prep["initial_state"]["contract_context"]

        # 7. Lawyer edits clauses (flips Clause 1 -> LOW, Clause 2 -> HIGH) and submits 1-click digital seal (empty signed_pdf_url)
        edited_clauses = [
            {
                "clause_number": "Clause 1",
                "clause_title": "Indemnity",
                "risk_level": "LOW",
                "original_text": "Vendor indemnifies client without cap.",
                "legal_explanation": "Reviewed and acceptable after side letter.",
                "proposed_safe_redline": "Cap confirmed.",
                "is_compliant": True,
                "statutory_status": "FULLY_COMPLIANT",
            },
            {
                "clause_number": "Clause 2",
                "clause_title": "Governing Law",
                "risk_level": "HIGH",
                "original_text": "Governed by laws of Bangladesh.",
                "legal_explanation": "Jurisdiction court city missing.",
                "proposed_safe_redline": "Courts at Dhaka shall have exclusive jurisdiction.",
                "is_compliant": False,
                "statutory_status": "COMMERCIAL_ISSUE",
            },
        ]
        sub_res = await ac.post(
            f"/api/lawyer/active/{memo_id}/submit",
            json={
                "updated_clauses": edited_clauses,
                "lawyer_notes": "Checked full agreement; Dhaka jurisdiction required.",
                "notes": "Checked full agreement; Dhaka jurisdiction required.",
                "signature_url": "digital_seal_test",
                "signed_pdf_url": "",
            },
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert sub_res.status_code == 200, sub_res.text
        assert sub_res.json()["earned_bdt"] > 0

        # 8. Archive: View Sealed Report (GET /api/contracts/{id}), Completed Archive, and Redline DOCX
        comp_res = await ac.get("/api/lawyer/completed", headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"})
        assert comp_res.status_code == 200, comp_res.text
        assert len(comp_res.json()) == 1
        assert comp_res.json()[0]["lawyer_notes"] == "Checked full agreement; Dhaka jurisdiction required."

        sealed_detail = await ac.get(
            f"/api/contracts/{contract.id}",
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert sealed_detail.status_code == 200, sealed_detail.text
        sd = sealed_detail.json()
        assert sd["hitl_status"] == "COMPLETED"
        assert sd["lawyer_notes"] == "Checked full agreement; Dhaka jurisdiction required."
        assert sd["counts"]["high_risk"] == 1
        assert sd["counts"]["compliant"] == 1

        sealed_docx = await ac.get(
            f"/api/contracts/{contract.id}/download-redline",
            headers={"Authorization": f"Bearer {token_by_id[next_lawyer_id]}"},
        )
        assert sealed_docx.status_code == 200
        assert sealed_docx.content[:2] == b"PK"


async def test_hitl_broadcast_queue_after_all_ranked_decline(db_session: AsyncSession):
    client, _, client_token = await _create_user_and_token(
        db_session, email="bc_client@test.bd", name="BC Client", phone="01720000001", role=UserRole.GENERAL, credits=5000
    )
    _, l1_prof, l1_token = await _create_user_and_token(
        db_session, email="bc_l1@test.bd", name="BC Adv 1", phone="01720000002", role=UserRole.LAWYER, make_lawyer=True, experience_years=7
    )
    _, l2_prof, l2_token = await _create_user_and_token(
        db_session, email="bc_l2@test.bd", name="BC Adv 2", phone="01720000003", role=UserRole.LAWYER, make_lawyer=True, experience_years=2
    )

    contract = Contract(
        user_id=client.id,
        title="Broadcast NDA",
        original_filename="nda.pdf",
        file_path="u_bc_nda.pdf",
    )
    db_session.add(contract)
    await db_session.flush()

    # Only l1 is initially ranked (e.g. l2 has fewer years); once l1 declines, memo moves to QUEUED_FOR_LAWYER
    memo = ContractMemo(
        contract_id=contract.id,
        overall_risk=RiskLevel.MODERATE,
        risk_score=45,
        executive_summary="Moderate NDA risk.",
        clauses_analysis=[],
        hitl_status=HITLStatus.OFFERED,
        hitl_current_offer_id=l1_prof.id,
        hitl_offer_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
        hitl_global_deadline=datetime.now(timezone.utc) + timedelta(hours=72),
        hitl_ranked_lawyers=[
            {"lawyer_id": l1_prof.id, "score": 0.9, "status": "ACTIVE", "offered_at": None, "expires_at": None}
        ],
    )
    db_session.add(memo)
    await db_session.commit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        dec = await ac.post(
            f"/api/lawyer/queue/{memo.id}/decline",
            json={"reason": "Busy"},
            headers={"Authorization": f"Bearer {l1_token}"},
        )
        assert dec.status_code == 200
        assert dec.json()["reassigned"] is False

        # l1 who declined must NOT see the broadcast task; l2 MUST see it
        q1 = await ac.get("/api/lawyer/queue", headers={"Authorization": f"Bearer {l1_token}"})
        assert q1.status_code == 200
        assert q1.json() == []

        q2 = await ac.get("/api/lawyer/queue", headers={"Authorization": f"Bearer {l2_token}"})
        assert q2.status_code == 200
        assert len(q2.json()) == 1
        assert q2.json()[0]["memo_id"] == memo.id

        # l2 accepts from broadcast queue
        acc = await ac.post(
            f"/api/lawyer/queue/{memo.id}/accept",
            headers={"Authorization": f"Bearer {l2_token}"},
        )
        assert acc.status_code == 200, acc.text
