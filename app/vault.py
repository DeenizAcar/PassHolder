"""Kasa (Vault) katmanı — oturum, anahtar yönetimi ve iş mantığı.

Bu katman türetilmiş anahtarı bellekte tutar, otomatik kilit uygular, kayıtları
şifreleyip çözer ve sağlık/üretici gibi yardımcı işlevleri sağlar. Düz metin
parolalar burada yalnızca gerektiği an, geçici olarak ele alınır; kalıcı olarak
saklanmaz.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import string
import threading
import time
import uuid

from . import crypto
from .storage import Storage, utcnow_iso

# Parola üreticide "benzer" görünen ve karıştırılabilen karakterler.
_SIMILAR_CHARS = set("l1IO0oB8S5Z2G6")

# "Zayıf parola" eşiği (sağlık paneli için). 12 karakterden kısa olanlar zayıf
# sayılır; ayrıca çok düşük çeşitlilik (tek karakter sınıfı) de zayıf kabul edilir.
_WEAK_MIN_LENGTH = 12


class VaultLocked(Exception):
    """Kasa kilitli; işlem yapılamaz."""


class Vault:
    def __init__(self, storage: Storage):
        self.storage = storage
        # Anahtar bytearray olarak tutulur ki kilitlerken üzerine sıfır yazabilelim.
        self._key: bytearray | None = None
        self._token: str | None = None
        self._last_activity: float = 0.0
        self._auto_lock_seconds: int = 300
        self._lock = threading.RLock()

    # --- durum -------------------------------------------------------------
    @property
    def is_initialized(self) -> bool:
        return self.storage.is_initialized()

    @property
    def is_unlocked(self) -> bool:
        with self._lock:
            self._enforce_autolock()
            return self._key is not None

    def status(self) -> dict:
        return {
            "initialized": self.is_initialized,
            "unlocked": self.is_unlocked,
        }

    # --- kurulum / kilit açma / kilitleme ----------------------------------
    def setup(self, master_password: str) -> str:
        """İlk kurulum: tuz + doğrulama bloğu üretir, kasayı oluşturur ve açar."""
        if self.storage.is_initialized():
            raise ValueError("Kasa zaten kurulmuş.")
        salt = crypto.new_salt()
        key = crypto.derive_key(master_password, salt)
        try:
            v_nonce, v_ct = crypto.make_verification(key)
            self.storage.create_meta(
                salt=salt,
                kdf_time_cost=crypto.ARGON2_TIME_COST,
                kdf_memory_kib=crypto.ARGON2_MEMORY_KIB,
                kdf_parallelism=crypto.ARGON2_PARALLELISM,
                verify_nonce=v_nonce,
                verify_ct=v_ct,
            )
        finally:
            # Yerel değişkeni temizle; anahtarı kalıcı tutmayı _set_key üstlenir.
            pass
        return self._set_key(key)

    def unlock(self, master_password: str) -> str | None:
        """Master parola ile kilidi açar. Başarılıysa oturum token'ı döner,
        değilse None. Yanlış parola hiçbir yere loglanmaz."""
        meta = self.storage.get_meta()
        if meta is None:
            raise ValueError("Kasa henüz kurulmamış.")
        key = crypto.derive_key(
            master_password,
            bytes(meta["salt"]),
            time_cost=meta["kdf_time_cost"],
            memory_kib=meta["kdf_memory_kib"],
            parallelism=meta["kdf_parallelism"],
        )
        if not crypto.check_verification(key, bytes(meta["verify_nonce"]), bytes(meta["verify_ct"])):
            # Anahtar yanlış -> türetilen anahtarı hemen temizle.
            crypto.wipe(bytearray(key))
            return None
        self._auto_lock_seconds = meta["auto_lock_seconds"]
        return self._set_key(key)

    def _set_key(self, key: bytes) -> str:
        with self._lock:
            self._key = bytearray(key)
            self._token = secrets.token_urlsafe(32)
            self._last_activity = time.monotonic()
            meta = self.storage.get_meta()
            if meta is not None:
                self._auto_lock_seconds = meta["auto_lock_seconds"]
        return self._token

    def lock(self) -> None:
        """Kilitler ve anahtarı bellekten (best-effort) siler."""
        with self._lock:
            crypto.wipe(self._key)
            self._key = None
            self._token = None

    def _enforce_autolock(self) -> None:
        if self._key is not None and self._auto_lock_seconds > 0:
            if time.monotonic() - self._last_activity > self._auto_lock_seconds:
                crypto.wipe(self._key)
                self._key = None
                self._token = None

    def seconds_until_lock(self) -> int:
        with self._lock:
            if self._key is None:
                return 0
            remaining = self._auto_lock_seconds - (time.monotonic() - self._last_activity)
            return max(0, int(remaining))

    # --- oturum doğrulama ---------------------------------------------------
    def check_token(self, token: str | None) -> bool:
        with self._lock:
            self._enforce_autolock()
            if self._key is None or self._token is None or token is None:
                return False
            ok = secrets.compare_digest(self._token, token)
            if ok:
                self._last_activity = time.monotonic()  # etkinlik -> kilidi ertele
            return ok

    def _require_key(self) -> bytes:
        if self._key is None:
            raise VaultLocked("Kasa kilitli.")
        return bytes(self._key)

    def _entry_aad(self, entry_id: str) -> bytes:
        # Ciphertext'i kaydın kimliğine bağlar (kayıtlar arası swap'ı önler).
        return f"entry:{entry_id}".encode("utf-8")

    # --- kayıt işlemleri ----------------------------------------------------
    def _encrypt_payload(self, entry_id: str, payload: dict) -> tuple[bytes, bytes]:
        key = self._require_key()
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return crypto.encrypt(key, raw, aad=self._entry_aad(entry_id))

    def _decrypt_payload(self, row) -> dict:
        key = self._require_key()
        raw = crypto.decrypt(
            key, bytes(row["nonce"]), bytes(row["ciphertext"]),
            aad=self._entry_aad(row["id"]),
        )
        return json.loads(raw.decode("utf-8"))

    @staticmethod
    def _normalize_payload(data: dict) -> dict:
        tags = data.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",")]
        tags = [t.strip().lower() for t in tags if t and t.strip()]
        return {
            "title": (data.get("title") or "").strip(),
            "username": (data.get("username") or "").strip(),
            "password": data.get("password") or "",
            "url": (data.get("url") or "").strip(),
            "notes": data.get("notes") or "",
            "tags": sorted(set(tags)),
        }

    def create_entry(self, data: dict) -> str:
        with self._lock:
            payload = self._normalize_payload(data)
            entry_id = str(uuid.uuid4())
            nonce, ct = self._encrypt_payload(entry_id, payload)
            self.storage.insert_entry(entry_id, nonce, ct)
            return entry_id

    def update_entry(self, entry_id: str, data: dict) -> bool:
        with self._lock:
            row = self.storage.get_entry(entry_id)
            if row is None:
                return False
            payload = self._normalize_payload(data)
            nonce, ct = self._encrypt_payload(entry_id, payload)
            return self.storage.update_entry(entry_id, nonce, ct)

    def delete_entry(self, entry_id: str) -> bool:
        with self._lock:
            return self.storage.delete_entry(entry_id)

    def get_entry_meta(self, entry_id: str) -> dict | None:
        """Kaydı parola OLMADAN döner (detay paneli için)."""
        with self._lock:
            row = self.storage.get_entry(entry_id)
            if row is None:
                return None
            payload = self._decrypt_payload(row)
            return self._to_meta(row, payload)

    def get_entry_password(self, entry_id: str) -> str | None:
        """Yalnızca açıkça istendiğinde parolayı döner."""
        with self._lock:
            row = self.storage.get_entry(entry_id)
            if row is None:
                return None
            payload = self._decrypt_payload(row)
            return payload.get("password", "")

    @staticmethod
    def _to_meta(row, payload: dict) -> dict:
        pw = payload.get("password", "")
        return {
            "id": row["id"],
            "title": payload.get("title", ""),
            "username": payload.get("username", ""),
            "url": payload.get("url", ""),
            "notes": payload.get("notes", ""),
            "tags": payload.get("tags", []),
            "has_password": bool(pw),
            "password_length": len(pw),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_entries(self, query: str = "", tag: str = "") -> list[dict]:
        """Tüm kayıtları çözer, filtreler ve parola OLMADAN meta listeler.

        Arama başlık/kullanıcı adı/URL/etiket üzerinde yapılır. Parolalar
        listede asla düz metin olarak dönmez.
        """
        with self._lock:
            self._require_key()
            q = (query or "").strip().lower()
            tag_f = (tag or "").strip().lower()
            result: list[dict] = []
            for row in self.storage.all_entries():
                payload = self._decrypt_payload(row)
                meta = self._to_meta(row, payload)
                if tag_f and tag_f not in [t.lower() for t in meta["tags"]]:
                    continue
                if q:
                    haystack = " ".join([
                        meta["title"], meta["username"], meta["url"],
                        " ".join(meta["tags"]),
                    ]).lower()
                    if q not in haystack:
                        continue
                # notu listede taşımayalım (gereksiz veri) — detayda gelir
                meta.pop("notes", None)
                result.append(meta)
            return result

    def list_tags(self) -> list[dict]:
        with self._lock:
            self._require_key()
            counts: dict[str, int] = {}
            for row in self.storage.all_entries():
                payload = self._decrypt_payload(row)
                for t in payload.get("tags", []):
                    counts[t] = counts.get(t, 0) + 1
            return [{"tag": t, "count": c} for t, c in sorted(counts.items())]

    # --- sağlık paneli ------------------------------------------------------
    def health(self) -> dict:
        """Kayıt sayısı, zayıf parolalar ve tekrar kullanılan parolalar.

        Karşılaştırmayı düz metin parolaları açığa çıkarmadan yapmak için
        parolaların SHA-256 özetini kullanırız; sonuç sadece kimlik/başlık
        bilgisi taşır, asla parola içermez.
        """
        with self._lock:
            self._require_key()
            digests: dict[str, list[str]] = {}
            weak: list[dict] = []
            total = 0
            for row in self.storage.all_entries():
                total += 1
                payload = self._decrypt_payload(row)
                pw = payload.get("password", "")
                if not pw:
                    continue
                d = hashlib.sha256(pw.encode("utf-8")).hexdigest()
                digests.setdefault(d, []).append(payload.get("title", "(başlıksız)"))
                if self._is_weak(pw):
                    weak.append({
                        "id": row["id"],
                        "title": payload.get("title", "(başlıksız)"),
                        "length": len(pw),
                    })
            reused = [
                {"titles": titles, "count": len(titles)}
                for titles in digests.values() if len(titles) > 1
            ]
            return {
                "total": total,
                "weak": weak,
                "weak_count": len(weak),
                "reused": reused,
                "reused_count": sum(r["count"] for r in reused),
            }

    @staticmethod
    def _is_weak(pw: str) -> bool:
        if len(pw) < _WEAK_MIN_LENGTH:
            return True
        classes = 0
        if any(c.islower() for c in pw):
            classes += 1
        if any(c.isupper() for c in pw):
            classes += 1
        if any(c.isdigit() for c in pw):
            classes += 1
        if any(not c.isalnum() for c in pw):
            classes += 1
        return classes < 2

    # --- parola üretici -----------------------------------------------------
    @staticmethod
    def generate_password(
        length: int = 20,
        *,
        lowercase: bool = True,
        uppercase: bool = True,
        digits: bool = True,
        symbols: bool = True,
        exclude_similar: bool = False,
    ) -> str:
        """`secrets` modülü ile kriptografik rastgele parola üretir.

        Kütüphane RNG'si yerine `secrets` kullanılır çünkü kriptografik olarak
        güvenli kaynaktır. Seçilen her karakter sınıfından en az bir karakter
        bulunması sağlanır.
        """
        length = max(8, min(64, int(length)))
        pools: list[str] = []
        if lowercase:
            pools.append(string.ascii_lowercase)
        if uppercase:
            pools.append(string.ascii_uppercase)
        if digits:
            pools.append(string.digits)
        if symbols:
            pools.append("!@#$%^&*()-_=+[]{};:,.?/")
        if not pools:
            raise ValueError("En az bir karakter seti seçilmelidir.")
        if exclude_similar:
            pools = ["".join(c for c in p if c not in _SIMILAR_CHARS) for p in pools]
            pools = [p for p in pools if p]
            if not pools:
                raise ValueError("Seçilen ayarlarla kullanılabilir karakter kalmadı.")

        alphabet = "".join(pools)
        # Her seçili sınıftan en az bir karakter garanti et.
        chars = [secrets.choice(p) for p in pools]
        while len(chars) < length:
            chars.append(secrets.choice(alphabet))
        # secrets tabanlı Fisher-Yates karıştırma (garanti karakterlerin yeri
        # tahmin edilemesin diye).
        for i in range(len(chars) - 1, 0, -1):
            j = secrets.randbelow(i + 1)
            chars[i], chars[j] = chars[j], chars[i]
        return "".join(chars[:length])

    # --- ayarlar ------------------------------------------------------------
    def get_settings(self) -> dict:
        meta = self.storage.get_meta()
        return {
            "auto_lock_seconds": meta["auto_lock_seconds"],
            "clipboard_clear_seconds": meta["clipboard_clear_seconds"],
        }

    def update_settings(self, *, auto_lock_seconds: int, clipboard_clear_seconds: int) -> dict:
        auto_lock_seconds = max(30, min(24 * 3600, int(auto_lock_seconds)))
        clipboard_clear_seconds = max(5, min(300, int(clipboard_clear_seconds)))
        self.storage.update_settings(
            auto_lock_seconds=auto_lock_seconds,
            clipboard_clear_seconds=clipboard_clear_seconds,
        )
        with self._lock:
            self._auto_lock_seconds = auto_lock_seconds
        return self.get_settings()

    # --- yedekleme / geri yükleme ------------------------------------------
    def export_backup(self) -> dict:
        """Kasanın şifreli içeriğini taşınabilir bir JSON yapısına çıkarır.

        Yedek, kayıtların şifreli ciphertext'lerini ve KDF parametreleri +
        tuz + doğrulama bloğunu içerir. Parolalar/anahtar ASLA düz metin
        içermez; yedek yalnızca aynı master parola ile çözülebilir.
        """
        import base64

        meta = self.storage.get_meta()
        b64 = lambda b: base64.b64encode(bytes(b)).decode("ascii")
        entries = [
            {
                "id": r["id"],
                "nonce": b64(r["nonce"]),
                "ciphertext": b64(r["ciphertext"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in self.storage.all_entries()
        ]
        return {
            "format": "passholder-backup",
            "version": 1,
            "exported_at": utcnow_iso(),
            "kdf": {
                "salt": b64(meta["salt"]),
                "time_cost": meta["kdf_time_cost"],
                "memory_kib": meta["kdf_memory_kib"],
                "parallelism": meta["kdf_parallelism"],
            },
            "verification": {
                "nonce": b64(meta["verify_nonce"]),
                "ciphertext": b64(meta["verify_ct"]),
            },
            "settings": {
                "auto_lock_seconds": meta["auto_lock_seconds"],
                "clipboard_clear_seconds": meta["clipboard_clear_seconds"],
            },
            "created_at": meta["created_at"],
            "entries": entries,
        }

    def import_backup(self, backup: dict, master_password: str) -> bool:
        """Yedeği geri yükler. Yedeğin master parolası doğrulanmadan hiçbir şey
        değiştirilmez. Başarılıysa mevcut kasa yedekle DEĞİŞTİRİLİR ve kilitlenir.
        """
        import base64

        if backup.get("format") != "passholder-backup":
            raise ValueError("Geçersiz yedek dosyası biçimi.")
        d = lambda s: base64.b64decode(s)
        kdf = backup["kdf"]
        ver = backup["verification"]
        salt = d(kdf["salt"])
        # Yedeğin parolasını doğrula: türetilen anahtar doğrulama bloğunu çözebilmeli.
        key = crypto.derive_key(
            master_password, salt,
            time_cost=kdf["time_cost"], memory_kib=kdf["memory_kib"],
            parallelism=kdf["parallelism"],
        )
        ok = crypto.check_verification(key, d(ver["nonce"]), d(ver["ciphertext"]))
        crypto.wipe(bytearray(key))
        if not ok:
            return False

        settings = backup.get("settings", {})
        meta = {
            "salt": salt,
            "kdf_time_cost": kdf["time_cost"],
            "kdf_memory_kib": kdf["memory_kib"],
            "kdf_parallelism": kdf["parallelism"],
            "verify_nonce": d(ver["nonce"]),
            "verify_ct": d(ver["ciphertext"]),
            "auto_lock_seconds": settings.get("auto_lock_seconds", 300),
            "clipboard_clear_seconds": settings.get("clipboard_clear_seconds", 20),
            "created_at": backup.get("created_at", utcnow_iso()),
        }
        entries = [
            {
                "id": e["id"],
                "nonce": d(e["nonce"]),
                "ciphertext": d(e["ciphertext"]),
                "created_at": e["created_at"],
                "updated_at": e["updated_at"],
            }
            for e in backup.get("entries", [])
        ]
        self.storage.replace_all(meta=meta, entries=entries)
        self.lock()  # Geri yükleme sonrası yeniden kilit açılması gerekir.
        return True
