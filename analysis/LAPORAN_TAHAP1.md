# Laporan Tahap 1 — Analisis Source Code & Baseline EXIM

Tanggal analisis: 1 Desember 2026
Lingkungan: Windows 11, Python 3.12.0, CPU Intel (Family 6 Model 186), tanpa GPU dipakai.

> Legenda status temuan:
> **[TERBUKTI]** = dibuktikan dari kode dan/atau dijalankan ·
> **[POTENSI]** = ada indikasi di kode, perlu diuji lebih lanjut ·
> **[TIDAK DITEMUKAN]** = sudah dicek, tidak ada masalah.

---

## 1. Ringkasan aplikasi

EXIM (di web tampil sebagai **"Custom-Local AI: Asisten Ekspor Impor"**) adalah aplikasi
**RAG (Retrieval-Augmented Generation)**: chatbot tanya-jawab soal aturan ekspor-impor
Indonesia dan Vietnam. RAG artinya: sebelum AI menjawab, sistem **mencari dulu potongan
dokumen yang relevan** (retrieval), lalu potongan itu diberikan ke model bahasa (LLM)
supaya jawabannya berdasarkan dokumen dan menyertakan sitasi `[1]`, `[2]`, dst.

Sumber dokumennya adalah hasil *crawl* (salinan otomatis) situs pemerintah seperti
beacukai.go.id, JDIH Kemenkeu, customs.gov.vn. Data di situs live (dari
`/api/public/overview`): **5.219 dokumen, 178.301 chunk, 2 folder negara, ±3,2 GB**,
terakhir diindeks 30 September 2026.

## 2. Teknologi yang digunakan

| Lapisan | Teknologi (diverifikasi dari kode) |
|---|---|
| Bahasa backend | Python 3 (diuji di 3.12) |
| Web framework | FastAPI + Uvicorn (ASGI) — `app/server.py`, `main.py` |
| Frontend | HTML + CSS + **JavaScript murni** (tanpa React/Vue), `web/` |
| Render Markdown | `marked` + `DOMPurify` (di-vendor di `web/vendor/`) |
| Database | **SQLite** (`data/index.db` untuk indeks, `data/conversations.db` untuk chat) |
| Pencarian kata kunci | **SQLite FTS5 dengan BM25** (`app/storage.py`) — jadi BM25 *sudah ada* |
| Pencarian semantik | Vektor embedding **BAAI/bge-m3** (sentence-transformers/PyTorch), disimpan sebagai matriks NumPy `.npz`, dicari dengan *dot product* (exact search) |
| Penggabungan hasil | Reciprocal Rank Fusion (RRF) — `app/retrieval.py` |
| Reranking | Cross-encoder **bge-reranker-v2-m3**, opsional OpenVINO int8 |
| LLM penjawab | Ollama lokal (default `qwen3:8b`) atau CLI agent: `claude`, `codex`, `agy` |
| Ekstraksi dokumen | PyMuPDF, python-docx, openpyxl, python-pptx, BeautifulSoup; OCR opsional (RapidOCR) |
| Autentikasi | Buatan sendiri: PBKDF2 (600k iterasi) + cookie token bertanda tangan HMAC |
| Komunikasi FE-BE | `fetch()` JSON + **Server-Sent Events (SSE)** untuk streaming jawaban |
| Testing | pytest (18 file test, 644 test) |
| Deployment live | Di balik **Cloudflare** (header `Server: cloudflare`) |

Versi yang terpasang di venv analisis: FastAPI 0.165.0, Starlette 1.10.0, Uvicorn 0.55.0,
Pydantic 2.14.4, NumPy 2.5.5, PyMuPDF 2.2, pytest 9.2.0.
`requirements.txt` hanya memakai batas bawah (`>=`), **tidak ada lock file**, jadi versi
bisa berbeda di mesin lain.

## 3. Arsitektur aplikasi

Arsitekturnya **monolit Python** satu proses: server web, pencarian, pemanggilan LLM, dan
indexing otomatis berjalan di proses yang sama (indexing via tombol admin memakai
subprocess terpisah untuk embedding).

```
Browser (web/app.js)
   │  POST /api/ask  (JSON)                    ← cookie exim_session
   ▼
FastAPI (app/server.py) ── middleware _require_session (cek login)
   │
   ▼
RagEngine.stream_answer (app/rag.py)  ── berjalan di thread AnswerJob (app/answer_streams.py)
   │ 1. ambil riwayat chat ............ ConversationStore (SQLite conversations.db)
   │ 2. (opsional) tulis ulang query .. CountryQueryRewriter → Ollama
   │ 3. retrieve ...................... HybridRetriever (app/retrieval.py)
   │        ├─ dense: TextEmbedder (bge-m3) → VectorIndex.search (NumPy)
   │        ├─ sparse: DocumentCatalogue.search_by_keyword (SQLite FTS5/BM25)
   │        ├─ RRF fusion
   │        └─ CrossEncoderReranker
   │ 4. susun prompt .................. PromptBuilder
   │ 5. generate (streaming) .......... LanguageModelFactory → Ollama / CLI
   │ 6. simpan jawaban ................ ConversationStore
   ▼
SSE frames: accepted → status → sources (sitasi) → token... → done
   ▼
Browser merender Markdown (marked + DOMPurify) + kartu sumber
```

Indexing: `AutomaticIngestion` (thread) memeriksa folder korpus tiap 60 detik →
`IngestionPipeline`: scan file → ekstrak teks → chunking per token → embedding →
simpan ke SQLite + `.npz`.

## 4. Struktur repository

| Path | Fungsi |
|---|---|
| `main.py` | CLI: `serve`, `ingest`, `crawl`, `ask`, `hash-password`, `convert-reranker`, dll. |
| `app/server.py` | Semua route HTTP, middleware login, endpoint status/dokumen/sesi |
| `app/authentication.py` | Hash password, token sesi, throttle login |
| `app/config.py` | Semua konfigurasi dari env/.env (kelas `Settings`) |
| `app/storage.py` | `DocumentCatalogue` (SQLite+FTS5) dan `VectorIndex` (NumPy) |
| `app/retrieval.py` | Hybrid retrieval + RRF |
| `app/rag.py` | Orkestrasi tanya-jawab, prompt, sitasi |
| `app/answer_streams.py` | Job jawaban di thread terpisah + format SSE + resume |
| `app/conversations.py` | Simpan/muat percakapan |
| `app/language_models.py` | Backend Ollama dan CLI agent |
| `app/embeddings.py`, `reranking.py` | Model embedding & reranker (lazy load) |
| `app/ingestion.py`, `chunking.py`, `extractors.py`, `ocr.py` | Pipeline indexing |
| `app/crawler.py`, `crawl_sites.py`, `web_sources.py`, `browser_sources.py` | Crawler situs pemerintah (dipakai lewat CLI, bukan lewat web) |
| `app/safety.py` | Penjaga agar data tidak pernah ditulis ke folder korpus |
| `web/landing.*` | Landing page + form login |
| `web/index.html`, `app.js`, `styles.css`, `i18n.js` | Aplikasi chat (SPA), 3 bahasa: id/en/vi |
| `tests/` | 18 file pytest |
| `evaluation/` | Konversi model ke OpenVINO (bukan evaluasi kualitas jawaban) |
| `docs/` | Dokumentasi arsitektur/konfigurasi/operasional (bahasa Indonesia) |
| `publications/` | Paper & poster |

Tidak ditemukan: file migrasi database (skema dibuat langsung di kode dengan
`CREATE TABLE IF NOT EXISTS`), folder model/controller terpisah (pola-nya kelas per modul),
`package.json` (frontend tanpa build tool), Dockerfile.

## 5. Fitur dan alur kerja

| Fitur | Halaman/endpoint | Siapa |
|---|---|---|
| Landing + statistik publik | `/`, `/api/public/overview` | Publik |
| Login / logout | `/api/auth/login`, `/logout`, `/me` | Publik |
| Tanya-jawab streaming + sitasi | `/app`, `POST /api/ask`, `/api/answers/{id}/events`, `/cancel` | Login |
| Filter negara (Indonesia/Vietnam) + query rewriting | field `folder_filter` | Login |
| Pilih backend LLM | field `backend_name` | Login (admin & guest) |
| Riwayat percakapan | `/api/sessions` (GET/POST/PATCH/DELETE) | Login |
| Telusuri potongan (retrieval saja) | `POST /api/search` | UI: admin, API: siapa saja yang login |
| Daftar dokumen | `GET /api/documents` | UI: admin, API: siapa saja yang login |
| Unduh dokumen sumber | `/api/documents/{id}/download` | Login |
| Buka file di Explorer server | `POST /api/file-action` | Hanya dari komputer server |
| Perbarui / bangun ulang indeks | `POST /api/ingest/start` | Admin saja (dicek di server) |

**Yang benar-benar saya cek di website live** (tanpa login): landing page bisa dibuka
(isi `landing.html` identik dengan lokal), `/api/public/overview` membalas data,
`/api/status` → 401, `/app` dan `/docs` → redirect 303 ke `/#masuk`. Perilaku ini sesuai
kode. **Bagian setelah login belum saya uji** karena tidak ada kredensial (dan memang
tidak boleh dibuat/ditebak).

---

## 6. Audit Performance

### P1. Pekerjaan berat/blocking di dalam handler `async` — **[TERBUKTI]** · Prioritas **High** · Kesulitan: Rendah–Sedang

- **Lokasi:** `app/server.py` → `get_status` (baris 402–466) memanggil
  `LANGUAGE_MODEL_FACTORY.check_all_statuses()` (`app/language_models.py:950`);
  `post_search` (baris 561); juga `get_sessions`, `get_documents`, dll.
- **Kode:**
  ```python
  async def get_status(self, request: Request) -> JSONResponse:
      ...
      "backends": LANGUAGE_MODEL_FACTORY.check_all_statuses(),   # 4 probe sinkron
  ```
  `check_all_statuses` menjalankan `subprocess.run([...,"--version"], timeout=45)` untuk
  tiap CLI + HTTP ke Ollama, **setiap kali** `/api/status` dipanggil (dipanggil saat
  halaman `/app` dibuka dan setelah indexing).
- **Kenapa masalah:** di FastAPI, fungsi `async def` berjalan di *event loop* (satu
  "antrean" utama). Kalau di dalamnya ada kode sinkron yang lama (subprocess, encoding
  model, query SQLite), **seluruh server berhenti melayani request lain** sampai selesai.
  Analogi: kasir tunggal yang menelepon gudang sambil membiarkan antrean menunggu.
- **Bukti (benchmark):** probe CLI dimock 2 detik/backend →
  `/api/status` = **10,42 s**, dan request ringan `/api/public/overview` yang dikirim
  bersamaan **ikut menunggu 10,11 s** (idle: 1,35 s). Di produksi timeout tiap CLI 45 s.
- **Dampak:** semua pengguna "nge-hang" ketika satu orang membuka halaman / melakukan
  pencarian. `/api/search` juga menjalankan embedding + reranking di event loop.
- **Rekomendasi:** ubah handler yang sinkron menjadi `def` biasa (FastAPI otomatis
  menjalankannya di threadpool) atau `run_in_threadpool`; **cache hasil cek backend**
  (mis. TTL 60 s) dan jalankan probe secara paralel.

### P2. Filter negara membuat pencarian vektor ~12× lebih lambat — **[TERBUKTI]** · **High/Medium** · Kesulitan: Sedang

- **Lokasi:** `HybridRetriever._resolve_folder_restriction` (`app/retrieval.py:135`) →
  `DocumentCatalogue.fetch_chunk_ids_for_folder` (`app/storage.py:446`) →
  `VectorIndex.search` (`app/storage.py:699-704`).
- **Kode:**
  ```python
  allowed = catalogue.fetch_chunk_ids_for_folder(folder)       # SQL JOIN → set Python, tiap pertanyaan
  selection = np.isin(candidate_ids, np.fromiter(allowed_chunk_ids, dtype=np.int64))
  ```
- **Kenapa masalah:** setiap pertanyaan dengan filter negara mengambil **puluhan ribu ID
  chunk** dari SQLite, mengubahnya jadi `set`, lalu jadi array lagi, lalu `np.isin`.
  Padahal daftar chunk per negara hanya berubah saat indexing.
- **Bukti (50.000 chunk sintetis, 1024 dimensi, 30 ulangan):**

  | Operasi | Median |
  |---|---|
  | Pencarian vektor tanpa filter | **16,9 ms** |
  | Pencarian vektor dengan filter folder | **212,4 ms** |
  | — di antaranya `fetch_chunk_ids_for_folder` saja | 85,4 ms |

  Situs live punya 178.301 chunk (3,5× lebih banyak), jadi overhead-nya diperkirakan
  lebih besar (belum diukur pada data asli). UI selalu mengirim filter negara.
- **Rekomendasi:** cache *mask* boolean/array posisi per folder di `VectorIndex`
  (di-invalidate saat `add/remove/clear`), atau simpan array `folder_id` sejajar dengan
  matriks vektor. Ini **caching** yang bisa diukur sebelum-sesudah dengan jelas.

### P3. Query BM25 lambat pada kosakata padat — **[POTENSI]** · Medium · Kesulitan: Sedang

- **Lokasi:** `KeywordQueryBuilder.build` + `search_by_keyword` (`app/storage.py:60, 371`).
  Semua kata digabung dengan `OR`, jadi hampir semua chunk cocok dan harus diberi skor.
- **Bukti terbatas:** di data sintetis 50k chunk median **803 ms**. *Catatan:* data
  sintetis saya memakai kosakata kecil (~60 kata) sehingga hampir semua chunk cocok —
  ini **melebih-lebihkan** biaya di korpus asli. Perlu diukur di indeks asli.
- **Rekomendasi (jika terbukti):** batasi jumlah term, atau pakai pola dua tahap
  (AND dulu, fallback OR).

### P4. Tidak ada batas jumlah jawaban yang berjalan bersamaan — **[POTENSI]** · Medium · Kesulitan: Rendah

- **Lokasi:** `AnswerJobRegistry.start` (`app/answer_streams.py`) — setiap `POST /api/ask`
  membuat thread baru yang menjalankan retrieval + LLM; job yang sedang berjalan tidak
  pernah dibuang. Tidak ada antrean/semaphore.
- **Dampak:** banyak pertanyaan sekaligus → GPU/CPU/RAM habis; LLM lokal 8 GB VRAM
  pada dasarnya hanya bisa melayani satu per satu.

### P5. Situs live lambat dan tidak stabil — **[TERAMATI, penyebab belum diketahui]**

Pengukuran `curl` dari mesin ini, 1 Des 2026: landing page **14,6 s**,
`/api/public/overview` **137 s** pada percobaan pertama, lalu 2,7–4,3 s pada percobaan
berikutnya. Penyebabnya tidak bisa dipastikan dari luar (beban server, Cloudflare tunnel,
atau event loop terblokir seperti P1). Ini **bukan** angka baseline yang bisa diulang.

### Tidak ditemukan / sudah baik
- Penyimpanan vektor tanpa kompresi, `argpartition` untuk top-k, `optimise()` FTS hanya
  jika berubah, model di-*preload* di background — sudah dioptimasi penulisnya.
- Static file sudah memakai `Cache-Control: no-cache` + revalidasi (304).

---

## 7. Audit Security

### S1. Percakapan tidak dipisah per pengguna (IDOR) — **[TERBUKTI]** · **High** · Kesulitan: Sedang

- **Lokasi:** `app/server.py:615-649`, `app/conversations.py` (tabel `sessions` tidak
  punya kolom pemilik).
- **Kode:**
  ```python
  async def delete_session(self, session_id: str) -> JSONResponse:
      if not CONVERSATION_STORE.delete_session(session_id):   # tanpa cek siapa pemiliknya
  ```
- **Penjelasan:** IDOR (*Insecure Direct Object Reference*) = siapa pun bisa mengakses
  data milik orang lain cukup dengan tahu/menebak ID-nya. Di sini bahkan tidak perlu
  menebak: `/api/sessions` menampilkan **semua** percakapan.
- **Bukti (`analysis/security_probe.py`):** guest bisa melihat (`True`), membaca (200),
  mengganti nama (200), dan **menghapus (200)** percakapan yang dibuat admin. Semua orang
  yang memakai akun guest bersama juga saling melihat pertanyaan masing-masing.
- **Rekomendasi:** tambahkan kolom `owner` (username/role) ke `sessions`, filter semua
  query berdasarkan principal dari cookie, kembalikan 404 untuk milik orang lain.

### S2. Guest menerima lokasi file di server (`absolute_path`) — **[TERBUKTI]** · Medium · Kesulitan: Rendah

- **Lokasi:** `DocumentCatalogue.list_documents` (`app/storage.py:528`) memilih
  `absolute_path`, `error_message`; `get_documents` (`app/server.py:472`) tidak cek role.
- Ironisnya `get_status` sengaja menyembunyikan `source.directory` dari guest
  ("so hiding the panel is not merely cosmetic"), tapi `/api/documents` membocorkannya.
- **Bukti:** guest menerima `C:\...\corpus\Indonesia\rahasia.pdf`.
- **Rekomendasi:** batasi `/api/documents` & `/api/search` ke admin (atau buang field
  sensitif untuk guest), sesuai niat UI.

### S3. Guest bebas memilih backend LLM berbayar/eksternal — **[TERBUKTI dari kode]** · Medium · Kesulitan: Rendah

- **Lokasi:** `AskPayload.backend_name` (`app/server.py:64`) → `LanguageModelFactory.create`
  hanya mengecek nama ada di daftar.
- **Dampak:** guest bisa memaksa `claude_cli`/`codex_cli` (effort `max`, timeout 900 s),
  yang **mengirim isi dokumen ke layanan luar** dan memakan kuota akun pemilik server.
  README sendiri menandai backend ini "teks dokumen keluar dari komputer".
- **Rekomendasi:** whitelist backend per role (guest hanya `ollama`).

### S4. Logout tidak mencabut token — **[TERBUKTI]** · Medium/Low · Kesulitan: Sedang

- Token stateless berlaku 12 jam; `post_logout` hanya menghapus cookie di browser.
  **Bukti:** cookie lama setelah logout tetap diterima (`/api/folders` → 200).
- **Rekomendasi:** daftar token dicabut (denylist berisi `jti` sampai kedaluwarsa) atau
  tabel sesi server-side.

### S5. Cookie sesi tanpa atribut `Secure`; tanpa header keamanan — **[TERBUKTI]** · Low/Medium · Kesulitan: Rendah

- `set_cookie(..., httponly=True, samesite="lax")` tanpa `secure=True`
  (`app/server.py:312`). Header aktual: `HttpOnly; Max-Age=43200; Path=/; SameSite=lax`.
- Tidak ada `Content-Security-Policy`, `X-Frame-Options`, `X-Content-Type-Options`
  di kode maupun respons situs live.
- **Rekomendasi:** `secure` bisa dikonfigurasi (aktif di produksi HTTPS), middleware
  header keamanan.

### S6. Throttle login berbasis IP di memori — **[POTENSI]** · Low/Medium

- `LoginThrottle` memakai `request.client.host`. Jika reverse proxy/tunnel tidak
  meneruskan IP asli, **semua pengunjung tampak satu IP** → satu orang salah password
  5× mengunci login semua orang 60 s; sebaliknya penyerang dengan banyak IP tidak terhambat.
  Perlu dicek konfigurasi tunnel di server live (tidak bisa saya akses).

### S7. Hash password default tertanam di repo publik — **[POTENSI]** · Low

- `app/config.py` berisi `ADMIN_PASSWORD_HASH` default. PBKDF2 600k membuat brute-force
  offline mahal, tetapi jika password-nya lemah atau operator lupa mengisi `.env`,
  akun default berlaku. Lebih aman: tolak start jika hash tidak dikonfigurasi.

### S8. Pesan error membocorkan detail internal — **[TERBUKTI dari kode]** · Low

- `post_file_action` mengembalikan path lengkap; `search_failed`/`model_failed`
  mengirim `str(error)` ke browser (`app/rag.py:457, 532`).

### Tidak ditemukan
- **SQL Injection — [TIDAK DITEMUKAN]:** semua query parameterized (`?`); f-string hanya
  untuk menyusun placeholder `?,?,?`. Query FTS5 hanya berisi kata `\w+` yang di-quote.
- **XSS — [TIDAK DITEMUKAN]:** semua `innerHTML` di `web/app.js` memakai
  `escaper.escape(...)`; jawaban Markdown disanitasi `DOMPurify`.
- **Path traversal di download — [TIDAK DITEMUKAN]:** hanya path yang tercatat di indeks.
- **CSRF untuk ingest:** dimitigasi `SameSite=Lax` + body JSON.
- Password: PBKDF2-SHA256 600k + `hmac.compare_digest` — baik.

---

## 8. Audit Correctness

### C1. Parameter `limit` tidak dibatasi, nilai negatif = tanpa batas — **[TERBUKTI]** · Low/Medium · Kesulitan: Rendah
- `get_documents(limit: int = 1000)`, `get_sessions(limit=100)` tanpa `ge/le`. SQLite
  memperlakukan `LIMIT -1` sebagai tanpa batas. **Bukti:** `?limit=-1` → 200.
- **Rekomendasi:** `Query(ge=1, le=...)`.

### C2. Stop-word & panjang minimum kata tidak cocok untuk bahasa Vietnam — **[POTENSI]** · Medium · Kesulitan: Rendah–Sedang
- `KeywordQueryBuilder.STOP_WORDS` hanya Indonesia + Inggris, `MINIMUM_WORD_LENGTH = 3`
  (`app/storage.py:49-58`). Padahal setengah korpus berbahasa Vietnam dan UI mendukung `vi`.
  Kata Vietnam bersuku kata pendek (mis. "về", "có", "và", "là") lolos/terbuang secara
  tidak tepat → kualitas BM25 untuk pertanyaan Vietnam bisa turun. Perlu dataset uji kecil.

### C3. Pertanyaan ke sesi yang tidak ada dijawab tapi tidak disimpan, tanpa pemberitahuan — **[TERBUKTI dari kode]** · Low
- `ConversationStore.append_turn` mengembalikan 0 dan hanya menulis log
  (`app/conversations.py:298`); stream tetap sukses.

### C4. Test menulis ke folder `data/` proyek — **[TERBUKTI]** · Medium (Testing/Maintainability)
- `tests/conftest.py` menjanjikan suite "never touches ... the project's own data/ index",
  tetapi singleton tingkat modul (`DOCUMENT_CATALOGUE`, `CONVERSATION_STORE`,
  `AUTHENTICATION_SERVICE`) dibuat saat **import**. Menjalankan pytest di workspace ini
  **membuat** `data/index.db`, `data/conversations.db`, `data/session-secret.key`.
  Di mesin produksi, test bisa menyentuh DB asli.

### C5. Pesan error server hanya berbahasa Indonesia — **[TERBUKTI]** · Low
- Contoh `"Silakan masuk terlebih dahulu."`, `ADMIN_ONLY_MESSAGE` — padahal UI 3 bahasa.

---

## 9. Audit Maintainability

| Metrik (radon) | Hasil |
|---|---|
| Rata-rata cyclomatic complexity, 634 fungsi/metode `app/` | **2,90 (A — sangat baik)** |
| Fungsi dengan kompleksitas C (11–20) | 7, kebanyakan di `crawler.py` (`PageParser.parse` = 18) |
| Maintainability Index terendah | `crawler.py` **7,36 (C)**; file lain A |
| `web/app.js` | 2.548 baris, 27 kelas dalam satu file |

Kesimpulan umum: **kode rapi**, banyak docstring, kelas kecil, penamaan konsisten.
Masalah yang nyata:

### M1. Singleton global dibuat saat import — **[TERBUKTI]** · Medium · Kesulitan: Sedang
- `SETTINGS`, `DOCUMENT_CATALOGUE`, `VECTOR_INDEX`, `CONVERSATION_STORE`,
  `AUTHENTICATION_SERVICE`, `LANGUAGE_MODEL_FACTORY`, `QUERY_EMBEDDER`… dibuat di akhir
  modul. `RagWebApplication` mengklaim "request handling inside the object graph rather
  than in module-level functions closing over globals", tetapi handler-nya tetap memakai
  `DOCUMENT_CATALOGUE`/`CONVERSATION_STORE` global. Akibat: efek samping saat import (C4),
  test harus *monkeypatch* atribut modul (saya juga harus melakukannya di probe).
- **Rekomendasi:** dependency injection lewat konstruktor / `Depends` FastAPI.

### M2. Dukungan bahasa tersebar di banyak tempat — **[TERBUKTI]** · Medium · Kesulitan: Sedang
- Menambah bahasa (contoh dosen: Tagalog/Mandarin) harus mengubah: `AskPayload.language`
  (`Literal["id","en","vi"]`), `PromptBuilder.ANSWER_LANGUAGES`, `EMPTY_RESULT_MESSAGES`,
  `STATUS_MESSAGES`, `COUNTRY_NAMES`, `web/i18n.js` (1.004 baris), dan stop-word.
  Tidak ada satu "registry bahasa".
- Catatan: menambah bahasa UI tidak otomatis berguna karena **korpusnya hanya ID & VN**.

### M3. File frontend monolitik — Low
- `web/app.js` 2.548 baris tanpa modul/bundler. Masih terbaca karena berbasis kelas.

---

## 10. Audit Testing

| Item | Hasil |
|---|---|
| Framework | pytest, 18 file, **644 test** |
| Hasil di workspace ini | **642 lulus, 2 gagal**, 145,7 detik |
| Penyebab 2 gagal | `ModuleNotFoundError: torch` di `tests/test_embeddings.py::TestQuestionEncoderThreads` — **keterbatasan lingkungan** (PyTorch sengaja tidak diinstal), bukan bug |
| Coverage total `app/` | **76 %** |
| Coverage rendah | `server.py` 64 %, `retrieval.py` 56 %, `web_sources.py` 59 %, `ocr.py` 26 %, `browser_sources.py` 0 %, `embedding_worker.py` 0 % |

Celah pengujian yang penting:
- **T1. Tidak ada test otorisasi endpoint** — tidak ada test bahwa guest ditolak 403 di
  `/api/ingest/start`, tidak ada test kepemilikan sesi, download, file-action, atau
  penyembunyian `source` di `/api/status`. Inilah sebabnya S1–S3 lolos. **[TERBUKTI]**
- **T2. `HybridRetriever.retrieve` tidak dites end-to-end** (hanya RRF yang dites).
- **T3. Tidak ada test/benchmark performa** dan tidak ada evaluasi kualitas retrieval
  (folder `evaluation/` hanya untuk konversi OpenVINO).
- **T4. Test punya efek samping** ke `data/` (lihat C4).
- Tidak ada test frontend (JS).

---

## 11. Kondisi baseline

| Item | Kondisi |
|---|---|
| Versi kode | Workspace **bukan repo Git** (tidak ada `.git`). HEAD upstream saat dicek: `ad4e4eef9caaa5ebdd3b572d69d48a555cc0a83d`. 5 file sampel (`server.py`, `config.py`, `storage.py`, `web/app.js`, `README.md`) **identik** dengan commit tersebut → kemungkinan besar workspace = commit itu (tidak semua file dibandingkan). |
| Perubahan lokal sebelum analisis | Tidak bisa dicek via Git. Tidak ada `.venv`, `data/`, korpus, atau `.env` saat mulai. |
| Konfigurasi | Default dari `app/config.py` (tanpa `.env`). |
| Database | Tidak ada indeks asli di lokal. Benchmark memakai data sintetis di folder temp. |
| Model AI / Ollama / GPU | Tidak terpasang/dipakai di analisis ini. |
| Website live | Versi bisa berbeda dari lokal (`landing.html` identik; `last-modified` 30 Sep 2026). |

> **Pembaruan 15 Desember 2026 — baseline UAS dipindah ke branch `uas-mandarin`**
> (kode teman: EXIM + bahasa Mandarin + demo China, `teman/main` @ `2bbbbc4`).
> Angka 1 Desember di bawah **tidak dipakai lagi**: diukur ulang pada 15 Desember,
> kode lama (`sumatif-baseline`) dan kode `uas-mandarin` menghasilkan angka yang hampir
> sama, dan keduanya 3–8× lebih cepat daripada angka 1 Desember. Penyebabnya kondisi
> laptop saat itu (pengukuran dilakukan tepat setelah instalasi paket dan test suite),
> bukan perbedaan kode. Pelajaran: baseline dan versi improved harus diukur di
> kondisi yang sama, berdekatan waktunya.
>
> | Metrik (median, 50k chunk, 30 ulangan) | 1 Des (lama, **dibuang**) | 15 Des kode lama | **15 Des `uas-mandarin` (baseline UAS)** |
> |---|---|---|---|
> | Vektor tanpa filter | 16,93 ms | 6,70 ms | **7,59 ms** (p95 9,02) |
> | Vektor + filter folder | 212,44 ms | 52,35 ms | **41,92 ms** (p95 50,76) |
> | — `fetch_chunk_ids_for_folder` | 85,43 ms | 19,00 ms | **11,86 ms** |
> | BM25 | 803,42 ms | 119,16 ms | **100,22 ms** (p95 121,75) |
> | BM25 + filter folder | 698,26 ms | 84,56 ms | **83,21 ms** |
> | `/api/status` (mock 2 s × 4) | 10,42 s | 8,32 s | **8,26 s** |
> | Request lain saat `/api/status` jalan | 10,11 s | 8,03 s | **7,96 s** (idle 0,158 s) |
>
> Kesimpulan temuan tidak berubah: filter folder tetap ~5,5× lebih lambat daripada
> tanpa filter, dan `/api/status` tetap memblokir request lain.
> Test di `uas-mandarin`: **653 lulus, 2 gagal** (torch, lingkungan), coverage 76 %;
> test JS `tests/test_locales.cjs` 4/4 lulus (Node v24.14.1). Security probe: hasil
> identik dengan kode lama (semua celah S1, S2, S4, S5, C1 masih ada).
> File hasil: `analysis/baseline_results_uas-mandarin.json`.

**Hasil pengukuran 1 Desember (tidak dipakai lagi, lihat catatan di atas)**
(`analysis/baseline_results.json`, Python 3.12, NumPy 2.5.5,
50.000 chunk sintetis × 1024 dim, 30 ulangan setelah 1 warm-up):

| Metrik | Mean | Median | p95 |
|---|---|---|---|
| Vektor tanpa filter | 18,61 ms | 16,93 ms | 29,50 ms |
| Vektor + filter folder | 210,12 ms | 212,44 ms | 251,10 ms |
| `fetch_chunk_ids_for_folder` saja | 96,07 ms | 85,43 ms | 110,99 ms |
| BM25 (sintetis, lihat catatan P3) | 875,30 ms | 803,42 ms | 1.220,70 ms |
| BM25 + filter folder | 706,31 ms | 698,26 ms | 769,75 ms |

| Endpoint (probe CLI dimock 2 s × 4 backend) | Hasil |
|---|---|
| `/api/status` | 10,42 s |
| `/api/public/overview` saat `/api/status` berjalan | **10,11 s** (terblokir) |
| `/api/public/overview` idle | 1,35 s |

| Security probe (`analysis/security_probe.py`) | Hasil |
|---|---|
| Guest melihat `absolute_path` | Ya |
| Guest list/baca/rename/hapus sesi admin | Ya / 200 / 200 / 200 |
| `/api/documents?limit=-1` | 200 |
| Token setelah logout | Masih diterima (200) |
| Cookie `Secure` | Tidak |

| Testing | 642 lulus / 2 gagal (env) / coverage 76 % |
|---|---|

**Cara mengulang** (lingkungan yang sama):
```powershell
.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider --cov=app
.venv\Scripts\python.exe analysis\baseline_benchmark.py --chunks 50000 --repeats 30
.venv\Scripts\python.exe analysis\security_probe.py
```
Angka benchmark bergantung pada mesin; bandingkan *before/after* di mesin yang sama,
dengan aplikasi lain ditutup. Disarankan juga mengulang dengan `--chunks 178000`
(ukuran situs live; butuh ±730 MB RAM untuk matriks vektor).

**Rekomendasi penyimpanan baseline:** jalankan `git init`, commit seluruh isi workspace
apa adanya sebagai commit "baseline (upstream ad4e4ee)", lalu kerjakan improvement di
branch terpisah. Belum saya lakukan karena membuat repo/commit adalah keputusan Anda.

---

## 12. Daftar permasalahan

| ID | Masalah | Aspek | Status | Prioritas |
|---|---|---|---|---|
| S1 | Percakapan tidak dipisah per pengguna (IDOR) | Security | Terbukti | High |
| P1 | Kode blocking di handler async (`/api/status`, `/api/search`) | Performance | Terbukti | High |
| P2 | Filter folder memperlambat pencarian vektor ~12× | Performance | Terbukti | High/Medium |
| T1 | Tidak ada test otorisasi endpoint | Testing | Terbukti | High |
| S2 | `absolute_path` bocor ke guest; search/dokumen hanya disembunyikan di UI | Security | Terbukti | Medium |
| S3 | Guest bisa memilih backend LLM eksternal | Security | Terbukti (kode) | Medium |
| S4 | Logout tidak mencabut token | Security | Terbukti | Medium/Low |
| C4/M1 | Singleton global saat import; test menulis ke `data/` | Maint./Testing | Terbukti | Medium |
| C2 | Stop-word/tokenisasi tidak mendukung Vietnam | Correctness | Potensi | Medium |
| M2 | Dukungan bahasa tersebar | Maintainability | Terbukti | Medium |
| P4 | Tanpa batas jawaban bersamaan | Perf./Security | Potensi | Medium |
| P3 | BM25 OR-query lambat | Performance | Potensi | Medium |
| S5 | Cookie tanpa `Secure`, tanpa security header | Security | Terbukti | Low/Medium |
| C1 | `limit` tanpa batas / negatif | Correctness | Terbukti | Low/Medium |
| S6 | Throttle login per-IP di memori | Security | Potensi | Low/Medium |
| S7 | Hash password default di repo | Security | Potensi | Low |
| S8 | Pesan error membocorkan detail | Security | Terbukti (kode) | Low |
| C3 | Sesi tak dikenal → jawaban tak tersimpan diam-diam | Correctness | Terbukti (kode) | Low |
| C5 | Pesan error server hanya Bahasa Indonesia | Correctness | Terbukti | Low |
| M3 | `app.js` monolitik | Maintainability | Terbukti | Low |

## 13. Kandidat improvement

| No. | Improvement | Aspek | Dampak | Prioritas | Kompleksitas | Bisa diukur before/after? |
|---|---|---|---|---|---|---|
| 1 | **Otorisasi berbasis kepemilikan & role**: owner di sesi, `/api/documents`+`/api/search` admin-only atau tanpa field sensitif, whitelist backend untuk guest | Security | Tinggi | Tinggi | Sedang | Ya — `security_probe.py` (Ya → Tidak / 200 → 403/404) |
| 2 | **Hilangkan blocking event loop + cache status backend (TTL)** | Performance | Tinggi | Tinggi | Rendah–Sedang | Ya — waktu `/api/status` & request paralel |
| 3 | **Cache mask folder di `VectorIndex`** | Performance (caching) | Sedang–Tinggi | Tinggi | Sedang | Ya — 212 ms → target mendekati 17 ms |
| 4 | **Test integrasi otorisasi + retrieval** (dan perbaiki efek samping `data/`) | Testing | Tinggi (mencegah regresi 1–3) | Tinggi | Rendah–Sedang | Ya — jumlah test, coverage `server.py`/`retrieval.py` |
| 5 | Pencabutan token saat logout + cookie `Secure` + security header | Security | Sedang | Menengah | Sedang | Ya — probe D/E |
| 6 | Validasi `limit` & batas job jawaban bersamaan | Correctness/Perf. | Sedang | Menengah | Rendah | Ya — probe C, uji beban kecil |
| 7 | Stop-word & tokenisasi Vietnam di BM25 | Correctness | Sedang | Menengah | Sedang | Perlu dataset tanya-jawab kecil + metrik (Recall@k/MRR) |
| 8 | Registry bahasa terpusat (memudahkan Tagalog/Mandarin) | Maintainability | Sedang | Tambahan | Sedang | Kualitatif (jumlah file yang harus diubah) |
| 9 | Dependency injection (hapus singleton import-time) | Maintainability | Sedang | Tambahan | Tinggi (refactor besar) | Kualitatif |
| 10 | Ganti DB / ganti strategi rendering / tambah BM25 | — | Rendah | **Tidak disarankan** | — | BM25 sudah ada; SQLite cocok untuk skala ini; SPA sudah sesuai |

- **Prioritas tinggi:** 1, 2, 3, 4
- **Prioritas menengah:** 5, 6, 7
- **Tambahan:** 8, 9

## 14. Rekomendasi awal

Paket yang paling realistis untuk tugas (≈3 aspek, semuanya bisa dibandingkan dengan
baseline tanpa butuh GPU/model/korpus asli):

1. **Security — Otorisasi (kandidat 1, + sebagian 5):** temuan paling serius dan terbukti,
   perubahan terlokalisasi di `server.py` + `conversations.py` (tambah kolom `owner`).
2. **Performance — Non-blocking + caching (kandidat 2 dan 3):** dua masalah terukur dengan
   angka sebelum-sesudah yang jelas; caching adalah materi kuliah.
3. **Testing (kandidat 4):** test integrasi yang mengunci perbaikan 1–3, plus perbaikan
   agar test tidak menyentuh `data/`.

Kandidat 7 (Vietnam) menarik secara akademik, tapi butuh dataset evaluasi buatan sendiri
→ cocok sebagai tambahan jika waktu cukup.

## 15. File lokal yang dibuat/diubah selama analisis

| File | Jenis | Tujuan | Alasan |
|---|---|---|---|
| `.venv/` | Dibuat | Virtual env Python 3.12 untuk menjalankan test | Dependensi ringan saja (tanpa torch/sentence-transformers/openvino); sudah di `.gitignore` |
| `analysis/baseline_benchmark.py` | Dibuat | Benchmark baseline yang bisa diulang | Mengukur P1 & P2 dengan kelas asli |
| `analysis/baseline_results.json` | Dibuat (output) | Angka baseline mentah | Bukti pengukuran |
| `analysis/security_probe.py` | Dibuat | Membuktikan S1, S2, S4, S5, C1 | Mengubah "potensi" jadi "terbukti" |
| `analysis/LAPORAN_TAHAP1.md` | Dibuat | Laporan ini | Dokumentasi |
| `data/` (`index.db`, `conversations.db`, `session-secret.key`, `models/`) | **Terbuat otomatis** saat menjalankan pytest | — | Efek samping singleton import-time (temuan C4). Kosong, aman dihapus, di `.gitignore` |

**Tidak ada file implementasi aplikasi (`app/`, `web/`, `tests/`, `main.py`) yang diubah.**

## 16. Keterbatasan analisis

- Workspace bukan repo Git → kondisi "perubahan lokal" tidak bisa diverifikasi; kecocokan
  dengan upstream hanya dicek pada 5 file.
- Tidak ada akses login ke situs live → fitur setelah login tidak diuji di live.
- PyTorch, sentence-transformers, OpenVINO, Ollama, dan CLI agent tidak dipasang → kualitas
  jawaban, latensi end-to-end (embedding + rerank + LLM), dan 2 test terkait torch tidak diukur.
- Benchmark memakai data sintetis; angka BM25 kemungkinan tidak representatif (lihat P3).
- Angka waktu situs live diambil dari jaringan saya sekali waktu dan sangat bervariasi.
- `crawler.py`, `browser_sources.py`, `web_sources.py`, `ocr.py` hanya ditinjau sekilas
  karena dipakai lewat CLI, bukan lewat aplikasi web.
