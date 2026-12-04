# Rendarr Progress

**Current Status**: Active · `main` at `d717499` · `pytest`: **63 passed** (`38.11s`)

---

## Completed Milestones

### Core Platform & Automation
- FastAPI + SQLAlchemy (async SQLite) + APScheduler backend with Movies/TV Series libraries, disk scanning, and automatic file importing.
- Unified Indexer Manager (Torznab/Newznab + 7 built-in public presets) and release quality scoring.
- Download Clients (Built-in BitTorrent engine, qBittorrent WebUI v2, Transmission JSON-RPC) with live queue polling and per-item detail modal.
- Subtitles automation (local sidecar detection + OpenSubtitles, SubDL, Podnapisi, Addic7ed, SubDB) and live player cue timing sync (`[` / `]`).
- Windows desktop launcher/installer (`packaging/windows/build_installer.ps1`) and installable Android/iOS PWA with LAN QR code.

### Design System & Recent UX Improvements
- **Projection Room & Archive Catalog** design system documented in `DESIGN.md` and `.impeccable/design.json`, with dual-scene **Cinema Dark** and **Archival Paper** themes (`4509c00`, `6453331`).
- **Player & Loading Hardening** (`83032a4`, `7a02d04`, `700acb5`): `#shared-player-dialog` stream status/retry banner, keyboard sync shortcuts, `Intl.DisplayNames` subtitle labels, and typed `RESET` confirmation.
- **2-Step Onboarding & Jargon Cleanup** (`d90cf67`, `6bf21f0`): Split `#onboarding-dialog` into Step 1 (Storage + `Skip & Use Defaults` / `Next`) and Step 2 (Sources & Downloader + `Back` / `Save & Finish`); removed raw `imdb_id` from `discover.html` cards; replaced comma-separated `#qp-allowed` and `#sp-langs` inputs in `settings.html` with toggleable chips.
- **Queue Controls, Busy States & Error Persistence** (`d90cf67`):
  - Added `pause_torrent` / `resume_torrent` across all download clients and `POST /api/queue/{item_id}/pause` & `/resume` endpoints, wired to `Pause` / `Resume` buttons in `downloads.html`.
  - Standardized `withBusyButton` across `dashboard.html`, `indexers.html`, `subtitles.html`, and `downloads.html`.
  - Added `Rentarr.renderErrorBanner` for persistent dismissible/retryable inline errors and raised mobile `.toast-close` touch target to `40x40px`.
- **Settings Enhancements** (`28b476a`, `d717499`):
  - Made **Danger Zone / Reset Application** visible without Advanced Mode.
  - Added **Online Subtitle Providers** checkboxes (`subtitle_providers` persisted via `/api/system/settings`), **Default Player Subtitle Language** selector, **Re-run Setup Wizard** button, and **Automation Schedule** table.

---

## Remaining / Backlog (from `/impeccable critique` — 26/40)

- **Consolidate Legacy Library Views (P1)**: Route `movies.html` and `series.html` playback through `#shared-player-dialog` (removing inline `.jf-player-shell` players) and unify duplicate Add modals.
- **Solo-Host Discover & Nav Focus (P1)**: Prioritize `Add` over `Request` on `discover.html` cards and optionally gate multi-user `Requests` behind a Settings toggle.
- **Polish & Cleanup (P3)**: Remove 4 orphaned theme blocks (`midnight`, `nord`, `dracula`, `forest`) in `app.css` / `base.html`, rename remaining `.jf-*` classes, add static `aria-labelledby` to `<dialog>` elements, and unify `rentarr-*` / `rendarr-*` `localStorage` keys.
