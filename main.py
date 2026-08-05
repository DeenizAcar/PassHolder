"""PassHolder giriş noktası.

`python main.py` (veya bu makinede `py main.py`) ile çalışır:
* Kasa dosyasını (data/vault.db) açar/oluşturur.
* Sunucuyu YALNIZCA 127.0.0.1 üzerinde başlatır — dış ağa asla açılmaz.
* Tarayıcıyı otomatik açar.

Veri konumu ortam değişkeni ile değiştirilebilir: PASSHOLDER_DATA_DIR
"""

from __future__ import annotations

import os
import threading
import webbrowser

import uvicorn

from app.server import create_app
from app.storage import Storage
from app.vault import Vault

# Yalnızca yerel geri döngü (loopback) arayüzü. 0.0.0.0 ASLA kullanılmaz.
HOST = "127.0.0.1"
PORT = int(os.environ.get("PASSHOLDER_PORT", "8737"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("PASSHOLDER_DATA_DIR", os.path.join(BASE_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "vault.db")
STATIC_DIR = os.path.join(BASE_DIR, "app", "static")


def _open_browser(url: str) -> None:
    # Sunucunun ayağa kalkması için kısa bir gecikmeyle tarayıcıyı aç.
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()


def build_app():
    storage = Storage(DB_PATH)
    vault = Vault(storage)
    return create_app(vault, PORT, STATIC_DIR)


def main() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    app = build_app()
    url = f"http://{HOST}:{PORT}/"
    print("=" * 60)
    print("  PassHolder — yerel parola yöneticisi")
    print(f"  Adres:      {url}")
    print(f"  Veri dosyası: {DB_PATH}")
    print("  Kapatmak için: Ctrl+C")
    print("=" * 60)
    _open_browser(url)
    # log_level=warning: erişim logları master parola içermez ama yine de
    # gereksiz gürültüyü azaltıyoruz.
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
