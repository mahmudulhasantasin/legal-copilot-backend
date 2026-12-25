# -*- coding: utf-8 -*-
"""
Extract Saudi law corpus (Bangla translation) from the "Ayn-Sathi Saudi Arabia"
Claude artifact and convert it to this project's law-corpus JSON format
(same shape as data/laws/all_bangladesh_laws.json, consumed by
scripts/reingest_small.py).

Source artifact page : https://claude.ai/artifact/XoG7g1oacngEHByCoSYGQw
Source frame (HTML)  : embedded in the artifact page; it contains
                       ``window.DATA={...}`` (per-law article lists) plus a
                       ``const LAWS={...}`` metadata block in the app script.

The artifact site itself states (About page / footer):
  - Article texts are verbatim Bangla translations of the official Arabic text.
  - Article TITLES and topic tags were added by the editor (not part of law).
  - Unofficial translation; official Arabic text is final. Not legal advice.
Those titles are preserved here with ``title_source="editorial"`` so citation
code never presents them as statutory text.

Outputs (under data/laws/saudi/):
  all_saudi_laws.json  flat RAG corpus: 1 doc per article (no>0) + 1 doc per
                       nested regulation, BD-compatible fields + SA extras.
  <law_key>.json       per-law file with full metadata + raw article items
                       (including the no=0 royal-decree intro item, kept for
                       provenance but excluded from the RAG corpus).
  manifest.json        counts, source URLs, disclaimer, extraction note.

Usage:
  python scripts/extract_saudi_laws.py                 # fetch frame URL below
  python scripts/extract_saudi_laws.py --html saved.html
  python scripts/extract_saudi_laws.py --url <frame-url>

If the frame URL token expires, open the artifact in a browser, copy the
iframe URL (…frame.claudeusercontent.com/_f/…) and pass it via --url.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DEFAULT_FRAME_URL = (
    "https://f967b02d-b741-4f76-80d7-6c8f78ecd570.frame.claudeusercontent.com"
    "/_f/1797064313-f7b9/?__frame_v=manifest.1fd90919a95e1787.json"
)
ARTIFACT_URL = "https://claude.ai/artifact/XoG7g1oacngEHByCoSYGQw"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "laws" / "saudi"
EXTRACTED_AT = "2026-12-25"

# Law metadata copied from the artifact's LAWS block:
# key -> (Bangla title, Arabic title, description incl. decree no/date, category)
LAWS = {
    "basic": ("শাসনব্যবস্থার মৌলিক আইন", "النظام الأساسي للحكم",
              "রাজকীয় আদেশ নং আ/৯০, তারিখ ২৭/৮/১৪১২ হি.। রাষ্ট্রের ভিত্তি, শাসনব্যবস্থা, অধিকার ও কর্তব্য, বিচার বিভাগ ও রাষ্ট্রীয় কর্তৃপক্ষ।", "basic"),
    "tasattur": ("বেনামি ব্যবসা (তাসাত্তুর) দমন আইন", "نظام مكافحة التستر",
                 "রাজকীয় ফরমান নং ম/৪, তারিখ ১/১/১৪৪২ হি.। সৌদির নামে বিদেশির ব্যবসা চালানো — অপরাধ, শাস্তি, জরিমানা ও পুরস্কার।", "expat"),
    "drugs": ("মাদকদ্রব্য ও মনোপ্রভাবক পদার্থ নিয়ন্ত্রণ আইন", "نظام مكافحة المخدرات والمؤثرات العقلية",
              "রাজকীয় ফরমান নং ম/৩৯, তারিখ ৮/৭/১৪২৬ হি.। চোরাচালান, বিক্রি, সেবন ও দখলের অপরাধ, শাস্তি এবং চিকিৎসা।", "criminal"),
    "cyber": ("সাইবার অপরাধ দমন আইন", "نظام مكافحة جرائم المعلوماتية",
              "রাজকীয় ফরমান নং ম/১৭, তারিখ ৮/৩/১৪২৮ হি.। অনলাইনে মানহানি, হ্যাকিং, গোপনীয়তা লঙ্ঘন ও প্রতারণার শাস্তি।", "criminal"),
    "harassment": ("যৌন হয়রানি প্রতিরোধ আইন", "نظام مكافحة جريمة التحرش",
                   "রাজকীয় ফরমান নং ম/৯৬, তারিখ ১৬/৯/১৪৩৯ হি.। হয়রানির সংজ্ঞা, অভিযোগ, কর্মস্থলের দায়িত্ব ও শাস্তি।", "criminal"),
    "trafficking": ("মানবপাচার অপরাধ দমন আইন", "نظام مكافحة جرائم الاتجار بالأشخاص",
                    "রাজকীয় ফরমান নং ম/৪০, তারিখ ২১/৭/১৪৩০ হি.। জোরপূর্বক শ্রম, পাচার ও শোষণের শাস্তি এবং ভুক্তভোগীর সুরক্ষা।", "criminal"),
    "bribery": ("ঘুষবিরোধী আইন", "نظام مكافحة الرشوة",
                "রাজকীয় ফরমান নং ম/৩৬, তারিখ ২৯/১২/১৪১২ হি. — সংশোধনীসহ। ঘুষ দেওয়া-নেওয়া, মধ্যস্থতা ও শাস্তি।", "criminal"),
    "labor": ("সৌদি শ্রম আইন", "نظام العمل",
              "রাজকীয় ফরমান নং ম/৫১, তারিখ ২৩/৮/১৪২৬ হি. — পরবর্তী সংশোধনীসহ। নিয়োগ, কর্মচুক্তি, মজুরি, কর্মঘণ্টা, ছুটি, চাকরি সমাপ্তি, নারী ও কিশোর শ্রমিক, বিরোধ নিষ্পত্তি ও শাস্তি।", "labor"),
    "iqama": ("ইকামা (বসবাস) আইন", "نظام الإقامة",
              "রাজকীয় অনুমোদন, ১১/৯/১৩৭১ হি. — সংশোধনীসহ। বিদেশিদের প্রবেশ-প্রস্থান, ভিসা, ইকামা, অবৈধ অবস্থান, আশ্রয়দান ও বহিষ্কার।", "expat"),
    "ijraat": ("ফৌজদারি কার্যবিধি আইন", "نظام الإجراءات الجزائية",
               "রাজকীয় ফরমান নং ম/২, ২২/১/১৪৩৫ হি. ও নির্বাহী প্রবিধান — ১৪৪৫ হি. পর্যন্ত সংশোধনীসহ। গ্রেফতার, তল্লাশি, আটক, জামিন, তদন্ত, বিচার, আপিল ও রায় কার্যকর।", "criminal"),
}

HIJRI_DATE_RE = re.compile(r"[\d০-৯]+/[\d০-৯]+/[\d০-৯]+\s*হি\.")
DECREE_RE = re.compile(r"নং\s*([^\s,।]+)")


def fetch_html(url: str, html_file: str | None) -> str:
    if html_file:
        return Path(html_file).read_text(encoding="utf-8")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=120).read().decode("utf-8")


def parse_window_data(html: str) -> dict:
    marker = "window.DATA="
    start = html.find(marker)
    if start < 0:
        raise ValueError("window.DATA= not found in source HTML (frame URL expired?)")
    start += len(marker)
    data, _end = json.JSONDecoder().raw_decode(html, start)
    return data


def build_docs(data: dict) -> tuple[list[dict], dict]:
    docs: list[dict] = []
    per_law_counts: dict[str, dict] = {}
    tags_all: set[str] = set()

    for law_key, (title_bn, title_ar, desc, category) in LAWS.items():
        items = data.get(law_key) or []
        decree_m = DECREE_RE.search(desc)
        date_m = HIJRI_DATE_RE.search(desc)
        act_no = decree_m.group(1) if decree_m else ""
        published_date = date_m.group(0) if date_m else ""
        real_articles = 0
        reg_count = 0

        for idx, item in enumerate(items):
            no = int(item.get("no") or 0)
            regs = item.get("regulations") or []
            reg_count += len(regs)
            for t in item.get("tags") or []:
                tags_all.add(t)
            if no <= 0:
                continue  # royal-decree intro: kept only in per-law raw file
            real_articles += 1
            suffix = str(item.get("suffix") or "")
            section = f"Article {no}{suffix}"
            base = {
                "id": item.get("id") or f"{law_key}-{idx}",
                "act": title_bn,
                "act_arabic": title_ar,
                "category": category,
                "section": section,
                "article_no": no,
                "suffix": suffix,
                "title": item.get("title", ""),
                "title_source": "editorial",
                "text": item.get("text", ""),
                "jurisdiction": "Saudi Arabia",
                "jurisdiction_code": "sa",
                "act_no": act_no,
                "published_date": published_date,
                "act_description": desc,
                "part": item.get("part", ""),
                "chapter": item.get("chapter", ""),
                "tags": item.get("tags") or [],
                "amendments": item.get("amendments") or "",
            }
            docs.append(base)
            for reg in regs:
                reg_no = reg.get("no")
                reg_doc = dict(base)
                reg_doc.update({
                    "id": f"{base['id']}-reg-{reg_no}",
                    "section": f"Article {no}{suffix} Regulation {reg_no}",
                    "title": f"{base['title']} — প্রবিধান {reg_no}",
                    "text": reg.get("text", ""),
                    "parent_article_no": no,
                    "regulation_no": reg_no,
                })
                docs.append(reg_doc)

        per_law_counts[law_key] = {
            "title_bn": title_bn,
            "title_ar": title_ar,
            "category": category,
            "act_no": act_no,
            "published_date": published_date,
            "articles": real_articles,
            "regulations": reg_count,
            "raw_items_incl_intro": len(items),
        }

    return docs, {"per_law": per_law_counts, "topic_tags": len(tags_all)}


def main() -> None:
    ap = argparse.ArgumentParser(description="Extract Saudi laws JSON corpus from the Ayn-Sathi artifact.")
    ap.add_argument("--url", default=DEFAULT_FRAME_URL, help="Artifact frame HTML URL")
    ap.add_argument("--html", default=None, help="Local saved frame HTML file (alternative to --url)")
    args = ap.parse_args()

    html = fetch_html(args.url, args.html)
    data = parse_window_data(html)
    missing = [k for k in LAWS if k not in data]
    if missing:
        raise ValueError(f"DATA missing law keys: {missing}")

    docs, stats = build_docs(data)
    articles = sum(v["articles"] for v in stats["per_law"].values())
    regulations = sum(v["regulations"] for v in stats["per_law"].values())

    # Basic integrity checks (fail loud rather than ingest junk).
    ids = [d["id"] for d in docs]
    assert len(ids) == len(set(ids)), "duplicate doc ids"
    assert all(d["text"].strip() for d in docs), "empty text doc found"
    assert articles == 781, f"expected 781 articles, got {articles}"
    assert regulations == 182, f"expected 182 regulations, got {regulations}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    with open(OUT_DIR / "all_saudi_laws.json", "w", encoding="utf-8") as f:
        json.dump(docs, f, ensure_ascii=False, indent=1)

    for law_key, items in data.items():
        title_bn, title_ar, desc, category = LAWS[law_key]
        per_law = {
            "law_key": law_key,
            "title_bn": title_bn,
            "title_ar": title_ar,
            "description": desc,
            "category": category,
            "source_articles_note": "items include the no=0 royal-decree intro where present; titles/tags are editorial (added by artifact editor)",
            "articles": items,
        }
        with open(OUT_DIR / f"{law_key}.json", "w", encoding="utf-8") as f:
            json.dump(per_law, f, ensure_ascii=False, indent=1)

    manifest = {
        "source_artifact_url": ARTIFACT_URL,
        "source_frame_url": args.url if not args.html else f"local file: {args.html}",
        "extracted_at": EXTRACTED_AT,
        "extractor_script": "scripts/extract_saudi_laws.py",
        "jurisdiction": "Saudi Arabia",
        "jurisdiction_code": "sa",
        "totals": {
            "laws": len(LAWS),
            "articles": articles,
            "regulations": regulations,
            "rag_docs": len(docs),
            "topic_tags": stats["topic_tags"],
        },
        "per_law": stats["per_law"],
        "disclaimer": "Unofficial Bangla translation from the artifact; official Arabic text is final. Not legal advice. Article titles/tags are editorial additions, not part of the law.",
        "rag_corpus_file": "all_saudi_laws.json",
        "ingest_note": "Point scripts/reingest_small.py (parameterized) at all_saudi_laws.json with collection sa_laws_e5_small and jurisdiction='sa'. Intro items (no=0) are excluded from the RAG corpus and kept only in per-law files.",
    }
    with open(OUT_DIR / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(f"OK articles={articles} regulations={regulations} rag_docs={len(docs)} tags={stats['topic_tags']}")
    for k, v in stats["per_law"].items():
        print(f"  {k}: {v['articles']} articles, {v['regulations']} regulations ({v['category']})")
    print(f"Wrote: {OUT_DIR}/all_saudi_laws.json, per-law files, manifest.json")


if __name__ == "__main__":
    main()
