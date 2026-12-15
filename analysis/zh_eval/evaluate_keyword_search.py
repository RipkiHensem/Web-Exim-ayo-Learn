"""Evaluasi pencarian kata kunci (BM25) untuk pertanyaan Mandarin — Tahap 2.

File ini BUKAN bagian aplikasi. Ia memakai kelas asli dari `app/`
(DocumentCatalogue, TokenAwareChunker, KeywordQueryBuilder) di folder
sementara, jadi tidak menyentuh `data/index.db`.

Korpus uji:
  * demo-corpus/            -> 6 ringkasan buatan teman (Indonesia, Vietnam, Tiongkok)
  * analysis/zh_eval/corpus -> 10 dokumen Mandarin SINTETIS khusus evaluasi

Yang diukur (per pertanyaan di questions.json):
  * hit@1, hit@5  : apakah dokumen yang benar ada di peringkat 1 / 5 teratas
  * MRR@10        : rata-rata 1/peringkat dokumen benar (0 kalau tidak muncul)
  * zero-result   : persentase pertanyaan yang tidak mengembalikan apa pun
  * latensi       : median dan p95 waktu search_by_keyword (ms)
  * ukuran indeks : byte di tabel bayangan FTS5 (`chunk_search_data` dan `_content`)

Dua mode: tanpa filter negara, dan dengan filter negara (seperti saat pengguna
memilih "Aturan negara" di aplikasi).

Jalankan (sebelum dan sesudah perubahan, di kondisi yang sama):
    .venv\\Scripts\\python.exe analysis\\zh_eval\\evaluate_keyword_search.py --label baseline
    .venv\\Scripts\\python.exe analysis\\zh_eval\\evaluate_keyword_search.py --label improved

Untuk membandingkan berdampingan, `--code-root` menunjuk ke salinan kode lama
(misalnya git worktree), dan `--scale-chunks 20000` menambah uji latensi pada
indeks Mandarin besar.
"""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EVAL_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = EVAL_ROOT.parent.parent
#: Folder whose `app/` package is evaluated; --code-root can point it at a
#: worktree holding the code before the change, so both run side by side.
CODE_ROOT = PROJECT_ROOT

CORPUS_ROOTS = (PROJECT_ROOT / "demo-corpus", EVAL_ROOT / "corpus")
COUNTRY_OF_LANGUAGE = {"zh": "China", "id": "Indonesia", "vi": "Vietnam", "en": None}


def build_catalogue(workdir: Path):
    """Index every .txt of the test corpora into a fresh catalogue."""
    from app.chunking import TokenAwareChunker
    from app.config import EnvironmentReader, Settings
    from app.documents import ExtractedSection, SourceDocument
    from app.safety import SourceTreeGuard
    from app.storage import DocumentCatalogue

    settings = Settings(EnvironmentReader())
    settings.source_directory = workdir / "corpus"
    settings.data_directory = workdir / "data"
    settings.source_directory.mkdir(parents=True, exist_ok=True)
    settings.create_directories()
    catalogue = DocumentCatalogue(settings, SourceTreeGuard(settings))
    chunker = TokenAwareChunker(settings)

    country_of_file: dict[str, str] = {}
    chunk_total = 0
    for root in CORPUS_ROOTS:
        for path in sorted(root.rglob("*.txt")):
            text = path.read_text(encoding="utf-8")
            document = SourceDocument(
                absolute_path=path,
                relative_path=path.relative_to(root).as_posix(),
                display_name=path.name,
                extension=".txt",
                size_bytes=path.stat().st_size,
                modified_timestamp=path.stat().st_mtime,
            )
            sections = [ExtractedSection(ordinal=0, label="Teks", text=text)]
            chunks = chunker.chunk_sections(document.document_id, sections)
            catalogue.save_document(
                document, chunks, section_count=1, character_count=len(text),
                scanned_section_count=0, ocr_section_count=0, status="indexed",
            )
            country_of_file[path.name] = document.top_level_folder
            chunk_total += len(chunks)
    catalogue.optimise()
    return catalogue, settings, country_of_file, chunk_total


def index_size(database_path: Path) -> dict:
    """Bytes held by the FTS5 shadow tables, read through a second connection."""
    connection = sqlite3.connect(database_path)
    try:
        data = connection.execute("SELECT sum(length(block)) FROM chunk_search_data").fetchone()[0]
        content = connection.execute(
            "SELECT sum(length(c0)) FROM chunk_search_content"
        ).fetchone()[0]
    finally:
        connection.close()
    return {"fts_index_bytes": int(data or 0), "fts_content_bytes": int(content or 0)}


def evaluate(catalogue, questions, country_of_file, use_filter: bool, repeats: int) -> dict:
    """Score one question set; return aggregate metrics and per-question rows."""
    rows, latencies = [], []
    for item in questions:
        language = item.get("language", "zh")
        folder = COUNTRY_OF_LANGUAGE[language] if use_filter else None
        if use_filter and folder is None:
            folder = country_of_file[item["expected"]]

        def run():
            return catalogue.search_by_keyword(item["question"], limit=10, folder_filter=folder)

        passages = run()  # warm-up + the result we score
        samples = []
        for _ in range(repeats):
            start = time.perf_counter()
            run()
            samples.append((time.perf_counter() - start) * 1000)
        latencies.append(statistics.median(samples))

        ranked_documents = list(dict.fromkeys(p.document_name for p in passages))
        rank = ranked_documents.index(item["expected"]) + 1 if item["expected"] in ranked_documents else None
        rows.append({
            "question": item["question"],
            "language": language,
            "expected": item["expected"],
            "rank": rank,
            "results": len(passages),
            "top3": ranked_documents[:3],
        })

    count = len(rows)
    latencies.sort()
    return {
        "questions": count,
        "hit_at_1": round(sum(1 for r in rows if r["rank"] == 1) / count, 3),
        "hit_at_5": round(sum(1 for r in rows if r["rank"] and r["rank"] <= 5) / count, 3),
        "mrr_at_10": round(sum(1 / r["rank"] for r in rows if r["rank"]) / count, 3),
        "zero_result_rate": round(sum(1 for r in rows if r["results"] == 0) / count, 3),
        "latency_median_ms": round(statistics.median(latencies), 3),
        "latency_p95_ms": round(latencies[max(0, int(count * 0.95) - 1)], 3),
        "per_question": rows,
    }


def scale_test(questions, chunk_count: int, repeats: int, workdir: Path) -> dict:
    """Latency of Mandarin questions against a large, all-Chinese index.

    Chunks are built from random sentences of the Chinese test documents, so
    common bigrams occur in thousands of rows, as they would in a real corpus.
    """
    import random

    from app.config import EnvironmentReader, Settings
    from app.documents import SourceDocument, TextChunk
    from app.safety import SourceTreeGuard
    from app.storage import DocumentCatalogue

    sentences = []
    for root in CORPUS_ROOTS:
        for path in sorted((root / "China").rglob("*.txt")):
            body = path.read_text(encoding="utf-8").split("\n", 3)[-1]
            sentences += [part + "。" for part in body.split("。") if len(part) > 8]

    settings = Settings(EnvironmentReader())
    settings.source_directory = workdir / "corpus"
    settings.data_directory = workdir / "data"
    settings.source_directory.mkdir(parents=True, exist_ok=True)
    settings.create_directories()
    catalogue = DocumentCatalogue(settings, SourceTreeGuard(settings))
    generator = random.Random(7)
    per_document = 35
    started = time.perf_counter()
    for number in range(chunk_count // per_document):
        relative = f"China/skala/dokumen-{number:05d}.txt"
        document = SourceDocument(
            absolute_path=workdir / "corpus" / relative, relative_path=relative,
            display_name=Path(relative).name, extension=".txt", size_bytes=1000,
            modified_timestamp=1_700_000_000.0,
        )
        chunks = []
        for ordinal in range(per_document):
            text = "".join(generator.sample(sentences, 4))
            chunks.append(TextChunk(document.document_id, ordinal, "Teks", text, len(text) // 2))
        catalogue.save_document(document, chunks, 1, 0, 0, 0, "indexed")
    catalogue.optimise()
    indexing_seconds = time.perf_counter() - started

    latencies, nonempty = [], 0
    for item in questions:
        nonempty += bool(catalogue.search_by_keyword(item["question"], limit=10))
        samples = []
        for _ in range(repeats):
            begin = time.perf_counter()
            catalogue.search_by_keyword(item["question"], limit=10)
            samples.append((time.perf_counter() - begin) * 1000)
        latencies.append(statistics.median(samples))
    catalogue.close()
    latencies.sort()
    return {
        "chunks": (chunk_count // per_document) * per_document,
        "indexing_seconds": round(indexing_seconds, 2),
        "database_bytes": settings.database_path.stat().st_size,
        "questions_with_results": nonempty,
        "latency_median_ms": round(statistics.median(latencies), 2),
        "latency_p95_ms": round(latencies[max(0, int(len(latencies) * 0.95) - 1)], 2),
    }


def git_state() -> dict:
    def git(*args):
        return subprocess.run(["git", *args], cwd=CODE_ROOT, capture_output=True,
                              text=True, encoding="utf-8").stdout.strip()
    return {
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "commit": git("rev-parse", "--short", "HEAD"),
        "storage_py_modified": bool(git("status", "--porcelain", "app/storage.py")),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True, help="mis. baseline / improved")
    parser.add_argument("--repeats", type=int, default=50)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--code-root", type=Path, default=PROJECT_ROOT,
                        help="folder berisi app/ yang dievaluasi (default: proyek ini)")
    parser.add_argument("--scale-chunks", type=int, default=0,
                        help="jika > 0, ukur juga latensi pada indeks Mandarin sebesar ini")
    arguments = parser.parse_args()
    global CODE_ROOT
    CODE_ROOT = arguments.code_root.resolve()
    sys.path.insert(0, str(CODE_ROOT))
    output = arguments.output or EVAL_ROOT / f"results_{arguments.label}.json"

    questions = json.loads((EVAL_ROOT / "questions.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        catalogue, settings, country_of_file, chunk_total = build_catalogue(Path(temporary))
        report = {
            "label": arguments.label,
            "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "machine": {"platform": platform.platform(), "python": platform.python_version(),
                        "sqlite": sqlite3.sqlite_version},
            "git": git_state(),
            "corpus": {"documents": len(country_of_file), "chunks": chunk_total},
            "repeats_per_question": arguments.repeats,
            "index_size": None,
            "results": {},
        }
        for name, use_filter in (("no_filter", False), ("country_filter", True)):
            report["results"][name] = {
                "mandarin": evaluate(catalogue, questions["mandarin"], country_of_file,
                                     use_filter, arguments.repeats),
                "control_id_vi_en": evaluate(catalogue, questions["control"], country_of_file,
                                             use_filter, arguments.repeats),
            }
        catalogue.close()
        report["index_size"] = index_size(settings.database_path)
    report["code_root"] = str(CODE_ROOT)
    if arguments.scale_chunks:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            report["scale_test"] = scale_test(questions["mandarin"], arguments.scale_chunks,
                                              max(5, arguments.repeats // 5), Path(temporary))

    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"Disimpan ke {output}")
    for name, groups in report["results"].items():
        for group, metrics in groups.items():
            summary = {k: v for k, v in metrics.items() if k != "per_question"}
            print(name, group, summary)
    print("index", report["index_size"], "corpus", report["corpus"])
    if "scale_test" in report:
        print("scale", report["scale_test"])


if __name__ == "__main__":
    main()
