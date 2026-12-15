"""Probe otorisasi untuk Tahap 1 (analisis). BUKAN bagian aplikasi.

Membuktikan perilaku endpoint dengan FastAPI TestClient di folder sementara:
  A. Guest menerima `absolute_path` (lokasi berkas di server) dari /api/documents.
  B. Percakapan milik admin terlihat, bisa dibaca, diganti nama, dan dihapus guest.
  C. /api/documents menerima limit negatif (SQLite: LIMIT -1 = tanpa batas).
  D. Logout tidak mematikan token: cookie lama tetap diterima.
  E. Cookie sesi tidak memakai atribut Secure.

Jalankan:  .venv\\Scripts\\python.exe analysis\\security_probe.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    from fastapi.testclient import TestClient

    from app import conversations, server, storage
    from app.authentication import AuthenticationService, PasswordHasher
    from app.config import EnvironmentReader, Settings
    from app.documents import SourceDocument, TextChunk
    from app.safety import SourceTreeGuard

    tmp = Path(tempfile.mkdtemp())
    settings = Settings(EnvironmentReader())
    settings.source_directory = tmp / "corpus"
    settings.data_directory = tmp / "data"
    settings.source_directory.mkdir(parents=True)
    settings.create_directories()
    hasher = PasswordHasher()
    settings.admin_password_hash = hasher.hash("probe-admin")
    settings.guest_password_hash = hasher.hash("probe-guest")
    guard = SourceTreeGuard(settings)

    catalogue = storage.DocumentCatalogue(settings, guard)
    store = conversations.ConversationStore(settings, guard)
    document = SourceDocument(
        absolute_path=settings.source_directory / "Indonesia" / "rahasia.pdf",
        relative_path="Indonesia/rahasia.pdf", display_name="rahasia.pdf",
        extension=".pdf", size_bytes=10, modified_timestamp=0.0,
    )
    catalogue.save_document(document, [TextChunk(document.document_id, 0, "p1", "isi " * 30, 30)],
                            1, 120, 0, 0, "indexed")
    # Swap the process-wide stores the server module uses.
    server.DOCUMENT_CATALOGUE = catalogue
    server.CONVERSATION_STORE = store

    class NoAutoIngest:
        def start(self): ...
        def stop(self): ...

    auth = AuthenticationService(settings)
    app = server.RagWebApplication(settings, authentication=auth, automatic_ingestion=NoAutoIngest())

    admin = TestClient(app.api)
    guest = TestClient(app.api)
    r = admin.post("/api/auth/login", json={"username": "admin", "password": "probe-admin"})
    set_cookie = r.headers.get("set-cookie", "")
    guest.post("/api/auth/login", json={"username": "guest", "password": "probe-guest"})

    results = {}
    docs = guest.get("/api/documents").json()["documents"]
    results["A_guest_sees_absolute_path"] = docs[0].get("absolute_path")

    session_id = admin.post("/api/sessions", json={"title": "Catatan admin"}).json()["session_id"]
    results["B1_guest_lists_admin_session"] = any(
        s["session_id"] == session_id for s in guest.get("/api/sessions").json()["sessions"])
    results["B2_guest_reads_admin_session"] = guest.get(f"/api/sessions/{session_id}").status_code
    results["B3_guest_renames_admin_session"] = guest.patch(
        f"/api/sessions/{session_id}", json={"title": "diubah guest"}).status_code
    results["B4_guest_deletes_admin_session"] = guest.delete(f"/api/sessions/{session_id}").status_code

    results["C_negative_limit_status"] = guest.get("/api/documents?limit=-1").status_code

    old_cookie = guest.cookies.get(AuthenticationService.COOKIE_NAME)
    guest.post("/api/auth/logout")
    replay = TestClient(app.api)
    replay.cookies.set(AuthenticationService.COOKIE_NAME, old_cookie)
    results["D_token_after_logout_status"] = replay.get("/api/folders").status_code

    results["E_cookie_has_secure_flag"] = "secure" in set_cookie.lower()
    results["E_cookie_header"] = set_cookie.split(";", 1)[1].strip() if ";" in set_cookie else set_cookie

    for key, value in results.items():
        print(f"{key:36} {value}")
    catalogue.close()
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
