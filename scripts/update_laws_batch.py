#!/usr/bin/env python
"""Batch ingestion pipeline for newly enacted Bangladesh acts.

Brings a fresh set of gazetted acts (taken from a DOCX act list) into the
statutory corpus and the Qdrant collection so they become retrievable:

  data/laws/<slug>.json          per-act documents (existing schema)
  data/laws/all_bangladesh_laws.json   merged corpus read by reingest_small.py
  act_aliases.json               act-name resolution used by the retriever
  Qdrant bd_laws_e5_small        metadata.act_norm aligned with alias values

Phases (run in order; every phase is idempotent / re-runnable):

  build      Parse a DOCX act list, resolve bdlaws act ids, write a manifest.
  scrape     Scrape every pending act from bdlaws.minlaw.gov.bd into data/laws/.
  merge      Append scraped docs into data/laws/all_bangladesh_laws.json.
  aliases    Register act-name aliases in act_aliases.json.
  fix-norm   Align stored Qdrant metadata.act_norm with the canonical alias value.
  report     Show corpus/Qdrant coverage for every manifest act.

Examples:
  python scripts/update_laws_batch.py build --docx "C:/.../Amendment Laws of Bangladesh 2026.docx"
  python scripts/update_laws_batch.py scrape --manifest data/laws/manifest_2026.json --limit 1
  python scripts/update_laws_batch.py merge  --manifest data/laws/manifest_2026.json
  python scripts/update_laws_batch.py aliases --manifest data/laws/manifest_2026.json
  python scripts/update_laws_batch.py fix-norm --manifest data/laws/manifest_2026.json
  python scripts/update_laws_batch.py report --manifest data/laws/manifest_2026.json
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
import unicodedata

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
sys.path.insert(0, SCRIPT_DIR)
sys.path.insert(0, ROOT)

import scrape_bdlaws_act as scraper  # noqa: E402  (reuses fetch/parse/HEADERS/DELAY)

LAWS_DIR = os.path.join(ROOT, "data", "laws")
MASTER_PATH = os.path.join(LAWS_DIR, "all_bangladesh_laws.json")
INDEX_PATH = os.path.join(LAWS_DIR, "bdlaws_index.json")
ALIASES_PATH = os.path.join(ROOT, "act_aliases.json")
DEFAULT_MANIFEST = os.path.join(LAWS_DIR, "manifest_2026.json")

SCHEMA_KEYS = ["id", "act", "section", "title", "text", "jurisdiction", "act_no", "published_date"]
QDRANT_COLLECTION = "bd_laws_e5_small"
BN_DIGITS = "০১২৩৪৫৬৭৮৯"
MONTHS = (
    "জানুয়ারি|ফেব্রুয়ারি|ফেব্রুয়ারী|মার্চ|এপ্রিল|মে|জুন|জুলাই|আগস্ট|"
    "সেপ্টেম্বর|সেপ্টেম্বর|অক্টোবর|নভেম্বর|ডিসেম্বর"
)
DATE_RE = re.compile(rf"([০-৯]{{1,2}})\s*({MONTHS})\s*,?\s*(২০[০-৯]{{2}}|20\d{{2}})")
# Section number at the start of the section text/title: "২৬ক।", "12.", "348খ।"
SEC_RE = re.compile(r"^\s*([০-৯0-9]+[ক-হ]?)\s*[।.]")
BENGALI_RE = re.compile(r"[ঀ-৿]")


# ───────────────────────────── helpers ─────────────────────────────
def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    # indent=1 + default newline translation matches the existing files
    # (indent=1, CRLF on Windows) produced by scrape_bdlaws_act.py.
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def backup(path):
    stamp = time.strftime("%Y%m%d")
    dest = f"{path}.bak-{stamp}"
    if os.path.exists(dest):
        return dest
    shutil.copy2(path, dest)
    return dest


def nfc(s):
    return unicodedata.normalize("NFC", s or "").strip()


def collapse_ws(s):
    return re.sub(r"\s+", " ", nfc(s))


def aggressive(s):
    """Whitespace/punctuation-insensitive form used only as a last-resort match."""
    return re.sub(r"[\W_]+", "", collapse_ws(s).lower(), flags=re.UNICODE)


def no_year_key(key):
    """'x act, ২০২৬' -> 'x act' (year suffix removed for alias lookup)."""
    out = re.sub(r"\s*,?\s*(?:২০২৬|2026)$", "", key.strip())
    return out.strip()


def strip_leading_zeros(act_no):
    act_no = collapse_ws(act_no)
    while len(act_no) > 1 and act_no[0] in ("০", "0"):
        act_no = act_no[1:]
    return act_no


def make_slug(title, act_id, slug_owner):
    """Deterministic file/id slug: English titles get a readable slug,
    Bengali titles fall back to the stable bdlaws id."""
    if BENGALI_RE.search(title):
        base = f"bdlaws_{act_id}"
    else:
        base = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
        if not base:
            base = f"bdlaws_{act_id}"
    slug = base
    if slug in slug_owner and slug_owner[slug] != act_id:
        slug = f"{base}_{act_id}"
        n = 2
        while slug in slug_owner and slug_owner[slug] != act_id:
            slug = f"{base}_{act_id}_{n}"
            n += 1
    slug_owner[slug] = act_id
    return slug


def extract_published_date(html):
    m = DATE_RE.search(html)
    if not m:
        return ""
    day, month, year = m.group(1), m.group(2), m.group(3)
    year = "২০" + year[-2:] if year.startswith("20") else year
    return f"{day} {month}, {year}"


def validate_docs(docs, canonical_act, slug):
    problems = []
    if not docs:
        return ["no documents scraped"]
    seen = set()
    for d in docs:
        if list(d.keys()) != SCHEMA_KEYS:
            problems.append(f"{d.get('id', '?')}: schema keys mismatch {list(d.keys())}")
        if d.get("act") != canonical_act:
            problems.append(f"{d.get('id', '?')}: act field mismatch")
        if not str(d.get("text", "")).strip():
            problems.append(f"{d.get('id', '?')}: empty text")
        if d.get("jurisdiction") != "Bangladesh":
            problems.append(f"{d.get('id', '?')}: jurisdiction mismatch")
        if d.get("id") in seen:
            problems.append(f"{d.get('id', '?')}: duplicate id")
        seen.add(d.get("id"))
        if not str(d.get("id", "")).startswith(slug):
            problems.append(f"{d.get('id', '?')}: id does not start with slug {slug}")
    return problems


# ───────────────────────────── build ─────────────────────────────
def phase_build(args):
    import docx

    doc = docx.Document(args.docx)
    rows = []
    for row in doc.tables[0].rows[1:]:
        cells = [c.text.strip() for c in row.cells]
        if len(cells) >= 2 and cells[0]:
            rows.append({"title": collapse_ws(cells[0]), "act_no": strip_leading_zeros(cells[1])})
    if not rows:
        raise SystemExit("No rows parsed from DOCX table")

    index = load_json(INDEX_PATH)
    exact_map = {}
    agg_map = {}
    for entry in index:
        t = nfc(entry["title"])
        exact_map.setdefault(t, entry)
        agg_map.setdefault(aggressive(t), []).append(entry)

    # Tier 1: exact title match against the local bdlaws index.
    resolved, pending = [], []
    for i, row in enumerate(rows, 1):
        hit = exact_map.get(nfc(row["title"]))
        row["row"] = i
        if hit:
            row["act_id"] = hit["id"]
            row["act_name"] = nfc(hit["title"])
            row["match"] = "index-exact"
            resolved.append(row)
        else:
            pending.append(row)

    # Tier 2: probe bdlaws for ids newer than the local index snapshot.
    if pending:
        session = requests_session()
        start = max(e["id"] for e in index) + 1
        found, misses, scanned = {}, 0, 0
        probe_titles = {}
        while misses < 6 and scanned < 60:
            act_id = start + scanned
            scanned += 1
            try:
                html = scraper.fetch(session, f"{scraper.BASE}/act-{act_id}.html")
            except Exception:
                misses += 1
                continue
            links = re.findall(rf"act-{act_id}/section-(\d+)\.html", html)
            if not links:
                misses += 1
                continue
            misses = 0
            title = ""
            m = re.search(r'og:title"\s+content="(.*?)"', html)
            if m:
                title = m.group(1)
            if not title:
                m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
                title = m.group(1) if m else ""
            title = collapse_ws(title)
            if title:
                found[act_id] = title
                probe_titles[act_id] = title
            time.sleep(0.3)
        print(f"  probed {scanned} new bdlaws ids -> {len(found)} new acts: "
              + ", ".join(f"{i}={t[:50]}" for i, t in found.items()))

        still_pending = []
        for row in pending:
            hit_id = None
            for act_id, title in found.items():
                if nfc(title) == nfc(row["title"]):
                    hit_id = act_id
                    break
            if hit_id is None:  # containment fallback (title tags may carry affixes)
                for act_id, title in found.items():
                    if aggressive(title) == aggressive(row["title"]):
                        hit_id = act_id
                        break
            if hit_id is not None:
                row["act_id"] = hit_id
                row["act_name"] = nfc(found[hit_id])
                row["match"] = "bdlaws-probe"
                resolved.append(row)
            else:
                still_pending.append(row)
        pending = still_pending

    # Tier 3: punctuation/space-insensitive match against the index (must be unique).
    still_pending = []
    for row in pending:
        candidates = agg_map.get(aggressive(row["title"]), [])
        if len(candidates) == 1:
            row["act_id"] = candidates[0]["id"]
            row["act_name"] = nfc(candidates[0]["title"])
            row["match"] = "index-fuzzy"
            resolved.append(row)
        else:
            still_pending.append(row)
    pending = still_pending

    resolved.sort(key=lambda r: r["row"])
    if pending:
        print("  ⚠ unresolved rows:")
        for row in pending:
            print(f"    row {row['row']} [{row['act_no']}] {row['title']}")

    # Corpus membership (acts already ingested are skipped by later phases).
    corpus_acts = set()
    if os.path.exists(MASTER_PATH):
        for doc_item in load_json(MASTER_PATH):
            corpus_acts.add(collapse_ws(doc_item.get("act", "")))

    slug_owner = {}
    manifest = []
    for row in resolved:
        slug = make_slug(row["act_name"], row["act_id"], slug_owner)
        manifest.append({
            "row": row["row"],
            "act_id": row["act_id"],
            "act_name": row["act_name"],
            "act_no": row["act_no"],
            "slug": slug,
            "docx_title": row["title"],
            "match": row["match"],
            "in_corpus": collapse_ws(row["act_name"]) in corpus_acts,
        })

    save_json(args.manifest, manifest)
    in_corpus = sum(1 for m in manifest if m["in_corpus"])
    print(f"✅ manifest: {len(manifest)} acts ({in_corpus} already in corpus, "
          f"{len(manifest) - in_corpus} pending) -> {args.manifest}")


def requests_session():
    import requests

    session = requests.Session()
    session.headers.update(scraper.HEADERS)
    return session


# ───────────────────────────── scrape ─────────────────────────────
def scrape_one(entry, session):
    out_path = os.path.join(LAWS_DIR, f"{entry['slug']}.json")
    if os.path.exists(out_path):
        try:
            existing = load_json(out_path)
            problems = validate_docs(existing, entry["act_name"], entry["slug"])
            if not problems:
                print(f"  skip {entry['act_name']} (already scraped: {len(existing)} docs)")
                return len(existing)
            print(f"  re-scrape {entry['act_name']} (existing file invalid: {problems[0]})")
        except Exception as exc:
            print(f"  re-scrape {entry['act_name']} (unreadable file: {exc})")

    url = f"{scraper.BASE}/act-{entry['act_id']}.html"
    html = scraper.fetch(session, url)
    links = list(dict.fromkeys(re.findall(rf"act-{entry['act_id']}/section-(\d+)\.html", html)))
    published_date = extract_published_date(html)
    if not links:
        print(f"  ⚠ {entry['act_name']}: no section links on {url}")
        return 0

    docs, used_ids, fallbacks, empties = [], set(), 0, 0
    for pos, link in enumerate(links, 1):
        parsed = scraper.parse_section(session, entry["act_id"], link)
        time.sleep(scraper.DELAY_SECONDS)
        if not parsed:
            empties += 1
            continue
        title, text = parsed
        m = SEC_RE.match(text) or SEC_RE.match(title)
        if m:
            sec_no = m.group(1)
        else:
            sec_no = str(pos)
            fallbacks += 1
        doc_id = f"{entry['slug']}_section_{sec_no}"
        if doc_id in used_ids:
            sec_no = f"{sec_no}_{pos}"
            doc_id = f"{entry['slug']}_section_{sec_no}"
        used_ids.add(doc_id)
        docs.append({
            "id": doc_id,
            "act": entry["act_name"],
            "section": f"Section {sec_no}",
            "title": title,
            "text": text,
            "jurisdiction": "Bangladesh",
            "act_no": entry["act_no"],
            "published_date": published_date,
        })
        if pos % 25 == 0:
            print(f"    {entry['slug']}: {pos}/{len(links)}")

    problems = validate_docs(docs, entry["act_name"], entry["slug"])
    if problems:
        raise RuntimeError(f"{entry['act_name']}: " + "; ".join(problems[:5]))
    save_json(out_path, docs)
    notes = []
    if fallbacks:
        notes.append(f"{fallbacks} positional section numbers")
    if empties:
        notes.append(f"{empties} skipped pages")
    note = f" ({', '.join(notes)})" if notes else ""
    print(f"  ✅ {entry['act_name']}: {len(docs)} docs, date={published_date or '?'}{note}")
    return len(docs)


def phase_scrape(args):
    manifest = load_json(args.manifest)
    pending = [m for m in manifest if not m["in_corpus"]]
    if args.limit:
        pending = pending[: args.limit]
    print(f"Scraping {len(pending)} acts from {scraper.BASE} "
          f"(delay {scraper.DELAY_SECONDS}s per section)...")
    session = requests_session()
    total_docs, failed = 0, []
    for i, entry in enumerate(pending, 1):
        print(f"[{i}/{len(pending)}] act_id={entry['act_id']} {entry['act_name']}")
        try:
            total_docs += scrape_one(entry, session)
        except Exception as exc:
            failed.append((entry, str(exc)))
            print(f"  ❌ FAILED {entry['act_name']}: {exc}")
    print(f"\nScrape done: {total_docs} docs written, {len(failed)} acts failed")
    for entry, err in failed:
        print(f"  FAILED: [{entry['act_id']}] {entry['act_name']}: {err[:160]}")


# ───────────────────────────── merge ─────────────────────────────
def phase_merge(args):
    manifest = load_json(args.manifest)
    if not os.path.exists(MASTER_PATH):
        raise SystemExit(f"missing {MASTER_PATH}")
    master = load_json(MASTER_PATH)
    existing_ids = {d.get("id") for d in master}
    existing_acts = {collapse_ws(d.get("act", "")) for d in master}
    print(f"master before: {len(master)} docs")

    added, skipped_acts, skipped_ids, bad_files = 0, 0, 0, []
    for entry in manifest:
        path = os.path.join(LAWS_DIR, f"{entry['slug']}.json")
        if not os.path.exists(path):
            continue
        if collapse_ws(entry["act_name"]) in existing_acts and entry["in_corpus"]:
            skipped_acts += 1
            continue
        try:
            docs = load_json(path)
        except Exception as exc:
            bad_files.append((path, str(exc)))
            continue
        problems = validate_docs(docs, entry["act_name"], entry["slug"])
        if problems:
            bad_files.append((path, "; ".join(problems[:3])))
            continue
        act_key = collapse_ws(entry["act_name"])
        if act_key in existing_acts and not entry["in_corpus"]:
            print(f"  ⚠ {entry['act_name']} already present under a different file; skipping")
            skipped_acts += 1
            continue
        for d in docs:
            if d["id"] in existing_ids:
                skipped_ids += 1
                continue
            master.append(d)
            existing_ids.add(d["id"])
            added += 1
        existing_acts.add(act_key)

    if bad_files:
        print("  ⚠ invalid per-act files (not merged):")
        for path, err in bad_files:
            print(f"    {os.path.basename(path)}: {err}")
    if added == 0:
        print("Nothing new to merge.")
        return

    bak = backup(MASTER_PATH)
    print(f"backup -> {bak}")
    save_json(MASTER_PATH, master)
    print(f"master after: {len(master)} docs (+{added}, "
          f"skipped duplicate ids: {skipped_ids}, acts already present: {skipped_acts})")


# ───────────────────────────── aliases ─────────────────────────────
def phase_aliases(args):
    manifest = load_json(args.manifest)
    aliases = load_json(ALIASES_PATH)
    added, conflicts, noop = [], [], 0

    def ensure(key, value, reason):
        nonlocal noop
        key = key.strip()
        if not key:
            return
        if key in aliases:
            if aliases[key] == value:
                noop += 1
            else:
                conflicts.append((key, aliases[key], value, reason))
            return
        aliases[key] = value
        added.append((key, value, reason))

    for entry in manifest:
        canonical = nfc(entry["act_name"])
        # exact (lowercased) key — this is what resolve_act() looks up
        ensure(canonical.lower(), canonical, "with-year")
        # year-less key so "X (সংশোধন) আইন" style queries still resolve
        base = no_year_key(canonical.lower())
        if base and base != canonical.lower():
            ensure(base, canonical, "no-year")
        # raw source variant (some bdlaws titles carry ",," typos)
        raw = nfc(entry.get("docx_title", "")).lower()
        if raw and raw != canonical.lower():
            ensure(raw, canonical, "docx-variant")

    if added:
        bak = backup(ALIASES_PATH)
        save_json(ALIASES_PATH, aliases)
        print(f"backup -> {bak}")
    print(f"aliases: +{added} added, {noop} already correct, {len(conflicts)} kept-existing conflicts")
    for key, value, reason in added[:40]:
        print(f"  + [{reason}] {key!r} -> {value!r}")
    if len(added) > 40:
        print(f"  ... and {len(added) - 40} more")
    for key, old, new, reason in conflicts:
        print(f"  ⚠ conflict [{reason}] {key!r}: kept {old!r} (wanted {new!r})")


# ───────────────────────────── fix-norm ─────────────────────────────
def phase_fix_norm(args):
    from qdrant_client import QdrantClient, models
    from app.config import settings
    from app.services.legal_normalizer import normalize_act

    manifest = load_json(args.manifest)
    client = QdrantClient(url=settings.QDRANT_URL, api_key=settings.QDRANT_API_KEY, timeout=120.0)
    print(f"collection count: {client.count(QDRANT_COLLECTION, exact=True).count}")

    total_fixed = 0
    for entry in manifest:
        canonical = nfc(entry["act_name"])
        old_norm = normalize_act(canonical)
        if old_norm == canonical:
            continue
        offset, fixed = None, 0
        while True:
            # NOTE: filter only on metadata.act_norm (the ONLY act-related
            # indexed field); metadata.act has no keyword index and Qdrant
            # rejects filtering on it. Verify act server-side below instead.
            points, offset = client.scroll(
                collection_name=QDRANT_COLLECTION,
                scroll_filter=models.Filter(must=[
                    models.FieldCondition(key="metadata.act_norm",
                                          match=models.MatchValue(value=old_norm)),
                ]),
                limit=100,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for pt in points:
                payload = dict(pt.payload or {})
                meta = dict(payload.get("metadata") or {})
                if meta.get("act") != canonical:
                    continue  # different act that normalizes to the same string
                meta["act_norm"] = canonical
                payload["metadata"] = meta
                client.set_payload(QDRANT_COLLECTION, payload=payload, points=[pt.id], wait=True)
                fixed += 1
            if offset is None:
                break
        if fixed:
            print(f"  🔧 {canonical}: act_norm {old_norm!r} -> {canonical!r} ({fixed} points)")
        total_fixed += fixed
    print(f"fix-norm done: {total_fixed} points updated")


# ───────────────────────────── report ─────────────────────────────
def phase_report(args):
    from qdrant_client import QdrantClient, models
    from app.config import settings
    from app.services.legal_normalizer import normalize_act, resolve_act_robust

    manifest = load_json(args.manifest)
    master = load_json(MASTER_PATH)
    corpus_counts = {}
    for d in master:
        key = collapse_ws(d.get("act", ""))
        corpus_counts[key] = corpus_counts.get(key, 0) + 1

    aliases = load_json(ALIASES_PATH)
    client = QdrantClient(url=settings.QDRANT_URL, api_key=settings.QDRANT_API_KEY, timeout=120.0)
    q_total = client.count(QDRANT_COLLECTION, exact=True).count

    print(f"corpus docs: {len(master)} | qdrant points: {q_total} | "
          f"delta: {len(master) - q_total}")
    missing, ok = [], 0
    for entry in manifest:
        canonical = nfc(entry["act_name"])
        corpus_n = corpus_counts.get(collapse_ws(canonical), 0)
        resolved = resolve_act_robust(canonical)
        q_n = client.count(
            QDRANT_COLLECTION, exact=True,
            count_filter=models.Filter(must=[
                models.FieldCondition(key="metadata.act_norm",
                                      match=models.MatchValue(value=canonical))
            ]),
        ).count
        alias_ok = aliases.get(canonical.lower()) == canonical
        status = "OK " if (corpus_n and q_n and resolved == canonical and alias_ok) else "FAIL"
        if status == "FAIL":
            missing.append(entry)
        else:
            ok += 1
        print(f"  [{status}] {entry['act_no']:>3} {canonical[:70]:72} "
              f"corpus={corpus_n:<4} qdrant={q_n:<4} alias={'Y' if alias_ok else 'N'} "
              f"resolve={'Y' if resolved == canonical else 'N(' + str(resolved)[:24] + ')'}")
    print(f"\n{ok}/{len(manifest)} acts fully retrievable; {len(missing)} failing")
    return 1 if missing else 0


# ───────────────────────────── cli ─────────────────────────────
def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="phase", required=True)

    p = sub.add_parser("build", help="parse DOCX list + resolve bdlaws ids")
    p.add_argument("--docx", required=True)
    p.add_argument("--manifest", default=DEFAULT_MANIFEST)

    for name in ("scrape", "merge", "aliases", "fix-norm", "report"):
        p = sub.add_parser(name)
        p.add_argument("--manifest", default=DEFAULT_MANIFEST)
        if name == "scrape":
            p.add_argument("--limit", type=int, default=0,
                           help="scrape only the first N pending acts (testing)")

    args = parser.parse_args()
    phases = {
        "build": phase_build,
        "scrape": phase_scrape,
        "merge": phase_merge,
        "aliases": phase_aliases,
        "fix-norm": phase_fix_norm,
        "report": phase_report,
    }
    started = time.time()
    rc = phases[args.phase](args) or 0
    print(f"[{args.phase}] finished in {time.time() - started:.1f}s")
    sys.exit(rc)


if __name__ == "__main__":
    main()
