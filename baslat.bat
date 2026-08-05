@echo off
chcp 65001 >nul
title PassHolder
cd /d "%~dp0"

REM Sanal ortam yoksa ilk kurulumu yap
if not exist ".venv\Scripts\python.exe" (
    echo Ilk kurulum yapiliyor, lutfen bekleyin...
    py -m venv .venv
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

REM Uygulamayi baslat (tarayici otomatik acilir)
".venv\Scripts\python.exe" main.py

echo.
echo PassHolder kapandi. Bu pencereyi kapatabilirsiniz.
pause
