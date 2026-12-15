"""Baseline micro-benchmark untuk jalur pencarian EXIM (Tahap 1 – analisis).

File ini BUKAN bagian aplikasi. Ia hanya memanggil kelas asli dari `app/`
dengan data sintetis di folder sementara, supaya angka baseline bisa diulang
setelah improvement dengan perintah yang sama.

Yang diukur (tanpa model AI, tanpa GPU, tanpa korpus asli):
  1. VectorIndex.search tanpa filter folder.
  2. Pencarian dense DENGAN filter folder, seperti HybridRetriever melakukannya:
     fetch_chunk_ids_for_folder() (SQL) + VectorIndex.search(allowed_chunk_ids).
  3. DocumentCatalogue.search_by_keyword (SQLite FTS5 / BM25).
  4. Waktu respons /api/status ketika satu backend CLI lambat (dimock 2 detik),
     sekaligus apakah request lain ikut tertahan (event loop terblokir).

Jalankan:
    .venv\\Scripts\\python.exe analysis\\baseline_benchmark.py --chunks 50000
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

WORDS = (
    "ekspor impor bea cukai tarif barang pabean dokumen izin karantina sertifikat "
    "asal kode hs pemberitahuan pib peb kite tpb gudang berikat kawasan pajak pertambahan "
    "nilai larangan pembatasan kuota lartas surat keterangan preferensi form e vietnam "
    "indonesia hai quan thuế xuất khẩu nhập khẩu giấy phép hàng hóa"
).split()


def timed(callable_, repeats: int) -> dict:
    """Run ``callable_`` ``repeats`` times; return ms statistics."""
    callable_()  # warm-up
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        callable_()
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return {
        "repeats": repeats,
        "mean_ms": round(statistics.mean(samples), 2),
        "median_ms": round(statistics.median(samples), 2),
        "p95_ms": round(samples[int(len(samples) * 0.95) - 1], 2),
        "min_ms": round(samples[0], 2),
    }


def build_stores(chunk_count: int, dimensions: int, workdir: Path):
    """Create a catalogue + vector index filled with synthetic chunks."""
    from app.config import EnvironmentReader, Settings
    from app.safety import SourceTreeGuard
    from app.storage import DocumentCatalogue, VectorIndex
    from app.documents import SourceDocument, TextChunk

    settings = Settings(EnvironmentReader())
    settings.source_directory = workdir / "corpus"
    settings.data_directory = workdir / "data"
    settings.embedding_dimensions = dimensions
    settings.source_directory.mkdir(parents=True, exist_ok=True)
    settings.create_directories()
    guard = SourceTreeGuard(settings)
    catalogue = DocumentCatalogue(settings, guard)
    vectors = VectorIndex(settings, guard)

    rng = np.random.default_rng(42)
    chunks_per_doc = 35  # ~ 178301 / 5219 pada situs live
    doc_count = max(1, chunk_count // chunks_per_doc)
    all_ids: list[int] = []
    for doc_index in range(doc_count):
        folder = "Indonesia" if doc_index % 2 == 0 else "Vietnam"
        document = SourceDocument(
            absolute_path=settings.source_directory / folder / f"d{doc_index}.html",
            relative_path=f"{folder}/d{doc_index}.html",
            display_name=f"d{doc_index}.html",
            extension=".html",
            size_bytes=1000,
            modified_timestamp=0.0,
        )
        chunks = [
            TextChunk(
                document_id=document.document_id,
                ordinal=i,
                section_label=f"Bagian {i}",
                text=" ".join(rng.choice(WORDS, size=120)),
                token_count=120,
            )
            for i in range(chunks_per_doc)
        ]
        ids = catalogue.save_document(document, chunks, 1, 1000, 0, 0, "indexed")
        all_ids.extend(ids)

    matrix = rng.standard_normal((len(all_ids), dimensions), dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    vectors.add(all_ids, matrix)
    return settings, catalogue, vectors


def bench_retrieval(chunk_count: int, dimensions: int, repeats: int) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        t0 = time.perf_counter()
        _settings, catalogue, vectors = build_stores(chunk_count, dimensions, Path(tmp))
        build_seconds = time.perf_counter() - t0
        rng = np.random.default_rng(7)
        query = rng.standard_normal(dimensions).astype(np.float32)
        query /= np.linalg.norm(query)

        def dense_unfiltered():
            vectors.search(query, 40)

        def dense_with_folder():
            allowed = catalogue.fetch_chunk_ids_for_folder("Indonesia")
            vectors.search(query, 40, allowed)

        def folder_ids_only():
            catalogue.fetch_chunk_ids_for_folder("Indonesia")

        def keyword():
            catalogue.search_by_keyword("tarif bea masuk impor barang dari vietnam", 40)

        def keyword_with_folder():
            catalogue.search_by_keyword("tarif bea masuk impor barang dari vietnam", 40, "Indonesia")

        result = {
            "chunk_count": vectors.size,
            "dimensions": dimensions,
            "build_seconds": round(build_seconds, 1),
            "dense_unfiltered": timed(dense_unfiltered, repeats),
            "dense_with_folder_filter": timed(dense_with_folder, repeats),
            "  of_which_fetch_chunk_ids_for_folder": timed(folder_ids_only, repeats),
            "keyword_bm25": timed(keyword, repeats),
            "keyword_bm25_with_folder": timed(keyword_with_folder, repeats),
        }
        catalogue.close()
        return result


def bench_status_blocking(cli_delay: float) -> dict:
    """Measure /api/status with a slow CLI probe and a concurrent cheap request."""
    import httpx
    import uvicorn
    from unittest import mock

    from app import language_models
    from app.language_models import BackendStatus

    def slow_status(self):
        time.sleep(cli_delay)
        return BackendStatus(is_available=False, backend_name=self.name,
                             model_name=self.model_name, detail="mock lambat")

    patches = [
        mock.patch.object(cls, "check_status", slow_status)
        for cls in language_models.LanguageModelFactory.BACKEND_CLASSES.values()
    ]
    for p in patches:
        p.start()
    try:
        from app.server import RagWebApplication
        from app.config import SETTINGS
        from app.authentication import AUTHENTICATION_SERVICE

        class NoAutoIngest:
            def start(self): ...
            def stop(self): ...

        application = RagWebApplication(SETTINGS, automatic_ingestion=NoAutoIngest())
        token = AUTHENTICATION_SERVICE._signer.issue("guest", "guest", 3600)
        config = uvicorn.Config(application.api, host="127.0.0.1", port=8931, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.05)

        cookies = {"exim_session": token}
        timings: dict = {}

        def call_status():
            start = time.perf_counter()
            httpx.get("http://127.0.0.1:8931/api/status", cookies=cookies, timeout=60)
            timings["status_seconds"] = round(time.perf_counter() - start, 2)

        status_thread = threading.Thread(target=call_status)
        status_thread.start()
        time.sleep(0.3)
        start = time.perf_counter()
        httpx.get("http://127.0.0.1:8931/api/public/overview", timeout=60)
        timings["overview_seconds_while_status_running"] = round(time.perf_counter() - start, 2)
        status_thread.join()

        start = time.perf_counter()
        httpx.get("http://127.0.0.1:8931/api/public/overview", timeout=60)
        timings["overview_seconds_idle"] = round(time.perf_counter() - start, 3)

        server.should_exit = True
        thread.join(timeout=5)
        timings["mocked_cli_delay_seconds_per_backend"] = cli_delay
        timings["backend_count"] = len(language_models.LanguageModelFactory.BACKEND_CLASSES)
        return timings
    finally:
        for p in patches:
            p.stop()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chunks", type=int, default=50000)
    parser.add_argument("--dims", type=int, default=1024)
    parser.add_argument("--repeats", type=int, default=30)
    parser.add_argument("--cli-delay", type=float, default=2.0)
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "analysis" / "baseline_results.json")
    args = parser.parse_args()

    report = {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "processor": platform.processor(),
            "numpy": np.__version__,
            "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "retrieval": bench_retrieval(args.chunks, args.dims, args.repeats),
    }
    # /api/status butuh direktori data default (data/) – dibuat oleh aplikasi
    # sendiri, sudah di-.gitignore, dan berisi DB kosong pada mesin ini.
    report["status_endpoint"] = bench_status_blocking(args.cli_delay)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    args.output.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
