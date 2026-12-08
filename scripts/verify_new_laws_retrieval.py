"""Verify new acts are retrievable from Qdrant using the SAME resolution the retriever uses."""
import json
import sys
import os

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.getcwd())

from dotenv import load_dotenv
load_dotenv()

from qdrant_client import QdrantClient, models
from fastembed import TextEmbedding
from fastembed.common.model_description import ModelSource, PoolingType
from app.config import settings
from app.services.legal_normalizer import resolve_act_robust, normalize_act

TextEmbedding.add_custom_model(
    model="intfloat/multilingual-e5-small",
    pooling=PoolingType.MEAN,
    normalization=True,
    sources=ModelSource(hf="intfloat/multilingual-e5-small"),
    dim=384,
    model_file="onnx/model.onnx",
)

COLL = "bd_laws_e5_small"
MANIFEST_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "laws", "manifest_2026.json",
)

PROBES = [
    ("copyright act", "কপিরাইট আইন, ২০২৩", 128),
    ("labour act", "বাংলাদেশ শ্রম আইন, ২০০৬", 369),
    ("cyber security act", "সাইবার সুরক্ষা আইন, ২০২৬", 52),
    ("data protection act", "ব্যক্তিগত উপাত্ত সুরক্ষা আইন, ২০২৬", 45),
    ("ict act", "তথ্য ও যোগাযোগ প্রযুক্তি আইন, ২০০৬", 90),
    ("telecom act", "বাংলাদেশ টেলিযোগাযোগ আইন, ২০০১", 115),
]

SEMANTIC = [
    ("who is the first owner of copyright in a commissioned software work", "কপিরাইট আইন, ২০২৩", "15"),
    ("termination of employment by employer notice period", "বাংলাদেশ শ্রম আইন, ২০০৬", "26"),
    ("data breach notification obligation service provider", "সাইবার সুরক্ষা আইন, ২০২৬", None),
    ("consent required for processing personal data rights", "ব্যক্তিগত উপাত্ত সুরক্ষা আইন, ২০২৬", None),
    # 2026 gazette batch (scripts/update_laws_batch.py)
    ("fast track resolution of commercial disputes commercial court", "বাণিজ্যিক আদালত আইন, ২০২৬", None),
    ("immunity from liability for participants of the july uprising", "জুলাই গণঅভ্যুত্থান (সুরক্ষা ও দায় নির্ধারণ) আইন, ২০২৬", None),
    ("prohibition and prevention of gambling", "জুয়া প্রতিরোধ আইন, ২০২৬", None),
    ("national sexual harassment prevention committee workplace", "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬", "83"),
    ("new occupational diseases computer vision syndrome list", "বাংলাদেশ শ্রম (সংশোধন) আইন, ২০২৬", "91"),
    ("bank resolution licensed bank resolution corporation", "ব্যাংক রেজল্যুশন আইন, ২০২৬", None),
]


def check_manifest_acts(client):
    """Coverage check for every act listed in the ingest manifest:
    the name must resolve through the alias catalog AND have points under
    exactly that canonical metadata.act_norm (the retriever's filter key)."""
    if not os.path.exists(MANIFEST_PATH):
        print("\n--- 3) manifest coverage: no manifest found, skipped ---")
        return True
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    print(f"\n--- 3) manifest act coverage ({len(manifest)} acts) ---")
    ok, failures, missing_alias, zero_hits = True, [], [], []
    for entry in manifest:
        canonical = entry["act_name"]
        resolved = resolve_act_robust(canonical)
        n = 0
        if resolved:
            n = client.count(
                COLL, exact=True,
                count_filter=models.Filter(must=[
                    models.FieldCondition(key="metadata.act_norm",
                                          match=models.MatchValue(value=resolved))
                ]),
            ).count
        if resolved != canonical:
            failures.append((canonical, f"resolved={resolved!r}"))
            missing_alias.append(canonical)
        elif n <= 0:
            failures.append((canonical, "0 points under act_norm"))
            zero_hits.append(canonical)
    for canonical, why in failures:
        print(f"  [FAIL] {canonical[:78]:80} {why}")
    good = len(manifest) - len(failures)
    print(f"  coverage: {good}/{len(manifest)} acts resolvable + present "
          f"(unresolved: {len(missing_alias)}, zero-points: {len(zero_hits)})")
    return ok and not failures


def main():
    client = QdrantClient(url=settings.QDRANT_URL, api_key=settings.QDRANT_API_KEY, timeout=120.0)
    print("collection count:", client.count(COLL, exact=True).count)

    print("\n--- 1) act filter via resolve_act_robust (retriever's own path) ---")
    ok = True
    for probe, expect_canon, expect_docs in PROBES:
        resolved = resolve_act_robust(probe)
        n = 0
        if resolved:
            n = client.count(
                COLL, exact=True,
                count_filter=models.Filter(must=[
                    models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=resolved))
                ]),
            ).count
        status = "OK " if resolved == expect_canon and n == expect_docs else "FAIL"
        if status == "FAIL":
            ok = False
        print(f"  [{status}] {probe!r:22} -> {resolved!r:48} docs={n}/{expect_docs}")

    print("\n--- 2) semantic search (EN query, act-filtered) ---")
    model = TextEmbedding(model_name="intfloat/multilingual-e5-small")
    for query, act, expect_sec in SEMANTIC:
        resolved = resolve_act_robust(act)
        vec = list(model.embed([f"query: {query}"]))[0].tolist()
        res = client.query_points(
            COLL, query=vec, limit=3,
            query_filter=models.Filter(must=[
                models.FieldCondition(key="metadata.act_norm", match=models.MatchValue(value=resolved))
            ]),
        ).points
        if res:
            top = res[0]
            meta = top.payload.get("metadata", {})
            sec = meta.get("section_norm", "")
            flag = ""
            if expect_sec:
                flag = "OK " if any(p.payload.get("metadata", {}).get("section_norm") == expect_sec for p in res) else "?? "
            print(f"  [{flag}] {query[:48]:50} -> {meta.get('act','')} S.{meta.get('section_norm')} score={top.score:.3f}")
        else:
            ok = False
            print(f"  [FAIL] {query[:48]:50} -> no hits under {resolved}")

    ok = check_manifest_acts(client) and ok

    print("\nVERDICT:", "ALL GOOD" if ok else "ISSUES FOUND")


if __name__ == "__main__":
    main()
