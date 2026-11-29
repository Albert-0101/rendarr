# Rentarr

Unified Python media automation stack combining **Sonarr** (TV series), **Radarr** (Movies), **Prowlarr** (Torznab/Newznab indexers), **Bazarr** (Subtitles), and **Overseerr** (Discovery & Requests) into a single FastAPI + SQLite + APScheduler application.

## Features

- **Movies & TV Series Library**: Track monitored movies, TV shows, seasons, and individual episodes with quality profiles, root folders, disk scanning, and automatic hardlink/copy file organization.
- **Unified Indexer Manager**: Configure Torznab and Newznab indexers, test capabilities (`?t=caps`), run concurrent release searches, score releases against quality profiles, and grab to your download client.
- **Download Clients & Queue**: Native async integrations for **qBittorrent WebUI API v2** and **Transmission JSON-RPC**, with live queue progress, speed, ETA, and automatic completed-download importing.
- **Subtitles Automation**: Sidecar `.srt`/`.ass`/`.vtt` detection on disk, language profiles, missing-subtitle tracking, and search/download through OpenSubtitles, Addic7ed, SubDL, Podnapisi, and SubDB. SubDL requires `RENTARR_SUBDL_API_KEY`; SubDB uses the video file hash.
- **Full Reset**: Settings can restore default profiles and configuration while clearing credentials, integrations, library, requests, history, and queue; media and subtitle files on disk are preserved.
- **Media Discovery & Requests**: Search/browse trending media via TMDB (with TVMaze zero-key fallback), submit requests, and auto-approve or review requests.
- **Background Scheduler**: APScheduler jobs for RSS sync, download queue sync/import, missing subtitle sync, and disk library scans.

## Quick Start

```bash
# Install in a virtual environment
uv venv
uv pip install -e ".[dev]"

# Run the server
rentarr --port 1337
```

Open `http://localhost:1337` for the Web UI or `http://localhost:1337/docs` for the OpenAPI docs.

## Running Tests

```bash
pytest
```
