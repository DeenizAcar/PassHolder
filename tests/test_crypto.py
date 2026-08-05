"""Kripto katmanı testleri.

Kapsam (şartname gereği):
* şifrele -> çöz döngüsünün doğruluğu
* yanlış parola/anahtar ile çözememe
* bozuk veride (kurcalanmış ciphertext/nonce) GCM doğrulama hatası
* doğrulama bloğunun doğru/yanlış anahtar davranışı
* nonce'ların her şifrelemede benzersiz olması
"""

import os
import sys

import pytest

# app paketini içe aktarabilmek için proje kökünü path'e ekle.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crypto  # noqa: E402


def test_derive_key_is_deterministic_and_256bit():
    salt = crypto.new_salt()
    k1 = crypto.derive_key("dogru-parola", salt)
    k2 = crypto.derive_key("dogru-parola", salt)
    assert k1 == k2                 # aynı parola+tuz -> aynı anahtar
    assert len(k1) == crypto.KEY_LEN == 32


def test_different_salt_gives_different_key():
    k1 = crypto.derive_key("parola", crypto.new_salt())
    k2 = crypto.derive_key("parola", crypto.new_salt())
    assert k1 != k2                 # tuz farklıysa anahtar farklı


def test_encrypt_decrypt_roundtrip():
    key = crypto.derive_key("parola", crypto.new_salt())
    plaintext = "çok gizli bir parola: Ω≈ç√∫˜µ".encode("utf-8")
    nonce, ct = crypto.encrypt(key, plaintext)
    assert len(nonce) == crypto.NONCE_LEN == 12
    assert ct != plaintext          # gerçekten şifrelenmiş
    assert crypto.decrypt(key, nonce, ct) == plaintext


def test_wrong_password_cannot_decrypt():
    salt = crypto.new_salt()
    key_ok = crypto.derive_key("dogru-parola", salt)
    key_bad = crypto.derive_key("yanlis-parola", salt)
    nonce, ct = crypto.encrypt(key_ok, b"veri")
    with pytest.raises(crypto.CorruptDataError):
        crypto.decrypt(key_bad, nonce, ct)


def test_corrupted_ciphertext_fails_gcm():
    key = crypto.derive_key("parola", crypto.new_salt())
    nonce, ct = crypto.encrypt(key, b"bozulacak veri")
    tampered = bytearray(ct)
    tampered[0] ^= 0x01             # tek bir bit bile değişince GCM tag tutmaz
    with pytest.raises(crypto.CorruptDataError):
        crypto.decrypt(key, nonce, bytes(tampered))


def test_corrupted_nonce_fails_gcm():
    key = crypto.derive_key("parola", crypto.new_salt())
    nonce, ct = crypto.encrypt(key, b"veri")
    bad_nonce = bytearray(nonce)
    bad_nonce[0] ^= 0xFF
    with pytest.raises(crypto.CorruptDataError):
        crypto.decrypt(key, bytes(bad_nonce), ct)


def test_aad_mismatch_fails():
    key = crypto.derive_key("parola", crypto.new_salt())
    nonce, ct = crypto.encrypt(key, b"veri", aad=b"entry:1")
    # Farklı AAD (ör. başka kaydın kimliği) ile çözme başarısız olmalı.
    with pytest.raises(crypto.CorruptDataError):
        crypto.decrypt(key, nonce, ct, aad=b"entry:2")


def test_verification_block_accepts_correct_key():
    key = crypto.derive_key("parola", crypto.new_salt())
    v_nonce, v_ct = crypto.make_verification(key)
    assert crypto.check_verification(key, v_nonce, v_ct) is True


def test_verification_block_rejects_wrong_key():
    salt = crypto.new_salt()
    key_ok = crypto.derive_key("dogru", salt)
    key_bad = crypto.derive_key("yanlis", salt)
    v_nonce, v_ct = crypto.make_verification(key_ok)
    # Yanlış anahtar sessizce False dönmeli (istisna sızmamalı).
    assert crypto.check_verification(key_bad, v_nonce, v_ct) is False


def test_nonces_are_unique_per_encryption():
    key = crypto.derive_key("parola", crypto.new_salt())
    nonces = {crypto.encrypt(key, b"ayni veri")[0] for _ in range(200)}
    assert len(nonces) == 200      # her şifrelemede taze rastgele nonce


def test_wipe_zeroes_buffer():
    buf = bytearray(b"gizli-anahtar-materyali")
    crypto.wipe(buf)
    assert all(b == 0 for b in buf)
