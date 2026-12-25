import asyncio
import re
import json
import logging
from typing import Dict, Any, List, Optional, Tuple
from app.config import settings
from app.services.legal_normalizer import check_repealed_citation

# ✅ Official MCP Client imports (handshake + session handled automatically)
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

logger = logging.getLogger(__name__)
BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def _parse_verify_tool_result(result: Any) -> bool:
    """Extract boolean `valid` flag from an MCP `verify_legal_citation` response."""
    for item in getattr(result, "content", None) or []:
        item_dict = item.model_dump() if hasattr(item, "model_dump") else item
        if isinstance(item_dict, dict) and item_dict.get("type") == "text":
            try:
                parsed_result = json.loads(item_dict.get("text", "{}"))
                return bool(parsed_result.get("valid", False))
            except json.JSONDecodeError:
                continue
    return False


# ✅ UPDATED: Official MCP Client (handles initialize handshake + Mcp-Session-Id automatically)
async def _call_remote_verify_mcp(act_name: str, section_num: str) -> bool:
    """
    Calls the standalone MCP server on Render to verify a specific statute section.
    Uses the official MCP Client for proper handshaking (initialize + session ID).
    """
    MCP_URL = getattr(settings, "MCP_SERVER_URL", "https://bd-legal-mcp-server-z1ea.onrender.com/mcp")

    # ✅ No try-except here. Let it raise so the caller can fallback to local regex.
    async with streamablehttp_client(MCP_URL) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(
                "verify_legal_citation",
                {"statute_act": act_name, "cited_section": section_num}
            )
            return _parse_verify_tool_result(result)

    return False


_DEFAULT_REMOTE_VERIFY_MCP = _call_remote_verify_mcp


async def _verify_sections_via_mcp_session(
    items: List[Tuple[str, str]],
) -> List[Optional[bool]]:
    """
    Verify multiple `(act_name, section_num)` citations over a single MCP
    Streamable HTTP session so initialize/handshake happens once per response.
    Returns a list aligned with `items` where `None` indicates an individual
    call failed and the caller should fall back to local regex.
    """
    if not items:
        return []

    mcp_url = getattr(settings, "MCP_SERVER_URL", "https://bd-legal-mcp-server-z1ea.onrender.com/mcp")
    timeout_s = float(getattr(settings, "MCP_TOOL_TIMEOUT_S", 40) or 40)

    async def _run() -> List[Optional[bool]]:
        async with streamablehttp_client(mcp_url) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                async def _call_one(act_name: str, sec_num: str) -> Optional[bool]:
                    try:
                        res = await session.call_tool(
                            "verify_legal_citation",
                            {"statute_act": act_name, "cited_section": sec_num},
                        )
                        return _parse_verify_tool_result(res)
                    except Exception as exc:
                        logger.warning(f"[MCP Verify] Tool call failed for {act_name} s.{sec_num}: {exc}")
                        return None

                return list(await asyncio.gather(*(_call_one(a, s) for a, s in items)))

    return await asyncio.wait_for(_run(), timeout=timeout_s)


class CitationVerifier:
    def __init__(self, store=None):
        self.store = store

    def verify_citations(self, text: str, context_docs: List[str]) -> Dict[str, Any]:
        """
        [LEGACY FUNCTION] Extracts statutory citations from raw text (Regex based).
        Kept for backward compatibility. Use `verify_structured_response` for the new JSON output.
        """
        if not text:
            return {"citation_verified": False, "details": "Empty answer text."}

        normalized_text = text.translate(BN_TO_EN_DIGITS)
        normalized_docs = [doc.translate(BN_TO_EN_DIGITS) for doc in (context_docs or [])]

        prefix_pattern = r"(?:Section|Sec\.|ধারা)\s*[:\-]?\s*(\d+[A-Za-z]?)"
        postfix_pattern = r"(\d+[A-Za-z]?)\s*(?:নং\s*)?ধারা"

        found_sections = set(
            re.findall(prefix_pattern, normalized_text, re.IGNORECASE)
            + re.findall(postfix_pattern, normalized_text, re.IGNORECASE)
        )

        found_sections = {
            sec for sec in found_sections
            if not (sec.isdigit() and len(sec) == 4 and 1700 <= int(sec) <= 2100)
        }

        if not found_sections:
            return {"citation_verified": True, "details": "No explicit statutory section numbers found."}

        verified_citations = []
        all_matched = True

        for sec in sorted(found_sections):
            matched = any(
                re.search(rf"\b{re.escape(sec)}\b", doc, re.IGNORECASE)
                for doc in normalized_docs
            )
            verified_citations.append({"section": sec, "verified": matched})
            if not matched:
                all_matched = False

        return {"citation_verified": all_matched, "citations": verified_citations}

    # ✅ Async: calls the remote MCP server for strict verification (BD) or local check (SA)
    async def verify_structured_response(
        self,
        parsed_json: dict,
        retrieved_docs: List[dict],
        jurisdiction: str = "bd",
    ) -> dict:
        """
        [NEW STRICT VERIFIER] Verifies the LLM's JSON output.
        - jurisdiction == "bd" (default): BD repealed-law gate + remote BD MCP (with local regex fallback).
        - jurisdiction == "sa": strictly local verification against retrieved Saudi docs
          (never hits the BD MCP server or BD repealed-law gate).
        """
        if not parsed_json:
            return {"all_valid": False, "verified_sections": [], "verified_cases": []}

        jurisdiction_norm = (jurisdiction or "bd").strip().lower()
        cited_sections = parsed_json.get("cited_sections", []) or []
        cited_cases = parsed_json.get("cited_cases", []) or []

        # 1. Prepare Context Strings from retrieved docs
        statute_docs: List[Tuple[str, str]] = []
        statute_context = ""
        precedent_context = ""
        
        for doc in retrieved_docs:
            text = doc.get("text") or doc.get("content") or ""
            text = str(text).translate(BN_TO_EN_DIGITS).lower()

            if doc.get("source_type") == "precedent":
                title = str(doc.get("title", "")).lower()
                precedent_context += f" {title} {text} "
            else:
                act = str(doc.get("act", "")).lower()
                sec = str(doc.get("section", "")).translate(BN_TO_EN_DIGITS).lower()
                doc_blob = f" {act} {sec} {text} "
                statute_docs.append((act, doc_blob))
                statute_context += doc_blob

        verified_sections = []
        all_sections_valid = True

        # 2. Saudi Phase 1 path: local verification strictly against retrieved Saudi docs
        if jurisdiction_norm == "sa":
            for sec in cited_sections:
                raw_act_name = str(sec.get("act", "")).strip()
                raw_sec_num = str(sec.get("section", "")).strip()
                sec_norm = raw_sec_num.translate(BN_TO_EN_DIGITS)
                sec_clean = re.sub(
                    r'(article|art\.?|section|sec\.?|অনুচ্ছেদ|ধারা|[\{\}\[\]\(\)])',
                    '',
                    sec_norm,
                    flags=re.IGNORECASE,
                ).strip()
                if not sec_clean:
                    continue

                sec_pat = rf"\b{re.escape(sec_clean.lower())}\b"
                act_tokens = [
                    t for t in re.findall(r"[a-z0-9\u0980-\u09ff]{3,}", raw_act_name.lower())
                    if t not in {"the", "act", "law", "saudi", "arabia", "আইন", "সৌদি"}
                ]
                if act_tokens and statute_docs:
                    is_valid = any(
                        any(tok in doc_act or tok in doc_blob for tok in act_tokens)
                        and re.search(sec_pat, doc_blob)
                        for doc_act, doc_blob in statute_docs
                    )
                else:
                    is_valid = any(
                        re.search(sec_pat, doc_blob) for _, doc_blob in statute_docs
                    ) or bool(re.search(sec_pat, statute_context))

                verified_sections.append({
                    "act": sec.get("act"),
                    "section": sec.get("section"),
                    "valid": is_valid,
                    "status": "Verified against Saudi JSON pack" if is_valid else "Unverified (not in retrieved Saudi context)",
                })
                if not is_valid:
                    all_sections_valid = False

            return {
                "all_valid": all_sections_valid,
                "verified_sections": verified_sections,
                "verified_cases": [],
            }

        # 3. Verify Statutory Sections via deterministic anti-repeal gate + MCP (with local regex fallback)
        repealed_entries: List[Dict[str, Any]] = []
        pending_sections: List[Tuple[dict, str, str]] = []
        for sec in cited_sections:
            raw_act_name = str(sec.get("act", ""))
            act_name = re.sub(r"\s*\(as amended by [^)]+\)", "", raw_act_name, flags=re.IGNORECASE).strip()
            sec_num = str(sec.get("section", ""))

            # Clean up section number just in case LLM outputs "Section 73" or "Section ১৭ (ধারা ৪৭ এর সংশোধন)"
            sec_no_parens = re.sub(r"\([^)]{5,}\)", "", sec_num)
            sec_num_clean = re.sub(
                r'(section|sec\.?|article|art\.?|ধারা|অনুচ্ছেদ|[\{\}\[\]\(\)])',
                '',
                sec_no_parens,
                flags=re.IGNORECASE,
            ).strip()

            repeal_info = check_repealed_citation(act_name, sec_num_clean or None)
            if repeal_info:
                repealed_entries.append({
                    "act": sec.get("act"),
                    "section": sec.get("section"),
                    "valid": False,
                    "currency_status": "repealed",
                    "replaced_by": repeal_info["replaced_by"],
                    "repeal_note": repeal_info["note"],
                    "status": f"Repealed — use '{repeal_info['replaced_by']}' instead",
                })
                all_sections_valid = False
                continue

            if not sec_num_clean:
                continue
            pending_sections.append((sec, act_name, sec_num_clean))

        verified_sections.extend(repealed_entries)

        mcp_outcomes: List[Optional[bool]] = [None] * len(pending_sections)
        if pending_sections:
            try:
                if _call_remote_verify_mcp is _DEFAULT_REMOTE_VERIFY_MCP:
                    mcp_outcomes = await _verify_sections_via_mcp_session(
                        [(act_name, sec_num_clean) for _, act_name, sec_num_clean in pending_sections]
                    )
                else:
                    async def _call_patched(act_name: str, sec_num_clean: str) -> Optional[bool]:
                        try:
                            return bool(await _call_remote_verify_mcp(act_name, sec_num_clean))
                        except Exception as exc:
                            logger.warning(f"[MCP Verify] Failed (likely 502/Timeout). Falling back to local regex: {exc}")
                            return None

                    mcp_outcomes = list(
                        await asyncio.gather(
                            *(_call_patched(act_name, sec_num_clean) for _, act_name, sec_num_clean in pending_sections)
                        )
                    )
            except Exception as e:
                logger.warning(f"[MCP Verify] Failed (likely 502/Timeout). Falling back to local regex: {e}")

        for (sec, act_name, sec_num_clean), remote_valid in zip(pending_sections, mcp_outcomes):
            if remote_valid is None:
                sec_pat = rf"\b{re.escape(sec_num_clean.lower())}\b"
                act_tokens = [t for t in re.findall(r"[a-z0-9\u0980-\u09ff]{3,}", act_name.lower()) if t not in {"the", "act", "bangladesh", "code", "ordinance", "আইন"}]
                if act_tokens and statute_docs:
                    is_valid = any(
                        any(tok in doc_act or tok in doc_blob for tok in act_tokens)
                        and re.search(sec_pat, doc_blob)
                        for doc_act, doc_blob in statute_docs
                    )
                else:
                    is_valid = bool(re.search(sec_pat, statute_context))
            else:
                is_valid = bool(remote_valid)

            verified_sections.append({
                "act": sec.get("act"),
                "section": sec.get("section"),
                "valid": is_valid,
                "status": "Verified via MCP" if is_valid else "Unverified (Hallucination suspected)"
            })
            if not is_valid:
                all_sections_valid = False

        # 3. Verify Case Laws (Substring match against fetched web results)
        verified_cases = []
        all_cases_valid = True

        for case in cited_cases:
            case_name = str(case.get("case_name", "")).lower().strip()

            if not case_name or len(case_name) < 5:
                continue

            is_valid = case_name in precedent_context

            verified_cases.append({
                "case_name": case.get("case_name"),
                "valid": is_valid,
                "status": "Verified" if is_valid else "Unverified (Hallucination suspected)"
            })
            if not is_valid:
                all_cases_valid = False

        return {
            "all_valid": all_sections_valid and all_cases_valid,
            "verified_sections": verified_sections,
            "verified_cases": verified_cases
        }


# Global singleton instance for agents
verifier = CitationVerifier()
