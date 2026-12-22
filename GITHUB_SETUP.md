# ULTRAVIS — GitHub Upload, Portable Build & Multi-PC Setup Guide

This repository is pre-configured to run portably on **any 64-bit Windows 10 or Windows 11 PC** and to build downloadable **Installer (`.exe`)** and **Portable (`.zip`)** releases automatically via GitHub Actions.

> **Compatibility:** the built app needs no Python install and no Visual C++ Redistributable. The Python runtime, the Microsoft C runtime DLLs (`vcruntime140.dll`, `msvcp140.dll`), the Universal CRT and the PortAudio DLL are all inside the download. **Windows 7 and 8 are not supported** — the Python runtime this build uses cannot start on them, so the installer stops with a clear message instead of a DLL error.

> **Security check:** Personal keys and memory files (`config/api_keys.json`, `memory/long_term.json`, `config/certs/`) are excluded in `.gitignore` so your API keys and private data are never uploaded to GitHub.

---

## 1. Upload This Project to GitHub

If `git` is not installed on this PC yet, install **Git for Windows** (`winget install --id Git.Git -e`) or use **GitHub Desktop**.

From PowerShell inside your project folder:

```powershell
# 1. Create an empty repository on GitHub (e.g. https://github.com/<your-user>/ULTRAVIS.git)
# 2. Initialize/verify git, commit, and push:
git init
git branch -M main
git add .
git status   # Confirm config/api_keys.json and memory/long_term.json are NOT listed
git commit -m "ULTRAVIS tactical HUD & portable Windows release pipeline"
git remote add origin https://github.com/<your-user>/ULTRAVIS.git
git push -u origin main
```

As soon as you push/upload to `main` or `master` (or push a tag like `v1.0.0`), GitHub Actions **automatically** builds and publishes a **GitHub Release** containing both separate downloads:
- **`ULTRAVIS-Setup-<version>.exe`** (Windows Installer)
- **`ULTRAVIS-Portable-<version>-win64.zip`** (Standalone Portable Edition)
- Plus their `.sha256` checksums and `build-meta.json`

Both are also uploaded as **two separate artifacts** under the **Actions** tab (`ULTRAVIS-Setup-<version>-win64` and `ULTRAVIS-Portable-<version>-win64`).

To publish a clean numbered version release instead of `0.1.0-dev.<run>`:

```powershell
git tag v1.0.0
git push origin v1.0.0
```

You can also trigger a build manually anytime from GitHub → **Actions** → **ULTRAVIS Windows Release** → **Run workflow**.

---

## 2. Download & Run on Another Desktop PC

On any other Windows 10/11 (x64) desktop, choose whichever option you prefer:

### Option A: Portable ZIP (Zero Installation — No Python Needed)
1. Go to your GitHub repo → **Releases** (or **Actions** → latest workflow run → **Artifacts**).
2. Download **`ULTRAVIS-Portable-<version>-win64.zip`**.
3. Extract the ZIP anywhere (Desktop, `D:\ULTRAVIS`, or a USB drive).
4. Double-click **`ULTRAVIS.exe`** — it launches directly into the live HUD.

### Option B: Windows Installer (`setup.exe` — No Python Needed)
1. Download **`ULTRAVIS-Setup-<version>.exe`** from GitHub Releases.
2. Run the installer (installs per-user to `%LOCALAPPDATA%\Programs\ULTRAVIS`, with optional Desktop and Start Menu shortcuts).
3. Launch **ULTRAVIS** directly into the live HUD.

### Option C: Run From Source (Portable `.venv` Auto-Bootstrap)
1. On the second PC (with Python 3.11–3.13 installed):
   - Either `git clone https://github.com/<your-user>/ULTRAVIS.git`
   - Or click **Code → Download ZIP** on GitHub and extract it.
2. Double-click **`run.bat`**.
   - On first launch, `run.bat` automatically creates a local `.venv`, installs dependencies via `setup.py`, initializes `config\api_keys.json` from `config\api_keys.example.json`, and boots `main.py` straight into the live HUD.

---

## 3. Optional: Enable Live Gemini Voice Uplink on the New PC

The HUD, telemetry, terminal, and local modules work immediately out of the box. To connect the live Gemini voice assistant on the new PC, either:
- Set the `GEMINI_API_KEY` environment variable, **or**
- Paste your key into `"gemini_api_key"` inside `config\api_keys.json` (next to `ULTRAVIS.exe` in portable/installed builds, or inside the repo root when running from source).

---

## 4. Verify Release Integrity (Optional)

In PowerShell, compare the downloaded file hash against its `.sha256` file:

```powershell
Get-FileHash .\ULTRAVIS-Portable-1.0.0-win64.zip -Algorithm SHA256
Get-Content .\ULTRAVIS-Portable-1.0.0-win64.zip.sha256
```
