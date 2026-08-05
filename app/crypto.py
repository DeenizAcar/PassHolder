"""Kripto katmanı — PassHolder.

Bu modül parola yöneticisinin tüm kriptografik işlemlerini içerir. Kendi
algoritmamızı YAZMIYORUZ; sadece iyi denetlenmiş kütüphaneleri (argon2-cffi ve
`cryptography`) doğru parametrelerle kullanıyoruz.

Tasarım kararları (neden böyle yapıldığı):

* Anahtar türetme (KDF): **Argon2id**. Argon2id, hem GPU/ASIC saldırılarına karşı
  bellek-zorlu (memory-hard) olması hem de yan-kanal saldırılarına karşı
  dayanıklılığı bir arada sunduğu için modern standarttır (2015 Password Hashing
  Competition galibi). Parametreler şartname gereği: memory=64 MB, time_cost=3,
  parallelism=4, çıktı 256-bit.
* Simetrik şifreleme: **AES-256-GCM**. GCM "authenticated encryption" (AEAD)
  sağlar: hem gizlilik hem bütünlük. GCM tag'i her çözmede doğrulanır; veri
  kurcalanmışsa `InvalidTag` fırlatılır ve çözme başarısız olur.
* Nonce: Her şifreleme için 12 byte (96-bit) **rastgele** nonce. GCM için 96-bit
  rastgele nonce standart öneridir. Aynı anahtar altında nonce tekrarı GCM'de
  felakettir; bu yüzden her `encrypt` çağrısında `os.urandom` ile TAZE bir nonce
  üretilir (güncellemede bile). 96-bit uzayda ve bu ölçekteki (birkaç yüz kayıt)
  mesaj sayısında çakışma olasılığı ihmal edilebilir düzeydedir.
* Master parola HİÇBİR yerde saklanmaz. Doğrulama, bilinen bir sabitin
  (VERIFY_MAGIC) türetilen anahtarla şifrelenmiş halinin başarıyla çözülmesiyle
  yapılır. Yanlış parola -> yanlış anahtar -> GCM tag doğrulaması başarısız.
"""

from __future__ import annotations

import os

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# --- Şartname ile sabitlenmiş kriptografik parametreler ---------------------
ARGON2_TIME_COST = 3          # iterasyon sayısı
ARGON2_MEMORY_KIB = 64 * 1024  # 64 MB (argon2 birimi KiB)
ARGON2_PARALLELISM = 4         # paralel şerit sayısı
KEY_LEN = 32                   # 256-bit anahtar (AES-256 için)
SALT_LEN = 16                  # 128-bit tuz
NONCE_LEN = 12                 # 96-bit GCM nonce (önerilen boyut)

# Doğrulama bloğunun düz metni. Bu sabit gizli değildir; amacı sadece anahtarın
# doğru olup olmadığını GCM tag'i üzerinden anlamaktır.
VERIFY_MAGIC = b"PASSHOLDER-VERIFY-v1"


class CorruptDataError(Exception):
    """Şifreli veri bozuk ya da anahtar yanlış (GCM doğrulaması başarısız)."""


def new_salt() -> bytes:
    """Kriptografik olarak güvenli 16 byte tuz üretir."""
    return os.urandom(SALT_LEN)


def derive_key(
    master_password: str,
    salt: bytes,
    *,
    time_cost: int = ARGON2_TIME_COST,
    memory_kib: int = ARGON2_MEMORY_KIB,
    parallelism: int = ARGON2_PARALLELISM,
) -> bytes:
    """Master parola + tuz -> 256-bit anahtar (Argon2id).

    Parametreler dosyada saklanır ki gelecekte değişse bile eski kasalar
    açılabilsin. Dönen anahtar bellekte tutulan tek gizli malzemedir.
    """
    return hash_secret_raw(
        secret=master_password.encode("utf-8"),
        salt=salt,
        time_cost=time_cost,
        memory_cost=memory_kib,
        parallelism=parallelism,
        hash_len=KEY_LEN,
        type=Type.ID,  # Argon2id
    )


def encrypt(key: bytes, plaintext: bytes, aad: bytes | None = None) -> tuple[bytes, bytes]:
    """Düz metni AES-256-GCM ile şifreler.

    Her çağrıda taze rastgele nonce üretilir (nonce tekrarını önlemek için).
    Dönen ciphertext, sona eklenmiş 16 byte GCM tag'ini içerir.

    `aad` (Additional Authenticated Data) şifrelenmez ama tag'e dahil edilir;
    bir ciphertext'i başka bir kaydın yerine koymayı (swap) engellemek için
    kayıt kimliği gibi bir bağlam bağlayıcı olarak kullanılır.
    """
    nonce = os.urandom(NONCE_LEN)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    return nonce, ciphertext


def decrypt(key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes | None = None) -> bytes:
    """AES-256-GCM çözer ve GCM tag'ini doğrular.

    Anahtar yanlışsa, veri bozuksa ya da AAD uyuşmuyorsa `cryptography`
    `InvalidTag` fırlatır; bunu tek tip `CorruptDataError`'a çeviriyoruz.
    Hata mesajında ASLA anahtar veya düz metin sızdırılmaz.
    """
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise CorruptDataError(
            "Veri çözülemedi: parola yanlış olabilir veya veri bozulmuş "
            "(GCM bütünlük doğrulaması başarısız)."
        ) from exc


def make_verification(key: bytes) -> tuple[bytes, bytes]:
    """Doğrulama bloğunu üretir: (nonce, ciphertext).

    Kurulum sırasında bir kez çağrılır ve dosyada saklanır.
    """
    return encrypt(key, VERIFY_MAGIC, aad=b"verification")


def check_verification(key: bytes, nonce: bytes, ciphertext: bytes) -> bool:
    """Verilen anahtarın doğru olup olmadığını doğrulama bloğu ile sınar.

    True dönerse master parola doğrudur. Hiçbir istisna dışarı sızmaz.
    """
    try:
        return decrypt(key, nonce, ciphertext, aad=b"verification") == VERIFY_MAGIC
    except CorruptDataError:
        return False


def wipe(buffer: bytearray | None) -> None:
    """Bir bytearray içeriğini sıfırlar (best-effort bellek temizliği).

    Python'da tam bellek temizliği garanti edilemez (immutable bytes kopyaları,
    çöp toplayıcı vb.). Yine de anahtarı `bytearray` olarak tutup kilitlerken
    üzerine sıfır yazarak elimizden geleni yapıyoruz.
    """
    if buffer is None:
        return
    for i in range(len(buffer)):
        buffer[i] = 0
