# Rendarr Progress

**Current Status**: Active · `main` · `pytest`: **92 passed**

---

## Completed Milestones

### Core Platform & Automation
- FastAPI + SQLAlchemy (async SQLite) + APScheduler backend with Movies/TV Series libraries, disk scanning, automatic file importing, and Tdarr-style FFmpeg transcoding (`transcode.html`).
- Unified Indexer Manager (Torznab/Newznab + 7 built-in public presets), release quality scoring, and unified filterable/sortable Release Explorer with automatic `.exe` filtering.
- Download Clients (Built-in BitTorrent engine, qBittorrent WebUI v2, Transmission JSON-RPC) with live queue polling and per-item detail modal.
- Subtitles automation (local sidecar detection + OpenSubtitles, SubDL, Podnapisi, Addic7ed, SubDB) and live player cue timing sync (`[` / `]`).
- Multi-step Windows desktop launcher & installation wizard (`packaging/windows/build_installer.ps1`) and installable Android/iOS PWA with LAN QR code.

### Design System & UX Improvements
- **Projection Room & Archive Catalog** design system documented in `DESIGN.md` and `.impeccable/design.json`, with selectable themes (**Cinema Dark**, **Archival Paper**, **Classic Windows**, **Midnight**, **Nord**, **Dracula**, **Forest**).
- **Consolidated Library & Overview** (`library.html`, `dashboard.html`): Unified Movies/Series/Live Watch inside `library.html`, reworked Overview with progress bars and storage/integrations panel, and routed playback through `#shared-player-dialog`.
- **Discover Enhancements** (`discover.html`, `metadata.py`): Added **Trending** / **Popular** / **New** categories, genre filtering, card genre tags, skeleton loading cards, and TTL caching.
- **Settings & Onboarding**: 2-step onboarding wizard, FFmpeg auto-installer, Danger Zone controls (database reset + media file cleanup), online subtitle provider toggles, and automation scheduler controls.
