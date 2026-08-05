"""Depolama katmanı — SQLite.

Tek bir SQLite dosyası tüm kasayı tutar. İçindeki hassas alanlar (başlık,
kullanıcı adı, parola, URL, not, etiketler) her zaman AES-256-GCM ile şifreli
`ciphertext` blob'u içinde durur; SQLite dosyasını doğrudan açan biri düz metin
göremez. Yalnızca hassas olmayan alanlar (kayıt kimliği, oluşturma/güncelleme
zamanı) düz tutulur çünkü bunlar sıralama/AAD için gereklidir ve gizli değildir.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone


def utcnow_iso() -> str:
    """ISO 8601 (UTC) zaman damgası."""
    return datetime.now(timezone.utc).isoformat()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    id                      INTEGER PRIMARY KEY CHECK (id = 1),
    salt                    BLOB    NOT NULL,
    kdf_time_cost           INTEGER NOT NULL,
    kdf_memory_kib          INTEGER NOT NULL,
    kdf_parallelism         INTEGER NOT NULL,
    verify_nonce            BLOB    NOT NULL,
    verify_ct               BLOB    NOT NULL,
    auto_lock_seconds       INTEGER NOT NULL DEFAULT 300,
    clipboard_clear_seconds INTEGER NOT NULL DEFAULT 20,
    created_at              TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS entries (
    id          TEXT PRIMARY KEY,   -- uuid4 (AAD olarak da kullanılır)
    nonce       BLOB NOT NULL,      -- 12 byte GCM nonce (kayıt başına benzersiz)
    ciphertext  BLOB NOT NULL,      -- AES-256-GCM(payload json) + tag
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
"""


class Storage:
    """SQLite üzerinde ince bir sarmalayıcı. Şifreleme burada YAPILMAZ;
    yalnızca şifreli blob'lar ve meta veriler saklanır."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        # check_same_thread=False: uvicorn worker'ları farklı thread kullanabilir.
        # Erişim vault katmanında tek bir kilitle serileştirilir.
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # --- meta / kurulum -----------------------------------------------------
    def is_initialized(self) -> bool:
        row = self._conn.execute("SELECT 1 FROM meta WHERE id = 1").fetchone()
        return row is not None

    def create_meta(
        self,
        *,
        salt: bytes,
        kdf_time_cost: int,
        kdf_memory_kib: int,
        kdf_parallelism: int,
        verify_nonce: bytes,
        verify_ct: bytes,
        auto_lock_seconds: int = 300,
        clipboard_clear_seconds: int = 20,
    ) -> None:
        self._conn.execute(
            """INSERT INTO meta (id, salt, kdf_time_cost, kdf_memory_kib,
                   kdf_parallelism, verify_nonce, verify_ct, auto_lock_seconds,
                   clipboard_clear_seconds, created_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                salt, kdf_time_cost, kdf_memory_kib, kdf_parallelism,
                verify_nonce, verify_ct, auto_lock_seconds,
                clipboard_clear_seconds, utcnow_iso(),
            ),
        )
        self._conn.commit()

    def get_meta(self) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM meta WHERE id = 1").fetchone()

    def update_settings(self, *, auto_lock_seconds: int, clipboard_clear_seconds: int) -> None:
        self._conn.execute(
            "UPDATE meta SET auto_lock_seconds = ?, clipboard_clear_seconds = ? WHERE id = 1",
            (auto_lock_seconds, clipboard_clear_seconds),
        )
        self._conn.commit()

    # --- kayıtlar (entries) -------------------------------------------------
    def insert_entry(self, entry_id: str, nonce: bytes, ciphertext: bytes) -> None:
        now = utcnow_iso()
        self._conn.execute(
            "INSERT INTO entries (id, nonce, ciphertext, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (entry_id, nonce, ciphertext, now, now),
        )
        self._conn.commit()

    def update_entry(self, entry_id: str, nonce: bytes, ciphertext: bytes) -> bool:
        cur = self._conn.execute(
            "UPDATE entries SET nonce = ?, ciphertext = ?, updated_at = ? WHERE id = ?",
            (nonce, ciphertext, utcnow_iso(), entry_id),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def delete_entry(self, entry_id: str) -> bool:
        cur = self._conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
        self._conn.commit()
        return cur.rowcount > 0

    def get_entry(self, entry_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM entries WHERE id = ?", (entry_id,)
        ).fetchone()

    def all_entries(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM entries ORDER BY updated_at DESC"
        ).fetchall()

    def replace_all(
        self,
        *,
        meta: dict,
        entries: list[dict],
    ) -> None:
        """Yedekten geri yükleme: tüm kasa içeriğini atomik olarak değiştirir."""
        with self._conn:  # tek transaction
            self._conn.execute("DELETE FROM entries")
            self._conn.execute("DELETE FROM meta")
            self._conn.execute(
                """INSERT INTO meta (id, salt, kdf_time_cost, kdf_memory_kib,
                       kdf_parallelism, verify_nonce, verify_ct, auto_lock_seconds,
                       clipboard_clear_seconds, created_at)
                   VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    meta["salt"], meta["kdf_time_cost"], meta["kdf_memory_kib"],
                    meta["kdf_parallelism"], meta["verify_nonce"], meta["verify_ct"],
                    meta["auto_lock_seconds"], meta["clipboard_clear_seconds"],
                    meta["created_at"],
                ),
            )
            for e in entries:
                self._conn.execute(
                    "INSERT INTO entries (id, nonce, ciphertext, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (e["id"], e["nonce"], e["ciphertext"], e["created_at"], e["updated_at"]),
                )

    def close(self) -> None:
        self._conn.close()
