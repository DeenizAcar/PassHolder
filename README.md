# PassHolder 🔒 — Yerel Parola Yöneticisi

Kendi web sitesi/proje hesaplarınızın (GitHub, domain sağlayıcı, hosting, Google
Play Console, veritabanı, API anahtarları vb.) kimlik bilgilerini **tamamen yerel
ve şifreli** olarak saklayan kişisel bir parola yöneticisi.

- **Hiçbir veri internete çıkmaz.** Sunucu yalnızca `127.0.0.1` üzerinde dinler.
- **Master parola hiçbir yerde saklanmaz.** Doğrulama, bir doğrulama bloğunun
  başarıyla çözülmesiyle yapılır.
- **Güçlü kripto:** Argon2id anahtar türetme + AES-256-GCM (kimlik doğrulamalı
  şifreleme). Kendi algoritmamız yazılmadı; denetlenmiş kütüphaneler kullanıldı.

---

## Kurulum

Python **3.11+** gerekir.

```bash
# 1) Proje klasörüne girin
cd PassHolder

# 2) (Önerilir) sanal ortam oluşturun
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 3) Bağımlılıkları kurun
pip install -r requirements.txt
```

> Bu makinede `python` yerine `py` başlatıcısı varsa, komutları `py -m venv .venv`
> ve `py main.py` şeklinde kullanabilirsiniz.

## Çalıştırma

```bash
python main.py
```

- Sunucu `http://127.0.0.1:8737/` adresinde başlar ve tarayıcı otomatik açılır.
- Kapatmak için terminalde `Ctrl+C`.
- Portu değiştirmek isterseniz: `PASSHOLDER_PORT=9000 python main.py`

### İlk açılış
İlk çalıştırmada bir **master parola** belirlersiniz. Bir güç göstergesi eşlik
eder. **Bu parola geri alınamaz** — unutursanız kasadaki hiçbir kayda
erişemezsiniz. Bir kurtarma mekanizması bilinçli olarak yoktur (aksi hâlde
güvenlik zayıflardı).

---

## Veri dosyası nerede?

Tüm kasa tek bir SQLite dosyasında tutulur:

```
PassHolder/data/vault.db
```

- Konumu değiştirmek için: `PASSHOLDER_DATA_DIR=/başka/klasör python main.py`
- Dosyanın içindeki tüm hassas alanlar (başlık, kullanıcı adı, **parola**, URL,
  not, etiketler) AES-256-GCM ile şifreli blob'lar hâlinde durur. Dosyayı bir
  SQLite tarayıcıyla açan biri düz metin göremez; yalnızca kayıt kimliği ve
  tarih gibi hassas olmayan alanlar açıktadır.

### ⚠️ Yedekleme uyarısı
- Bu dosya **tek kopyadır**. Diskiniz bozulursa/kaybolursa verileriniz gider.
- Uygulama içindeki **Yedekle** düğmesiyle düzenli olarak şifreli yedek (`.phbackup`)
  alın ve güvenli bir yerde saklayın. Yedek de aynı master parolayla şifrelidir.
- `vault.db` dosyasını doğrudan kopyalamak da geçerli bir yedektir (zaten şifreli),
  ancak taşınabilir yedek için `.phbackup` önerilir.

---

## Özellikler

- **Kayıt yönetimi (CRUD):** başlık, kullanıcı adı/e-posta, parola, URL, notlar,
  etiketler, oluşturma/güncelleme tarihi.
- **Etiket sistemi** ve etikete göre filtreleme (sol panel).
- **Anlık arama** (başlık, kullanıcı adı, URL, etiket).
- **Parola üretici:** 8–64 uzunluk, karakter seti seçimi, benzer karakterleri
  (`l 1 I O 0 …`) hariç tutma; `secrets` modülü ile kriptografik rastgelelik.
- **Gizli parolalar** (`••••`), göz ikonuyla göster/gizle.
- **Panoya kopyalama:** kopyalanan parola varsayılan 20 saniye sonra otomatik
  temizlenir; geri sayım gösterilir.
- **Şifreli yedek al / geri yükle.**
- **Sağlık paneli:** toplam kayıt, zayıf parolalar, tekrar kullanılan parolalar.
- **Otomatik kilit:** varsayılan 5 dakika işlemsizlikte kasa kilitlenir, anahtar
  bellekten silinir (ayarlardan değiştirilebilir).
- **Klavye kısayolları:** `Ctrl+K` arama, `Ctrl+N` yeni kayıt, `Ctrl+L` kilitle,
  `Esc` kapat.

---

## Güvenlik tasarımı (özet)

| Konu | Karar | Neden |
|------|-------|-------|
| Anahtar türetme | **Argon2id** — memory=64 MB, time=3, parallelism=4, 256-bit | Bellek-zorlu; GPU/ASIC kaba kuvvete dirençli, PHC galibi |
| Şifreleme | **AES-256-GCM** | AEAD: gizlilik + bütünlük; her çözmede tag doğrulanır |
| Nonce | Kayıt başına 12 byte **rastgele**, her şifrelemede taze | 96-bit standart; tekrar önlenir |
| Tuz (salt) | 16 byte rastgele, dosyada **açık** saklanır | Tuzun gizli olması gerekmez; amacı rainbow-table'ı engellemek |
| Master parola | **Hiçbir yerde saklanmaz** | Doğrulama, doğrulama bloğunun çözülmesiyle yapılır |
| Bellek | Anahtar `bytearray`; kilitte üzerine sıfır yazılır | En iyi çaba bellek temizliği (Python sınırları dahilinde) |
| Ağ | Yalnızca `127.0.0.1`, CORS kapalı, Host başlığı doğrulama | Dış erişim ve DNS rebinding'e karşı |
| Loglama | Master parola / çözülmüş parola **asla** loglanmaz | Sızıntı yüzeyini kaldırmak |

### Oturum ve API güvenliği
- Kilit açıldığında rastgele bir **oturum token'ı** üretilir; korumalı tüm API
  uçları `X-Session-Token` başlığını ister.
- CORS başlığı hiç eklenmez → tarayıcı başka origin'den okuma yapamaz.
- `Host` başlığı yalnızca `localhost`/`127.0.0.1` için kabul edilir (DNS
  rebinding koruması).

---

## Testler

Kripto ve kasa katmanı için testler:

```bash
pip install pytest
pytest -q
```

Kapsam:
- `tests/test_crypto.py` — şifrele→çöz döngüsü, yanlış parolada çözememe, bozuk
  veride/nonce'ta GCM doğrulama hatası, AAD uyuşmazlığı, doğrulama bloğu, nonce
  benzersizliği, bellek temizleme.
- `tests/test_vault.py` — kurulum/kilit açma, diskte şifreli saklama, arama/etiket
  filtresi, üretici seçenekleri, sağlık paneli, yedek al/geri yükle döngüsü.

---

## Proje yapısı

```
PassHolder/
├── main.py               # Giriş noktası: 127.0.0.1'de başlatır, tarayıcıyı açar
├── requirements.txt
├── README.md
├── app/
│   ├── crypto.py         # Argon2id KDF + AES-256-GCM + doğrulama bloğu
│   ├── storage.py        # SQLite depolama katmanı
│   ├── vault.py          # Oturum/anahtar yönetimi, kayıt işlemleri, otomatik kilit
│   ├── server.py         # FastAPI uçları + localhost güvenlik ara katmanı
│   └── static/           # SPA (index.html, styles.css, app.js)
├── tests/
│   ├── test_crypto.py
│   └── test_vault.py
└── data/                 # Çalışma anında oluşur; vault.db burada
```

---

## Varsayımlar (belirsiz noktalarda alınan makul kararlar)

Şartnamede net olmayan yerlerde şu varsayımlar yapıldı:

1. **Yalnızca parola değil, tüm hassas alanlar şifreli.** Başlık, kullanıcı adı,
   URL, not ve etiketler de şifreli blob içinde tutulur; arama/etiketleme kasa
   açıkken bellekte, geçici çözme ile yapılır. Parola düz metni yalnızca açıkça
   "göster" veya "kopyala" dendiğinde döner.
2. **Varsayılan port `8737`** (ortam değişkeniyle değiştirilebilir).
3. **Zayıf parola tanımı:** 12 karakterden kısa **veya** ikiden az karakter sınıfı.
   **Tekrar kullanım:** aynı parolanın (SHA-256 özet karşılaştırması ile, düz metin
   açığa çıkarmadan) birden fazla kayıtta bulunması.
4. **Yedek biçimi:** taşınabilir, kendi kendine yeten şifreli bir JSON (`.phbackup`).
   Geri yükleme mevcut kasanın üzerine yazar ve ardından yeniden kilit açılması
   istenir (yedeğin parolasıyla).
5. **Otomatik kilit** hem istemci (hareketsizlik zamanlayıcısı) hem sunucu
   (son etkinlikten sonra süre dolunca anahtarı siler) tarafında uygulanır.
6. **Oturum token'ı** sayfa yenilenince bellekte kaybolur; bu durumda kasa
   yeniden kilit açma ister (güvenli varsayılan).
7. **Pano temizleme:** 20 sn sonra pano boşaltılır; mümkünse yalnızca içerik hâlâ
   kopyalanan parolaysa (tarayıcı okuma izni varsa) temizlenir, aksi hâlde boşaltılır.

---

Kişisel kullanım içindir. Kaynak koddaki yorumlar kripto kararlarının nedenlerini
açıklar.
