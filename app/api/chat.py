import asyncio
import json
import logging
import re
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, desc, func
from sqlalchemy.ext.asyncio import AsyncSession
from langchain_core.messages import HumanMessage, AIMessage

from app.config import settings
from app.core.database import get_db
from app.core.security import get_current_user, check_and_deduct_credits, detect_language
from app.core.tier_limits import (
    get_tier_key, 
    get_session_limit, 
    get_max_active_sessions,
    get_monthly_chat_cap,
    should_generate_summary,
    is_unlimited_demo_user,
)
from app.models.user import User, UserRole, CreditTxType
from app.models.chat import ChatSession, ChatMessage, ChatMode
from app.models.lawyer import LawyerProfile
from app.models.memo import ContractMemo, Contract, HITLStatus
from app.agents.qa_graph import qa_graph, should_auto_switch_to_saudi
from app.services.llm_provider import get_llm
from app.services.verifier import verifier 
from app.services.metrics import track_event, timed_event
from app.core.rate_limit import check_rate_limit
from app.core.uploads import read_upload_limited
from app.services.voice import synthesize_speech, transcribe_audio
from app.services.ingestion import sanitize_pii

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["Legal Chat"])

# ──────────────────────────────────────────────────────────
# SCHEMAS
# ──────────────────────────────────────────────────────────

class CitedSectionDetail(BaseModel):
    act: str
    section_number: str
    title: Optional[str] = "Statutory Provision"
    provision_summary: Optional[str] = ""
    relevance: Optional[str] = ""

class CitedCaseDetail(BaseModel):
    case_name: str
    ruling: Optional[str] = ""
    relevance: Optional[str] = ""

class StructuredLegalResponse(BaseModel):
    detailed_answer: str
    cited_sections: List[CitedSectionDetail] = Field(default_factory=list)
    cited_cases: List[CitedCaseDetail] = Field(default_factory=list) 
    suggested_next_steps: List[str] = Field(default_factory=list)
    suggested_follow_ups: List[str] = Field(default_factory=list)
    needs_clarification: bool = False 

class CreateSessionRequest(BaseModel):
    mode: str = Field(default="GENERAL", description="GENERAL, LAWYER_RESEARCH, or USER_CONTRACT")
    title: Optional[str] = None
    contract_id: Optional[int] = None
    jurisdiction: str = Field(default="bd", description="Jurisdiction pack code: 'bd' (Bangladesh) or 'sa' (Saudi Arabia Phase 1)")

class RenameSessionRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)

class QueryRequest(BaseModel):
    session_id: int
    query: str = Field(..., min_length=2, max_length=2000)

class ChatResponse(BaseModel):
    session_id: int
    user_query: str
    response: StructuredLegalResponse
    credits_remaining: int
    credits_source: str
    language_detected: str

# ──────────────────────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────────────────────

# ✅ FIX: Made async to support the new MCP-based verifier
async def _format_agent_output(
    structured_response: dict,
    raw_answer: str,
    retrieved_docs: list,
    jurisdiction: str = "bd",
) -> StructuredLegalResponse:
    """
    Takes the LLM's JSON output, strictly verifies citations against retrieved docs,
    and returns a safe StructuredLegalResponse.
    """
    if not structured_response:
        return StructuredLegalResponse(
            detailed_answer=raw_answer,
            cited_sections=[],
            cited_cases=[],
            suggested_next_steps=[],
            suggested_follow_ups=[],
            needs_clarification=False
        )

    answer_text = structured_response.get("detailed_answer") or raw_answer
    needs_clarification = structured_response.get("needs_clarification", False)
    next_steps = structured_response.get("suggested_next_steps", [])
    follow_ups = structured_response.get("suggested_follow_ups", [])
    raw_sections = structured_response.get("cited_sections", [])
    raw_cases = structured_response.get("cited_cases", [])

    # 1. STRICT VERIFICATION: BD uses anti-repeal + MCP; SA verifies locally against retrieved Saudi docs
    verification = await verifier.verify_structured_response(
        structured_response, retrieved_docs, jurisdiction=jurisdiction
    )
    
    # 2. Filter Sections
    final_sections = []
    verified_sec_map = { f"{v.get('act','')}_{v.get('section','')}".lower(): v.get('valid') for v in verification.get("verified_sections", []) }
    
    for s in raw_sections:
        key = f"{s.get('act','')}_{s.get('section','')}".lower()
        if verified_sec_map.get(key, False):
            final_sections.append(CitedSectionDetail(
                act=re.sub(r"\s*\(as amended by [^)]+\)", "", str(s.get("act", "")), flags=re.IGNORECASE).strip(),
                section_number=re.sub(r"\s*\([^)]{5,}\)", "", str(s.get("section", ""))).strip(),
                title=s.get("title", "Statutory Provision"),
                provision_summary=s.get("provision_summary", ""),
                relevance=s.get("relevance", "Primary statutory grounding.")
            ))
    
    # 3. Filter Cases (Bypass strict verifier for Live Web Results/URLs)
    final_cases = []
    verified_case_map = { c.get('case_name','').lower(): c.get('valid') for c in verification.get("verified_cases", []) }
    
    for c in raw_cases:
        case_name = c.get("case_name", "")
        ruling = c.get("ruling", "")
        
        # ✅ FIX: If it's a live web result (contains http), we bypass strict verifier
        has_url = "http" in ruling.lower() or "http" in case_name.lower()
        is_verified = verified_case_map.get(case_name.lower(), False)
        
        if is_verified or has_url:
            final_cases.append(CitedCaseDetail(
                case_name=case_name,
                ruling=ruling,
                relevance=c.get("relevance", "Relevant judicial precedent.")
            ))

    return StructuredLegalResponse(
        detailed_answer=answer_text,
        cited_sections=final_sections,
        cited_cases=final_cases,
        suggested_next_steps=next_steps,
        suggested_follow_ups=follow_ups,
        needs_clarification=needs_clarification
    )


async def _generate_rolling_summary(db: AsyncSession, session: ChatSession):
    """Generates a summary of the conversation so far if it exceeds 10 messages."""
    if session.message_count < 10 or session.rolling_summary:
        return

    stmt = select(ChatMessage).where(ChatMessage.session_id == session.id).order_by(ChatMessage.created_at.asc())
    messages = (await db.execute(stmt)).scalars().all()
    
    history_text = "\n".join([f"{m.role.capitalize()}: {m.content}" for m in messages])
    
    prompt = f"""Summarize the following legal consultation in 3-4 concise sentences. 
Focus on the core legal issue, the statutes discussed, and the final advice given.
DO NOT include greetings or filler.

Transcript:
{history_text}
"""
    try:
        llm = get_llm()
        response = await llm.ainvoke(prompt)
        session.rolling_summary = response.content.strip()
        session.last_summarized_at = datetime.now(timezone.utc)
        session.summarized_up_to_message_id = messages[-1].id
        await db.commit()
        logger.info(f"[Chat] Generated rolling summary for session {session.id}")
    except Exception as e:
        logger.error(f"[Chat] Failed to generate summary: {e}")


# ──────────────────────────────────────────────────────────
# ENDPOINTS: SESSIONS
# ──────────────────────────────────────────────────────────

@router.post("/sessions", response_model=dict)
async def create_session(
    payload: CreateSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    valid_modes = [ChatMode.GENERAL.value, ChatMode.LAWYER_RESEARCH.value, ChatMode.USER_CONTRACT.value]
    if payload.mode not in valid_modes:
        raise HTTPException(400, f"Invalid mode. Use {', '.join(valid_modes)}.")

    jurisdiction = (payload.jurisdiction or "bd").strip().lower()
    if jurisdiction not in ("bd", "sa"):
        raise HTTPException(400, "Invalid jurisdiction. Use 'bd' or 'sa'.")
    
    if payload.mode == ChatMode.LAWYER_RESEARCH.value and current_user.role != UserRole.LAWYER:
        raise HTTPException(403, "Only lawyers can use LAWYER_RESEARCH mode.")

    if payload.mode == ChatMode.USER_CONTRACT.value and not payload.contract_id:
        raise HTTPException(400, "contract_id is required for USER_CONTRACT mode.")

    max_sessions = get_max_active_sessions(current_user)
    if max_sessions != -1:
        now = datetime.now(timezone.utc)
        first_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        active_count = (await db.execute(
            select(func.count(ChatSession.id)).where(
                ChatSession.user_id == current_user.id,
                ChatSession.created_at >= first_of_month,
                ChatSession.session_mode != ChatMode.CONTRACT_REVIEW.value
            )
        )).scalar_one()
        
        if active_count >= max_sessions:
            raise HTTPException(
                status_code=403,
                detail=f"You have reached your monthly limit of {max_sessions} sessions. Closing or deleting chats does not restore this quota. Quota resets on the 1st of next month."
            )

    scoped_contract_id = None
    if payload.mode == ChatMode.USER_CONTRACT.value:
        contract = await db.scalar(select(Contract).where(Contract.id == payload.contract_id, Contract.user_id == current_user.id))
        if not contract:
            raise HTTPException(404, "Contract not found or you don't have access.")
        scoped_contract_id = contract.id

    session = ChatSession(
        user_id=current_user.id,
        title=payload.title or ("Saudi Legal Query" if jurisdiction == "sa" else "Contract Chat"),
        session_mode=payload.mode,
        jurisdiction=jurisdiction,
        scoped_contract_id=scoped_contract_id,
        tier_at_creation=get_tier_key(current_user),
        session_limit=get_session_limit(current_user),
        auto_close_at=datetime.now(timezone.utc) + timedelta(days=7)
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)

    return {
        "session_id": session.id,
        "mode": session.session_mode,
        "jurisdiction": session.jurisdiction,
        "message_limit": get_session_limit(current_user) if is_unlimited_demo_user(current_user) else session.session_limit,
        "title": session.title
    }


@router.get("/sessions", response_model=List[dict])
async def list_sessions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(ChatSession)
        .where(
            ChatSession.user_id == current_user.id,
            ChatSession.is_closed == False,
            ChatSession.session_mode != ChatMode.CONTRACT_REVIEW.value
        )
        .order_by(desc(ChatSession.updated_at))
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "session_id": s.id,
            "title": s.title,
            "mode": s.session_mode,
            "jurisdiction": getattr(s, "jurisdiction", "bd") or "bd",
            "message_count": s.message_count,
            "message_limit": get_session_limit(current_user) if is_unlimited_demo_user(current_user) else s.session_limit,
            "created_at": s.created_at,
            "updated_at": s.updated_at,
        }
        for s in rows
    ]


@router.get("/sessions/{session_id}", response_model=dict)
async def get_session_history(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id
        )
    )
    if not session:
        raise HTTPException(404, "Session not found.")

    msg_stmt = select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at.asc())
    messages = (await db.execute(msg_stmt)).scalars().all()

    return {
        "session_id": session.id,
        "mode": session.session_mode,
        "jurisdiction": getattr(session, "jurisdiction", "bd") or "bd",
        "message_count": session.message_count,
        "message_limit": get_session_limit(current_user) if is_unlimited_demo_user(current_user) else session.session_limit,
        "messages": [
            {
                "role": m.role,
                "content": m.content,
                "citations": m.citations,
                "cited_cases": m.cited_cases,                   
                "suggested_next_steps": m.suggested_next_steps, 
                "suggested_follow_ups": getattr(m, "suggested_follow_ups", None) or [],
                "needs_clarification": m.needs_clarification,   
                "created_at": m.created_at
            }
            for m in messages
        ]
    }


@router.patch("/sessions/{session_id}")
async def rename_session(
    session_id: int,
    payload: RenameSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
            ChatSession.is_closed == False,
        )
    )
    if not session:
        raise HTTPException(404, "Session not found.")

    session.title = payload.title.strip()
    await db.commit()
    return {"session_id": session.id, "title": session.title}


@router.post("/sessions/{session_id}/close")
async def close_session(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id
        )
    )
    if not session:
        raise HTTPException(404, "Not found.")
    
    session.is_closed = True
    await db.commit()
    return {"status": "success"}


# ──────────────────────────────────────────────────────────
def _lookup_statute_sync(act_name: str, section_number: str) -> Dict[str, Any]:
    """
    Fetches the full verbatim statutory provision from Qdrant Cloud for popup inspection.
    Reuses act alias resolution + section variant normalization (0 credit cost).
    """
    from qdrant_client import models
    from app.services.legal_normalizer import (
        resolve_act_robust,
        get_section_variants,
        normalize_section,
    )
    from app.services.vector_store import vector_manager

    clean_act = (act_name or "").strip()
    clean_sec = (section_number or "").strip()
    act_stored = resolve_act_robust(clean_act) if clean_act else None

    sec_variants = get_section_variants(clean_sec)
    norm_sec = normalize_section(clean_sec)
    if norm_sec and norm_sec not in sec_variants:
        sec_variants.append(norm_sec)

    base_sec = re.split(r"[(\-\s]", norm_sec)[0].strip() if norm_sec else ""
    if base_sec:
        for v in get_section_variants(base_sec):
            if v not in sec_variants:
                sec_variants.append(v)

    if not sec_variants and clean_sec:
        sec_variants = [clean_sec]

    def _collect_points(points, require_act_match: bool) -> Dict[str, Any]:
        chunks: List[str] = []
        seen_texts = set()
        resolved_act = ""
        resolved_sec = ""
        resolved_title = ""
        resolved_url = ""

        act_tokens = [
            t for t in re.findall(r"[\w\u0980-\u09FF]{3,}", clean_act.lower())
            if t not in ("the", "act", "ordinance", "code", "rules", "bangladesh")
        ]

        for pt in points:
            payload = getattr(pt, "payload", None) or {}
            metadata = payload.get("metadata", {}) or {}
            pt_act = str(metadata.get("act") or payload.get("act") or "").strip()

            if require_act_match and clean_act:
                low_pt_act = pt_act.lower()
                if clean_act.lower() not in low_pt_act and low_pt_act not in clean_act.lower():
                    if act_tokens and not any(tok in low_pt_act for tok in act_tokens):
                        continue

            text_val = str(payload.get("text") or payload.get("content") or "").strip()
            if not text_val or text_val in seen_texts:
                continue

            seen_texts.add(text_val)
            chunks.append(text_val)
            if not resolved_act:
                resolved_act = pt_act
            if not resolved_sec:
                resolved_sec = str(metadata.get("section") or payload.get("section") or "").strip()
            if not resolved_title:
                resolved_title = str(metadata.get("title") or payload.get("title") or "").strip()
            if not resolved_url:
                resolved_url = str(
                    metadata.get("url")
                    or metadata.get("bdlaws_url")
                    or payload.get("url")
                    or ""
                ).strip()

        if not chunks:
            return {"found": False}

        return {
            "found": True,
            "act": resolved_act or clean_act or "Bangladesh Statute",
            "section": resolved_sec or clean_sec,
            "title": resolved_title or "Statutory Provision",
            "verbatim_text": "\n\n".join(chunks),
            "bdlaws_url": resolved_url or "http://bdlaws.minlaw.gov.bd/laws-of-bangladesh.html",
            "status": "Verified against Bangladesh Statutory Gazette",
        }

    try:
        client = vector_manager.client

        if sec_variants:
            must_conditions = [
                models.FieldCondition(
                    key="metadata.section_norm",
                    match=models.MatchAny(any=sec_variants),
                )
            ]
            if act_stored:
                must_conditions.insert(
                    0,
                    models.FieldCondition(
                        key="metadata.act_norm",
                        match=models.MatchValue(value=act_stored),
                    ),
                )

            points, _ = client.scroll(
                collection_name=settings.QDRANT_COLLECTION_NAME,
                scroll_filter=models.Filter(must=must_conditions),
                limit=10,
                with_payload=True,
                with_vectors=False,
            )
            matched = _collect_points(points, require_act_match=not bool(act_stored))
            if matched.get("found"):
                return matched

            # Fallback: section-only scroll across all acts when strict alias misses
            if act_stored:
                fallback_points, _ = client.scroll(
                    collection_name=settings.QDRANT_COLLECTION_NAME,
                    scroll_filter=models.Filter(
                        must=[
                            models.FieldCondition(
                                key="metadata.section_norm",
                                match=models.MatchAny(any=sec_variants),
                            )
                        ]
                    ),
                    limit=15,
                    with_payload=True,
                    with_vectors=False,
                )
                matched = _collect_points(fallback_points, require_act_match=True)
                if matched.get("found"):
                    return matched

        # Final fallback: semantic similarity lookup constrained to the requested section
        search_query = f"{clean_act} {clean_sec}".strip()
        if search_query:
            hits = vector_manager.similarity_search(search_query, limit=6)
            for hit in hits:
                hit_sec = normalize_section(str(hit.get("section") or ""))
                hit_act = str(hit.get("act") or "").lower()
                if base_sec and base_sec not in hit_sec:
                    continue
                if clean_act and (not act_stored or act_stored.lower() not in hit_act):
                    tokens = [t for t in re.findall(r"[\w\u0980-\u09FF]{3,}", clean_act.lower())]
                    if tokens and not any(tok in hit_act for tok in tokens):
                        continue
                verbatim = str(hit.get("text") or hit.get("content") or "").strip()
                if verbatim:
                    return {
                        "found": True,
                        "act": hit.get("act") or clean_act,
                        "section": hit.get("section") or clean_sec,
                        "title": hit.get("title") or "Statutory Provision",
                        "verbatim_text": verbatim,
                        "bdlaws_url": "http://bdlaws.minlaw.gov.bd/laws-of-bangladesh.html",
                        "status": "Verified against Bangladesh Statutory Gazette",
                    }
    except Exception as exc:
        logger.warning(f"[Chat Statute Lookup] Qdrant lookup failed: {exc}")

    return {
        "found": False,
        "act": clean_act,
        "section": clean_sec,
        "title": "Statutory Provision",
        "verbatim_text": "",
        "bdlaws_url": "http://bdlaws.minlaw.gov.bd/laws-of-bangladesh.html",
        "status": "Summary Only",
    }


@router.get("/statute-lookup", response_model=dict)
async def lookup_statute_section(
    section: str = Query(..., min_length=1, max_length=100),
    act: str = Query("", max_length=300),
    jurisdiction: str = Query("bd", max_length=10),
    current_user: User = Depends(get_current_user),
):
    """Fetch full verbatim text of a statutory section for the UI popup drawer (0 credits)."""
    jur = (jurisdiction or "bd").strip().lower()
    if jur == "sa":
        from app.services.saudi_laws import lookup_saudi_article
        return await asyncio.to_thread(lookup_saudi_article, act, section)
    if jur != "bd":
        raise HTTPException(400, "Invalid jurisdiction. Use 'bd' or 'sa'.")
    return await asyncio.to_thread(_lookup_statute_sync, act, section)


# ENDPOINT: QUERY (Main Chat)
# ──────────────────────────────────────────────────────────

def _build_contract_context(memo: ContractMemo) -> str:
    """Serialize contract audit memo into prompt context for contract-scoped chat."""
    parts = [
        f"CONTRACT SUMMARY: {memo.executive_summary or ''}",
        f"OVERALL RISK: {memo.overall_risk.value} (Score: {memo.risk_score}/100)",
        f"RISK COUNTS: {memo.high_risk_count} High, {memo.moderate_risk_count} Moderate, {memo.compliant_count} Compliant.",
    ]
    if memo.domain_name or memo.party_a or memo.party_b:
        parts.append(
            f"DOMAIN: {memo.domain_name or memo.domain or 'Commercial'} | "
            f"PARTY A: {memo.party_a or 'N/A'} | PARTY B: {memo.party_b or 'N/A'}"
        )
    if memo.stamp_duty_advisory:
        parts.append(f"STAMP DUTY ADVISORY: {memo.stamp_duty_advisory}")
    if memo.missing_provisions:
        parts.append(
            "MISSING MANDATORY PROVISIONS:\n"
            + json.dumps(memo.missing_provisions, ensure_ascii=False, indent=2)
        )
    parts.append(
        "DETAILED CLAUSES ANALYSIS:\n"
        + json.dumps(memo.clauses_analysis or [], ensure_ascii=False, indent=2)
    )
    return "\n".join(parts)


async def _prepare_chat_turn(
    payload: QueryRequest,
    current_user: User,
    db: AsyncSession,
) -> Dict[str, Any]:
    """Validate session/quota, deduct credits, and build initial LangGraph state."""
    session = await db.scalar(
        select(ChatSession).where(
            ChatSession.id == payload.session_id,
            ChatSession.user_id == current_user.id,
        )
    )
    if not session or session.is_closed:
        raise HTTPException(404, "Session not found or closed.")

    if session.is_full and not is_unlimited_demo_user(current_user):
        raise HTTPException(
            status_code=403,
            detail=f"Session limit reached ({session.session_limit} messages). Please start a new session.",
        )

    monthly_cap = get_monthly_chat_cap(current_user)
    if monthly_cap is not None:
        now = datetime.now(timezone.utc)
        first_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        monthly_queries = (
            await db.execute(
                select(func.count(ChatMessage.id))
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(
                    ChatSession.user_id == current_user.id,
                    ChatMessage.role == "user",
                    ChatMessage.created_at >= first_of_month,
                )
            )
        ).scalar_one()

        if monthly_queries >= monthly_cap:
            raise HTTPException(
                status_code=403,
                detail=f"Monthly chat limit reached ({monthly_cap} queries). Your quota will reset on the 1st of next month.",
            )

    contract_context = ""
    if session.session_mode == ChatMode.CONTRACT_REVIEW.value:
        lawyer_profile = getattr(current_user, "lawyer_profile", None)
        if not lawyer_profile:
            lawyer_profile = await db.scalar(
                select(LawyerProfile).where(LawyerProfile.user_id == current_user.id)
            )
        if not lawyer_profile:
            raise HTTPException(403, "Lawyer profile required for contract review chat.")
        memo = await db.scalar(
            select(ContractMemo).where(
                ContractMemo.contract_id == session.scoped_contract_id,
                ContractMemo.lawyer_id == lawyer_profile.id,
                ContractMemo.hitl_status.in_(
                    [HITLStatus.ASSIGNED, HITLStatus.IN_REVIEW, HITLStatus.COMPLETED]
                ),
            )
        )
        if not memo:
            raise HTTPException(403, "You are not assigned to review this contract.")
        contract_context = _build_contract_context(memo)
    elif session.session_mode == ChatMode.USER_CONTRACT.value:
        memo = await db.scalar(
            select(ContractMemo).where(ContractMemo.contract_id == session.scoped_contract_id)
        )
        if memo:
            contract_context = _build_contract_context(memo)

    lang = detect_language(payload.query)

    # Defence-in-depth PII scrubbing: the browser masks before sending, but the
    # backend never trusts that — the text handed to retrieval/LLM (current
    # query and history) is scrubbed here too. The owner's own stored chat
    # history keeps their original wording (private to their account).
    scrubbed_query, _pii_stats = sanitize_pii(payload.query or "")
    if _pii_stats.get("total", 0) > 0:
        logger.info(f"[PII Redactor] Scrubbed {_pii_stats['total']} item(s) from chat query")

    deduction = await check_and_deduct_credits(
        user=current_user,
        db=db,
        cost=1,
        tx_type=CreditTxType.CHAT_QUERY,
        description=f"Chat query: {scrubbed_query[:30]}...",
        chat_mode=session.session_mode,
        commit=False,
    )

    history_stmt = (
        select(ChatMessage)
        .where(ChatMessage.session_id == session.id)
        .order_by(ChatMessage.created_at.desc())
        .limit(6)
    )
    raw_history = (await db.execute(history_stmt)).scalars().all()
    raw_history.reverse()

    # Safe auto-detect + sticky fresh-session promotion:
    # A brand-new (0-message) non-contract BD session asking a pure Saudi question
    # (no Bangladesh/return/comparison context) is promoted and locked to 'sa' so
    # subsequent follow-ups stay in Saudi mode without requiring a frontend toggle.
    current_jur = (getattr(session, "jurisdiction", "bd") or "bd").strip().lower()
    is_fresh_general_session = (
        current_jur == "bd"
        and not raw_history
        and (session.message_count or 0) == 0
        and not contract_context
        and session.session_mode not in (ChatMode.USER_CONTRACT.value, ChatMode.CONTRACT_REVIEW.value)
    )
    if is_fresh_general_session and should_auto_switch_to_saudi(scrubbed_query):
        session.jurisdiction = "sa"
        logger.info(
            f"[Chat] Auto-promoted fresh session {session.id} to jurisdiction='sa'"
        )

    formatted_chat_history = []
    is_follow_up_to_clarification = False

    for msg in raw_history:
        if msg.role == "user":
            formatted_chat_history.append(HumanMessage(content=sanitize_pii(msg.content or "")[0]))
        elif msg.role == "assistant":
            formatted_chat_history.append(AIMessage(content=msg.content))
            is_follow_up_to_clarification = getattr(msg, "needs_clarification", False)

    initial_state = {
        "messages": formatted_chat_history,
        "user_id": current_user.id,
        "user_role": current_user.role.value,
        "query": scrubbed_query,
        "retrieved_docs": [],
        "final_answer": None,
        "citation_verified": False,
        "contract_id": session.scoped_contract_id,
        "contract_context": contract_context,
        "language": lang,
        "jurisdiction": getattr(session, "jurisdiction", "bd") or "bd",
        "query_type": None,
        "needs_case_law": False,
        "structured_response": None,
        "force_answerable": is_follow_up_to_clarification,
    }

    return {
        "session": session,
        "lang": lang,
        "deduction": deduction,
        "initial_state": initial_state,
    }


async def _finalize_chat_turn(
    payload: QueryRequest,
    current_user: User,
    db: AsyncSession,
    session: ChatSession,
    lang: str,
    deduction: Dict[str, Any],
    graph_output: Dict[str, Any],
) -> ChatResponse:
    """Verify citations, persist chat messages, and build ChatResponse."""
    raw_answer = graph_output.get("final_answer") or "No legal answer generated."
    retrieved_docs = graph_output.get("retrieved_docs") or []
    structured_response_json = graph_output.get("structured_response")

    structured_res = await _format_agent_output(
        structured_response_json,
        raw_answer,
        retrieved_docs,
        jurisdiction=getattr(session, "jurisdiction", "bd") or "bd",
    )

    if structured_response_json:
        for sec in (structured_response_json.get("cited_sections") or []):
            was_verified = any(
                c.act == sec.get("act") and c.section_number == sec.get("section")
                for c in structured_res.cited_sections
            )
            await track_event(
                db,
                "citation_checked",
                user_id=current_user.id,
                entity_id=session.id,
                success=was_verified,
                commit=False,
            )

    user_msg = ChatMessage(
        session_id=session.id,
        role="user",
        content=payload.query,
        credit_deducted=deduction["deducted"],
        language_detected=lang,
    )

    assistant_msg = ChatMessage(
        session_id=session.id,
        role="assistant",
        content=structured_res.detailed_answer,
        citations=[c.model_dump() for c in structured_res.cited_sections],
        cited_cases=[c.model_dump() for c in structured_res.cited_cases],
        suggested_next_steps=structured_res.suggested_next_steps,
        suggested_follow_ups=structured_res.suggested_follow_ups,
        needs_clarification=structured_res.needs_clarification,
        language_detected=lang,
    )

    db.add(user_msg)
    db.add(assistant_msg)

    session.message_count += 1
    session.last_message_at = datetime.now(timezone.utc)
    session.auto_close_at = datetime.now(timezone.utc) + timedelta(days=7)

    await db.commit()

    if should_generate_summary(current_user) and session.message_count >= 10:
        await _generate_rolling_summary(db, session)

    return ChatResponse(
        session_id=session.id,
        user_query=payload.query,
        response=structured_res,
        credits_remaining=deduction.get("remaining", 0),
        credits_source=deduction.get("source", "wallet"),
        language_detected=lang,
    )


@router.post("/query", response_model=ChatResponse)
async def process_chat_query(
    payload: QueryRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ctx = await _prepare_chat_turn(payload, current_user, db)
    session = ctx["session"]
    lang = ctx["lang"]
    deduction = ctx["deduction"]
    initial_state = ctx["initial_state"]

    try:
        async with timed_event(
            db,
            "chat_query",
            user_id=current_user.id,
            entity_id=session.id,
            event_data={"mode": session.session_mode, "lang": lang},
            commit=False,
        ):
            graph_output = await qa_graph.ainvoke(initial_state)
    except Exception as exc:
        logger.exception(f"Error processing query: {exc}")
        raise HTTPException(500, "An error occurred while generating the response.")

    return await _finalize_chat_turn(
        payload=payload,
        current_user=current_user,
        db=db,
        session=session,
        lang=lang,
        deduction=deduction,
        graph_output=graph_output,
    )


def _sse_event(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/query-stream")
async def process_chat_query_stream(
    payload: QueryRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream real-time LangGraph pipeline stage updates and final ChatResponse via SSE."""
    ctx = await _prepare_chat_turn(payload, current_user, db)
    session = ctx["session"]
    lang = ctx["lang"]
    deduction = ctx["deduction"]
    initial_state = ctx["initial_state"]

    stage_map = {
        "classify_query": 1,
        "retrieve": 2,
        "generate_answer": 3,
    }

    async def event_generator():
        yield _sse_event("stage", {"stage": 0, "node": "start"})
        accumulated_state: Dict[str, Any] = dict(initial_state)

        try:
            async with timed_event(
                db,
                "chat_query_stream",
                user_id=current_user.id,
                entity_id=session.id,
                event_data={"mode": session.session_mode, "lang": lang},
                commit=False,
            ):
                async for update in qa_graph.astream(initial_state, stream_mode="updates"):
                    for node_name, node_delta in update.items():
                        if isinstance(node_delta, dict):
                            accumulated_state.update(node_delta)
                        if node_name in stage_map:
                            yield _sse_event("stage", {"stage": stage_map[node_name], "node": node_name})

            chat_res = await _finalize_chat_turn(
                payload=payload,
                current_user=current_user,
                db=db,
                session=session,
                lang=lang,
                deduction=deduction,
                graph_output=accumulated_state,
            )
            yield _sse_event("done", chat_res.model_dump())
        except Exception as exc:
            logger.exception(f"Error streaming query: {exc}")
            yield _sse_event("error", {"detail": "An error occurred while generating the response."})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ──────────────────────────────────────────────────────────
# VOICE MODE ENDPOINTS (STT & TTS - 0 CREDITS)
# ──────────────────────────────────────────────────────────

class VoiceTranscribeResponse(BaseModel):
    text: str
    language: str
    provider: str
    model: str


class VoiceTtsRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=20000)
    language: Optional[str] = Field(default=None, max_length=16)
    voice: Optional[str] = Field(default=None, max_length=64)
    rate: Optional[str] = Field(default=None, max_length=12)


@router.post("/transcribe", response_model=VoiceTranscribeResponse)
async def transcribe_chat_voice(
    audio: UploadFile = File(...),
    language: Optional[str] = Form(default=None),
    current_user: User = Depends(get_current_user),
):
    """Transcribe voice input for Legal Chat using Groq Whisper with Gemini fallback (0 credits)."""
    check_rate_limit(
        f"voice_stt:{current_user.id}",
        max_requests=20,
        window_seconds=60,
        detail="Too many voice transcriptions. Please wait a moment.",
    )
    max_bytes = max(1, int(settings.MAX_VOICE_UPLOAD_MB)) * 1024 * 1024
    audio_bytes = await read_upload_limited(audio, max_bytes)
    result = await transcribe_audio(
        audio_bytes,
        filename=audio.filename,
        content_type=audio.content_type,
        language=language,
    )
    return VoiceTranscribeResponse(**result)


@router.post("/tts")
async def synthesize_chat_speech(
    payload: VoiceTtsRequest,
    current_user: User = Depends(get_current_user),
):
    """Convert a legal chat answer to spoken MP3 audio via Microsoft Edge Neural TTS (0 credits)."""
    check_rate_limit(
        f"voice_tts:{current_user.id}",
        max_requests=30,
        window_seconds=60,
        detail="Too many read-aloud requests. Please wait a moment.",
    )
    tts_result = await synthesize_speech(
        payload.text,
        language=payload.language,
        voice=payload.voice,
        rate=payload.rate,
    )
    return Response(
        content=tts_result["audio_bytes"],
        media_type=tts_result.get("media_type", "audio/mpeg"),
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Voice": tts_result["voice"],
            "X-TTS-Language": tts_result["language"],
            "X-TTS-Provider": tts_result.get("provider", "edge-tts"),
        },
    )
