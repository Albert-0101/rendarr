# Rendarr Codebase & File-by-File Explanation

Welcome! This guide explains **Rendarr** (found in the `rentarr` repository) from top to bottom for someone with basic programming knowledge. It covers what the app does, how the pieces talk to each other, and what every single file and major block of code is responsible for.

---

## 1. What Is Rendarr? (The Big Picture)

**Rendarr** is a self-hosted media automation and streaming web application written in Python. Normally, people run several separate apps for this:
- **Radarr** (for movies)
- **Sonarr** (for TV shows)
- **Prowlarr** (for searching torrent/usenet indexers)
- **Bazarr** (for subtitles)
- **Overseerr / Jellyseerr** (for discovering and requesting media)
- **qBittorrent / Transmission** (for downloading torrents)

Rendarr combines all of those into **one unified application** with a built-in BitTorrent downloader and a browser video player that can even stream a movie or episode **while it is still downloading** ("Live Watch").

### How the Pieces Fit Together

```text
Browser (HTML/CSS/JS)
   │
   ├──► Web Page Routes (src/rendarr/web/routes.py) ──► Jinja2 HTML Templates
   │
   └──► JSON REST API (src/rendarr/api/*.py)
           │
           ├──► Services (src/rendarr/services/*.py)
           │       ├── MetadataService (TMDB, IMDb, Cinemeta, TVMaze, iTunes)
           │       ├── IndexerService + release_parser (Torznab, Newznab, YTS, EZTV, etc.)
           │       ├── Download Clients (Built-in BitTorrent Engine, qBittorrent, Transmission)
           │       ├── Importer & Disk Scanner (Hardlinks/copies & organizes files)
           │       └── SubtitleService (Local sidecars + OpenSubtitles, Addic7ed, SubDL, Podnapisi, SubDB)
           │
           ├──► Background Scheduler (APScheduler in scheduler.py)
           │       └── Periodically syncs RSS, download queue, subtitles, and disk files
           │
           └──► SQLite Database (src/rendarr/database.py + models.py)
```

### A Typical User Flow (End-to-End)
1. **First-Run Setup (Onboarding)**: When you open Rendarr for the first time, a popup asks for your movie/TV folders, indexers (torrent search sites), subtitle providers, and download client—or lets you click *Skip & Use Defaults* to enable 7 public indexers and the built-in torrent engine right away.
2. **Discover & Add**: On the **Discover** page, Rendarr fetches trending/popular movies and shows (using TMDB if you added an API key, or free no-key sources like IMDb/Cinemeta/iTunes/TVMaze). Clicking **Add** or **Request** saves the movie or series into the SQLite database.
3. **Search & Grab**: Rendarr searches all enabled indexers at the same time, reads each torrent title (e.g., `1080p`, `BluRay`, `x265`), scores them against your **Quality Profile**, and sends the best match to your download client.
4. **Download & Live Watch**: The built-in BitTorrent engine (or qBittorrent/Transmission) downloads the video pieces to `data/downloads/`. As soon as a playable video file exists on disk—even mid-download—the app marks it `playable = true` and streams it to your browser in small chunks (HTTP Range requests, which let you jump ahead or rewind).
5. **Import & Subtitles**: Once a download finishes, `scheduler.py` + `importer.py` organize the video and any bundled subtitle files into your media folder (`data/media/movies/` or `data/media/tv/`) using a **hardlink** (a zero-extra-space file link) or a copy, and `subtitles.py` fetches any missing subtitles online and converts `.srt`/`.ass` files to `.vtt` for the browser player.

---

## 2. Naming Conventions & Plain-English Glossary

### Why You Might See Both "Rendarr" and "Rentarr"
The project started under the name **Rentarr** (which is why the repository folder is `rentarr`, `localStorage` uses keys like `rentarr-theme`, `app.js` aliases `window.Rentarr = window.Rendarr`, and `dist/` contains legacy `Rentarr.exe` alongside `Rendarr.exe`). The current, official product and Python package name is **Rendarr** (`rendarr`).

### Code & File Naming Patterns
- **`__init__.py`**: Tells Python "this folder is an importable package."
- **`__main__.py`**: Tells Python what to run if someone types `python -m rendarr`.
- **`_leading_underscore` functions** (e.g., `_seed_defaults`, `_stream_video_file`): Private helper functions meant to be used only inside that same file.
- **`*In`, `*Out`, `*Create`, `*Update` classes** (in `schemas.py`):
  - `*Create` / `*In` = rules checking data **coming into** the API from the user.
  - `*Out` = rules shaping data **going out** from the API to the browser.
  - `*Update` = fields that can be partially edited later.
- **`test_*.py`** (in `tests/`): Automated test files that `pytest` automatically discovers and runs.

### Plain-English Glossary of Terms Used Below
- **API / REST Endpoint**: A web address (like `/api/movies`) that sends or receives structured JSON data instead of a full HTML webpage.
- **ORM (Object-Relational Mapping)**: A way to represent database tables as Python classes (`Movie`, `Series`, etc.) so the code can read and save rows like normal Python objects.
- **Sidecar Subtitle**: A separate subtitle file saved right next to a video file with a matching name (for example, `Inception (2010).en.srt` next to `Inception (2010).mp4`).
- **Hardlink**: A filesystem trick that lets the exact same file appear in two folders (your downloads folder and your organized media library) without using double the disk space.
- **Torznab / Newznab**: Standardized XML search formats used by torrent and Usenet indexers (popularized by apps like Prowlarr and Jackett).
- **Bencode / DHT / BEP**: BitTorrent terms—*Bencode* is BitTorrent's compact data format, *DHT* is a decentralized network for finding other downloaders without a central server, and *BEP* stands for BitTorrent Enhancement Proposal (official feature specs).
- **Mocked / Fixture** (in tests): Fake or simulated data/servers used during automated testing so tests run fast and offline without touching real websites or your real media library.

---

## 3. Repository Structure

```text
rentarr/
├── .env.example                 # Template for environment variables
├── .gitignore                   # Files/folders Git should ignore
├── DESIGN.md                    # UI design system & color/typography rules
├── Dockerfile                   # Container image recipe
├── docker-compose.yml           # One-command Docker deployment config
├── PRODUCT.md                   # Product goals, target users, and UX principles
├── pyproject.toml               # Python dependencies, CLI entry point, pytest & ruff config
├── README.md                    # Quick-start and build instructions
├── data/                        # Runtime database, torrent state, downloads, and media library
├── dist/                        # Built Windows executables (Rendarr.exe, RendarrSetup.exe)
├── packaging/windows/           # Windows desktop wrapper & installer (PowerShell + C#)
├── src/rendarr/                 # Main Python package
│   ├── __init__.py, __main__.py, app.py, cli.py, config.py, database.py, models.py, schemas.py
│   ├── api/                     # FastAPI JSON endpoints
│   ├── services/                # Core business logic & background automation
│   └── web/                     # Server-rendered HTML templates, CSS, and client JS
└── tests/                       # Automated pytest suite
```

---

## 4. Root Configuration, Docker & Documentation Files

| File | Purpose & Details |
| :--- | :--- |
| **`README.md`** | Project overview, feature list, `uv` quick-start (`rendarr --port 1337`), Windows installer build commands, and `pytest` instructions. |
| **`pyproject.toml`** | Defines the Python package (`rendarr` v0.1.1, requires Python 3.11+) using `hatchling`. Lists runtime dependencies (`fastapi`, `uvicorn`, `sqlalchemy[asyncio]`, `aiosqlite`, `httpx`, `apscheduler`, `pydantic`, `pydantic-settings`, `jinja2`, `python-multipart`) and dev dependencies (`pytest`, `pytest-asyncio`, `ruff`). Registers the `rendarr` CLI command pointing to `rendarr.cli:main`, configures `pytest` (`asyncio_mode = "auto"`), and sets `ruff` linting rules (`E`, `F`, `I`, line length 110). |
| **`.env.example`** | Example environment file showing `RENDARR_*` variables: `RENDARR_HOST`, `RENDARR_PORT` (7979), `RENDARR_DATA_DIR` (`./data`), optional API keys (`RENDARR_TMDB_API_KEY`, `RENDARR_OPENSUBTITLES_API_KEY`, `RENDARR_SUBDL_API_KEY`), `RENDARR_AUTO_APPROVE_REQUESTS`, and scheduler intervals. |
| **`.gitignore`** | Excludes Python caches (`__pycache__/`, `*.pyc`), virtualenvs (`.venv/`), build outputs (`dist/`, `build/`), runtime `data/` and `*.db` files, `.env` secrets, logs, certificates, and `.exe`/`.zip` binaries. |
| **`Dockerfile`** | Builds a container from `python:3.12-slim`, sets `RENDARR_DATA_DIR=/data`, installs the package via `pip install --no-cache-dir .`, exposes port `7979`, declares `/data` as a volume, and runs `rendarr --host 0.0.0.0 --port 7979`. |
| **`docker-compose.yml`** | Runs the `rendarr` container, maps port `7979:7979`, mounts `./data:/data` for persistent storage, and sets environment variables (`RENDARR_DATA_DIR`, `RENDARR_AUTO_APPROVE_REQUESTS`). |
| **`PRODUCT.md`** | Documents the product vision ("Projection Room & Archive Catalog"), solo self-hoster target user, live-watch priority, and accessibility goals (WCAG 2.1 AA, 390px+ mobile support). |
| **`DESIGN.md`** | Documents the visual design system: **Cinema Dark** (`#0b0c0e`) and **Archival Paper** (`#f6f4ef`) themes, Cinema Vermilion (`#c92c25`) for primary actions, Live Mint/Teal (`#2dd4bf`) for active streams, typography, spacing, and component tokens. |

---

## 5. Core Application & Database Layer (`src/rendarr/`)

### `src/rendarr/__init__.py`
Defines the package docstring and `__version__ = "0.1.1"`.

### `src/rendarr/__main__.py`
Allows running the package directly as a module (`python -m rendarr`). Imports and calls `main()` from `rendarr.cli`.

### `src/rendarr/cli.py`
The command-line launcher:
- **`_ensure_stdio()`**: When launched via `pythonw.exe` (windowless Python on Windows, used by the desktop app), `sys.stdout` and `sys.stderr` can be `None`. This function redirects them to `os.devnull` so logging doesn't crash.
- **`main()`**: Parses `--host`, `--port`, and `--reload` arguments (defaulting to values in `settings`) and starts the `uvicorn` web server using `rendarr.app:create_app` as an app factory.

### `src/rendarr/config.py`
Uses `pydantic-settings` (`BaseSettings`) to load configuration from environment variables prefixed with `RENDARR_` or a `.env` file:
- Server settings: `host` (`0.0.0.0`), `port` (`7979`), `data_dir` (`./data`), `database_url` (optional override).
- Integration keys: `tmdb_api_key`, `opensubtitles_api_key`, `subdl_api_key`, `auto_approve_requests` (`True`).
- Scheduler intervals: `rss_sync_minutes` (`15`), `download_sync_seconds` (`30`), `subtitle_sync_minutes` (`30`), `library_scan_minutes` (`60`), `enable_scheduler` (`True`).
- **`resolved_database_url()`**: Creates `data_dir` if missing and returns `sqlite+aiosqlite:///.../rendarr.db` unless `database_url` was explicitly provided.

### `src/rendarr/database.py`
Manages the async SQLite connection using SQLAlchemy 2.0:
- **`Base`**: The `DeclarativeBase` class all ORM models inherit from.
- **`DatabaseManager`**: Creates an `AsyncEngine` and an `async_sessionmaker` (`expire_on_commit=False`).
  - **`init_db(data_dir)`**: Runs `Base.metadata.create_all` to create missing tables, applies lightweight schema migrations via `PRAGMA table_info` + `ALTER TABLE` (adding `imdb_id` to `media_requests` and `sort_order` to `quality_profiles` if missing), updates legacy YTS/EZTV URLs and removes dead indexer URLs, then calls `_seed_defaults()`.
  - **`dispose()`**: Cleanly closes database connections on shutdown.
- **`_seed_defaults()`**: Populates initial rows if tables are empty:
  - **Quality Profiles**: `HD-720p (~1 GB)` (default/first), `HD-1080p`, `Ultra-HD (4K)`, and `Any`.
  - **Subtitle Profiles**: `English` (`["en"]`) and `English + Spanish` (`["en", "es"]`).
  - **Root Folders**: Creates `data/media/movies` and `data/media/tv` on disk and registers them as default root folders.

### `src/rendarr/models.py`
Defines all 12 SQLite tables as SQLAlchemy ORM classes:
- **`AppSetting`**: Key-value table (`key`, `value`, `updated_at`) for runtime settings like API keys, naming formats, and onboarding state.
- **`QualityProfile`**: Defines `cutoff`, `upgrade_allowed`, `allowed_qualities` (JSON list), `min_size_mb`, `max_size_mb`, and `sort_order`.
- **`SubtitleProfile`**: Defines `languages` (JSON list), `hearing_impaired`, and `forced`.
- **`RootFolder`**: Tracks disk directories (`path`, `media_type` `"movie"` or `"series"`, `is_default`).
- **`Movie`**: Stores metadata (`tmdb_id`, `imdb_id`, `title`, `year`, `overview`, `poster_url`, `backdrop_url`, `released_date`, `genres`, `runtime_minutes`), automation settings (`monitored`, profile/folder foreign keys), and file status (`has_file`, `file_path`, `file_size_bytes`, `quality`, `release_group`, `subtitles_found`).
- **`Series` & `Episode`**: `Series` stores show-level metadata and links to `Episode` rows (`cascade="all, delete-orphan"`), with a unique constraint on `(series_id, season_number, episode_number)`. Each `Episode` tracks its own `air_date`, `monitored`, `has_file`, `file_path`, `quality`, and `subtitles_found`.
- **`Indexer`**: Stores indexer config (`name`, `protocol`, `base_url`, `api_key`, `categories`, `priority`, `enabled`, `enable_rss`, `enable_search`, `min_seeders`, `last_sync_at`, `last_error`).
- **`DownloadClient`**: Stores client config (`name`, `client_type`: `"builtin"`, `"qbittorrent"`, or `"transmission"`, `host`, `port`, `use_ssl`, `username`, `password`, `url_base`, `category_movies`, `category_tv`, `enabled`, `priority`).
- **`DownloadQueueItem`**: Tracks active/past downloads (`download_client_id`, `external_id`, `title`, `media_type`, `movie_id`, `episode_id`, `indexer_id`, `info_hash`, `status`, `progress`, `size_bytes`, `eta_seconds`, `download_speed`, `save_path`, `error_message`).
- **`MediaRequest`**: Tracks user requests (`media_type`, `tmdb_id`, `imdb_id`, `title`, `status`: `"pending"`, `"processing"`, `"available"`, `"declined"`, `seasons`, `movie_id`, `series_id`, `notes`).
- **`HistoryEvent`**: Unified audit log (`event_type`, `media_type`, `title`, `source_title`, `details` JSON, `created_at`).

### `src/rendarr/schemas.py`
Contains **Pydantic v2** data validation schemas (`*In`, `*Out`, `*Create`, `*Update`) used by FastAPI to validate incoming JSON requests and serialize outgoing responses. Notable schemas include `MovieOut` and `EpisodeOut` (which compute `playable`, `is_live_download`, `stream_url`, and `subtitle_tracks`), `IndexerIn` (restricting `protocol` to the 14 supported protocols), `ReleaseResult`, `SubtitleSearchResult`, `ResetApplicationIn` (requiring `confirmation == "RESET"`), and `OnboardingCompleteIn`.

### `src/rendarr/app.py`
The FastAPI application factory (`create_app()`):
- Initializes `DatabaseManager` and `AutomationScheduler`.
- Defines the **`lifespan`** async context manager: on startup, initializes the DB, resumes any incomplete built-in torrent downloads (`get_builtin_manager(...).ensure_all_started()`), and starts the scheduler; on shutdown, stops the scheduler, cancels/saves torrent tasks, and disposes the DB engine.
- Mounts `/static` for CSS/JS, includes `api_router` (`/api/*`) and `web_router` (HTML pages), and exposes `GET /health`.

---

## 6. REST API Layer (`src/rendarr/api/`)

All API routes are mounted under `/api`.

| File | Responsibility & Key Endpoints |
| :--- | :--- |
| **`__init__.py`** | Package marker for API routers. |
| **`deps.py`** | FastAPI dependency injectors: `get_db` (yields an `AsyncSession` from `app.state.db`) and `get_scheduler` (returns `app.state.scheduler`). |
| **`router.py`** | Combines `library`, `indexers`, `downloads`, `subtitles`, `requests`, and `system` routers under `/api`. |
| **`library.py`** | Largest API module (~989 lines). Handles:<br>• **Movies**: `GET/POST /movies`, `GET/PATCH/DELETE /movies/{id}`, `POST /movies/{id}/search`, `POST /library/search-missing`.<br>• **Series & Episodes**: `GET/POST /series`, `GET/PATCH/DELETE /series/{id}`, `POST /series/{id}/search`, `PATCH /episodes/{id}`, `POST /episodes/{id}/search`.<br>• **Calendar & Discovery**: `GET /calendar` (upcoming/recent movies & episodes), `GET /discover`, `GET /discover/search`, `GET /discover/details`.<br>• **Live Watch & Video Streaming**: `GET /watch` (lists all playable movies/series), `GET /movies/{id}/stream` and `GET /episodes/{id}/stream` (implements `_stream_video_file()` with HTTP `Range` / `206 Partial Content` support for seeking in the browser, even while downloading).<br>• **Per-Media Subtitles**: `GET .../subtitles`, `POST .../subtitles/auto` (checks local torrent folder first, then searches online), `GET .../subtitles/{track_id}` (converts `.srt`/`.ass` to WebVTT on the fly with optional `offset_ms`), and `POST .../subtitles/{track_id}/sync` (saves timing offset to disk). |
| **`indexers.py`** | Manages indexers (`GET/POST /indexers`, `PUT/DELETE /indexers/{id}`, `POST /indexers/{id}/test`), unified search (`GET /indexers/search` with automatic quality-profile fallback if the top profile accepts nothing), and manual release grabbing (`POST /indexers/grab`). |
| **`downloads.py`** | Manages download clients (`GET/POST /download-clients`, `DELETE /download-clients/{id}`, `POST /download-clients/{id}/test`) and the download queue (`GET /queue`, `GET /queue/{id}` which enriches DB status with live seeder/leecher/piece/availability stats from the client, `POST /queue/sync`, `DELETE /queue` to cancel all, and `DELETE /queue/{id}`). |
| **`requests.py`** | Manages media requests (`GET/POST /requests`, `POST /requests/{id}/action` to approve/decline, `DELETE /requests/{id}`). If `auto_approve_requests` is enabled, creating a request immediately calls `approve_request()`. |
| **`subtitles.py`** | Manages global subtitle automation: `GET /subtitles/missing` (lists files on disk missing a profile language), `GET /subtitles/search` (searches all 5 providers), and `POST /subtitles/download` (downloads to a sidecar file next to the video and logs a `HistoryEvent`). |
| **`system.py`** | System status & settings: `GET /system/status` (counts, integration flags, root folder disk space, scheduler job status), `GET /system/onboarding`, `POST /system/onboarding/skip`, `POST /system/onboarding/complete`, `GET/PUT /system/settings`, `POST /system/reset` (safe all-or-nothing reset requiring `"RESET"`), `GET /system/history`, `POST /system/tasks/{job_id}/run`, `POST /system/scan`, and create/list/delete/reorder endpoints for `quality-profiles`, `subtitle-profiles`, and `root-folders`. |

---

## 7. Business Logic & Automation Services (`src/rendarr/services/`)

### `src/rendarr/services/__init__.py`
Package marker for domain services.

### `src/rendarr/services/metadata.py`
Provides `MetadataService` and `MetadataItem` for searching and discovering movies/TV shows:
- **With a TMDB API key**: Uses TMDB v3 API (`/search/multi`, `/trending/.../week`, `/movie/popular`, `/tv/popular`, `/movie/{id}`, `/tv/{id}` + season episodes).
- **Zero-key fallback (no TMDB key required)**: Automatically uses **IMDb Suggestion JSON** (`v3.sg.media-imdb.com`), **Cinemeta** (`v3-cinemeta.strem.io`, with Metahub poster URLs), **iTunes Search/Top Movies RSS** for movies, and **TVMaze API** (`api.tvmaze.com`) for TV series and episode lists.
- Includes helpers to normalize media types, strip HTML tags, upscale iTunes artwork, and interleave movies and series in `"all"` results.

### `src/rendarr/services/release_parser.py`
Parses messy torrent/release filenames (e.g., `Dark.Matter.2024.S02E01.720p.ATVP.WEB-DL.DDP5.1.H.264-NTb`) into structured data (`ParsedRelease`):
- Extracts **resolution** (`2160p`, `1080p`, `720p`, `480p`), **source** (`Remux`, `Bluray`, `WEBDL`, `WEBRip`, `HDTV`), **codec** (`AV1`, `x265`, `x264`), **audio** (`Atmos`, `TrueHD`, `DTS-HD`, `DDP5.1`, `DTS`, `AAC`), **season/episodes** (including multi-episode ranges like `S01E01-E03` and season packs `S01`), **year**, **release group**, and **clean title**.
- **`score_release()`**: Checks a release against a `QualityProfile` (allowed qualities, min/max MB size, minimum seeders) and computes a numeric score favoring the profile's `cutoff` resolution, `x265`, source quality, ~1 GB target size, and seeder count.

### `src/rendarr/services/indexer.py`
Unified search engine (`IndexerService`) supporting **14 protocols**:
- Standard **Torznab** & **Newznab** XML APIs (`parse_torznab_xml()`).
- Public JSON/RSS/HTML indexers: **YTS** (with mirror fallback), **EZTV** (with mirror fallback), **APIBay**, **1337x** (custom `_1337xTableParser` HTML scraper + magnet detail fetch), **Nyaa**, **SubsPlease**, **AnimeTosho**, **SolidTorrents**, **Bitsearch**, **Knaben**, **Torrents-CSV**, and **Internet Archive**.
- **`search_all()`**: Queries all enabled indexers concurrently via `asyncio.gather()`, detects anti-bot/Cloudflare challenges (`_raise_if_anti_bot_challenge`), scores every result with `release_parser`, and sorts by `(accepted, score, seeders)`.
- **`rescore_releases()`**: Re-evaluates existing results against a fallback `QualityProfile`.

### `src/rendarr/services/download_client.py`
Defines a common `TorrentClientProtocol` and `RemoteTorrent` dataclass with three implementations:
- **`QBittorrentClient`**: Talks to qBittorrent WebUI API v2 (`/api/v2/auth/login`, `/app/version`, `/torrents/add`, `/torrents/info`, `/torrents/delete`).
- **`TransmissionClient`**: Talks to Transmission JSON-RPC (`/transmission/rpc`), automatically handling the `409` `X-Transmission-Session-Id` handshake.
- **`BuiltinTorrentClient`**: Wraps Rendarr's built-in BitTorrent engine (`torrent_engine.py`), storing queue metadata in `data/builtin_torrents.json`.

### `src/rendarr/services/torrent_engine.py`
A **pure-Python async BitTorrent client** (~1,149 lines) implementing BitTorrent BEPs 3, 5, 9, 10, and 15 so Rendarr works with zero external software:
- **Bencode codec**: `bencode()`, `bdecode()`, `bdecode_with_span()`.
- **Magnet & `.torrent` parsing**: `parse_magnet_uri()`, `parse_btih()` (hex & base32), `parse_info_dict()`, and HTTP `.torrent` fetching (`_load_http_torrent()`).
- **Peer Discovery (`discover_peers()`)**: Concurrently queries HTTP/HTTPS trackers (`announce_http_tracker`), UDP trackers (`announce_udp_tracker`, BEP 15), and Mainline DHT bootstrap nodes (`discover_dht_peers`, BEP 5) over asyncio UDP sockets.
- **Download Job (`_TorrentDownloadJob`)**: Connects to up to 24 peers over TCP, performs the BitTorrent handshake + BEP 10 extension handshake, fetches `.torrent` metadata from peers via `ut_metadata` (BEP 9), pipelines 16 KiB block requests (`MAX_PIPELINED_BLOCKS = 8`), verifies each completed piece's SHA-1 hash, and writes verified pieces directly to disk (`_write_piece_to_disk()`).
- **Resume Support (`BuiltinTorrentManager`)**: Saves `.info` and `.json` resume files in `data/resume/` using atomic file writes (`os.replace`) and re-verifies pieces on disk when restarting.

### `src/rendarr/services/importer.py`
Handles media file organization, disk scanning, and subtitle file processing:
- **`find_largest_video()`**: Finds the main video file in a download folder (ignoring `sample` files).
- **`transfer_media_file()`**: Places the file into the library using `os.link()` (hardlink, zero extra disk space) and falls back to `shutil.copy2()` if cross-filesystem.
- **`import_movie_file()` / `import_episode_file()`**: Moves/links video + sidecar subtitles into `Movie Title (Year)/Movie Title (Year).ext` or `Series Name/Season XX/Series Name - SXXEYY - Title.ext` and logs a `HistoryEvent`.
- **`scan_library()`**: Walks all `RootFolder` paths to verify tracked files still exist, refresh `subtitles_found`, and match any untracked video files on disk to library items.
- **Subtitle helpers**: `find_sidecar_subtitle_files()` (searches beside the video and in nested `Subs/` folders, matching episode tags for season packs), `normalize_language_code()`, `subtitle_file_to_vtt()` (converts `.srt`, `.vtt`, and `.ass`/`.ssa` to WebVTT with optional millisecond shift), and `shift_subtitle_file()` (saves sync offsets back to `.srt`/`.vtt` files).

### `src/rendarr/services/subtitles.py` & `src/rendarr/services/subtitle_providers.py`
Together, these two files power subtitle discovery and downloading across **5 online providers**:
- **`subtitles.py`**:
  - `SubtitleService`: Searches **OpenSubtitles** REST API (requires key) and **Addic7ed** HTML (free, with anti-bot detection) alongside the 3 providers in `subtitle_providers.py` concurrently.
  - `score_subtitle_sync()`: Ranks subtitle candidates by matching release group (+100), source (+45), resolution (+20), and codec (+10) against the video filename.
  - `list_missing_subtitles()` & `record_downloaded_subtitle()`: Tracks which movies/episodes are missing languages from their `SubtitleProfile`.
  - `ensure_subtitles_for_media()`: Checks local/torrent-folder subtitles first; if none match, searches online and downloads the best-scoring subtitle.
- **`subtitle_providers.py`**:
  - `search_subdl()`: Queries SubDL API (requires `RENDARR_SUBDL_API_KEY`).
  - `search_podnapisi()`: Scrapes Podnapisi's public search (zero-key).
  - `search_subdb()` & `download_subdb_subtitle()`: Computes the SubDB 64 KiB start+end video hash (`_subdb_hash()`) and queries `api.thesubdb.com` (zero-key).
  - `download_provider_subtitle()`: Securely downloads `.srt`/`.vtt`/`.ass` or `.zip` subtitle archives, validating HTTPS hosts (`_PROVIDER_HOSTS`) and rejecting oversized or invalid files.

### `src/rendarr/services/requests_service.py`
Orchestrates searching, grabbing, and request approval:
- **`grab_release_to_client()`**: Picks the highest-priority enabled `DownloadClient`, sends the magnet/torrent URL, and creates a `DownloadQueueItem` + `HistoryEvent`.
- **`_search_and_grab_with_fallback()`**: Searches indexers using the item's preferred `QualityProfile`; if no release is accepted/grabbed, automatically re-scores against other profiles in `sort_order`. Skips releases that previously failed (`_failed_release_keys()`) and prefers releases with peers > 0.
- **`auto_search_and_grab_movie()` / `auto_search_and_grab_episode()` / `auto_search_and_grab_series()`**: Entry points for single-item auto-grabbing.
- **`search_missing_movies()` / `search_all_missing()`**: Batch-searches all monitored movies and aired episodes that don't have files or active downloads.
- **`approve_request()`**: Creates the `Movie` or `Series` (+ `Episode` rows) in the library from metadata, sets request status to `processing` (or `available`), and triggers auto-search.

### `src/rendarr/services/scheduler.py`
`AutomationScheduler` wraps `APScheduler` (`AsyncIOScheduler`) to run 4 periodic background jobs:
1. **`rss_sync`** (default every 15m): Polls RSS feeds on enabled indexers and grabs wanted monitored movies.
2. **`download_sync`** (default every 30s): Syncs progress/speed/ETA from download clients, detects stalled 0-peer or failed torrents and automatically retries the next-best release (up to 5 failures), and imports completed downloads via `importer.py` (also marking linked `MediaRequest`s as `"available"`).
3. **`subtitle_sync`** (default every 30m): Searches and downloads missing subtitles for up to 10 media items per run.
4. **`library_scan`** (default every 60m): Runs `scan_library()` and `search_missing_movies()`.

### `src/rendarr/services/onboarding.py`
Handles first-run setup:
- Defines `DEFAULT_INDEXERS` (YTS, EZTV, APIBay, Knaben, Torrents-CSV, Bitsearch, SubsPlease) and `DEFAULT_BUILTIN_CLIENT`.
- **`get_onboarding_status()`**: Returns `needs_onboarding: true` if onboarding hasn't been completed and there are 0 indexers and 0 download clients.
- **`skip_onboarding()` / `complete_onboarding()`**: Saves root folders, default/custom indexers, download client, and subtitle provider preferences, then marks `onboarding_completed = "true"`.

### `src/rendarr/services/settings_store.py`
Provides `get_effective_settings()` (merges `AppSetting` DB rows over `.env` defaults from `config.py`) and `upsert_settings()`, plus `DEFAULT_MOVIE_FORMAT` and `DEFAULT_SERIES_FORMAT`.

### `src/rendarr/services/reset.py`
`reset_application()` performs an atomic transactional wipe of all 12 database tables (`DownloadQueueItem`, `MediaRequest`, `HistoryEvent`, `Episode`, `Movie`, `Series`, `Indexer`, `DownloadClient`, `RootFolder`, `QualityProfile`, `SubtitleProfile`, `AppSetting`), re-seeds default profiles/folders, and restores default settings—**without deleting any media or subtitle files on disk**.

---

## 8. Web User Interface (`src/rendarr/web/`)

Rendarr uses server-rendered **Jinja2 HTML templates** paired with vanilla CSS and vanilla JavaScript (no React/Vue/Webpack build step, zero external CDNs).

### `src/rendarr/web/__init__.py` & `src/rendarr/web/routes.py`
`routes.py` defines the HTML page routes:
- `/` → `dashboard.html` (Overview)
- `/library` → `library.html`
- `/movies` → `movies.html`
- `/series` → `series.html`
- `/series/{series_id}` → `series_detail.html` (returns 404 if series doesn't exist)
- `/watch` → `302` redirect to `/movies?tab=watch`
- `/discover`, `/requests`, `/indexers`, `/downloads`, `/subtitles`, `/calendar`, `/settings` → their respective templates.
- `/manifest.webmanifest` → serves the PWA web app manifest (`application/manifest+json`).
- `/sw.js` → serves the root-scoped PWA service worker (`application/javascript` with `Service-Worker-Allowed: /`).

### Mobile App (PWA) (`manifest.webmanifest`, `sw.js`, `static/icons/`)
Rendarr is installable on Android and iOS as a Progressive Web App:
- **`src/rendarr/web/static/manifest.webmanifest`**: Defines the standalone app metadata (`name`, `short_name`, `#0b0c0e` theme/background colors, `display: "standalone"`), icon entries, and quick-launch shortcuts (*Library*, *Discover*, *Downloads*, *Requests*).
- **`src/rendarr/web/static/sw.js`**: Service worker (`rendarr-pwa-v1`) that pre-caches static shell assets (`/static/css/app.css?v=3`, `/static/js/app.js?v=3`, icons, and manifest), uses network-first with cache fallback for page navigations, and bypasses `/api/` and `/stream/` endpoints.
- **`src/rendarr/web/static/icons/`**: Houses `icon.svg`, `icon-180.png` (iOS `apple-touch-icon`), `icon-192.png`, `icon-512.png`, and `icon-maskable-512.png`.
- **`base.html`**: Declares PWA/iOS meta tags (`theme-color`, `apple-mobile-web-app-capable`, `apple-mobile-web-app-status-bar-style`), links `/manifest.webmanifest` and the icons, and registers `/sw.js` on load.

### `src/rendarr/web/static/css/app.css`
Implements the **Projection Room & Archive Catalog** design system (~40 KB):
- Defines CSS custom properties for 6 themes (`dark`, `light`, `midnight`, `nord`, `dracula`, `forest`).
- Styles the fixed sidebar + topbar shell, responsive mobile drawer (`390px+`), `.status-ledger` 4-cell summary strip, media poster cards, tables, modals (`<dialog>`), toast notifications, and the HTML5 video player shell.

### `src/rendarr/web/static/js/app.js`
Shared client-side runtime (`window.Rendarr`, also aliased as `window.Rentarr`):
- **`api(path, options)`**: Fetch wrapper that parses JSON and throws readable errors.
- **`toast()`, `confirm()`, `showLoading()` / `hideLoading()`**: UI feedback and accessible confirmation modal helpers.
- **`initTheme()` / `applyTheme()`** & **`initAdvancedMode()` / `applyAdvancedMode()`**: Persists theme and advanced-mode toggle in `localStorage`.
- **`initOnboarding()`**: Checks `/api/system/onboarding` on load and opens the first-run setup modal if needed.
- **`openPlayerModal()` / `attachPlayerSubtitles()`**: Opens the shared video player `<dialog>`, loads `/api/.../stream`, fetches subtitle tracks, auto-selects the preferred language, and wires live `-0.5s` / `+0.5s` cue shifting + `Save Sync`.
- **`refreshNavBadges()`**: Updates the sidebar pill counts for active downloads, pending requests, and missing subtitles.
- **`initShell()`**: Wires mobile menu drawer, `/` keyboard shortcut for topbar search, modal backdrop click-to-close, and tablist keyboard navigation (`initAllTabGroups()`).

### HTML Templates (`src/rendarr/web/templates/`)
| Template | Purpose |
| :--- | :--- |
| **`base.html`** | Master layout shell: sidebar navigation, topbar search, theme switcher, loading overlay, shared video player `<dialog>`, confirmation `<dialog>`, and first-run onboarding `<dialog>`. |
| **`dashboard.html`** | Overview page: quick-action bar (*Discover Media*, *Scan Disk*, *Sync Queue*), 4-cell `.status-ledger`, playable/live-watch strip, active downloads, and recent `HistoryEvent` log. |
| **`library.html`** | Unified Movies + TV Series library browser with filtering, sorting, view switching, and quick actions. |
| **`movies.html`** | Movies library page with *All Movies* / *Live Watch* tabs, card/table views, movie detail modal, manual release search, and instant playback. |
| **`series.html`** | TV Series library page with *All Series* / *Live Watch* tabs, completion progress, card/table views, and add/search actions. |
| **`series_detail.html`** | Individual TV show page showing seasons, episode air dates, file status, per-episode monitoring toggles, search/grab buttons, and episode playback. |
| **`discover.html`** | Media discovery & search page (*Trending* / *Popular*, media type filter, pagination, detail modal with *Add to Library* / *Auto-Grab* / *Request*). |
| **`requests.html`** | Request queue with status filter tabs (*All*, *Pending*, *Processing*, *Available*, *Declined*), *New Request* modal, and approve/decline/delete actions. |
| **`indexers.html`** | Indexer manager: add/edit/test/delete Torznab, Newznab, and public indexers, plus a live unified release search & manual grab table. |
| **`downloads.html`** | Live download queue (auto-polls every 4s) with speed/ETA/progress, *Watch Live* buttons, torrent detail modal (seeders, leechers, pieces, availability), and download client management. |
| **`subtitles.html`** | Missing subtitles tracker with *Run Subtitle Sync* button, language search modal, and one-click download. |
| **`calendar.html`** | Upcoming & recent movie release dates and TV episode air dates, filterable by media type and disk status. |
| **`settings.html`** | Configuration hub: API keys (TMDB, OpenSubtitles, SubDL), auto-approve toggle, file naming formats, root folders, quality profiles (with drag/button reordering), subtitle profiles, theme picker, background task triggers, and *Full Application Reset*. |

---

## 9. Windows Desktop & Installer Packaging (`packaging/windows/` & `dist/`)

Rendarr can be packaged as a standalone Windows desktop app and installer using only built-in .NET Framework 4.x (`csc.exe`):
- **`packaging/windows/build_installer.ps1`**: PowerShell build script that compiles `RendarrDesktop.cs` into `Rendarr.exe`, stages `Rendarr.exe`, `pyproject.toml`, `src/`, and `.venv/` into a zip (`rentarr-payload.zip`), embeds that zip as a resource inside `RendarrInstaller.cs`, and compiles `RendarrSetup.exe` into `dist/`.
- **`packaging/windows/RendarrDesktop.cs`**: C# WinForms launcher (`Rendarr.exe`). Uses a `Mutex` to ensure single-instance behavior, finds an available port (preferring `7979`), sets `RENDARR_DATA_DIR` to `%LocalAppData%\Rendarr\data`, starts `pythonw.exe -m rendarr` hidden, shows a splash screen while polling `/health`, and opens the UI in Edge/Chrome `--app` mode (falling back to a WinForms `WebBrowser` or system tray icon).
- **`packaging/windows/RendarrInstaller.cs`**: C# WinForms installer (`RendarrSetup.exe`). Supports GUI and silent (`/S`, `/D=...`, `/uninstall`, `/nolaunch`, `/noshortcuts`) modes, extracts `rentarr-payload.zip` to `%LocalAppData%\Programs\Rendarr`, creates Desktop/Start Menu `.lnk` shortcuts, and registers an `Uninstall.bat` + Windows Registry uninstall entry.
- **`dist/`**: Holds the compiled Windows binaries (`Rendarr.exe`, `RendarrSetup.exe`, and legacy-named `Rentarr.exe`, `RentarrSetup.exe`) plus `.gitkeep`.

---

## 10. Runtime Data Directory (`data/`)

Created and populated while Rendarr runs (ignored by Git):
- **`data/rendarr.db`** (and legacy `data/rentarr.db`): SQLite database storing all tables from `models.py`.
- **`data/builtin_torrents.json`**: Persistent list of torrents managed by `BuiltinTorrentManager` (external ID, magnet URL, status, progress, speed, save path).
- **`data/resume/`**: `.info` (raw bencoded torrent info dicts) and `.json` (completed piece indices + tracker lists) files keyed by info-hash for resuming torrents across restarts.
- **`data/downloads/`**: Raw downloaded torrent files organized by category (`rendarr-movies/`, `rendarr-tv/`).
- **`data/media/`**: Organized final media library (`movies/`, `tv/`) with hardlinked/copied video files and sidecar `.srt`/`.vtt` subtitles.

---

## 11. Automated Test Suite (`tests/`)

Run with `pytest` (configured in `pyproject.toml` with `asyncio_mode = "auto"`). All tests use isolated temporary directories and mocked HTTP calls so they never hit the real internet or touch your `data/` folder.

| File | What It Tests |
| :--- | :--- |
| **`conftest.py`** | Defines the `app_client` fixture: creates an isolated `tmp_path` data directory and SQLite DB, disables the background scheduler, and yields `(app, httpx.AsyncClient, tmp_path)`. |
| **`test_api.py`** | Health check, all HTML page routes, full create/read/update/delete lifecycle for movies/series/indexers/requests, auto-grab on add, quality-profile reordering & fallback, `search-all-missing`, `library_scan` auto-search, and `DELETE /queue` cancel-all. |
| **`test_download_client.py`** | Mocked qBittorrent WebUI v2 auth/add/list/delete, Transmission JSON-RPC `409` session handshake, and `GET /api/queue/{id}` detail enrichment + modal HTML markup. |
| **`test_importer_subtitles.py`** | Importing a movie file + sidecar `.srt` into a root folder, detecting missing subtitle languages, importing an episode into `Season 01/`, and reconciling files via `scan_library()`. |
| **`test_indexer.py`** | Torznab XML parsing, `IndexerService` test/search, browser `User-Agent` + mirror fallback, empty-message exception formatting, Knaben & Torrents-CSV protocols, skipping 0-peer releases, and `download_sync` retrying when a torrent stalls with no peers. |
| **`test_metadata.py`** | Zero-key discovery & search (IMDb Suggest, Cinemeta, iTunes, TVMaze), episode/poster detail loading, fallback chains when providers fail, `/api/discover` filtering, TMDB search/discover, and free movie pagination. |
| **`test_onboarding.py`** | `onboarding/skip` and `onboarding/complete` endpoints, `BuiltinTorrentClient` add/list/remove lifecycle, and mocked public indexers (YTS, EZTV, APIBay, 1337x HTML + anti-bot block, Nyaa, AnimeTosho, SubsPlease, SolidTorrents, Bitsearch, Internet Archive). |
| **`test_pwa.py`** | Verifies `/manifest.webmanifest` JSON & headers, `/sw.js` (`Service-Worker-Allowed: /`), all PWA PNG/SVG icons, and manifest/service-worker markup in `/`. |
| **`test_release_parser.py`** | Parsing movie titles, TV `S01E02` tags, season packs & multi-episode ranges, quality profile filtering, and 720p / ~1 GB target scoring. |
| **`test_reset_and_subtitle_providers.py`** | Searching SubDL, Podnapisi, and SubDB; downloading zipped subtitles & rejecting untrusted hosts; SubDB hash download; and `POST /api/system/reset` (clearing DB while keeping disk files, rolling back on error, requiring `"RESET"`). |
| **`test_torrent_engine.py`** | Bencode encode/decode round-trip & magnet parsing, `_TorrentDownloadJob` fetching metadata (`ut_metadata`) and verifying SHA-1 pieces from a mock local peer, auto-resuming after shutdown, and recovering verified pieces from disk without `.json` state. |
| **`test_ui_redesign.py`** | Verifies UI shell markup/ARIA roles across pages, WebVTT conversion & Range streaming, torrent-folder & nested-subfolder subtitle matching, subtitle sync offset persistence, and Addic7ed release-sync scoring. |
| **`test_watch_and_ui.py`** | Verifies `/api/watch` separation of movies & series, live-download playability while a torrent is still downloading, and UI card/modal markers across `movies.html` and `series.html`. |
