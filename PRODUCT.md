# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Solo self-hoster managing their own media automation stack and watching movies or TV episodes directly in a desktop or mobile (`390px+`) browser.

## Product Purpose

Rentarr replaces a fragmented *arr stack (Radarr, Sonarr, Prowlarr, Bazarr, Overseerr) plus standalone media player with one self-hosted Python web application for discovering media, automating grabs and imports, and streaming active or library video in the browser. Success means finding a title, grabbing a release, and watching it play smoothly—even mid-download—with synchronized subtitles and clear system health on desktop and phone.

## Positioning

Unlike traditional *arr dashboards that stop at torrent orchestration or media servers that only play completed files, Rentarr puts **Live Watch + Instant Grab** first: users can search/add a title and stream active downloads directly in the browser with automatic torrent-folder and online (Addic7ed/OpenSubtitles) subtitle detection plus live timing sync.

## Operating Context

- Served over HTTP on a self-hosted server (`uvicorn` / `rentarr --port 1337`), accessed across desktop monitors and mobile viewports (`390x844` and up) in both dark-room and daylight viewing conditions.
- Built on FastAPI + SQLAlchemy (SQLite) + APScheduler + Jinja2 server templates + vanilla CSS/JS (`/static/css/app.css`, `/static/js/app.js`) with zero external CDN asset dependencies.
- Fast-evolving local repository (`pytest` suite covering API routes, importers, metadata, onboarding, release parsing, torrent engine, subtitles, and UI markers).

## Capabilities and Constraints

- **Core workflows to preserve**: Overview dashboard, Discover (TMDB + zero-key TVMaze/iTunes fallback), Movies & TV Series libraries with metadata lookup, Season/Episode monitoring & disk scanning, Downloads queue (built-in torrent engine + qBittorrent/Transmission), Calendar, Requests, Indexers (Torznab/Newznab + presets), Subtitles (local subfolder + online + cue sync offset), and Settings (root folders, quality/subtitle profiles, naming rules, theme selection).
- **Technical constraints**: Preserve existing FastAPI routes, API contracts, dark + light theme support, and test compatibility across all pages; avoid external CDN font/script dependencies.
- **Primary action priority**: For a solo self-hoster, direct library actions (`Add`, `Auto-Grab`, `Watch Live`) and active queue playback take priority over multi-user request gating.

## Evidence on Hand

- Working FastAPI application and templates under `src/rentarr/web/`.
- Prior `/impeccable critique` (`main`, commit `3b4b087`) documented current friction: *arr/Jellyfin category tropes, light-mode contrast failures (`--accent` & `--text-dim`), `/settings` `390x844` grid overflow (`698px`), polling `innerHTML` focus resets, missing `role="tab"`/`role="radio"` ARIA states, dead `watch.html`, and buried `Watch Live` entry points.

## Product Principles

1. **Live playback is a first-class action, not a hidden tab** — Make playable library items and live-downloading torrents watchable directly from Dashboard, Downloads, and library surfaces.
2. **Solo-host speed without giving up power-user control** — Keep release search, quality/subtitle profiles, indexer diagnostics, and naming rules accessible without cluttering everyday browsing.
3. **Calm precision across light and dark rooms** — Maintain WCAG AA readability and touch ergonomics across both themes from `390px` mobile to wide desktop screens.
4. **Honest status and safe automation** — Never drop keyboard focus on poll ticks, never silently fail grabs or stream errors, and always guard non-destructive deletes clearly.

## Accessibility & Inclusion

- Target WCAG 2.1 AA contrast across dark and `[data-theme="light"]` themes, valid ARIA tablist/radiogroup/dialog semantics, keyboard efficiency on media grids, and `40px+` touch targets without horizontal viewport overflow down to `390x844`.
