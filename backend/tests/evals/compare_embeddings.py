from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

MODELS_TO_COMPARE = [
    ("BAAI/bge-base-en-v1.5", 768),
    ("BAAI/bge-small-en-v1.5", 384),
]


def _run_isolated_eval(model_name: str, dimension: int) -> dict[str, Any]:
    backend_dir = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["EMBEDDING_PROVIDER"] = "bge"
    env["EMBEDDING_MODEL_NAME"] = model_name
    env["EMBEDDING_DIMENSION"] = str(dimension)
    env["OCR_ENABLED"] = "false"

    script = (
        "import asyncio, json, logging\n"
        "logging.disable(logging.CRITICAL)\n"
        "from tests.evals.run_eval import run_evaluation\n"
        f"res = asyncio.run(run_evaluation(embedding_model_name={model_name!r}, "
        f"embedding_dimension={dimension}, concurrent_requests=100))\n"
        "print('__EVAL_JSON_START__')\n"
        "print(json.dumps(res))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    marker = "__EVAL_JSON_START__"
    if marker not in proc.stdout:
        raise RuntimeError(
            f"Missing eval output marker for {model_name}: "
            f"stdout={proc.stdout}, stderr={proc.stderr}"
        )
    json_payload = proc.stdout.split(marker, 1)[1].strip()
    return json.loads(json_payload)


def _format_comparison_markdown(reports: list[dict[str, Any]]) -> str:
    lines = [
        "# StudyOS — Phase 8 Embedding Model Comparison (`bge-base` vs `bge-small`)",
        "",
        "Measured across isolated subprocess runs on the 12-question Phase 7 university dataset "
        "(`CS301` Automata Theory + `CS401` Machine Learning across PDF, PPTX, DOCX, TXT) and "
        "100 concurrent student queries.",
        "",
        "## 1. Hybrid Retrieval Quality & Accuracy",
        "",
        (
            "| Model | Dim | Hybrid R@3 | Hybrid R@5 | Precision@3 | MRR@5 | Unit Acc | "
            "Topic Acc | Citation Acc | Cross-Course Leak |"
        ),
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for r in reports:
        h = next(m for m in r["modes"] if m["mode"] == "hybrid")
        lines.append(
            f"| `{r['embedding_model']}` | {r['embedding_dimension']} | {h['recall_at_3']} | "
            f"{h['recall_at_5']} | {h['precision_at_3']} | {h['mrr_at_5']} | "
            f"{h['unit_accuracy']} | {h['topic_accuracy']} | {h['citation_accuracy']} | "
            f"{h['cross_course_leak_rate']} |"
        )

    lines.extend(
        [
            "",
            "## 2. Vector-Only Retrieval Comparison (Pure Dense Signal)",
            "",
            "| Model | Dim | Vector R@3 | Vector R@5 | Vector MRR@5 | Vector Citation Acc |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for r in reports:
        v = next(m for m in r["modes"] if m["mode"] == "vector_only")
        lines.append(
            f"| `{r['embedding_model']}` | {r['embedding_dimension']} | {v['recall_at_3']} | "
            f"{v['recall_at_5']} | {v['mrr_at_5']} | {v['citation_accuracy']} |"
        )

    lines.extend(
        [
            "",
            "## 3. Compute, Latency, Ingestion Speed & RAM Footprint",
            "",
            (
                "| Model | Dim | Cold Model Load (ms) | Docs Ingestion (ms) | "
                "Doc Embed (ms) | Query Embed Mean / P95 (ms) | Hybrid Cold P95 (ms) | "
                "Hybrid Warm P95 (ms) | 100-Concurrent P95 (ms) | "
                "Process CPU Time (ms) | Peak RSS (MB) |"
            ),
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )

    for r in reports:
        h = next(m for m in r["modes"] if m["mode"] == "hybrid")
        cl = r["concurrent_load"]
        lines.append(
            f"| `{r['embedding_model']}` | {r['embedding_dimension']} | {r['model_load_ms']} | "
            f"{r['ingestion_total_ms']} | {r['embedding_total_ms']} | "
            f"{r['query_embed_mean_ms']} / {r['query_embed_p95_ms']} | "
            f"{h['cold_p95_ms']} | {h['warm_p95_ms']} | {cl['p95_ms']} | "
            f"{r['cpu_time_ms']} | {r['peak_rss_mb']} |"
        )

    base_r, small_r = reports[0], reports[1]
    base_h = next(m for m in base_r["modes"] if m["mode"] == "hybrid")
    small_h = next(m for m in small_r["modes"] if m["mode"] == "hybrid")

    quality_preserved = (
        small_h["recall_at_5"] >= base_h["recall_at_5"]
        and small_h["mrr_at_5"] >= base_h["mrr_at_5"] - 0.03
        and small_h["citation_accuracy"] >= base_h["citation_accuracy"] - 0.05
        and small_h["cross_course_leak_rate"] == 0.0
    )
    decision = (
        "Adopt `BAAI/bge-small-en-v1.5` (384d) as canonical shared-library default"
        if quality_preserved
        else "Retain `BAAI/bge-base-en-v1.5` (768d) as canonical shared-library default"
    )

    lines.extend(
        [
            "",
            "## 4. Decision & Engineering Summary",
            "",
            f"- **Selected Canonical Default:** **{decision}**",
            (
                "- **Vector Index Footprint Reduction:** `768d -> 384d` "
                "(50% smaller pgvector index & storage per chunk)"
            ),
            (
                "- **Model Load Time Change:** "
                f"`{base_r['model_load_ms']} ms` -> `{small_r['model_load_ms']} ms`"
            ),
            (
                "- **Process Peak RSS Change:** "
                f"`{base_r['peak_rss_mb']} MB` -> `{small_r['peak_rss_mb']} MB`"
            ),
            (
                "- **Query Embed Mean Latency Change:** "
                f"`{base_r['query_embed_mean_ms']} ms` -> `{small_r['query_embed_mean_ms']} ms`"
            ),
            (
                "- Both models remain registered in `embedding_models` with explicit dimension, "
                "normalization, chunking config, and pipeline version tracking; never mix "
                "embeddings from different dimensions without explicit re-indexing or validation."
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    reports = [_run_isolated_eval(name, dim) for name, dim in MODELS_TO_COMPARE]
    md = _format_comparison_markdown(reports)
    out_path = (
        Path(__file__).resolve().parents[3]
        / "docs"
        / "benchmarks"
        / "phase8_embedding_comparison.md"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    print(md)
    print(f"Saved comparison to {out_path}")


if __name__ == "__main__":
    main()
