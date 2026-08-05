"""Kasa (vault) entegrasyon testleri — depolama + kripto birlikte.

Kayıtların diskte şifreli durduğunu, yanlış parolayla açılamadığını ve
üretici/sağlık/yedek işlevlerini doğrular.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.storage import Storage  # noqa: E402
from app.vault import Vault  # noqa: E402


@pytest.fixture
def vault(tmp_path):
    db = os.path.join(str(tmp_path), "vault.db")
    return Vault(Storage(db)), db


def test_setup_unlock_and_crud(vault):
    v, _ = vault
    assert not v.is_initialized
    token = v.setup("dogru-master-parola")
    assert token and v.is_unlocked

    eid = v.create_entry({
        "title": "GitHub", "username": "deniz", "password": "S3cret-Pass-123!",
        "url": "https://github.com", "tags": ["github", "kişisel"], "notes": "iki adımlı açık",
    })
    meta = v.get_entry_meta(eid)
    assert meta["title"] == "GitHub"
    assert "notes" in meta and meta["notes"] == "iki adımlı açık"
    # meta parola içermez, yalnızca uzunluk/var mı bilgisi
    assert "password" not in meta and meta["has_password"] is True
    assert v.get_entry_password(eid) == "S3cret-Pass-123!"


def test_password_stored_encrypted_on_disk(vault):
    v, db_path = vault
    v.setup("master")
    v.create_entry({"title": "Test", "password": "GIZLI-DUZ-METIN-XYZ"})
    # Ham dosyayı oku: düz metin parola HİÇBİR yerde görünmemeli.
    with open(db_path, "rb") as f:
        raw = f.read()
    assert b"GIZLI-DUZ-METIN-XYZ" not in raw
    assert b"Test" not in raw  # başlık da şifreli blob içinde


def test_wrong_password_unlock_fails(vault):
    v, db_path = vault
    v.setup("dogru-parola")
    v.lock()
    assert v.unlock("yanlis-parola") is None
    assert not v.is_unlocked
    assert v.unlock("dogru-parola") is not None
    assert v.is_unlocked


def test_lock_wipes_key(vault):
    v, _ = vault
    v.setup("master")
    assert v.is_unlocked
    v.lock()
    assert not v.is_unlocked
    # kilitliyken kayıt işlemleri çalışmamalı
    from app.vault import VaultLocked
    with pytest.raises(VaultLocked):
        v.create_entry({"title": "x", "password": "y"})


def test_search_and_tag_filter(vault):
    v, _ = vault
    v.setup("master")
    v.create_entry({"title": "GitHub", "username": "deniz", "tags": ["github"], "password": "aaaaaaaaaaaa"})
    v.create_entry({"title": "Hosting", "url": "https://host.example", "tags": ["hosting"], "password": "bbbbbbbbbbbb"})
    assert len(v.list_entries(query="github")) == 1
    assert len(v.list_entries(query="host")) == 1
    assert len(v.list_entries(tag="hosting")) == 1
    assert len(v.list_entries()) == 2
    tags = {t["tag"] for t in v.list_tags()}
    assert {"github", "hosting"} <= tags


def test_generate_password_respects_options():
    pw = Vault.generate_password(24, symbols=False, exclude_similar=True)
    assert len(pw) == 24
    assert not any(c in "!@#$%^&*()-_=+[]{};:,.?/" for c in pw)
    assert not any(c in "l1IO0oB8S5Z2G6" for c in pw)
    with pytest.raises(ValueError):
        Vault.generate_password(20, lowercase=False, uppercase=False, digits=False, symbols=False)


def test_health_detects_weak_and_reused(vault):
    v, _ = vault
    v.setup("master")
    v.create_entry({"title": "A", "password": "kisa"})          # zayıf (kısa)
    v.create_entry({"title": "B", "password": "TekrarEden-Uzun-1!"})
    v.create_entry({"title": "C", "password": "TekrarEden-Uzun-1!"})  # tekrar
    h = v.health()
    assert h["total"] == 3
    assert h["weak_count"] >= 1
    assert h["reused_count"] >= 2


def test_backup_export_import_roundtrip(vault):
    v, _ = vault
    v.setup("master-1")
    v.create_entry({"title": "Kayit", "password": "Parola-123456!"})
    backup = v.export_backup()
    # Yedekte düz metin parola olmamalı (base64 şifreli blob).
    import json
    assert "Parola-123456!" not in json.dumps(backup)

    # Yanlış parolayla geri yükleme reddedilmeli.
    assert v.import_backup(backup, "yanlis") is False
    # Doğru parolayla geri yükleme çalışmalı ve kasa kilitlenmeli.
    assert v.import_backup(backup, "master-1") is True
    assert not v.is_unlocked
    assert v.unlock("master-1") is not None
    entries = v.list_entries()
    assert len(entries) == 1 and entries[0]["title"] == "Kayit"
