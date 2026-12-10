"""Tests for Mail MCP (`send_legal_email`) and Supabase Read-Only MCP (`query_supabase_readonly`, `get_supabase_contract_status`)."""

import sys
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.core import database as db_mod
from app.core.database import Base
from app.models.memo import Contract, ContractMemo, HITLStatus, RiskLevel
from app.models.user import User, UserRole
from app.services import email_service
from app.services import mcp_client
from app.services import mcp_server


@pytest.fixture
async def patched_async_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_mod, "AsyncSessionLocal", session_factory)

    async with session_factory() as session:
        user = User(
            full_name="MCP Test Client",
            email="mcpclient@example.com",
            phone="01730000001",
            hashed_password="x",
            role=UserRole.GENERAL,
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        await session.flush()

        contract = Contract(
            user_id=user.id,
            title="MCP NDA Test",
            file_path="contracts/mcp_nda.pdf",
        )
        session.add(contract)
        await session.flush()

        memo = ContractMemo(
            contract_id=contract.id,
            overall_risk=RiskLevel.MODERATE,
            risk_score=42,
            executive_summary="Moderate risk.",
            clauses_analysis=[],
            hitl_status=HITLStatus.COMPLETED,
        )
        session.add(memo)
        await session.commit()
        yield session, contract.id, memo.id

    await engine.dispose()


async def test_mcp_server_registers_mail_and_supabase_tools():
    tools = await mcp_server.mcp.list_tools()
    names = {t.name for t in tools}
    assert {
        "search_live_bd_judgements",
        "get_statute_by_section",
        "verify_legal_citation",
        "send_legal_email",
        "query_supabase_readonly",
        "get_supabase_contract_status",
    }.issubset(names)


async def test_mail_mcp_validation_and_delivery(monkeypatch):
    called = []

    async def _fake_send(to: str, subject: str, body: str) -> bool:
        called.append((to, subject, body))
        return True

    monkeypatch.setattr(email_service, "_send_email", _fake_send)

    bad = await mcp_server.send_legal_email("not-an-email", "Hi", "Body")
    assert bad["sent"] is False
    assert called == []

    good = await mcp_server.send_legal_email("tasinoutlook@gmail.com", "Test Subject", "Hello MCP")
    assert good == {"sent": True, "recipient": "tasinoutlook@gmail.com", "subject": "Test Subject"}
    assert called == [("tasinoutlook@gmail.com", "Test Subject", "Hello MCP")]


@pytest.mark.parametrize(
    "bad_sql",
    [
        "",
        "DELETE FROM contracts",
        "DROP TABLE contracts",
        "INSERT INTO contracts (title) VALUES ('x')",
        "SELECT * FROM users",
        "SELECT * FROM payments",
        "SELECT * FROM contracts; DROP TABLE contracts",
        "SELECT * FROM contracts -- comment",
    ],
)
async def test_supabase_mcp_blocks_unsafe_or_sensitive_sql(bad_sql):
    res = await mcp_server.query_supabase_readonly(bad_sql)
    assert res["ok"] is False
    assert res["rows"] == []


async def test_supabase_mcp_readonly_query_and_contract_status(patched_async_db):
    _, contract_id, memo_id = patched_async_db

    res = await mcp_server.query_supabase_readonly(
        "SELECT id, title FROM contracts ORDER BY id DESC", limit=10
    )
    assert res["ok"] is True
    assert res["row_count"] == 1
    assert res["rows"][0]["title"] == "MCP NDA Test"

    cte_res = await mcp_server.query_supabase_readonly(
        "WITH c AS (SELECT id, title FROM contracts) SELECT * FROM c"
    )
    assert cte_res["ok"] is True
    assert cte_res["row_count"] == 1

    status = await mcp_server.get_supabase_contract_status(contract_id)
    assert status["found"] is True
    assert status["memo_id"] == memo_id
    assert status["overall_risk"] == "MODERATE"
    assert status["hitl_status"] == "COMPLETED"

    missing = await mcp_server.get_supabase_contract_status(999999)
    assert missing == {"found": False, "contract_id": 999999}


async def test_mcp_stdio_client_roundtrip():
    # Exercises real MCP stdio transport + JSON-RPC handshake against app.services.mcp_server
    res = await mcp_client.call_local_mcp_tool(
        "send_legal_email",
        {"recipient_email": "invalid-email", "subject": "Test", "body": "Body"},
    )
    assert res["sent"] is False
    assert "Invalid" in res["error"]
