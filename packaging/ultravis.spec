# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "core" / "prompt.txt"), "core"),
    (str(ROOT / "core" / "face_model.obj"), "core"),
    (str(ROOT / "core" / "chief_logo.png"), "core"),
    (str(ROOT / "core" / "models"), "core/models"),
    (str(ROOT / "dashboard" / "static"), "dashboard/static"),
    (str(ROOT / "config" / "jarvis.ico"), "config"),
    (str(ROOT / "config" / "api_keys.example.json"), "config"),
    (str(ROOT / "actions"), "actions"),
    (str(ROOT / "plugins"), "plugins"),
]

meta_file = ROOT / "build-meta.json"
if meta_file.is_file():
    datas.append((str(meta_file), "."))

# Data that lives in package folders rather than in Python modules. Without
# these the frozen app fails at import time or at the first network call:
#   _sounddevice_data  — the PortAudio DLL ("Error loading PortAudio")
#   certifi            — the CA bundle for every HTTPS request (TLS errors)
for pkg in ("_sounddevice_data", "certifi", "mediapipe"):
    try:
        datas += collect_data_files(pkg)
    except Exception as exc:      # optional in a bare build environment
        print(f"[spec] WARNING: collect_data_files({pkg}) failed: {exc}")

hiddenimports = (
    collect_submodules("core")
    + collect_submodules("memory")
    + collect_submodules("dashboard")
    + [
        "PyQt6.QtCore",
        "PyQt6.QtGui",
        "PyQt6.QtWidgets",
        "sounddevice",
        "_sounddevice_data",
        "certifi",
        "tzdata",
        "numpy",
        "google.genai",
        "requests",
        "bs4",
        "ddgs",
        "playwright",
        "pyautogui",
        "pyperclip",
        "pygetwindow",
        "PIL",
        "PIL.Image",
        "PIL.ImageDraw",
        "PIL.ImageFilter",
        "cv2",
        "mediapipe",
        "mediapipe.tasks.python.vision",
        "mss",
        "psutil",
        "send2trash",
        "youtube_transcript_api",
        "pptx",
        "openpyxl",
        "fastapi",
        "uvicorn",
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.lifespan.on",
        "cryptography",
        "multipart",
        "qrcode",
        "pdfplumber",
        "PyPDF2",
        "docx",
        "googleapiclient",
        "google_auth_oauthlib",
        "tinytuya",
        "paho.mqtt",
        "pynvml",
        "comtypes",
        "pycaw",
        "win10toast",
        "pywinauto",
        "pythoncom",
        "pywintypes",
        "win32api",
        "win32com",
        "win32com.client",
        "win32con",
        "win32gui",
        "wmi",
    ]
)

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "scipy", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ULTRAVIS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "config" / "jarvis.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ULTRAVIS",
)
