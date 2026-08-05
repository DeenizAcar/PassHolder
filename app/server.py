"""FastAPI sunucusu — yalnızca 127.0.0.1 için.

Güvenlik önlemleri:
* Uygulama yalnızca 127.0.0.1'e bağlanır (bkz. main.py); dış ağdan erişilemez.
* CORS KAPALI: hiçbir CORS başlığı eklenmez, dolayısıyla tarayıcı başka bir
  origin'den yapılan okuma isteklerini engeller.
* Host başlığı doğrulaması: yalnızca localhost/127.0.0.1 Host başlıklı istekler
  kabul edilir. Bu, DNS rebinding saldırılarına karşı koruma sağlar.
* Oturum token'ı: kilit açıldıktan sonra üretilen rastgele token, korumalı tüm
  uçlarda `X-Session-Token` başlığında beklenir.
* Master parola ve çözülmüş parolalar asla loglanmaz; hata yanıtları genel Türkçe
  mesajlar döner.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .crypto import CorruptDataError
from .vault import Vault, VaultLocked

STATIC_DIR = None  # main.py tarafından ayarlanır


# --- İstek gövdesi modelleri ------------------------------------------------
class PasswordBody(BaseModel):
    password: str = Field(min_length=1)


class EntryBody(BaseModel):
    title: str = ""
    username: str = ""
    password: str = ""
    url: str = ""
    notes: str = ""
    tags: list[str] = []


class GenerateBody(BaseModel):
    length: int = 20
    lowercase: bool = True
    uppercase: bool = True
    digits: bool = True
    symbols: bool = True
    exclude_similar: bool = False


class SettingsBody(BaseModel):
    auto_lock_seconds: int
    clipboard_clear_seconds: int


class RestoreBody(BaseModel):
    backup: dict
    password: str


def create_app(vault: Vault, port: int, static_dir: str) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Arka plan otomatik kilit görevi: süre dolan oturumların anahtarını
        # istek gelmese bile bellekten siler.
        async def autolock_loop():
            while True:
                await asyncio.sleep(10)
                _ = vault.is_unlocked  # erişim, süre dolmuşsa kilidi uygular
        task = asyncio.create_task(autolock_loop())
        try:
            yield
        finally:
            task.cancel()

    app = FastAPI(
        title="PassHolder", docs_url=None, redoc_url=None, openapi_url=None,
        lifespan=lifespan,
    )

    allowed_hosts = {
        f"127.0.0.1:{port}", f"localhost:{port}",
        "127.0.0.1", "localhost",
    }

    @app.middleware("http")
    async def security_headers_and_host_check(request: Request, call_next):
        # --- DNS rebinding koruması: Host başlığını doğrula ---
        host = (request.headers.get("host") or "").lower()
        if host and host not in allowed_hosts:
            return JSONResponse(
                status_code=403,
                content={"detail": "Geçersiz Host başlığı; yalnızca localhost erişimine izin verilir."},
            )
        # --- Origin doğrulaması (varsa) ---
        origin = request.headers.get("origin")
        if origin:
            allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if origin not in allowed_origins:
                return JSONResponse(status_code=403, content={"detail": "Geçersiz origin."})

        response = await call_next(request)
        # Güvenlik başlıkları (CORS başlığı EKLENMEZ -> tarayıcı cross-origin okumayı engeller)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    # --- Oturum doğrulama bağımlılığı --------------------------------------
    def require_session(x_session_token: str | None = Header(default=None)):
        if not vault.check_token(x_session_token):
            raise HTTPException(status_code=401, detail="Oturum kilitli veya geçersiz. Lütfen tekrar giriş yapın.")

    # --- Hata çeviricileri (hassas bilgi sızdırmadan) ----------------------
    @app.exception_handler(VaultLocked)
    async def _locked_handler(_: Request, __: VaultLocked):
        return JSONResponse(status_code=401, content={"detail": "Kasa kilitli."})

    @app.exception_handler(CorruptDataError)
    async def _corrupt_handler(_: Request, __: CorruptDataError):
        return JSONResponse(status_code=422, content={"detail": "Veri çözülemedi (bozuk veri veya bütünlük hatası)."})

    # --- Genel uçlar (oturum gerektirmez) ----------------------------------
    @app.get("/api/status")
    async def status():
        return vault.status()

    @app.post("/api/setup")
    async def setup(body: PasswordBody):
        if vault.is_initialized:
            raise HTTPException(status_code=400, detail="Kasa zaten kurulmuş.")
        if len(body.password) < 8:
            raise HTTPException(status_code=400, detail="Master parola en az 8 karakter olmalıdır.")
        token = vault.setup(body.password)
        return {"token": token}

    @app.post("/api/unlock")
    async def unlock(body: PasswordBody):
        if not vault.is_initialized:
            raise HTTPException(status_code=400, detail="Kasa henüz kurulmamış.")
        token = vault.unlock(body.password)
        if token is None:
            # Yanlış parola: sabit, genel mesaj. Parola loglanmaz.
            raise HTTPException(status_code=401, detail="Master parola hatalı.")
        return {"token": token}

    @app.post("/api/lock")
    async def lock():
        vault.lock()
        return {"ok": True}

    # --- Korumalı uçlar ----------------------------------------------------
    @app.get("/api/session", dependencies=[Depends(require_session)])
    async def session_info():
        return {"seconds_until_lock": vault.seconds_until_lock()}

    @app.get("/api/entries", dependencies=[Depends(require_session)])
    async def list_entries(query: str = "", tag: str = ""):
        return vault.list_entries(query=query, tag=tag)

    @app.post("/api/entries", dependencies=[Depends(require_session)])
    async def create_entry(body: EntryBody):
        entry_id = vault.create_entry(body.model_dump())
        return {"id": entry_id}

    @app.get("/api/entries/{entry_id}", dependencies=[Depends(require_session)])
    async def get_entry(entry_id: str):
        meta = vault.get_entry_meta(entry_id)
        if meta is None:
            raise HTTPException(status_code=404, detail="Kayıt bulunamadı.")
        return meta

    @app.put("/api/entries/{entry_id}", dependencies=[Depends(require_session)])
    async def update_entry(entry_id: str, body: EntryBody):
        if not vault.update_entry(entry_id, body.model_dump()):
            raise HTTPException(status_code=404, detail="Kayıt bulunamadı.")
        return {"ok": True}

    @app.delete("/api/entries/{entry_id}", dependencies=[Depends(require_session)])
    async def delete_entry(entry_id: str):
        if not vault.delete_entry(entry_id):
            raise HTTPException(status_code=404, detail="Kayıt bulunamadı.")
        return {"ok": True}

    @app.get("/api/entries/{entry_id}/password", dependencies=[Depends(require_session)])
    async def reveal_password(entry_id: str):
        pw = vault.get_entry_password(entry_id)
        if pw is None:
            raise HTTPException(status_code=404, detail="Kayıt bulunamadı.")
        return {"password": pw}

    @app.get("/api/tags", dependencies=[Depends(require_session)])
    async def list_tags():
        return vault.list_tags()

    @app.get("/api/health", dependencies=[Depends(require_session)])
    async def health():
        return vault.health()

    @app.post("/api/generate-password", dependencies=[Depends(require_session)])
    async def generate_password(body: GenerateBody):
        try:
            pw = vault.generate_password(
                body.length,
                lowercase=body.lowercase, uppercase=body.uppercase,
                digits=body.digits, symbols=body.symbols,
                exclude_similar=body.exclude_similar,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"password": pw}

    @app.get("/api/settings", dependencies=[Depends(require_session)])
    async def get_settings():
        return vault.get_settings()

    @app.put("/api/settings", dependencies=[Depends(require_session)])
    async def update_settings(body: SettingsBody):
        return vault.update_settings(
            auto_lock_seconds=body.auto_lock_seconds,
            clipboard_clear_seconds=body.clipboard_clear_seconds,
        )

    @app.get("/api/backup", dependencies=[Depends(require_session)])
    async def backup():
        return vault.export_backup()

    @app.post("/api/restore", dependencies=[Depends(require_session)])
    async def restore(body: RestoreBody):
        try:
            ok = vault.import_backup(body.backup, body.password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not ok:
            raise HTTPException(status_code=401, detail="Yedek parolası hatalı; geri yükleme yapılmadı.")
        return {"ok": True}

    # --- Statik SPA --------------------------------------------------------
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    async def index():
        return FileResponse(f"{static_dir}/index.html")

    return app
