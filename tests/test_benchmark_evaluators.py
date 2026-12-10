import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.benchmark import run_benchmark
from scripts.benchmark.evaluators.hallucination_evaluator import _ABSENCE_CUES
from scripts.benchmark.evaluators.performance_evaluater import summarize_performance
from scripts.benchmark.evaluators.rag_evaluator import _compute_section_recall


def test_summarize_performance_excludes_skipped_dry_run():
    suite_outputs = [
        {
            "suite": "rag",
            "cases": [
                {"id": "RAG-1", "status": "SKIPPED_DRY_RUN", "passed": None, "latency_ms": 0},
                {"id": "RAG-2", "status": "SKIPPED_DRY_RUN", "passed": None, "latency_ms": 0},
            ],
        },
        {
            "suite": "contract",
            "cases": [
                {"id": "CON-1", "status": "PASS", "passed": True, "latency_ms": 120},
                {"id": "CON-2", "status": "FAIL", "passed": False, "latency_ms": 180},
            ],
        },
    ]
    summary = summarize_performance(suite_outputs)
    assert summary["by_suite"]["rag"]["executed"] == 0
    assert summary["by_suite"]["rag"]["passed"] == 0
    assert summary["by_suite"]["rag"]["pass_rate"] == 0.0
    assert summary["by_suite"]["contract"]["executed"] == 2
    assert summary["by_suite"]["contract"]["passed"] == 1
    assert summary["by_suite"]["contract"]["pass_rate"] == 0.5
    assert summary["overall"]["executed"] == 2
    assert summary["overall"]["passed"] == 1


def test_hallucination_absence_cues_exclude_overbroad_tokens():
    assert "bangladesh" not in _ABSENCE_CUES
    assert "নেই" not in _ABSENCE_CUES


def test_compute_section_recall_requires_section_context():
    # Bare number in prose ("3 দিন") must not match Section 3
    false_pos_recall = _compute_section_recall(["3"], [], [], "আপনি 3 দিন সময় পাবেন।")
    assert false_pos_recall == 0.0

    # Explicit section context in English or Bengali must match
    assert _compute_section_recall(["3"], [], [], "According to Section 3 of the Act.") == 1.0
    assert _compute_section_recall(["3"], [], [], "আইনের ধারা ৩ অনুযায়ী এটি প্রযোজ্য।") == 1.0


def test_partial_cache_isolates_model_and_dataset_sigs(tmp_path, monkeypatch):
    monkeypatch.setattr(run_benchmark, "PARTIAL_DIR", tmp_path)

    p_local = run_benchmark._partial_path("local_qwen", "rag", True, model_sig="sig_local")
    p_live = run_benchmark._partial_path("local_qwen", "rag", True, model_sig="sig_live")
    assert p_local != p_live

    run_benchmark._save_partial(
        p_local,
        ["RAG-1"],
        [{"id": "RAG-1", "passed": True}],
        dataset_sig="ds_v1",
    )

    loaded_same = run_benchmark._load_partial(p_local, ["RAG-1"], dataset_sig="ds_v1")
    assert "RAG-1" in loaded_same

    loaded_diff_ds = run_benchmark._load_partial(p_local, ["RAG-1"], dataset_sig="ds_v2")
    assert loaded_diff_ds == {}

    loaded_other_model = run_benchmark._load_partial(p_live, ["RAG-1"], dataset_sig="ds_v1")
    assert loaded_other_model == {}


def test_validate_datasets_offline_passes():
    report = run_benchmark.validate_datasets_offline()
    assert report["total_cases"] == 126
    assert report["unique_ids"] is True
    assert report["schema_errors"] == []
    assert report["missing_fixtures"] == []
