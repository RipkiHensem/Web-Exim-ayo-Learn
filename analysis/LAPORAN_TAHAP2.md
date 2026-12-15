# Tahap 2 — Perbaikan Pencarian Kata Kunci untuk Bahasa Mandarin

> Bab ini bisa langsung disambung ke laporan kelompok ("Laporan UAS Exim RAG").
> Semua angka di bawah berasal dari file hasil di `analysis/zh_eval/` dan bisa
> diulang dengan perintah di bagian 8. Pengukuran dilakukan 15 Desember 2026
> di laptop yang sama, kode lama dan kode baru dijalankan **bergantian**.

## 1. Latar belakang masalah

Fitur Mandarin yang ditambahkan kelompok kami membuat antarmuka dan jawaban AI
bisa berbahasa Mandarin, dan menambah dokumen aturan Tiongkok. Tapi kami belum
pernah mengukur apakah **pencarian dokumennya** benar-benar bekerja untuk
pertanyaan Mandarin.

Exim RAG memakai *hybrid retrieval*, yaitu dua cara mencari yang digabung:

- **Pencarian vektor (dense)**: mencari berdasarkan kemiripan makna, memakai
  model embedding BGE-M3.
- **Pencarian kata kunci (BM25)**: mencari berdasarkan kata yang sama persis,
  memakai fitur FTS5 milik SQLite.

Saat diperiksa, ternyata BM25 **tidak pernah bisa menemukan teks Mandarin**.
Penyebabnya ada di cara SQLite memecah teks menjadi kata (*tokenizer*
`unicode61`): kata dipisah berdasarkan spasi dan tanda baca. Bahasa Mandarin
ditulis tanpa spasi, jadi satu kalimat utuh seperti `进出口货物申报需要哪些材料`
dianggap **satu kata panjang**. Pertanyaan pengguna hampir tidak mungkin sama
persis dengan "kata panjang" itu, sehingga hasilnya kosong. Akibatnya, untuk
pertanyaan Mandarin, separuh sistem pencarian hybrid praktis mati.

## 2. Metode

Kami memakai pola pengukuran dari buku mata kuliah (*Measurement-Based Web
Engineering*): **ukur baseline → ubah satu hal → ukur ulang dengan beban dan
kondisi yang sama → bandingkan**.

- **Satu perubahan saja:** cara teks Mandarin dipecah untuk indeks BM25 dan
  untuk query. Kode lain tidak diubah.
- **Kondisi sama:** laptop, korpus, pertanyaan, dan skrip ukur sama. Kode lama
  dijalankan dari *git worktree* commit `d6a6fac` (sebelum perubahan), kode baru
  dari working tree. Keduanya dijalankan bergantian dua putaran
  (lama → baru → lama → baru) agar kondisi laptop tidak menguntungkan salah satu.
- **Yang diuji hanya komponen BM25.** Model embedding dan reranker tidak
  dijalankan karena `torch` tidak terpasang di laptop pengujian.

### 2.1 Korpus uji

| Sumber | Jumlah | Keterangan |
|---|---|---|
| `demo-corpus/` (buatan kelompok) | 6 dokumen | 2 Indonesia, 2 Vietnam, 2 Tiongkok |
| `analysis/zh_eval/corpus/China/Sintetis/` | 10 dokumen | Dokumen Mandarin **sintetis** khusus evaluasi |

Ke-10 dokumen sintetis membahas topik kepabeanan yang berbeda-beda (surat
keterangan asal, tarif, restitusi pajak ekspor, karantina, gudang berikat,
e-commerce lintas batas, klasifikasi HS, izin impor, ATA Carnet, pemeriksaan
fisik). Setiap file diberi label bahwa isinya **bukan aturan resmi** dan hanya
dipakai untuk mengukur pencarian. Kami sengaja tidak mengklaimnya sebagai
ringkasan sumber resmi karena isinya belum dicocokkan dengan dokumen asli.

### 2.2 Pertanyaan uji (`analysis/zh_eval/questions.json`)

- **24 pertanyaan Mandarin**, 2 per dokumen Tiongkok, ditulis dengan parafrase
  (bukan disalin dari dokumen). Untuk setiap pertanyaan dicatat dokumen mana
  yang seharusnya ditemukan.
- **10 pertanyaan kontrol** dalam bahasa Indonesia, Vietnam, dan Inggris. Gunanya
  memastikan perbaikan untuk Mandarin tidak merusak bahasa lain.

### 2.3 Metrik

| Metrik | Arti |
|---|---|
| **Hit@1** | Persentase pertanyaan yang dokumen benarnya ada di peringkat 1 |
| **Hit@5** | Persentase pertanyaan yang dokumen benarnya ada di 5 teratas |
| **MRR@10** | Rata-rata 1/peringkat dokumen benar (1 = selalu nomor satu, 0 = tidak pernah muncul) |
| **Zero-result rate** | Persentase pertanyaan yang tidak menghasilkan dokumen apa pun (dipakai sebagai *error rate*) |
| **Latensi** | Waktu `search_by_keyword`, median dan p95 (ms) |
| **Ukuran indeks** | Byte tabel indeks FTS5 dan ukuran file database |

## 3. Perubahan yang dilakukan

**Ide:** setiap rangkaian huruf Han dipecah menjadi pasangan dua huruf yang
saling tumpang tindih (*bigram*). Contoh: `申报材料` → `申报 报材 材料`.
Pemecahan yang sama dilakukan di dua tempat, yaitu saat dokumen disimpan ke
indeks dan saat pertanyaan diubah menjadi query. Dengan begitu kata Mandarin
dua huruf (panjang kata paling umum dalam bahasa Mandarin) bisa cocok tanpa
kamus dan tanpa library tambahan.

Alternatif yang ditolak:

- **Tokenizer `trigram` bawaan SQLite:** butuh minimal 3 huruf, jadi kata
  seperti `申报` (2 huruf) tidak akan pernah cocok.
- **Library segmentasi seperti jieba:** menambah dependensi dan kamus baru.

| File | Perubahan |
|---|---|
| `app/storage.py` | Kelas baru `HanTextSegmenter`. `KeywordQueryBuilder` memecah huruf Han jadi bigram dan membuang kata tanya umum (`什么`, `怎么`, `哪些`, …). `save_document` menyimpan teks yang sudah dipecah ke indeks FTS5. `SCHEMA_VERSION` naik ke 2 dengan migrasi otomatis: indeks lama yang berisi teks Mandarin dipecah ulang saat aplikasi dibuka, tanpa perlu indexing ulang. |
| `tests/test_storage.py` | 10 test baru: pemecahan bigram, teks non-Mandarin tidak berubah, query Mandarin menemukan dokumen yang benar, teks sitasi tetap asli, dan migrasi indeks lama. |

**Yang tidak berubah:** teks yang tidak mengandung huruf Han (Indonesia,
Inggris, Vietnam) disimpan dan dicari **persis sama** seperti sebelumnya. Teks
asli yang ditampilkan di sitasi juga tidak berubah, karena yang dipecah hanya
salinan di indeks pencarian.

## 4. Hasil: kualitas pencarian (korpus 16 dokumen)

Nilai di dua putaran **identik**, dan nilai dengan atau tanpa filter negara
juga sama.

| Kelompok pertanyaan | Metrik | Sebelum | Sesudah |
|---|---|---|---|
| Mandarin (24) | Hit@1 | 8,3% (2/24) | **95,8%** (23/24) |
| | Hit@5 | 8,3% | **100%** |
| | MRR@10 | 0,083 | **0,979** |
| | Zero-result (*error rate*) | **91,7%** (22/24) | **0%** |
| Kontrol id/vi/en (10) | Hit@1, Hit@5, MRR@10 | 100% / 100% / 1,000 | 100% / 100% / 1,000 |
| | Zero-result | 0% | 0% |

Catatan:

- Dua pertanyaan yang berhasil di baseline ternyata cocok **lewat kata Latin**
  di dalamnya (`Form E`, `ATA`), bukan lewat huruf Mandarinnya.
- Satu pertanyaan yang masih di peringkat 2 sesudah perbaikan adalah
  `如何确定商品的 HS 编码？`. Dokumen tarif naik ke peringkat 1 karena kata
  `HS` (2 huruf) dibuang oleh aturan lama "minimal 3 huruf" untuk kata Latin.
  Aturan itu tidak kami ubah supaya perubahan tetap hanya satu.

## 5. Hasil: kecepatan dan ukuran (trade-off)

### 5.1 Indeks Mandarin besar (19.985 potongan teks, 24 pertanyaan Mandarin)

| Ukuran | Sebelum (putaran 1 / 2) | Sesudah (putaran 1 / 2) |
|---|---|---|
| Pertanyaan yang menghasilkan dokumen | 2 / 24 | **24 / 24** |
| Latensi median | 0,05 / 0,01 ms | 21,50 / 20,28 ms |
| Latensi p95 | 0,05 / 0,01 ms | 26,77 / 25,60 ms |
| Ukuran file database | 21,19 MB | 41,54 MB |
| Waktu membangun indeks | 1,11 / 0,60 s | 6,20 / 1,72 s |

Cara membaca tabel ini:

- **Latensi sebelum perbaikan sangat kecil karena pencariannya tidak
  menemukan apa-apa.** Query langsung selesai karena tidak ada yang cocok. Itu
  bukan "cepat", tapi gagal.
- Sesudah perbaikan, satu pencarian butuh sekitar 20–27 ms. Ini masih di bawah
  pencarian BM25 untuk teks Latin di 50 ribu potongan (sekitar 95 ms, lihat 5.2).
- **Biaya yang nyata adalah ukuran.** Untuk korpus yang seluruhnya Mandarin,
  database kira-kira dua kali lebih besar karena setiap huruf masuk ke dua
  bigram. Waktu membangun indeks juga naik, walaupun angkanya cukup berisik
  antarputaran.

### 5.2 Uji regresi teks Latin (49.980 potongan, `analysis/baseline_benchmark.py`)

| Ukuran (median / p95) | Sebelum putaran 1 | Sebelum putaran 2 | Sesudah putaran 1 | Sesudah putaran 2 |
|---|---|---|---|---|
| BM25 tanpa filter | 95,18 / 97,74 ms | 96,58 / 99,70 ms | 94,66 / 96,77 ms | 95,37 / 98,23 ms |
| BM25 + filter negara | 79,11 / 80,79 ms | 79,60 / 82,41 ms | 78,21 / 81,24 ms | 79,32 / 81,29 ms |
| Waktu bangun indeks (termasuk vektor) | 4,5 s | 4,4 s | 4,7 s | 4,7 s |

Untuk teks Indonesia, Inggris, dan Vietnam, latensi pencarian **tidak berubah**:
selisihnya lebih kecil daripada variasi antarputaran. Waktu membangun indeks
naik sekitar 0,2–0,3 detik dari 4,4–4,7 detik, karena setiap potongan sekarang
dicek apakah mengandung huruf Han.

### 5.3 Korpus kecil (16 dokumen)

Latensi di korpus kecil di bawah 0,5 ms dan berubah-ubah antarputaran
(misalnya kode baru 0,294 ms di putaran 1, lalu 0,091 ms di putaran 2). Pada
skala ini angkanya lebih banyak dipengaruhi noise daripada kode, jadi tidak
kami pakai sebagai kesimpulan. Ukuran indeks FTS5 naik dari 8.898 ke 14.864
byte.

## 6. Pengujian otomatis

| Pengujian | Sebelum Tahap 2 | Sesudah Tahap 2 |
|---|---|---|
| pytest | 653 lulus, 2 gagal | 663 lulus, 2 gagal |
| Coverage total | 76% | 76% |
| Coverage `app/storage.py` | 94% | 95% |
| `node tests/test_locales.cjs` | 4/4 lulus | 4/4 lulus |

Dua test yang gagal (`tests/test_embeddings.py::TestQuestionEncoderThreads`)
sudah gagal sejak sebelum perubahan, karena `torch` tidak terpasang di laptop
pengujian. Kegagalan ini tidak berhubungan dengan perubahan di Tahap 2.

## 7. Keterbatasan

1. **Hanya BM25 yang diukur.** Kualitas jawaban akhir juga dipengaruhi
   pencarian vektor dan reranker, yang tidak bisa dijalankan di laptop ini
   (tidak ada `torch`). Perbaikan ini membuat BM25 berfungsi untuk Mandarin,
   tapi dampaknya ke jawaban akhir AI belum diukur.
2. **Korpus kecil dan sebagian sintetis.** 12 dokumen Mandarin dan 24
   pertanyaan cukup untuk menunjukkan masalah dan perbaikannya, tapi belum
   mewakili korpus aturan Tiongkok yang sesungguhnya.
3. **Pertanyaan dibuat oleh kami sendiri**, jadi bisa ada bias. Idealnya diuji
   juga dengan pertanyaan dari penutur Mandarin.
4. **Bigram menimbulkan pasangan yang tidak bermakna** (misalnya `报材` dari
   `申报材料`). BM25 cenderung memberi bobot rendah untuk pasangan seperti ini,
   tapi pada korpus besar bisa menambah sedikit noise.
5. **Migrasi indeks lama** sudah diuji dengan test otomatis, tapi belum
   dicoba pada indeks produksi (178 ribu potongan). Indeks produksi saat ini
   tidak berisi teks Mandarin, jadi migrasi hanya membaca tabelnya sekali dan
   tidak mengubah apa pun.

## 8. Cara mengulang pengukuran

```powershell
# Kualitas + latensi + uji skala (kode saat ini)
.venv\Scripts\python.exe analysis\zh_eval\evaluate_keyword_search.py --label improved_run1 --scale-chunks 20000

# Kode sebelum perubahan, dari worktree commit d6a6fac
git worktree add --detach ..\wt-baseline d6a6fac
.venv\Scripts\python.exe analysis\zh_eval\evaluate_keyword_search.py --label baseline_run1 --code-root ..\wt-baseline --scale-chunks 20000

# Regresi teks Latin 50 ribu potongan
.venv\Scripts\python.exe analysis\baseline_benchmark.py --chunks 50000 --repeats 30 --output analysis\zh_eval\latin_regression_improved_run1.json
```

File hasil:

- `analysis/zh_eval/results_baseline_run{1,2}.json` dan `results_improved_run{1,2}.json`
- `analysis/zh_eval/latin_regression_{baseline,improved}_run{1,2}.json`

## 9. Kesimpulan

Sebelum perbaikan, pencarian kata kunci Exim RAG gagal di **91,7%** pertanyaan
Mandarin (tidak ada hasil sama sekali). Setelah teks Mandarin dipecah menjadi
bigram, kegagalan turun ke **0%** dan dokumen yang benar muncul di peringkat
pertama untuk **95,8%** pertanyaan. Pertanyaan bahasa Indonesia, Vietnam, dan
Inggris tetap 100% benar, dan latensinya tidak berubah. Biayanya: untuk korpus
yang seluruhnya Mandarin, ukuran indeks sekitar dua kali lipat dan satu
pencarian butuh sekitar 20–27 ms.
