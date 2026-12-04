# Rendarr Specification

## 1. Overview

Rendarr (`rendarr` v0.1.1) is a self-hosted Python media automation and live browser streaming application. It unifies media discovery, release searching and scoring, torrent downloading (built-in or external clients), library organization, subtitle automation, and mid-download browser playback in a single web server (`http://0.0.0.0:7979` by default).

- **Primary User**: Solo self-hoster managing their media stack and streaming movies or TV episodes in desktop (`>= 921px`) or mobile (`390x844+`) browsers.
- **Core Differentiator**: **Live Watch + Instant Grab** — active torrent downloads can stream directly in `#shared-player-dialog` with automatic local and online subtitle detection plus live `-0.5s` / `+0.5s` cue timing sync (`[` / `]`).

---

## 2. Architecture & Stack

- **Runtime & Web Framework**: Python `>= 3.11`, FastAPI (`src/rendarr/app.py`), Uvicorn (`src/rendarr/cli.py`), Jinja2 server-rendered templates (`src/rendarr/web/templates/`), vanilla CSS (`src/rendarr/web/static/css/app.css`) and vanilla JS (`src/rendarr/web/static/js/app.js`) with zero external CDN dependencies.
- **Persistence**: SQLAlchemy 2.0 async + `aiosqlite` (`src/rendarr/database.py`, `src/rendarr/models.py`), defaulting to `./data/rendarr.db` (`RENDARR_DATA_DIR` / `RENDARR_DATABASE_URL`).
- **Configuration**: `pydantic-settings` (`src/rendarr/config.py`, `RENDARR_`-prefixed env vars / `.env`) merged with persistent `AppSetting` DB overrides (`src/rendarr/services/settings_store.py`).
- **Background Scheduler**: APScheduler (`src/rendarr/services/scheduler.py`) running periodic jobs:
  - `rss_sync` (`rss_sync_minutes`, default `15m`)
  - `download_sync` (`download_sync_seconds`, default `30s`)
  - `subtitle_sync` (`subtitle_sync_minutes`, default `30m`)
  - `library_scan` (`library_scan_minutes`, default `60m`)

---

## 3. Modules & Surfaces

### 3.1 Backend API (`src/rendarr/api/`)
- **Library (`library.py`)**: Movies, TV series, seasons, episodes, monitoring toggles, disk scanning, file streaming (`/api/movies/{id}/stream`, `/api/episodes/{id}/stream`), and discover/metadata lookup (`src/rendarr/services/metadata.py` via TMDB with zero-key IMDb/TVMaze/iTunes fallback).
- **Indexers (`indexers.py`)**: Torznab/Newznab and built-in public release presets (YTS, EZTV, APIBay, Knaben, Torrents-CSV, Bitsearch, SubsPlease), capability testing (`?t=caps`), concurrent search, quality-profile scoring (`src/rendarr/services/release_parser.py`), and release grabbing.
- **Downloads (`downloads.py`)**: Queue listing, detailed torrent stats (`/api/queue/{id}`), queue sync (`/api/queue/sync`), per-item pause/resume (`/api/queue/{id}/pause`, `/api/queue/{id}/resume`), removal/clear, and client management for Built-in Torrent Engine (`src/rendarr/services/torrent_engine.py`), qBittorrent WebUI API v2, and Transmission JSON-RPC (`src/rendarr/services/download_client.py`).
- **Subtitles (`subtitles.py`)**: Sidecar `.srt`/`.ass`/`.vtt` scanning, missing-subtitle tracking, and online fetching via OpenSubtitles, SubDL, Podnapisi, Addic7ed, and SubDB (`src/rendarr/services/subtitle_providers.py`, `src/rendarr/services/subtitles.py`).
- **Requests (`requests.py`)**: Media request creation, approval/decline, and auto-approve workflow (`src/rendarr/services/requests_service.py`).
- **System (`system.py`)**: System status/counts/tasks, effective settings (`GET`/`PUT /api/system/settings`), 2-step onboarding (`/api/system/onboarding`, `/skip`, `/complete`), root folders, quality profiles (with drag/arrow reordering), subtitle profiles, history events, mobile QR/LAN access info (`src/rendarr/services/qr.py`), and full reset (`POST /api/system/reset` requiring `confirmation: "RESET"`, preserving media files on disk).

### 3.2 Web UI (`src/rendarr/web/`)
- **Templates (`templates/`)**: `base.html`, `dashboard.html`, `library.html`, `movies.html`, `series.html`, `series_detail.html`, `discover.html`, `downloads.html`, `requests.html`, `indexers.html`, `subtitles.html`, `calendar.html`, `settings.html`.
- **Packaging & Mobile**:
  - **PWA**: Installable Progressive Web App (`/sw.js`, manifest, QR code & LAN bind check in Settings).
  - **Windows Desktop**: `Rendarr.exe` tray/window launcher and `RendarrSetup.exe` installer built via `packaging/windows/build_installer.ps1`.

---

## 4. Design System & Quality Targets

- **Creative North Star**: *Projection Room & Archive Catalog* (`DESIGN.md`).
- **Dual-Scene Palette**:
  - **Cinema Dark** (`#0b0c0e` ground, `#111216` rail, `#16181d` surface) for low-light viewing.
  - **Archival Paper** (`#f6f4ef` ground, `#efece4` rail, `#ffffff` surface) for daytime management.
- **Two-Signal Color Discipline**: Cinema Vermilion (`#c92c25` / `#b42318`) for primary actions & active navigation; Live Mint/Teal (`#2dd4bf` / `#0f766e`) reserved strictly for active `Watch Live` playback and torrent progress.
- **Accessibility & Responsiveness**:
  - WCAG 2.1 AA contrast across both themes (`>= 4.5:1` text, `>= 5.0:1` primary button labels, `>= 3.0:1` input borders).
  - Roving-tabindex ARIA `tablist` / `radiogroup` (`Rentarr.initTabGroup`), focus-trapped mobile drawer (`inert`), focus-safe polling (`isInteractionActive()`), and `>= 40px` touch targets down to `390x844` with zero horizontal viewport overflow.

---

## 5. Verification

- **Automated Tests**: `pytest` suite under `tests/` (`63` tests covering API routes, download clients, torrent engine, metadata, onboarding, release parser, subtitles, PWA, reset, and UI markers).
- **Linter**: `ruff` (`line-length = 110`, `select = ["E", "F", "I"]`).
