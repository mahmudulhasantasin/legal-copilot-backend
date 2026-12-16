import os
import re
import json
import time
import logging
import asyncio
from pathlib import Path
from typing import List, Dict, Any, Optional
from urllib.parse import urlparse, unquote

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from duckduckgo_search import DDGS
from qdrant_client import models
from tavily import TavilyClient

from app.services.vector_store import vector_manager
from app.config import settings
from app.services.legal_normalizer import (
    resolve_act_robust,
    get_section_variants,
    normalize_act,
    latest_amendments_for,
)

logger = logging.getLogger("legal_mcp_server")

# DNS Rebinding Protection allowlist setup (aligned with live bd-legal-mcp-server)
security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=[
        "bd-legal-mcp-server-z1ea.onrender.com",
        "localhost:*",
        "127.0.0.1:*",
        "0.0.0.0:*",
    ],
    allowed_origins=[
        "https://bd-legal-mcp-server-z1ea.onrender.com",
        "http://localhost:*",
        "http://127.0.0.1:*",
    ],
)

# Initialize FastMCP with proxy-safe stateless HTTP + inline JSON responses
mcp = FastMCP(
    "Bangladesh-Legal-MCP",
    transport_security=security,
    json_response=True,
    stateless_http=True,
)


@mcp.custom_route("/health", methods=["GET", "HEAD"])
async def health_check(request):
    return JSONResponse({"status": "ok", "service": "MCP Server"})


# ==========================================
# TAVILY SETUP & DOMAIN ALLOWLIST
# ==========================================
TAVILY_API_KEY = getattr(settings, "TAVILY_API_KEY", os.getenv("TAVILY_API_KEY"))
_tavily_client = TavilyClient(api_key=TAVILY_API_KEY) if TAVILY_API_KEY else None

# Tier 1: Government & Official Sources
TIER1_DOMAINS = [
    "supremecourt.gov.bd",
    "bdlaws.minlaw.gov.bd",
    "minlaw.gov.bd",
    "lawjustic.gov.bd",
    "barcouncil.gov.bd",
    "dpp.gov.bd",
    "nhrc.org.bd",
]

# Tier 2: Reputable Legal News (Only used if Tier 1 is empty)
TIER2_DOMAINS = [
    "thedailystar.net",
    "dhakatribune.com",
    "tbsnews.net",
    "newagebd.net",
]

ALLOWED_DOMAINS = set(TIER1_DOMAINS + TIER2_DOMAINS)

# Legal relevance signals to filter out non-legal news (sports, politics, entertainment)
LEGAL_SIGNALS = (
    "court", "verdict", "judgment", "judgement", "ruling", "appeal",
    "petition", "writ", "high court", "supreme court", "appellate",
    "section", "act", "statute", "precedent", "plaintiff", "defendant",
    "criminal", "civil", "tribunal", "decree", "ordinance", "law",
    "আদালত", "রায়", "মামলা", "আপিল", "ধারা", "আইন", "বিচার", "আদেশ", "আইনি",
)


def _is_allowed(href: str) -> bool:
    """Checks if the URL belongs to our allowed domain list."""
    try:
        host = (urlparse(href).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS)
    except Exception:
        return False


def _looks_legal(*parts: str) -> bool:
    """Checks if the title/snippet contains legal keywords."""
    text = " ".join(p for p in parts if p).lower()
    return any(k in text for k in LEGAL_SIGNALS)


# ==========================================
# SEARCH HELPERS (TAVILY & DDGS)
# ==========================================
def _tavily_search_sync(query: str, domains: List[str], n: int) -> List[Dict[str, Any]]:
    if not _tavily_client:
        return []
    try:
        resp = _tavily_client.search(
            query=query,
            include_domains=domains,
            search_depth="basic",
            max_results=n,
        )
        return resp.get("results", [])
    except Exception as exc:
        logger.warning(f"[Tavily] Search failed: {exc}")
        return []


def _ddg_one_site_sync(query: str, site: str, n: int) -> List[Dict[str, Any]]:
    """Fallback: DuckDuckGo search for a single site."""
    try:
        with DDGS() as ddgs:
            return list(ddgs.text(f"{query} site:{site}", max_results=n, region="bd-en"))
    except Exception as exc:
        logger.warning(f"[DDGS] Failed for {site}: {exc}")
        return []


def _clean_web_query(query: str) -> str:
    """Extract ONLY English words from a messy hybrid query (Tavily/DDGS-safe)."""
    english_words = re.findall(r"[a-zA-Z0-9]+", query)
    if english_words:
        return " ".join(english_words[:8])
    stop_words = [
        "এর", "সাথে", "সম্পৃক্ত", "সাম্প্রতিক", "কোনো", "রায়", "বা", "লাইভ",
        "কেস", "ল", "খুঁজে", "দাও", "আইন", "ধারা", "অনুচ্ছেদ",
    ]
    clean_q = query
    for w in stop_words:
        clean_q = clean_q.replace(w, "")
    return " ".join(clean_q.split()[:8])


async def _merge_legal_web_results(clean_query: str, max_results: int) -> List[Dict[str, Any]]:
    """TIER1 gov domains -> TIER2 legal news -> DDG fallback, deduped + legal-filtered."""
    seen: set = set()
    merged: List[Dict[str, Any]] = []

    def _add_results(results, tier, source_name):
        for r in results:
            if len(merged) >= max_results:
                return
            url = r.get("url") or r.get("href") or ""
            title = r.get("title") or "Legal Update"
            snippet = r.get("content") or r.get("body") or ""
            snippet = re.sub(r"#+\s*", "", snippet)
            snippet = re.sub(r"[\r\n]+", " ", snippet).strip()
            snippet = re.sub(r"\s+", " ", snippet)
            if not url or url in seen or not _is_allowed(url):
                continue
            if not _looks_legal(title, snippet):
                continue
            seen.add(url)
            merged.append({
                "title": title,
                "snippet": snippet[:500],
                "reference_url": url,
                "source": source_name,
                "tier": tier,
            })

    if _tavily_client:
        t1_res = await asyncio.to_thread(_tavily_search_sync, clean_query, TIER1_DOMAINS, max_results)
        _add_results(t1_res, tier=1, source_name="Tavily/Gov")

        if len(merged) < max_results:
            t2_res = await asyncio.to_thread(_tavily_search_sync, clean_query, TIER2_DOMAINS, max_results)
            _add_results(t2_res, tier=2, source_name="Tavily/News")

    if not merged:
        for site in TIER1_DOMAINS[:4]:
            d_res = await asyncio.to_thread(_ddg_one_site_sync, clean_query, site, 2)
            _add_results(d_res, tier=1, source_name="DDGS/Gov")

    return merged[:max_results]


# ==========================================
# TOOL 1: Live Precedent & Legal News Search
# ==========================================
@mcp.tool()
async def search_live_bd_judgements(query: str, max_results: int = 4) -> List[Dict[str, Any]]:
    """Searches for recent Bangladesh High Court / Supreme Court verdicts."""
    if not query or not query.strip():
        return []

    clean_query = f"Bangladesh Supreme Court verdict {_clean_web_query(query)}".strip()
    logger.info(f"[MCP Search] Formatted Query: {clean_query}")
    return await _merge_legal_web_results(clean_query, max_results)


# ==========================================
# TOOL 2: Topic-Driven Case-Law Search
# ==========================================
TOPIC_SEARCH_MAP = {
    "bail": "bail anticipatory bail accused rights crpc",
    "cheque dishonor": "cheque dishonor section 138 notice demand bail",
    "non-compete": "restraint of trade non-compete void section 27 contract act",
    "divorce": "divorce talaq notice chairman iddat period",
    "maintenance": "maintenance arrears wife child family court",
    "termination": "wrongful termination notice period employment",
    "contract penalty": "liquidated damages penalty section 74 compensation",
    "land dispute": "land possession partition title deed suit",
    "cybercrime": "cyber tribunal online defamation hacking",
    "worker rights": "worker retrenchment gratuity labour court",
}


@mcp.tool()
async def search_case_law_by_topic(topic: str, extra_keywords: str = "", max_results: int = 4) -> List[Dict[str, Any]]:
    """Topic-driven Bangladesh case-law search (e.g. bail, non-compete, maintenance,
    cheque dishonor). Maps a legal topic to a well-formed search query, so AI
    assistants don't need to craft the search themselves."""
    key = (topic or "").strip().lower()
    if not key:
        return []

    base = None
    for k, v in TOPIC_SEARCH_MAP.items():
        if k in key or key in k:
            base = v
            break
    if base is None:
        base = _clean_web_query(topic)

    extras = _clean_web_query(extra_keywords) if extra_keywords else ""
    clean_query = f"Bangladesh Supreme Court verdict {base} {extras}".strip()
    logger.info(f"[MCP Topic Search] Formatted Query: {clean_query}")
    return await _merge_legal_web_results(clean_query, max_results)


# ==========================================
# TOOL 3: Exact Statutory Section Lookup
# ==========================================
@mcp.tool()
def get_statute_by_section(act_name: str, section_number: str) -> Dict[str, Any]:
    """Directly retrieves the verbatim text of an exact statutory section from Qdrant."""
    act_stored = resolve_act_robust(act_name)
    clean_sec_input = re.sub(r"\([^)]{5,}\)", "", str(section_number or "")).strip()
    sec_variants = get_section_variants(clean_sec_input) or [clean_sec_input]

    must_conditions = [
        models.FieldCondition(key="metadata.section_norm", match=models.MatchAny(any=sec_variants))
    ]
    if act_stored:
        must_conditions.insert(
            0,
            models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=act_stored)),
        )

    try:
        scroll_result, _ = vector_manager.client.scroll(
            collection_name=vector_manager.collection_name,
            scroll_filter=models.Filter(must=must_conditions),
            limit=5,
            with_payload=True,
            with_vectors=False,
        )

        for point in scroll_result:
            payload = point.payload or {}
            metadata = payload.get("metadata", {})
            if not act_stored and act_name and act_name.lower() not in metadata.get("act", "").lower():
                continue

            return {
                "found": True,
                "act": metadata.get("act", ""),
                "act_norm": metadata.get("act_norm", ""),
                "section": metadata.get("section", f"Section {section_number}"),
                "section_norm": metadata.get("section_norm", ""),
                "title": metadata.get("title", ""),
                "verbatim_text": payload.get("text", "") or payload.get("content", ""),
                "status": "Verified against Bangladesh Statutory Gazette",
            }
    except Exception as exc:
        logger.error(f"[MCP] Statute lookup failed: {exc}")

    return {
        "found": False,
        "message": f"Section {section_number} not found under {act_name}.",
        "status": "Unverified",
    }


# ==========================================
# TOOL 4: Real-Time Legal Citation Verifier
# ==========================================
@mcp.tool()
def verify_legal_citation(statute_act: str, cited_section: str) -> Dict[str, Any]:
    """Validates whether a cited section actually exists in recognized Bangladeshi enactments."""
    lookup = get_statute_by_section(act_name=statute_act, section_number=cited_section)
    if lookup.get("found"):
        return {
            "valid": True,
            "act": lookup["act"],
            "section": lookup["section"],
            "title": lookup["title"],
            "confidence": 1.0,
        }
    return {
        "valid": False,
        "reason": f"No authentic statutory record found for {cited_section} of {statute_act}.",
        "confidence": 0.0,
    }


# ==========================================
# TOOL 5: Semantic Statute Search (e5 over 35k-section corpus)
# ==========================================
MIN_DENSE_SCORE = 0.36
UNFILTERED_FALLBACK_SCORE = 0.42


@mcp.tool()
async def search_statutes(query: str, act_name: str = "", max_results: int = 5) -> List[Dict[str, Any]]:
    """Semantic search across the verified Bangladesh statute corpus (38,378 sections,
    1,384 acts from bdlaws.minlaw.gov.bd). Finds relevant sections by MEANING, not just
    section numbers. Optionally restrict to one act via act_name."""
    if not query or not query.strip():
        return []

    act_stored = resolve_act_robust(act_name) if act_name else None
    q_filter = None
    if act_stored:
        q_filter = models.Filter(must=[
            models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=act_stored))
        ])
    formatted_query = query.strip()
    if not formatted_query.lower().startswith("query:"):
        formatted_query = f"query: {formatted_query}"

    def _run_dense(filt):
        resp = vector_manager.client.query_points(
            collection_name=vector_manager.collection_name,
            query=models.Document(text=formatted_query, model="intfloat/multilingual-e5-small"),
            query_filter=filt,
            limit=max_results + 2,
            with_payload=True,
        )
        out = []
        for hit in resp.points:
            payload = hit.payload or {}
            meta = payload.get("metadata", {}) or {}
            out.append({
                "act": meta.get("act") or payload.get("act", ""),
                "section": meta.get("section") or payload.get("section", ""),
                "title": meta.get("title") or payload.get("title", ""),
                "snippet": (payload.get("text") or payload.get("content") or "")[:400],
                "score": round(float(getattr(hit, "score", 0.0)), 3),
            })
        return out

    try:
        results = [h for h in await asyncio.to_thread(_run_dense, q_filter) if h["score"] >= MIN_DENSE_SCORE]

        if act_stored and len(results) < 2:
            for h in await asyncio.to_thread(_run_dense, None):
                if h["score"] >= UNFILTERED_FALLBACK_SCORE:
                    h["score"] = round(h["score"] * 0.9, 3)
                    results.append(h)
    except Exception as exc:
        logger.error(f"[MCP search_statutes] failed: {exc}")
        return [{"error": f"Statute search failed: {exc}"}]

    seen, out = set(), []
    for h in sorted(results, key=lambda x: -x["score"]):
        key = (h["act"], h["section"])
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
        if len(out) >= max_results:
            break
    return out


# ==========================================
# TOOL 6: Repealed / In-Force Act Checker (Anti-Repeal Shield)
# ==========================================
REPEALED_REPLACEMENTS = {
    "cyber security act, 2023": "সাইবার সুরক্ষা আইন, ২০২৬",
    "digital security act, 2018": "সাইবার সুরক্ষা আইন, ২০২৬",
    "copyright act, 2000": "কপিরাইট আইন, ২০২৩",
}

_bdlaws_index_cache: Optional[List[Dict[str, Any]]] = None


def _load_bdlaws_index() -> List[Dict[str, Any]]:
    global _bdlaws_index_cache
    if _bdlaws_index_cache is None:
        p = Path(__file__).resolve().parents[2] / "data" / "laws" / "bdlaws_index.json"
        try:
            _bdlaws_index_cache = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning(f"[MCP] bdlaws_index.json unavailable: {exc}")
            _bdlaws_index_cache = []
    return _bdlaws_index_cache


@mcp.tool()
def check_act_status(act_name: str) -> Dict[str, Any]:
    """Is a Bangladesh act currently IN FORCE or REPEALED? Detects repealed acts
    (e.g. Cyber Security Act 2023 -> replaced by Cyber Protection Act 2026) so AI
    assistants never cite dead law. Checks: known replacement chains, the official
    bdlaws chronological index '[রহিত]' markers, and presence in the verified corpus."""
    raw = (act_name or "").strip()
    if not raw:
        return {"status": "unknown", "query": raw, "reason": "Empty act name."}

    canonical = resolve_act_robust(raw)

    replaced_by = None
    candidates = {raw.lower()}
    if canonical:
        candidates.add(canonical.lower())
    for c in candidates:
        if c in REPEALED_REPLACEMENTS:
            replaced_by = REPEALED_REPLACEMENTS[c]
            break

    def _norm_for_match(s: str) -> str:
        return re.sub(r"\s+", " ", normalize_act(s or "")).strip()

    index_hit = None
    targets = {_norm_for_match(raw)}
    if canonical:
        targets.add(_norm_for_match(canonical))
    for entry in _load_bdlaws_index():
        t_norm = _norm_for_match(entry.get("title", ""))
        if t_norm and t_norm in targets:
            index_hit = entry.get("title", "")
            break
    repealed_marker = bool(index_hit and ("[রহিত]" in index_hit or "[Repealed]" in index_hit))

    present = False
    section_count = 0
    lookup = canonical or raw
    try:
        pts, _ = vector_manager.client.scroll(
            collection_name=vector_manager.collection_name,
            scroll_filter=models.Filter(must=[
                models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=lookup))
            ]),
            limit=1,
            with_payload=False,
        )
        present = len(pts) > 0
        if present:
            cnt = vector_manager.client.count(
                vector_manager.collection_name,
                exact=True,
                count_filter=models.Filter(must=[
                    models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=lookup))
                ]),
            )
            section_count = cnt.count
    except Exception as exc:
        logger.warning(f"[MCP check_act_status] corpus check failed: {exc}")

    status = "repealed" if (replaced_by or repealed_marker) else ("in_force" if present else "unknown")
    result = {
        "query": raw,
        "canonical_name": canonical or raw,
        "status": status,
        "present_in_corpus": present,
        "corpus_sections": section_count,
        "bdlaws_index_entry": index_hit,
    }
    if repealed_marker:
        result["replaced_by"] = replaced_by or "(see bdlaws for the successor act)"
    elif replaced_by:
        result["replaced_by"] = replaced_by
    if status == "repealed":
        result["warning"] = (
            f"DO NOT cite '{raw}' — it is repealed."
            + (f" Cite '{result['replaced_by']}' instead." if result.get("replaced_by") else "")
        )
    recent_amendments = latest_amendments_for(canonical or raw)
    if recent_amendments:
        result["recent_amendments"] = recent_amendments
    return result


# ==========================================
# TOOL 7: Act Table of Contents
# ==========================================
@mcp.tool()
def list_act_sections(act_name: str, limit: int = 60) -> List[Dict[str, Any]]:
    """Table of contents: lists the sections of a Bangladesh act from the verified
    corpus, sorted in section order. Browse an act before drilling into sections."""
    act_stored = resolve_act_robust(act_name)
    if not act_stored:
        return [{"error": f"Act '{act_name}' was not found in the verified corpus. Try search_statutes instead."}]

    try:
        pts, _ = vector_manager.client.scroll(
            collection_name=vector_manager.collection_name,
            scroll_filter=models.Filter(must=[
                models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=act_stored))
            ]),
            limit=500,
            with_payload=True,
        )
    except Exception as exc:
        return [{"error": f"Corpus lookup failed: {exc}"}]

    rows = []
    for p in pts:
        meta = (p.payload or {}).get("metadata", {}) or {}
        rows.append({"section": meta.get("section", ""), "title": meta.get("title", "")})

    def _section_key(r):
        m = re.search(r"\d+", str(r["section"]))
        return (int(m.group()) if m else 10 ** 9, str(r["section"]))

    rows.sort(key=_section_key)
    return rows[: max(1, min(limit, 300))]


# ==========================================
# TOOL 8: Corpus Scale Stats (cached 10 min)
# ==========================================
_stats_cache: Dict[str, Any] = {"ts": 0.0, "data": None}


def _get_corpus_stats_impl() -> Dict[str, Any]:
    now = time.time()
    if _stats_cache["data"] and now - _stats_cache["ts"] < 600:
        return _stats_cache["data"]
    cnt = vector_manager.client.count(vector_manager.collection_name, exact=True)
    acts: set = set()
    offset = None
    while True:
        pts, offset = vector_manager.client.scroll(
            collection_name=vector_manager.collection_name,
            limit=1000,
            offset=offset,
            with_payload=True,
        )
        for p in pts:
            meta = (p.payload or {}).get("metadata", {}) or {}
            a = meta.get("act_norm") or meta.get("act")
            if a:
                acts.add(a)
        if offset is None:
            break
    data = {
        "total_statute_sections": cnt.count,
        "distinct_acts": len(acts),
        "collection": vector_manager.collection_name,
        "source": "bdlaws.minlaw.gov.bd (verified statutory gazette)",
        "tools_available": [
            "search_statutes", "get_statute_by_section", "verify_legal_citation",
            "check_act_status", "list_act_sections", "get_corpus_stats",
            "search_live_bd_judgements", "search_case_law_by_topic",
        ],
    }
    _stats_cache.update(ts=now, data=data)
    return data


@mcp.tool()
def get_corpus_stats() -> Dict[str, Any]:
    """Scale of the verified Bangladesh legal corpus: total statute sections and
    distinct acts available through this server (cached for 10 minutes)."""
    try:
        return _get_corpus_stats_impl()
    except Exception as exc:
        return {"error": f"Stats unavailable: {exc}"}


# ==========================================
# MCP Resources & Prompt Templates
# ==========================================
@mcp.resource("legal://corpus")
def corpus_resource() -> str:
    """Overview of the Bangladesh legal corpus exposed by this server."""
    try:
        d = _get_corpus_stats_impl()
        return (
            f"Bangladesh Legal Corpus — {d['total_statute_sections']} statute sections across "
            f"{d['distinct_acts']} distinct acts (source: {d['source']}). "
            f"Tools: {', '.join(d['tools_available'])}."
        )
    except Exception as exc:
        return f"Corpus overview unavailable: {exc}"


@mcp.resource("legal://acts/{act_name}")
def act_resource(act_name: str) -> str:
    """In-force status + section list for one act (browsable resource)."""
    act_decoded = unquote(act_name)
    status = check_act_status(act_decoded)
    lines = [
        f"Act: {status.get('canonical_name', act_decoded)}",
        f"Status: {status.get('status', 'unknown')}"
        + (f" | REPLACED BY: {status['replaced_by']}" if status.get("replaced_by") else ""),
        f"Verified corpus sections: {status.get('corpus_sections', 0)}",
        "",
        "Sections:",
    ]
    for row in list_act_sections(act_decoded, limit=100):
        if "error" in row:
            lines.append(row["error"])
        else:
            lines.append(f"  {row['section']} — {row['title']}")
    return "\n".join(lines)


@mcp.prompt()
def legal_research_prompt(topic: str) -> str:
    """Structured Bangladesh-law research workflow for any AI assistant."""
    return (
        f"Research Bangladesh law on: {topic}\n\n"
        "Workflow:\n"
        "1. search_statutes (semantic) to find relevant sections; use get_statute_by_section for verbatim text.\n"
        "2. check_act_status BEFORE citing any act — never cite a repealed act.\n"
        "3. search_case_law_by_topic for live High Court / Supreme Court precedents.\n"
        "4. Cite act + section number for every legal claim. Say 'not found' rather than inventing a provision."
    )


@mcp.prompt()
def audit_contract_prompt(contract_text: str) -> str:
    """Bangladesh-law contract audit workflow."""
    return (
        "Audit the following contract under Bangladesh law (The Contract Act 1872 s.27/56/64-65/73-74, "
        "Copyright Act 2023, Cyber Protection Act 2026, PDP Act 2026, Arbitration Act 2001, Labour Act 2006):\n\n"
        f"{contract_text[:8000]}\n\n"
        "Workflow:\n"
        "1. Identify risky clauses (penalties, non-compete, IP assignment, liability caps, termination, data privacy).\n"
        "2. search_statutes for the governing provisions; verify each citation with verify_legal_citation.\n"
        "3. check_act_status for every act you plan to cite.\n"
        "4. Output: clause -> risk level -> violated law (verified) -> negotiation recommendation."
    )


# ==========================================
# Backend-Internal Tools (Mail & Read-Only Supabase)
# ==========================================
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _internal_tools_enabled() -> bool:
    import sys

    raw = os.getenv("ENABLE_MCP_INTERNAL_TOOLS", "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on")
    if "--http" in sys.argv or os.getenv("ENVIRONMENT", "development").strip().lower() == "production":
        return False
    return True


@mcp.tool()
async def send_legal_email(recipient_email: str, subject: str, body: str) -> Dict[str, Any]:
    """
    Sends a legal notification or summary email using the configured Gmail API / SMTP backend.
    Disabled in production/--http unless ENABLE_MCP_INTERNAL_TOOLS=true.
    """
    if not _internal_tools_enabled():
        return {"sent": False, "error": "Internal MCP tools are disabled (ENABLE_MCP_INTERNAL_TOOLS=false)."}
    clean_to = (recipient_email or "").strip()
    if not _EMAIL_RE.match(clean_to):
        return {"sent": False, "error": "Invalid recipient email address."}

    clean_subject = (subject or "ContractMind Notification").strip()[:200]
    clean_body = (body or "")[:20000]
    from app.services.email_service import _send_email

    ok = await _send_email(clean_to, clean_subject, clean_body)
    return {"sent": bool(ok), "recipient": clean_to, "subject": clean_subject}


_ALLOWED_MCP_TABLES = {
    "contracts",
    "contract_memos",
    "lawyer_profiles",
    "metric_events",
    "chat_sessions",
    "docs_config",
}
_FORBIDDEN_SQL_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|copy|execute|call|vacuum|pragma|attach|detach|pg_read_file|pg_read_binary_file|pg_ls_dir|pg_stat_file|dblink|query_to_xml|lo_import|lo_export)\b",
    re.IGNORECASE,
)
_TABLE_REF_RE = re.compile(r"\b(?:from|join)\s+([a-zA-Z_][a-zA-Z0-9_.]*)", re.IGNORECASE)
_FROM_COMMA_BLOCK_RE = re.compile(
    r"\bfrom\s+([a-zA-Z_][a-zA-Z0-9_.]*(?:\s+(?:as\s+)?[a-zA-Z_][a-zA-Z0-9_]*)?(?:\s*,\s*[a-zA-Z_][a-zA-Z0-9_.]*(?:\s+(?:as\s+)?[a-zA-Z_][a-zA-Z0-9_]*)?)+)",
    re.IGNORECASE,
)
_CTE_NAME_RE = re.compile(r"(?:\bwith|,)\s*([a-zA-Z_][a-zA-Z0-9_]*)\s+as\s*\(", re.IGNORECASE)


def _validate_readonly_sql(sql: str) -> tuple[bool, str]:
    cleaned = (sql or "").strip()
    if not cleaned:
        return False, "SQL query cannot be empty."
    if "--" in cleaned or "/*" in cleaned:
        return False, "SQL comments are not permitted."
    if ";" in cleaned.rstrip(";"):
        return False, "Multi-statement SQL is not permitted."
    cleaned = cleaned.rstrip(";").strip()
    first_word = cleaned.split(None, 1)[0].lower()
    if first_word not in ("select", "with"):
        return False, "Only read-only SELECT queries are permitted."
    if _FORBIDDEN_SQL_RE.search(cleaned):
        return False, "Write, DDL, or restricted system-function statements are not permitted."
    if re.search(r"\b(?:pg_catalog|information_schema)\b", cleaned, re.IGNORECASE):
        return False, "System catalog schemas are not permitted."

    cte_aliases = {m.group(1).lower() for m in _CTE_NAME_RE.finditer(cleaned)}
    referenced = [m.group(1).split(".")[-1].lower() for m in _TABLE_REF_RE.finditer(cleaned)]
    # Also extract comma-joined table names (e.g. "FROM contracts c, users u")
    for block_match in _FROM_COMMA_BLOCK_RE.finditer(cleaned):
        for item in block_match.group(1).split(","):
            tok = item.strip().split()[0] if item.strip() else ""
            if tok:
                referenced.append(tok.split(".")[-1].lower())
    physical_refs = [t for t in referenced if t not in cte_aliases]
    if not physical_refs:
        return False, "Query must reference an allowed table."
    disallowed = [t for t in physical_refs if t not in _ALLOWED_MCP_TABLES]
    if disallowed:
        return False, f"Access denied for table(s): {', '.join(sorted(set(disallowed)))}."
    return True, cleaned


@mcp.tool()
async def query_supabase_readonly(sql: str, limit: int = 25) -> Dict[str, Any]:
    """
    Executes a validated read-only SELECT query against safe Supabase PostgreSQL tables
    (contracts, contract_memos, lawyer_profiles, metric_events, chat_sessions, docs_config).
    Disabled unless ENABLE_MCP_INTERNAL_TOOLS=true.
    """
    if not _internal_tools_enabled():
        return {"ok": False, "error": "Internal MCP tools are disabled (ENABLE_MCP_INTERNAL_TOOLS=false).", "rows": []}
    ok, result_or_err = _validate_readonly_sql(sql)
    if not ok:
        return {"ok": False, "error": result_or_err, "rows": []}

    safe_limit = max(1, min(int(limit or 25), 100))
    from sqlalchemy import text
    from app.core.database import AsyncSessionLocal

    wrapped_sql = f"SELECT * FROM ({result_or_err}) AS _mcp_q LIMIT {safe_limit}"
    try:
        async with AsyncSessionLocal() as db:
            async with db.begin():
                bind = db.get_bind()
                if bind is not None and getattr(bind.dialect, "name", "") == "postgresql":
                    await db.execute(text("SET LOCAL TRANSACTION READ ONLY;"))
                    await db.execute(text("SET LOCAL statement_timeout = '5000ms';"))
                res = await db.execute(text(wrapped_sql))
                rows = [dict(row._mapping) for row in res.fetchall()]
        return {"ok": True, "row_count": len(rows), "rows": rows}
    except Exception as exc:
        logger.error(f"[MCP Supabase] Read-only query failed: {exc}")
        return {"ok": False, "error": "Database query failed.", "rows": []}


@mcp.tool()
async def get_supabase_contract_status(contract_id: int) -> Dict[str, Any]:
    """
    Retrieves non-PII audit and HITL verification status for a contract from Supabase PostgreSQL.
    Disabled unless ENABLE_MCP_INTERNAL_TOOLS=true.
    """
    if not _internal_tools_enabled():
        return {"found": False, "error": "Internal MCP tools are disabled (ENABLE_MCP_INTERNAL_TOOLS=false)."}
    from sqlalchemy import select
    from app.core.database import AsyncSessionLocal
    from app.models.memo import Contract, ContractMemo

    try:
        async with AsyncSessionLocal() as db:
            row = (
                await db.execute(
                    select(Contract, ContractMemo)
                    .outerjoin(ContractMemo, Contract.id == ContractMemo.contract_id)
                    .where(Contract.id == int(contract_id), Contract.deleted_at == None)
                )
            ).first()
        if not row:
            return {"found": False, "contract_id": contract_id}
        contract, memo = row
        return {
            "found": True,
            "contract_id": contract.id,
            "title": contract.title,
            "memo_id": memo.id if memo else None,
            "overall_risk": memo.overall_risk.value if memo and memo.overall_risk else None,
            "risk_score": memo.risk_score if memo else None,
            "hitl_status": memo.hitl_status.value if memo and memo.hitl_status else None,
            "lawyer_verified_at": memo.lawyer_verified_at.isoformat() if memo and memo.lawyer_verified_at else None,
            "completed_at": memo.completed_at.isoformat() if memo and memo.completed_at else None,
        }
    except Exception as exc:
        logger.error(f"[MCP Supabase] Contract status lookup failed: {exc}")
        return {"found": False, "error": "Lookup failed."}


if __name__ == "__main__":
    import sys
    if "--http" in sys.argv:
        import uvicorn
        port = int(os.environ.get("PORT", 8000))
        uvicorn.run(mcp.streamable_http_app(), host="0.0.0.0", port=port)
    else:
        mcp.run()
