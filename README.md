# Rendarr

Unified Python media automation and streaming stack combining **TV series**, **Movies**, **Torznab/Newznab indexers**, **Subtitles**, and **Discovery & Requests** into a single FastAPI + SQLite + APScheduler application.

## Features

- **Movies & TV Series Library**: Track monitored movies, TV shows, seasons, and individual episodes with quality profiles, root folders, disk scanning, and automatic hardlink/copy file organization.
- **Unified Indexer Manager**: Configure Torznab and Newznab indexers, test capabilities (`?t=caps`), run concurrent release searches, score releases against quality profiles, and grab to your download client.
- **Download Clients & Queue**: Native async integrations for **qBittorrent WebUI API v2** and **Transmission JSON-RPC**, with live queue progress, speed, ETA, and automatic completed-download importing.
- **Subtitles Automation**: Sidecar `.srt`/`.ass`/`.vtt` detection on disk, language profiles, missing-subtitle tracking, and search/download through OpenSubtitles, Addic7ed, SubDL, Podnapisi, and SubDB. SubDL requires `RENDARR_SUBDL_API_KEY`; SubDB uses the video file hash.
- **Full Reset**: Settings can restore default profiles and configuration while clearing credentials, integrations, library, requests, history, and queue; media and subtitle files on disk are preserved.
- **Media Discovery & Requests**: Search/browse trending media via TMDB (with TVMaze zero-key fallback), submit requests, and auto-approve or review requests.
- **Background Scheduler**: APScheduler jobs for RSS sync, download queue sync/import, missing subtitle sync, and disk library scans.

## Quick Start

```bash
# Install in a virtual environment
uv venv
uv pip install -e ".[dev]"

# Run the server
rendarr --port 7979
```

Open `http://localhost:7979` for the Web UI or `http://localhost:7979/docs` for the OpenAPI docs.

## Building the Windows Desktop App

The Windows desktop launcher (`Rendarr.exe`) and self-contained installer (`RendarrSetup.exe`) are built with `packaging/windows/build_installer.ps1`.

### Prerequisites

- Windows with .NET Framework 4.x (`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`)
- A populated `.venv` directory at the repo root with runtime dependencies installed:
  ```powershell
  uv venv .venv
  uv pip install -e .
  ```

### Build

```powershell
powershell -ExecutionPolicy Bypass -File packaging\windows\build_installer.ps1
```

Optionally pass `-OutDir <path>` to write artifacts elsewhere. By default, outputs are written to `dist/`:

- `dist\Rendarr.exe` — desktop tray/window launcher
- `dist\RendarrSetup.exe` — installer bundling `Rendarr.exe`, `src/`, `pyproject.toml`, and `.venv/`

## Mobile App (PWA)

Rendarr includes an installable **Progressive Web App (PWA)** for Android and iOS—no separate mobile build or app store is required.

1. Start Rendarr (`0.0.0.0:7979` is enabled by default so devices on your Wi-Fi can connect):
   ```bash
   rendarr
   ```
   Rendarr prints the Android / Mobile URL on startup.
2. **Easiest way on Android:** Open **Settings → Install on Android & Mobile** on your computer and scan the **QR code** with your Android camera (or open `http://<your-server-ip>:7979`).
3. Tap **Install App** on the Android banner (or in Chrome / Edge tap `⋮` → **Add to Home screen** / **Install app**).
   > **Note:** Full standalone PWA installation on non-`localhost` addresses requires HTTPS (for example via Caddy, Nginx, or Tailscale Serve). Over plain HTTP on a LAN, Android Chrome still creates a fast Home Screen shortcut.
4. **iOS / iPadOS (Safari):** Tap the **Share** button → **Add to Home Screen**.

## Running Tests

```bash
pytest
```
