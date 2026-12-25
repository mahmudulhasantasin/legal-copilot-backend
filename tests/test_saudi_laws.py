from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException

from app.services import saudi_laws, verifier as verifier_mod
from app.services.verifier import CitationVerifier
from app.agents import qa_graph
from app.agents.prompts import SYSTEM_SAUDI_QA_PROMPT
from app.api import chat as chat_api, platform as platform_api
from app.models.user import UserRole


# ──────────────────────────────────────────────────────────
# 1. Saudi JSON Corpus Integrity & Hit Shape
# ──────────────────────────────────────────────────────────

def test_saudi_corpus_counts_and_integrity():
    docs = saudi_laws.load_saudi_corpus()
    stats = saudi_laws.get_saudi_corpus_stats()

    assert stats["laws"] == 10
    assert stats["articles"] == 781
    assert stats["regulations"] == 182
    assert stats["total_docs"] == 963
    assert len(docs) == 963

    ids = [d["id"] for d in docs]
    assert len(ids) == len(set(ids)), "Duplicate doc IDs found"
    assert all((d.get("text") or "").strip() for d in docs), "Empty text found"
    assert all(d.get("jurisdiction_code") == "sa" for d in docs)
    assert all(d.get("title_source") == "editorial" for d in docs)
    assert all(d.get("article_no") != 0 for d in docs), "Intro item leaked into corpus"


def test_saudi_search_overtime_cites_article_107_and_matches_hit_shape():
    hits = saudi_laws.search_saudi_laws("সৌদিতে ওভারটাইমের মজুরি কত?", top_k=5)
    assert hits, "Expected hits for overtime query"

    top = hits[0]
    required_keys = {"id", "score", "text", "content", "act", "section", "title", "metadata", "payload"}
    assert required_keys.issubset(top.keys())

    assert top["act"] == "সৌদি শ্রম আইন"
    assert top["section"] == "Article 107"
    assert "৫০%" in top["text"]
    assert top["metadata"]["title_source"] == "editorial"
    assert top["metadata"]["jurisdiction_code"] == "sa"
    assert top["metadata"]["law_key"] == "labor"


def test_saudi_search_english_overtime_and_iqama_renewal():
    en_hits = saudi_laws.search_saudi_laws("What is overtime wage in Saudi labor law?", top_k=5)
    assert any(h["metadata"]["law_key"] == "labor" and h["section"] == "Article 107" for h in en_hits)

    iq_hits = saudi_laws.search_saudi_laws("ইকামা রিনিউ করতে কী লাগে?", top_k=5)
    assert iq_hits, "Expected hits for iqama renewal query"
    assert any(h["metadata"]["law_key"] == "iqama" for h in iq_hits)

    # Ensure 'পাসপোর্ট আটকে রেখেছে' (withholding passport) does NOT trigger criminal arrest ('আটক') law
    passport_hits = saudi_laws.search_saudi_laws(
        "সৌদিতে আমার ইকামা রিনিউ করছে না এবং পাসপোর্ট আটকে রেখেছে, কার সাথে যোগাযোগ করব?",
        top_k=5,
    )
    assert passport_hits, "Expected hits for iqama+passport query"
    assert passport_hits[0]["metadata"]["law_key"] == "iqama"
    assert all(h["metadata"]["law_key"] != "ijraat" for h in passport_hits[:3])


def test_saudi_exact_article_lookup_uses_article_no_not_id_and_handles_bn_digits():
    res = saudi_laws.lookup_saudi_article("সৌদি শ্রম আইন", "১০৭")
    assert res["found"] is True
    assert res["section"] == "Article 107"
    assert res["title_source"] == "editorial"
    assert res["jurisdiction"] == "sa"
    assert "৫০%" in res["verbatim_text"]
    assert "unofficial" in res["disclaimer"].lower()

    missing = saudi_laws.lookup_saudi_article("সৌদি শ্রম আইন", "9999")
    assert missing["found"] is False


# ──────────────────────────────────────────────────────────
# 2. QA Graph Routing, Isolation & Guards
# ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_sa_session_overtime_skips_qdrant_and_bd_mcp(monkeypatch):
    def _fail_qdrant(*args, **kwargs):
        raise AssertionError("BD Qdrant retriever must NOT be called for SA session")

    async def _fail_mcp(*args, **kwargs):
        raise AssertionError("BD MCP must NOT be called for SA session")

    monkeypatch.setattr(qa_graph.hybrid_retriever, "aretrieve", _fail_qdrant)
    monkeypatch.setattr(qa_graph, "call_remote_mcp_tool", _fail_mcp)

    state = {
        "query": "সৌদিতে ওভারটাইমের মজুরি কত?",
        "jurisdiction": "sa",
        "messages": [],
        "contract_context": "",
    }
    cls_out = await qa_graph.classify_query_node(state)
    assert cls_out["final_answer"] is None
    assert cls_out["query_type"] == "ANSWERABLE"
    assert cls_out["needs_case_law"] is False

    ret_out = await qa_graph.retrieve_node({**state, **cls_out})
    docs = ret_out["retrieved_docs"]
    assert docs, "Expected Saudi docs"
    assert docs[0]["act"] == "সৌদি শ্রম আইন"
    assert docs[0]["section"] == "Article 107"


@pytest.mark.asyncio
async def test_sa_session_iqama_returns_iqama_articles(monkeypatch):
    monkeypatch.setattr(qa_graph.hybrid_retriever, "aretrieve", AsyncMock(side_effect=AssertionError("No Qdrant")))
    state = {"query": "ইকামা রিনিউ করার নিয়ম কী?", "jurisdiction": "sa", "messages": [], "needs_case_law": False}
    ret_out = await qa_graph.retrieve_node(state)
    assert any((d.get("metadata") or {}).get("law_key") == "iqama" for d in ret_out["retrieved_docs"])


@pytest.mark.asyncio
async def test_bd_session_saudi_query_redirects_without_bd_statutes():
    out = await qa_graph.classify_query_node({
        "query": "সৌদিতে ওভারটাইমের মজুরি কত?",
        "jurisdiction": "bd",
        "messages": [],
        "contract_context": "",
    })
    assert out["query_type"] == "INSUFFICIENT_EVIDENCE"
    assert out["retrieved_docs"] == []
    assert out["citation_verified"] is False
    assert "Saudi Arabia" in out["final_answer"] or "সৌদি" in out["final_answer"]


@pytest.mark.asyncio
async def test_sa_session_rejects_other_foreign_law():
    out = await qa_graph.classify_query_node({
        "query": "What is Section 103 of Indian BNS?",
        "jurisdiction": "sa",
        "messages": [],
        "contract_context": "",
    })
    assert out["query_type"] == "INSUFFICIENT_EVIDENCE"
    assert out["retrieved_docs"] == []


@pytest.mark.asyncio
async def test_bd_session_normal_bd_query_regression(monkeypatch):
    fake_llm = SimpleNamespace(
        ainvoke=AsyncMock(return_value=SimpleNamespace(content='{"status":"ANSWERABLE","needs_case_law":false,"response":""}'))
    )
    monkeypatch.setattr(qa_graph, "get_llm", lambda: fake_llm)
    out = await qa_graph.classify_query_node({
        "query": "What is Section 138 of NI Act 1881?",
        "jurisdiction": "bd",
        "messages": [],
        "contract_context": "",
    })
    assert out["final_answer"] is None
    assert out["query_type"] == "ANSWERABLE"


@pytest.mark.asyncio
async def test_sa_generate_answer_uses_saudi_prompt_with_disclaimer(monkeypatch):
    captured = {}

    class FakeLLM:
        async def ainvoke(self, messages):
            captured["system"] = messages[0].content
            return SimpleNamespace(
                content=(
                    '{"needs_clarification": false, "detailed_answer": "সৌদি শ্রম আইন Article 107 অনুযায়ী অতিরিক্ত ৫০% মজুরি প্রাপ্য। '
                    '(অনানুষ্ঠানিক বাংলা অনুবাদ; চূড়ান্ত পাঠ আরবি। এটি আইনি পরামর্শ নয়।)", '
                    '"cited_sections": [{"act": "সৌদি শ্রম আইন", "section": "Article 107", "relevance": "Overtime"}], '
                    '"cited_cases": [], "suggested_next_steps": ["চুক্তি ও পে-স্লিপ সংরক্ষণ করুন।"], '
                    '"suggested_follow_ups": ["ছুটির দিনে কাজ করলে কত মজুরি?"]}'
                )
            )

    monkeypatch.setattr(qa_graph, "get_llm", lambda: FakeLLM())
    hits = saudi_laws.search_saudi_laws("সৌদিতে ওভারটাইমের মজুরি কত?", top_k=3)
    out = await qa_graph.generate_answer_node({
        "query": "সৌদিতে ওভারটাইমের মজুরি কত?",
        "jurisdiction": "sa",
        "retrieved_docs": hits,
        "messages": [],
        "user_role": "GENERAL",
        "language": "bn",
    })
    assert captured["system"] == SYSTEM_SAUDI_QA_PROMPT
    assert "editorial title — NOT law text" in captured["system"] or "editorial" in captured["system"].lower()
    assert out["structured_response"]["cited_sections"][0]["section"] == "Article 107"


# ──────────────────────────────────────────────────────────
# 3. Verifier Local Mode (Never Calls BD MCP for SA)
# ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_verifier_sa_mode_verifies_locally_without_bd_mcp(monkeypatch):
    def _fail_mcp(*args, **kwargs):
        raise AssertionError("BD MCP verifier must NOT be called in SA mode")

    monkeypatch.setattr(verifier_mod, "streamablehttp_client", _fail_mcp)
    hits = saudi_laws.search_saudi_laws("সৌদিতে ওভারটাইমের মজুরি কত?", top_k=3)

    cv = CitationVerifier()
    res = await cv.verify_structured_response(
        {
            "cited_sections": [
                {"act": "সৌদি শ্রম আইন", "section": "Article 107"},
                {"act": "সৌদি শ্রম আইন", "section": "Article 999"},
            ],
            "cited_cases": [],
        },
        retrieved_docs=hits,
        jurisdiction="sa",
    )
    assert [s["valid"] for s in res["verified_sections"]] == [True, False]
    assert res["all_valid"] is False
    assert "Saudi" in res["verified_sections"][0]["status"]


# ──────────────────────────────────────────────────────────
# 4. Chat API & Platform API Contracts
# ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_session_rejects_invalid_jurisdiction():
    req = chat_api.CreateSessionRequest(mode="GENERAL", jurisdiction="xx")
    fake_user = SimpleNamespace(id=1, role=UserRole.GENERAL)
    with pytest.raises(HTTPException) as exc:
        await chat_api.create_session(req, current_user=fake_user, db=None)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_statute_lookup_sa_returns_article_107():
    fake_user = SimpleNamespace(id=1, role=UserRole.GENERAL)
    res = await chat_api.lookup_statute_section(
        section="107", act="সৌদি শ্রম আইন", jurisdiction="sa", current_user=fake_user
    )
    assert res["found"] is True
    assert res["jurisdiction"] == "sa"
    assert res["section"] == "Article 107"


@pytest.mark.asyncio
async def test_platform_jurisdictions_lists_sa_phase1_honestly():
    data = await platform_api.get_jurisdictions()
    codes = {j["code"]: j for j in data["active_jurisdictions"]}
    assert "bd" in codes and "sa" in codes
    sa = codes["sa"]
    assert "JSON-direct" in sa["status"]
    assert sa["articles_count"] == 781
    assert sa["regulations_count"] == 182
    assert sa["total_docs"] == 963
    assert "disclaimer" in sa


# ──────────────────────────────────────────────────────────
# 5. Safe Auto-Detect & Sticky Fresh-Session Promotion
# ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "query,expected",
    [
        ("আমি সৌদিতে থাকি, ওভারটাইম মজুরি কত?", True),
        ("আমি সৌদিতে কাজ করি, আমার বেতন দিচ্ছে না", True),
        ("ইকামা রিনিউ করতে কী লাগে?", True),
        ("I work in Saudi Arabia, what is overtime pay?", True),
        ("তাসাত্তুর বেনামি ব্যবসার শাস্তি কী?", True),
        # Must NOT auto-switch on return-to-BD, BD context, comparison, or other foreign laws
        ("সৌদি ফেরত প্রবাসী বাংলাদেশে মামলা করতে চায়", False),
        ("আমি আগে সৌদিতে কাজ করতাম, এখন বাংলাদেশে চাকরি করি", False),
        ("বাংলাদেশ আর সৌদি শ্রম আইনের পার্থক্য কী?", False),
        ("Compare Saudi labour law vs Bangladesh Labour Act", False),
        ("What is Section 103 of Indian BNS?", False),
        ("চেক বাউন্স হলে কী আইনি ব্যবস্থা নেওয়া যায়?", False),
    ],
)
def test_should_auto_switch_to_saudi_predicate(query, expected):
    assert qa_graph.should_auto_switch_to_saudi(query) is expected


@pytest.mark.asyncio
async def test_bd_return_query_does_not_redirect_away_from_bd(monkeypatch):
    fake_llm = SimpleNamespace(
        ainvoke=AsyncMock(return_value=SimpleNamespace(content='{"status":"ANSWERABLE","needs_case_law":false,"response":""}'))
    )
    monkeypatch.setattr(qa_graph, "get_llm", lambda: fake_llm)
    out = await qa_graph.classify_query_node({
        "query": "সৌদি ফেরত প্রবাসী বাংলাদেশে মামলা করতে চায়",
        "jurisdiction": "bd",
        "messages": [],
        "contract_context": "",
    })
    assert out["final_answer"] is None
    assert out["query_type"] == "ANSWERABLE"


@pytest.mark.asyncio
async def test_prepare_chat_turn_auto_promotes_fresh_session_only(monkeypatch):
    # Fake DB that returns empty history (fresh session) or non-empty history (existing BD session)
    def _make_db(history_rows):
        class FakeResult:
            def scalars(self):
                return self

            def all(self):
                return list(history_rows)

        class FakeDB:
            async def execute(self, stmt):
                return FakeResult()

        return FakeDB()

    fake_user = SimpleNamespace(id=7, role=UserRole.GENERAL, subscription_tier=None)
    monkeypatch.setattr(chat_api, "check_and_deduct_credits", AsyncMock(return_value={"deducted": 1, "remaining": 9, "source": "personal"}))
    monkeypatch.setattr(chat_api, "get_monthly_chat_cap", lambda u: None)
    monkeypatch.setattr(chat_api, "is_unlimited_demo_user", lambda u: True)

    # 1) Fresh session (0 messages) -> auto-promotes to 'sa' and locks on session object
    fresh_session = SimpleNamespace(
        id=101,
        user_id=7,
        session_mode="GENERAL",
        jurisdiction="bd",
        scoped_contract_id=None,
        message_count=0,
        session_limit=10,
        is_closed=False,
        is_full=False,
    )

    # Patch db.scalar per instance
    fresh_db = _make_db([])
    fresh_db.scalar = AsyncMock(return_value=fresh_session)
    monkeypatch.setattr(chat_api, "is_unlimited_demo_user", lambda u: True)

    ctx_fresh = await chat_api._prepare_chat_turn(
        chat_api.QueryRequest(session_id=101, query="আমি সৌদিতে থাকি, ওভারটাইম মজুরি কত?"),
        fake_user,
        fresh_db,
    )
    assert fresh_session.jurisdiction == "sa"
    assert ctx_fresh["initial_state"]["jurisdiction"] == "sa"

    # 2) Existing BD session (already has messages) -> MUST NOT auto-switch
    used_session = SimpleNamespace(
        id=102,
        user_id=7,
        session_mode="GENERAL",
        jurisdiction="bd",
        scoped_contract_id=None,
        message_count=2,
        session_limit=10,
        is_closed=False,
        is_full=False,
    )
    used_db = _make_db([SimpleNamespace(role="user", content="চেক বাউন্স হলে কী করব?")])
    used_db.scalar = AsyncMock(return_value=used_session)

    ctx_used = await chat_api._prepare_chat_turn(
        chat_api.QueryRequest(session_id=102, query="আমি সৌদিতে থাকি, ওভারটাইম মজুরি কত?"),
        fake_user,
        used_db,
    )
    assert used_session.jurisdiction == "bd"
    assert ctx_used["initial_state"]["jurisdiction"] == "bd"
