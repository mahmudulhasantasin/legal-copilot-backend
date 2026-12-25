"""
Saudi Arabia JSON-direct Legal Knowledge Store (Phase 1).

Loads the pre-extracted Saudi law corpus (`data/laws/saudi/all_saudi_laws.json`)
once in memory — no Qdrant collection or embeddings are required in Phase 1.

Important data caveats preserved on every hit:
- Unofficial Bangla translation; official Arabic text is final. Not legal advice.
- Article titles and tags are editorial additions (`title_source="editorial"`),
  never statutory text.
- Lookup matches strictly on `article_no` / `section`, never on `id`
  (some source indices are offset, e.g. `labor-108` holds `Article 107`).
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "laws" / "saudi"
_CORPUS_FILE = _DATA_DIR / "all_saudi_laws.json"
_MANIFEST_FILE = _DATA_DIR / "manifest.json"

_BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

PATH_A_SCORE = 2.0

_DEFAULT_DISCLAIMER = (
    "Unofficial Bangla translation; official Arabic text is final. "
    "Not legal advice. Article titles/tags are editorial additions, not part of the law."
)

# Stopwords ignored during free-text token scoring
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "what", "how", "can",
    "are", "does", "about", "under", "law", "laws", "act", "saudi", "arabia",
    "article", "section", "please", "tell", "give", "want", "need", "should",
    "সৌদি", "আরব", "আরবে", "আরবের", "সৌদিতে", "আইন", "আইনে", "আইনের",
    "অনুচ্ছেদ", "ধারা", "কি", "কী", "কত", "কেন", "কীভাবে", "হয়", "হবে", "করে",
    "করা", "করি", "করলে", "আমার", "আমি", "একটা", "একটি", "এবং", "ও", "বা",
    "জন্য", "সম্পর্কে", "বলে", "বলেন", "জানতে", "চাই", "দিতে", "হয়", "থেকে",
    "এর", "এ", "তে", "কে", "না", "যদি", "কোনো", "কোন", "সব", "হলে", "কিভাবে",
})

# Law key -> Bengali/English/Banglish/Arabic aliases for targeted filtering
_LAW_ALIASES: Dict[str, Tuple[str, ...]] = {
    "labor": (
        "labor", "labour", "শ্রমিক", "শ্রম আইন", "সৌদি শ্রম", "নিযামুল আমাল",
        "niyamul amal", "nizam al-amal", "نظام العمل", "shrom", "srom",
    ),
    "iqama": (
        "iqama", "ইকামা", "ইকামা আইন", "বসবাস", "বসবাস আইন", "রেসিডেন্সি",
        "residency", "نظام الإقامة", "ekama", "akama",
    ),
    "tasattur": (
        "tasattur", "তাসাত্তুর", "বেনামি", "বেনামি ব্যবসা", "cover-up", "cover up",
        "anti-concealment", "concealment", "نظام مكافحة التستر",
    ),
    "basic": (
        "basic law", "basic", "মৌলিক আইন", "শাসনব্যবস্থা", "সংবিধান",
        "constitution", "النظام الأساسي",
    ),
    "ijraat": (
        "ijraat", "criminal procedure", "ফৌজদারি কার্যবিধি", "কার্যবিধি",
        "نظام الإجراءات", "গ্রেপ্তার প্রক্রিয়া",
    ),
    "drugs": (
        "drugs", "narcotics", "মাদক", "মাদকদ্রব্য", "মনোপ্রভাবক",
        "نظام مكافحة المخدرات",
    ),
    "cyber": (
        "cyber", "সাইবার", "তথ্যপ্রযুক্তি", "সাইবার অপরাধ", "anti-cyber",
        "نظام مكافحة جرائم المعلوماتية",
    ),
    "harassment": (
        "harassment", "যৌন হয়রানি", "হয়রানি", "anti-harassment",
        "نظام مكافحة جريمة التحرش",
    ),
    "trafficking": (
        "trafficking", "মানবপাচার", "মানব পাচার", "পাচার",
        "نظام مكافحة جرائم الاتجار بالأشخاص",
    ),
    "bribery": (
        "bribery", "bribe", "ঘুষ", "ঘুষবিরোধী", "anti-bribery",
        "نظام مكافحة الرشوة",
    ),
}

# Bilingual concept expansion (helps keyword search bridge English/Banglish/Bangla)
_CONCEPT_EXPANSIONS: List[Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]] = [
    # (trigger substrings, expanded Bangla/English search terms, preferred law keys)
    (
        ("overtime", "extra hour", "extra work", "ওভারটাইম", "অতিরিক্ত কর্মঘণ্টা", "অতিরিক্ত কাজ"),
        ("ওভারটাইম", "অতিরিক্ত কর্মঘণ্টা", "অতিরিক্ত মজুরি", "৫০%", "কর্মঘণ্টা"),
        ("labor",),
    ),
    (
        ("salary", "wage", "pay", "wps", "unpaid", "বেতন", "মজুরি", "পারিশ্রমিক", "বকেয়া", "beton", "mojuri"),
        ("মজুরি", "বেতন", "মূল মজুরি", "পরিশোধ", "বকেয়া", "কর্তন"),
        ("labor",),
    ),
    (
        ("iqama", "ekama", "akama", "renew", "renewal", "residency", "ইকামা", "রিনিউ", "নবায়ন", "বসবাস", "রেসিডেন্সি"),
        ("ইকামা", "নবায়ন", "বসবাস", "মেয়াদ", "অনুমতিপত্র", "বৈধ"),
        ("iqama",),
    ),
    (
        ("leave", "vacation", "holiday", "annual leave", "sick leave", "eid", "ছুটি", "বার্ষিক ছুটি", "অসুস্থতা", "ঈদ", "মাতৃত্বকালীন", "chuti"),
        ("ছুটি", "বার্ষিক ছুটি", "ঈদ", "সবেতন", "অসুস্থতা", "মাতৃত্ব"),
        ("labor",),
    ),
    (
        ("end of service", "eosb", "gratuity", "severance", "service benefit", "সেবান্ত", "চাকরি সমাপ্তি", "গ্র্যাচুইটি", "টার্মিনেশন", "চাকরি ছাড়া", "পদত্যাগ", "resign", "terminat", "notice"),
        ("সমাপ্তি", "সেবান্ত", "পুরস্কার", "ক্ষতিপূরণ", "নোটিশ", "চুক্তির মেয়াদ", "বরখাস্ত"),
        ("labor",),
    ),
    (
        ("exit", "re-entry", "final exit", "khuruj", "খুরুজ", "এক্সিট", "প্রস্থান", "ফেরত"),
        ("প্রস্থান", "পুনঃপ্রবেশ", "বহির্গমন", "ভিসা", "ছাড়পত্র"),
        ("iqama", "labor"),
    ),
    (
        ("kafil", "kafeel", "sponsor", "kafala", "transfer", "huroob", "কফিল", "স্পনসর", "কফালা", "ট্রান্সফার", "হুরুব", "পলাতক"),
        ("কফিল", "নিয়োগকর্তা", "স্থানান্তর", "পলাতক", "দায়", "পাসপোর্ট"),
        ("iqama", "labor"),
    ),
    (
        ("working hour", "work hour", "rest", "ramadan", "shift", "কর্মঘণ্টা", "কাজের সময়", "বিশ্রাম", "রমজান"),
        ("কর্মঘণ্টা", "দৈনিক", "সাপ্তাহিক", "বিশ্রাম", "রমজান", "ঘণ্টা"),
        ("labor",),
    ),
    (
        ("passport", "পাসপোর্ট"),
        ("পাসপোর্ট", "বৈধ পাসপোর্ট", "আটকে", "সংরক্ষণ"),
        ("iqama", "labor"),
    ),
    (
        ("contract", "agreement", "probation", "চুক্তি", "কর্মচুক্তি", "নিয়োগ", "প্রবেশন"),
        ("কর্মচুক্তি", "চুক্তি", "পরীক্ষামূলক", "লিখিত", "নিয়োগকর্তা"),
        ("labor",),
    ),
    (
        ("complaint", "dispute", "labor court", "labour court", "অভিযোগ", "বিরোধ", "শ্রম আদালত", "মামলা"),
        ("বিরোধ", "অভিযোগ", "শ্রম আদালত", "নিষ্পত্তি", "দণ্ড", "মামলা"),
        ("labor",),
    ),
    (
        ("tasattur", "তাসাত্তুর", "বেনামি", "cover-up", "cover up", "illegal business"),
        ("বেনামি", "তাসাত্তুর", "ব্যবসা", "দণ্ড", "কারাদণ্ড", "জরিমানা"),
        ("tasattur",),
    ),
    (
        ("cyber", "blackmail", "hack", "defam", "social media", "সাইবার", "ব্ল্যাকমেইল", "হ্যাক", "ছবি", "ভিডিও", "অপবাদ", "প্রতারণা"),
        ("সাইবার", "তথ্যপ্রযুক্তি", "কম্পিউটার", "অপরাধ", "শাস্তি", "জরিমানা"),
        ("cyber",),
    ),
    (
        ("drug", "narcotic", "alcohol", "মাদক", "গাঁজা", "ইয়াবা", "হেরোইন", "মদ"),
        ("মাদক", "মাদকদ্রব্য", "পাচার", "সেবন", "মৃত্যুদণ্ড", "কারাদণ্ড"),
        ("drugs",),
    ),
    (
        ("harass", "sexual", "হয়রানি", "যৌন"),
        ("হয়রানি", "যৌন হয়রানি", "শাস্তি", "কারাদণ্ড", "অভিযোগ"),
        ("harassment",),
    ),
    (
        ("traffick", "forced labor", "forced labour", "মানবপাচার", "পাচার", "বাধ্যতামূলক শ্রম"),
        ("মানবপাচার", "পাচার", "শোষণ", "বাধ্যতামূলক", "ভুক্তভোগী"),
        ("trafficking",),
    ),
    (
        ("bribe", "bribery", "corruption", "ঘুষ", "দুর্নীতি"),
        ("ঘুষ", "সরকারি কর্মচারী", "জরিমানা", "কারাদণ্ড"),
        ("bribery",),
    ),
    (
        ("arrest", "detention", "bail", "police", "investigation", "witness", "lawyer", "গ্রেপ্তার", "আটক করেছে", "আটক করা", "জামিন", "পুলিশ", "তদন্ত", "সাক্ষী", "আইনজীবী"),
        ("গ্রেপ্তার", "আটক", "জামিন", "তদন্ত", "আদালত", "আইনজীবী", "অধিকার"),
        ("ijraat", "basic"),
    ),
    (
        ("injury", "accident", "medical", "health", "দুর্ঘটনা", "চিকিৎসা", "আহত"),
        ("দুর্ঘটনা", "আহত", "চিকিৎসা", "কর্মক্ষেত্রে", "ক্ষতিপূরণ"),
        ("labor",),
    ),
]

_ARTICLE_REF_RE = re.compile(
    r"(?:"
    r"(?:article|art\.?|section|sec\.?|অনুচ্ছেদ|ধারা|dhara[ry]?|onucched)\s*[:\-]?\s*([0-9০-৯]+[A-Za-z]?)"
    r"|"
    r"([0-9০-৯]+[A-Za-z]?)\s*(?:নং\s*|no\.?\s*)?(?:article|section|অনুচ্ছেদ|ধারা|dhara[ry]?|onucched)"
    r")",
    re.IGNORECASE,
)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0980-\u09FF\u0600-\u06FF]+")


def normalize_digits(text: str) -> str:
    """Convert Bengali digits (০-৯) to ASCII digits (0-9)."""
    return (text or "").translate(_BN_TO_EN_DIGITS)


def _law_key_from_doc(doc: Dict[str, Any]) -> str:
    return str(doc.get("id") or "").split("-")[0].strip().lower()


def _is_regulation_doc(doc: Dict[str, Any]) -> bool:
    return "-reg-" in str(doc.get("id") or "")


@lru_cache(maxsize=1)
def load_saudi_manifest() -> Dict[str, Any]:
    if not _MANIFEST_FILE.exists():
        logger.warning(f"[SaudiLaws] Manifest not found at {_MANIFEST_FILE}")
        return {"disclaimer": _DEFAULT_DISCLAIMER, "totals": {}}
    with _MANIFEST_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_saudi_corpus() -> Tuple[Dict[str, Any], ...]:
    if not _CORPUS_FILE.exists():
        logger.warning(f"[SaudiLaws] Corpus not found at {_CORPUS_FILE}")
        return ()
    with _CORPUS_FILE.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, list):
        return ()
    return tuple(doc for doc in raw if isinstance(doc, dict) and (doc.get("text") or "").strip())


def get_saudi_corpus_stats() -> Dict[str, Any]:
    manifest = load_saudi_manifest()
    docs = load_saudi_corpus()
    totals = manifest.get("totals") or {}
    articles_count = totals.get("articles") or sum(1 for d in docs if not _is_regulation_doc(d))
    regs_count = totals.get("regulations") or sum(1 for d in docs if _is_regulation_doc(d))
    return {
        "laws": totals.get("laws") or len(manifest.get("per_law") or {}),
        "articles": int(articles_count),
        "regulations": int(regs_count),
        "total_docs": len(docs),
        "disclaimer": manifest.get("disclaimer") or _DEFAULT_DISCLAIMER,
    }


def _detect_law_keys(text: str) -> List[str]:
    low = (text or "").lower()
    matched: List[str] = []
    for law_key, aliases in _LAW_ALIASES.items():
        if any(alias.lower() in low for alias in aliases):
            matched.append(law_key)
    return matched


def _extract_article_numbers(text: str) -> List[str]:
    norm = normalize_digits(text or "")
    nums: List[str] = []
    for m in _ARTICLE_REF_RE.finditer(norm):
        raw = (m.group(1) or m.group(2) or "").strip().lower()
        if raw and raw not in nums:
            nums.append(raw)
    return nums


def _normalize_article_no(value: Any) -> str:
    raw = normalize_digits(str(value or "")).strip().lower()
    m = re.search(r"(\d+[a-z]?)", raw)
    return m.group(1) if m else raw


def _tokenize(text: str) -> List[str]:
    norm = normalize_digits(text or "").lower()
    return [t for t in _TOKEN_RE.findall(norm) if len(t) >= 2 and t not in _STOPWORDS]


def _to_hit_dict(doc: Dict[str, Any], score: float) -> Dict[str, Any]:
    text = str(doc.get("text") or "").strip()
    act = str(doc.get("act") or "Saudi Law").strip()
    section = str(doc.get("section") or "").strip()
    title = str(doc.get("title") or "").strip()
    metadata = {
        "act": act,
        "act_arabic": doc.get("act_arabic", ""),
        "act_no": doc.get("act_no", ""),
        "published_date": doc.get("published_date", ""),
        "section": section,
        "article_no": doc.get("article_no"),
        "suffix": doc.get("suffix", ""),
        "title": title,
        "title_source": doc.get("title_source", "editorial"),
        "category": doc.get("category", ""),
        "law_key": _law_key_from_doc(doc),
        "part": doc.get("part", ""),
        "chapter": doc.get("chapter", ""),
        "tags": doc.get("tags") or [],
        "amendments": doc.get("amendments", ""),
        "jurisdiction": doc.get("jurisdiction", "Saudi Arabia"),
        "jurisdiction_code": doc.get("jurisdiction_code", "sa"),
        "doc_id": doc.get("id", ""),
        "is_regulation": _is_regulation_doc(doc),
        "disclaimer": _DEFAULT_DISCLAIMER,
    }
    payload = {
        "text": text,
        "content": text,
        "metadata": metadata,
        "act": act,
        "section": section,
        "title": title,
    }
    return {
        "id": doc.get("id", ""),
        "score": round(float(score), 4),
        "text": text,
        "content": text,
        "act": act,
        "section": section,
        "title": title,
        "metadata": metadata,
        "payload": payload,
    }


def _match_doc_to_act(doc: Dict[str, Any], act_hint: str, law_keys: Sequence[str]) -> bool:
    if law_keys and _law_key_from_doc(doc) in law_keys:
        return True
    if not act_hint:
        return False
    low_hint = act_hint.lower().strip()
    doc_act = str(doc.get("act") or "").lower()
    doc_act_ar = str(doc.get("act_arabic") or "").lower()
    if low_hint in doc_act or (doc_act and doc_act in low_hint):
        return True
    if doc_act_ar and (low_hint in doc_act_ar or doc_act_ar in low_hint):
        return True
    hint_tokens = _tokenize(act_hint)
    if hint_tokens and any(tok in doc_act for tok in hint_tokens):
        return True
    return False


def lookup_saudi_article(act_name: str, section_number: str) -> Dict[str, Any]:
    """
    Exact verbatim lookup in the Saudi JSON corpus for the 0-credit popup drawer.
    Matches strictly on `article_no` / `section`, NEVER on `id`.
    """
    docs = load_saudi_corpus()
    clean_act = (act_name or "").strip()
    clean_sec = (section_number or "").strip()
    target_no = _normalize_article_no(clean_sec)
    law_keys = _detect_law_keys(clean_act)

    if not target_no:
        return {
            "found": False,
            "act": clean_act,
            "section": clean_sec,
            "title": "Saudi Provision",
            "title_source": "editorial",
            "verbatim_text": "",
            "bdlaws_url": "",
            "jurisdiction": "sa",
            "status": "Not Found",
            "disclaimer": _DEFAULT_DISCLAIMER,
        }

    # Prefer exact article (non-regulation) matching both act & article_no
    candidates: List[Dict[str, Any]] = []
    for doc in docs:
        doc_no = _normalize_article_no(doc.get("article_no"))
        sec_no = _normalize_article_no(doc.get("section"))
        if doc_no != target_no and sec_no != target_no:
            continue
        candidates.append(doc)

    # Sort: act match first, primary article before regulation
    if clean_act:
        act_matched = [d for d in candidates if _match_doc_to_act(d, clean_act, law_keys)]
        if act_matched:
            candidates = act_matched
        else:
            candidates = []

    candidates.sort(key=lambda d: (1 if _is_regulation_doc(d) else 0, str(d.get("section") or "")))

    if candidates:
        primary = candidates[0]
        title = str(primary.get("title") or "").strip()
        # Preserve caveat: never present editorial title as statutory text
        status = "Unofficial Bangla translation — official Arabic text is final"
        return {
            "found": True,
            "act": primary.get("act") or clean_act,
            "act_arabic": primary.get("act_arabic") or "",
            "section": primary.get("section") or f"Article {target_no}",
            "title": title or "Statutory Provision",
            "title_source": primary.get("title_source", "editorial"),
            "verbatim_text": str(primary.get("text") or "").strip(),
            "bdlaws_url": "",
            "jurisdiction": "sa",
            "status": status,
            "disclaimer": _DEFAULT_DISCLAIMER,
        }

    return {
        "found": False,
        "act": clean_act,
        "section": clean_sec,
        "title": "Saudi Provision",
        "title_source": "editorial",
        "verbatim_text": "",
        "bdlaws_url": "",
        "jurisdiction": "sa",
        "status": "Not Found in Saudi JSON pack",
        "disclaimer": _DEFAULT_DISCLAIMER,
    }


def search_saudi_laws(
    query: str,
    top_k: int = 7,
    categories: Optional[Sequence[str]] = None,
    tags: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """
    In-memory keyword, phrase, concept-expansion, and exact article-number search
    over the Saudi Arabia law corpus (963 docs: 781 articles + 182 regulations).

    Returns hit dicts matching `app/services/retriever.py` shape exactly.
    """
    docs = load_saudi_corpus()
    if not docs or not (query or "").strip():
        return []

    norm_query = normalize_digits(query).lower()
    raw_tokens = _tokenize(query)
    law_hints = set(_detect_law_keys(query))
    article_nums = _extract_article_numbers(query)

    # Expand synonyms for bilingual/Banglish queries
    expanded_terms: List[str] = list(raw_tokens)
    preferred_laws: set[str] = set(law_hints)
    for triggers, additions, pref_laws in _CONCEPT_EXPANSIONS:
        if any(trig in norm_query for trig in triggers):
            for term in additions:
                t_norm = normalize_digits(term).lower()
                if t_norm not in expanded_terms:
                    expanded_terms.append(t_norm)
            preferred_laws.update(pref_laws)

    allowed_categories = {c.strip().lower() for c in categories if c} if categories else None
    allowed_tags = {t.strip().lower() for t in tags if t} if tags else None

    scored: List[Tuple[float, Dict[str, Any]]] = []

    for doc in docs:
        doc_cat = str(doc.get("category") or "").lower()
        if allowed_categories and doc_cat not in allowed_categories:
            continue

        doc_tags = [str(t).lower() for t in (doc.get("tags") or [])]
        if allowed_tags and not any(at in dt for at in allowed_tags for dt in doc_tags):
            continue

        doc_law = _law_key_from_doc(doc)
        is_reg = _is_regulation_doc(doc)
        doc_art_no = _normalize_article_no(doc.get("article_no"))
        doc_title = normalize_digits(str(doc.get("title") or "")).lower()
        doc_tags_blob = " ".join(normalize_digits(t) for t in doc_tags)
        doc_act_blob = normalize_digits(
            f"{doc.get('act', '')} {doc.get('act_arabic', '')} {doc.get('part', '')} {doc.get('chapter', '')}"
        ).lower()
        doc_text = normalize_digits(str(doc.get("text") or "")).lower()

        score = 0.0

        # Path A: exact article-number match
        if article_nums and doc_art_no in article_nums:
            if not law_hints or doc_law in law_hints:
                score += PATH_A_SCORE if not is_reg else (PATH_A_SCORE - 0.5)
                if doc_law in law_hints:
                    score += 0.6

        # Path B: weighted keyword / phrase scoring
        matched_term_count = 0
        for term in expanded_terms:
            hit_any = False
            if term in doc_title:
                score += 4.0
                hit_any = True
            if term in doc_tags_blob:
                score += 3.0
                hit_any = True
            if term in doc_act_blob:
                score += 1.5
                hit_any = True
            if term in doc_text:
                # Cap term frequency boost so long regulations don't drown concise articles
                tf = min(doc_text.count(term), 3)
                score += 1.0 + 0.25 * (tf - 1)
                hit_any = True
            if hit_any:
                matched_term_count += 1

        if score <= 0.0:
            continue

        # Multi-term coverage bonus
        if matched_term_count >= 2:
            score += 0.5 * (matched_term_count - 1)

        # Law hint / concept-preferred law boost
        if doc_law in law_hints:
            score += 2.0
        elif doc_law in preferred_laws:
            score += 1.2

        # Slight gentle bias for worker-core categories & primary articles on ties
        if doc_cat in ("labor", "expat"):
            score += 0.35
        if not is_reg:
            score += 0.25

        scored.append((score, doc))

    scored.sort(key=lambda pair: (-pair[0], 1 if _is_regulation_doc(pair[1]) else 0, pair[1].get("article_no") or 9999))

    results: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for score, doc in scored:
        did = str(doc.get("id") or "")
        if did and did in seen_ids:
            continue
        seen_ids.add(did)
        results.append(_to_hit_dict(doc, score))
        if len(results) >= top_k:
            break

    return results
