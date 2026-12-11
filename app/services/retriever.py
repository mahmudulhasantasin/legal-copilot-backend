import asyncio
import logging
import inspect
from collections import defaultdict
from typing import Any, Dict, List, Optional
from qdrant_client import models
from app.config import settings
from app.services.vector_store import vector_manager
from app.services.query_analyzer import analyze_query_dynamically
from app.services.legal_normalizer import (
    normalize_section, 
    normalize_act, 
    resolve_act_robust, 
    get_section_variants,
    detect_acts_in_query,
    latest_amendments_for,
    extract_year,
    extract_years,
    parse_published_date,
)

logger = logging.getLogger(__name__)

MIN_DENSE_SCORE = 0.36
UNFILTERED_FALLBACK_SCORE = 0.42
PATH_A_SCORE = 2.0
INFERRED_SCORE = 1.0
MIN_FILTERED_HITS = 2

# Small tie-breaking bonus so that, all else being equal, a newer enactment
# (e.g. a 2026 amendment) ranks above an older statute with the same relevance.
RECENCY_BONUS_PER_YEAR = 0.004
RECENCY_BONUS_CAP = 0.2
RECENCY_BASELINE_YEAR = 1990


def _extract_nested_fields(payload: Dict[str, Any]) -> tuple:
    meta = payload.get("metadata") or {}
    act = meta.get("act") or payload.get("act") or "Bangladesh Statute"
    sec = meta.get("section") or payload.get("section") or ""
    title = meta.get("title") or payload.get("title") or ""
    text = payload.get("text") or payload.get("content") or meta.get("text") or ""
    return str(act).strip(), str(sec).strip(), str(title).strip(), str(text).strip()


def _doc_key(payload: Dict[str, Any], act: str, sec: str) -> str:
    meta = payload.get("metadata") or {}
    act_key = meta.get("act_norm") or normalize_act(act) or act.lower()
    sec_key = meta.get("section_norm") or normalize_section(sec) or sec.lower()
    return f"{act_key}::{sec_key}"


def _payload_of(item) -> Dict[str, Any]:
    if hasattr(item, "payload"):
        return item.payload or {}
    if hasattr(item, "model_dump"):
        return item.model_dump().get("payload") or {}
    if isinstance(item, dict):
        return item.get("payload") or item.get("metadata") or item
    return {}


class ProductionHybridRetriever:
    def __init__(self):
        self.collection_name = settings.QDRANT_COLLECTION_NAME
        self.client = vector_manager.client

    # ---------------- Path A: Exact Section Lookup ----------------
    def _targeted_lookup(self, act: Optional[str], sections: List[str], limit: int = 12,
                         score: float = PATH_A_SCORE) -> List[tuple]:
        # Resolve canonical enactment name against full statutory alias catalog
        act_norm = resolve_act_robust(act)
        
        secs = []
        for s in sections[:6]:
            # Generate alphanumeric variants for both Bengali and English digits/subsections
            variants = get_section_variants(s)
            if variants:
                for v in variants:
                    if v and v not in secs:
                        secs.append(v)
            else:
                n = normalize_section(s)
                if n and n not in secs:
                    secs.append(n)

        if not secs:
            return []

        must_conditions = [
            models.FieldCondition(key="metadata.section_norm", match=models.MatchAny(any=secs))
        ]
        
        if act_norm:
            must_conditions.insert(
                0, models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=act_norm))
            )
        else:
            logger.info(f"[targeted_lookup] Act unknown ('{act}'), searching sections={secs} across all acts")

        try:
            points, _ = self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=models.Filter(must=must_conditions),
                limit=limit,
                with_payload=True,
                with_vectors=False,
            )
            logger.info(f"[targeted_lookup] act={act_norm} sections={secs} -> {len(points)} hits")
            
            results = []
            for p in points:
                payload = p.payload or {}
                text_content = payload.get("text") or payload.get("content") or ""
                metadata = payload.get("metadata", {})
                
                hit_dict = {
                    "id": p.id,
                    "score": score,
                    "text": text_content,
                    "content": text_content,
                    "act": metadata.get("act", ""),
                    "section": metadata.get("section", ""),
                    "title": metadata.get("title", ""),
                    "metadata": metadata,
                    "payload": payload
                }
                results.append((hit_dict, score))
            return results
            
        except Exception as e:
            logger.error(f"[targeted_lookup] failed: {e}")
            return []

    # ---------------- Path B: Dense Semantic Search ----------------
    def _run_dense(self, search_text: str, limit: int, q_filter, act_norm: Optional[str]):
        sig = inspect.signature(vector_manager.similarity_search)
        if q_filter is not None and "query_filter" in sig.parameters:
            return vector_manager.similarity_search(search_text, limit=limit, query_filter=q_filter)
        if q_filter is not None and "filter" in sig.parameters:
            return vector_manager.similarity_search(search_text, limit=limit, filter=q_filter)
        hits = vector_manager.similarity_search(search_text, limit=limit)
        if act_norm:
            hits = [
                h for h in hits
                if (_payload_of(h).get("metadata") or {}).get("act_norm") == act_norm
            ]
        return hits

    def _dense_semantic_search(self, search_text: str, act: Optional[str], limit: int = 8) -> List[tuple]:
        # Resolve canonical act identifier for metadata filtering
        act_norm = resolve_act_robust(act)
        q_filter = None
        if act_norm:
            q_filter = models.Filter(must=[
                models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=act_norm))
            ])

        results = []
        try:
            hits = self._run_dense(search_text, limit, q_filter, act_norm)
            for h in hits:
                score = h.get("score") if isinstance(h, dict) else getattr(h, "score", None)
                score = 0.8 if score is None else float(score)
                if score >= MIN_DENSE_SCORE:
                    results.append((h, score))

            # High-precision fallback if filtered search yields fewer than MIN_FILTERED_HITS
            if act_norm and len(results) < MIN_FILTERED_HITS:
                logger.info(
                    f"[dense] Only {len(results)} hits under act={act_norm}; running high-precision unfiltered fallback."
                )
                unfiltered_hits = self._run_dense(search_text, limit, None, None)
                for uh in unfiltered_hits:
                    u_score = uh.get("score") if isinstance(uh, dict) else getattr(uh, "score", None)
                    u_score = 0.8 if u_score is None else float(u_score)
                    if u_score >= UNFILTERED_FALLBACK_SCORE:
                        # Slightly penalize unfiltered fallback so exact act matches stay on top
                        results.append((uh, u_score * 0.9))

        except Exception as e:
            logger.error(f"[dense_semantic_search] failed: {e}")
            return []

        return results

    # ---------------- Merge & Rank ----------------
    def retrieve(self, query: str, history: list = None, llm_instance=None, top_k: int = 8) -> List[Dict[str, Any]]:
        # Dynamic query analysis capable of multi-act and composite statutory extraction
        analysis = analyze_query_dynamically(query, history=history, llm_instance=llm_instance)
        explicit = analysis.explicit_sections or []
        explicit_norm = {normalize_section(s) for s in explicit}
        inferred = [s for s in (analysis.inferred_sections or []) if normalize_section(s) not in explicit_norm]

        acts_to_search, auto_expanded = self._select_acts_with_amendments(query, analysis)

        merged: Dict[str, Dict[str, Any]] = {}
        
        for act in acts_to_search:
            # Skip Path A section-number lookup on auto-expanded amendment acts,
            # because section numbers in an amending act differ from the parent act.
            if act in auto_expanded:
                path_a = []
            else:
                path_a = (
                    self._targeted_lookup(act, explicit, score=PATH_A_SCORE)
                    + self._targeted_lookup(act, inferred, score=INFERRED_SCORE)
                )
            path_b = self._dense_semantic_search(analysis.optimized_query, act, limit=top_k + 2)

            for source, results in (("A", path_a), ("B", path_b)):
                for item, score in results:
                    payload = _payload_of(item)
                    d_act, d_sec, title, text = _extract_nested_fields(payload)
                    if not text:
                        continue
                    key = _doc_key(payload, d_act, d_sec)
                    if key in merged:
                        merged[key]["score"] = max(merged[key]["score"], score) + (0.2 if source not in merged[key]["paths"] else 0.0)
                        if source not in merged[key]["paths"]:
                            merged[key]["paths"].append(source)
                    else:
                        merged[key] = {
                            "id": key,
                            "act": d_act,
                            "section": d_sec,
                            "title": title,
                            "text": text,
                            "content": text,
                            "metadata": payload.get("metadata") or payload,
                            "payload": payload,
                            "score": score,
                            "paths": [source],
                        }

        # Recency boost: keep only the latest published_date per Act+Section
        deduped = self._dedup_by_latest_date(list(merged.values()))
        ranked = sorted(
            deduped,
            key=lambda x: (x["score"] + self._recency_bonus(x), x["score"]),
            reverse=True,
        )
        # Ensure auto-expanded amendment/successor acts never crowd out all
        # sections of the primary/parent act (e.g. Labour Amendment 2026 vs Labour Act 2006).
        primary_acts = {a for a in acts_to_search if a and a not in auto_expanded}
        if auto_expanded and primary_acts and len(ranked) > top_k:
            min_primary = max(2, top_k // 2)
            primary_hits = [r for r in ranked if r.get("act") in primary_acts]
            if primary_hits:
                selected = []
                selected_ids = set()
                for r in ranked[:top_k]:
                    selected.append(r)
                    selected_ids.add(r["id"])
                cur_primary = sum(1 for r in selected if r.get("act") in primary_acts)
                if cur_primary < min(min_primary, len(primary_hits)):
                    needed = min(min_primary, len(primary_hits)) - cur_primary
                    extra_primary = [r for r in primary_hits if r["id"] not in selected_ids][:needed]
                    non_primary = [r for r in selected if r.get("act") not in primary_acts]
                    keep_primary = [r for r in selected if r.get("act") in primary_acts]
                    combined = keep_primary + extra_primary + non_primary[: max(0, top_k - len(keep_primary) - len(extra_primary))]
                    return sorted(
                        combined,
                        key=lambda x: (x["score"] + self._recency_bonus(x), x["score"]),
                        reverse=True,
                    )[:top_k]
        return ranked[:top_k]

    # ---------------- Act selection ----------------
    @staticmethod
    def _select_acts_with_amendments(query: str, analysis) -> tuple:
        """
        Decide which acts to query, tracking which ones were auto-expanded
        amendment enactments (where parent-act section numbers should not be
        looked up via Path A).
        """
        explicit_acts = detect_acts_in_query(query)
        if explicit_acts:
            query_years = extract_years(query)
            expanded_explicit: List[Optional[str]] = []
            auto_expanded = set()
            for act in explicit_acts:
                if act not in expanded_explicit:
                    expanded_explicit.append(act)
                act_year = extract_year(act) or 0
                if not query_years or any(y > act_year for y in query_years):
                    for amend in latest_amendments_for(act):
                        if amend not in expanded_explicit:
                            expanded_explicit.append(amend)
                            auto_expanded.add(amend)
            logger.info(f"[retrieve] explicit acts detected in query: {expanded_explicit}")
            return expanded_explicit, auto_expanded

        analyzer_acts = [a for a in (getattr(analysis, "detected_acts", []) or []) if a]
        if not analyzer_acts:
            return [None], set()

        expanded: List[Optional[str]] = []
        auto_expanded = set()
        for act in analyzer_acts:
            if act not in expanded:
                expanded.append(act)
            canonical = resolve_act_robust(act) or act
            for amend in latest_amendments_for(canonical):
                if amend not in expanded:
                    expanded.append(amend)
                    auto_expanded.add(amend)
        return expanded, auto_expanded

    @staticmethod
    def _select_acts_to_search(query: str, analysis) -> List[Optional[str]]:
        acts, _ = ProductionHybridRetriever._select_acts_with_amendments(query, analysis)
        return acts

    # ---------------- Recency Boost ----------------
    @staticmethod
    def _recency_bonus(entry: Dict[str, Any]) -> float:
        meta = entry.get("metadata") or {}
        year = parse_published_date(str(meta.get("published_date", "")))[0]
        if not year:
            year = extract_year(meta.get("act", "")) or extract_year(entry.get("act", "")) or 0
        if not year:
            return 0.0
        bonus = (year - RECENCY_BASELINE_YEAR) * RECENCY_BONUS_PER_YEAR
        return max(0.0, min(RECENCY_BONUS_CAP, bonus))

    @staticmethod
    def _dedup_by_latest_date(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """If multiple versions of the same Act+Section exist, keep only the one
        with the latest published_date."""
        by_key: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for entry in entries:
            by_key[entry["id"]].append(entry)

        deduped = []
        for key, group in by_key.items():
            if len(group) == 1:
                deduped.append(group[0])
            else:
                latest = max(
                    group,
                    key=lambda e: parse_published_date(
                        str((e.get("metadata") or {}).get("published_date", ""))
                    ),
                )
                deduped.append(latest)
        return deduped

    async def aretrieve(self, query: str, history: list = None, llm_instance=None, top_k: int = 8):
        return await asyncio.to_thread(self.retrieve, query, history, llm_instance, top_k)


hybrid_retriever = ProductionHybridRetriever()