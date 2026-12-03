import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
import pytest

import app.services.verifier as verifier_mod
from app.services.verifier import CitationVerifier


def _make_tool_result(valid: bool):
    class FakeContent:
        def model_dump(self):
            return {"type": "text", "text": json.dumps({"valid": valid})}

    return SimpleNamespace(content=[FakeContent()])


@pytest.mark.asyncio
async def test_verify_structured_response_reuses_single_mcp_session(monkeypatch):
    init_calls = 0
    tool_calls = []

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def initialize(self):
            nonlocal init_calls
            init_calls += 1

        async def call_tool(self, name, arguments):
            tool_calls.append((name, arguments))
            return _make_tool_result(arguments["cited_section"] != "999")

    @asynccontextmanager
    async def fake_streamablehttp_client(url):
        yield ("read", "write", None)

    monkeypatch.setattr(verifier_mod, "streamablehttp_client", fake_streamablehttp_client)
    monkeypatch.setattr(verifier_mod, "ClientSession", lambda r, w: FakeSession())

    cv = CitationVerifier()
    res = await cv.verify_structured_response(
        {
            "cited_sections": [
                {"act": "The Penal Code, 1860", "section": "Section 323"},
                {"act": "The Penal Code, 1860", "section": "325"},
                {"act": "The Penal Code, 1860", "section": "999"},
            ],
            "cited_cases": [],
        },
        retrieved_docs=[],
    )

    assert init_calls == 1
    assert len(tool_calls) == 3
    assert [s["valid"] for s in res["verified_sections"]] == [True, True, False]
    assert res["all_valid"] is False


@pytest.mark.asyncio
async def test_verify_structured_response_falls_back_to_local_regex_on_mcp_error(monkeypatch):
    @asynccontextmanager
    async def broken_client(url):
        raise RuntimeError("502 Bad Gateway")
        yield  # pragma: no cover

    monkeypatch.setattr(verifier_mod, "streamablehttp_client", broken_client)

    cv = CitationVerifier()
    res = await cv.verify_structured_response(
        {
            "cited_sections": [
                {"act": "The Penal Code, 1860", "section": "Section 323"},
                {"act": "The Penal Code, 1860", "section": "Section 999"},
            ],
            "cited_cases": [],
        },
        retrieved_docs=[
            {"act": "The Penal Code, 1860", "section": "323", "text": "Voluntarily causing hurt under Section 323."}
        ],
    )

    assert [s["valid"] for s in res["verified_sections"]] == [True, False]
    assert res["all_valid"] is False
