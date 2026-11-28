---
name: Rentarr
description: Projection Room & Archive Catalog design system for unified media automation and live torrent-to-browser streaming.
colors:
  obsidian-ground: "#0b0c0e"
  projection-rail: "#111216"
  cinema-surface: "#16181d"
  elevated-frame: "#1e2128"
  archival-paper: "#f6f4ef"
  archival-rail: "#efece4"
  cinema-vermilion: "#c92c25"
  vermilion-text-dark: "#ff7a72"
  archival-vermilion: "#b42318"
  vermilion-text-light: "#9f1d14"
  live-mint-dark: "#2dd4bf"
  live-teal-light: "#0f766e"
  archival-ink: "#f4f3ef"
  charcoal-ink: "#161614"
typography:
  display:
    fontFamily: "\"Segoe UI Variable\", \"SF Pro Text\", system-ui, -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "\"Segoe UI Variable\", \"SF Pro Text\", system-ui, -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "16px"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "-0.01em"
  body:
    fontFamily: "\"Segoe UI Variable\", \"SF Pro Text\", system-ui, -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: "\"Cascadia Code\", \"JetBrains Mono\", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "12.5px"
    fontWeight: 400
    lineHeight: 1.45
rounded:
  sm: "4px"
  md: "6px"
  lg: "8px"
spacing:
  xs: "6px"
  sm: "10px"
  md: "16px"
  lg: "24px"
components:
  button-primary:
    backgroundColor: "{colors.cinema-vermilion}"
    textColor: "#ffffff"
    rounded: "{rounded.sm}"
    padding: "0 14px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "#ad221c"
  button-secondary:
    backgroundColor: "{colors.elevated-frame}"
    textColor: "{colors.archival-ink}"
    rounded: "{rounded.sm}"
    padding: "0 14px"
    height: "36px"
  button-live:
    backgroundColor: "rgba(45, 212, 191, 0.14)"
    textColor: "#5eead4"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "30px"
  card-media:
    backgroundColor: "{colors.cinema-surface}"
    rounded: "{rounded.md}"
  input-field:
    backgroundColor: "{colors.obsidian-ground}"
    textColor: "{colors.archival-ink}"
    rounded: "{rounded.sm}"
    padding: "8px 11px"
    height: "36px"
---

# Design System: Rentarr

## Overview

**Creative North Star: "Projection Room & Archive Catalog"**

Rentarr replaces cluttered multi-app *arr dark-slate and amber tropes with a disciplined archival cataloging system built for one job: finding a film or series, grabbing it, and streaming it live in the browser with synchronized subtitles. Every surface operates in Operate mode—prioritizing fast scanning, quiet structural hairlines, and unambiguous playback state over ornamental chrome.

Two deliberate viewing scenes share one semantic architecture: **Cinema Dark** (`#0b0c0e` warm obsidian ink for low-light playback rooms) and **Archival Paper** (`#f6f4ef` warm matte index stock for daytime management). Both enforce crisp `4px–8px` framing, integer font weights, tabular numerals across counts/schedules/sizes, and accessible WCAG AA contrast across text, accents, and input boundaries.

**Key Characteristics:**
- **Dual-scene precision**: Separate navigation rail layer (`#111216` dark / `#efece4` light) against elevated surfaces (`#16181d` / `#ffffff`).
- **Two-signal color discipline**: Cinema Vermilion (`#c92c25` / `#b42318`) owns primary actions (`Add`, active routes, tabs); Live Mint/Teal (`#2dd4bf` / `#0f766e`) is reserved strictly for active torrent streams and playback progress.
- **Hairline ledger instead of KPI walls**: Overview, Downloads, and Indexers summarize system state inside a 4-cell hairline `.status-ledger` strip.

## Colors

All colors target WCAG 2.1 AA (`>= 4.5:1` body/link text, `>= 5.0:1` button labels, `>= 3.0:1` non-text input borders).

### Primary
- **Cinema Vermilion** (`#c92c25` fill, `#ff7a72` dark text accent, `#b42318` light fill, `#9f1d14` light text accent): Primary buttons (`Add`, `Discover Media`, `Save`), active sidebar rail border/text, active segmented tab, inline links, and keyboard focus rings.

### Secondary
- **Live Transmission Mint / Teal** (`#2dd4bf` / `#5eead4` dark, `#0f766e` / `#115e59` light): Active `Watch Live` buttons, `Live` poster badges, active queue sidebar counter, and video download progress bars.

### Neutral
- **Dark Scene**: Obsidian Ground (`#0b0c0e`), Projection Rail (`#111216`), Cinema Surface (`#16181d`), Elevated Frame (`#1e2128`), Archival Ink (`#f4f3ef`), Muted Ink (`#b7b5ae`), Dim Ink (`#929088`), Crisp Boundary (`#606980`).
- **Light Scene**: Archival Paper (`#f6f4ef`), Archival Rail (`#efece4`), Pure Stock (`#ffffff`), Elevated Paper (`#eae6dc`), Charcoal Ink (`#161614`), Muted Slate (`#4b4a45`), Dim Stone (`#5c5a53`), Hairline Boundary (`#857f72`).

### Named Rules
**The Two-Signal Rule.** Reserve Cinema Vermilion for primary user actions and active navigation; reserve Live Mint exclusively for active download-to-browser streams. Semantic status colors (`ok`, `warn`, `danger`, `info`) never decorate static chrome.

## Typography

**Display & Body Font:** `"Segoe UI Variable", "SF Pro Text", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
**Mono Font:** `"Cascadia Code", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`

**Character:** Workhorse native UI sans paired with monospace purely for technical data (paths, IMDb/TMDB IDs, release names, naming templates, and `/` key hints). Only integer font weights (`400`, `500`, `600`, `700`) are used.

### Hierarchy
- **Page Heading** (`700`, `22px`, `1.2`, `-0.025em`): Single sticky topbar title; never preceded by an eyebrow/kicker.
- **Section Title** (`600`, `15px`, `1.3`, `-0.01em`): Above panels and grids.
- **Body / Table Cell** (`400`, `14px`, `1.5`): Max `65–75ch` on narrative overviews.
- **Metadata / Ledger Label** (`500`, `12px–12.5px`, `tabular-nums`): Media years, episode codes, file sizes, queue speeds.

## Layout

Two-column app shell (`236px` sticky rail + `1fr` `minmax(0, 1fr)` content stage capped at `1380px`, `24px` padding). `.panel-grid` uses `minmax(0, 1.28fr) minmax(0, 1fr)` with `min-width: 0` on all grid children so wide tables scroll inside `.table-wrap` without overflowing viewports down to `390px`. At `<= 920px`, the rail switches to a focus-trapped off-canvas drawer (`main-area.inert = true`), inputs scale to `16px` / `42px`, `.status-ledger` folds cleanly to `2x2`, and `.kbd-hint` hides.

## Elevation & Depth

Surfaces are primarily **hairline-bordered and flat at rest** (`border: 1px solid var(--border)`), using tonal step differences between ground, rail, surface, and elevated controls instead of ornamental blurs. Subtle shadows appear only on hover lift (`.media-tile:hover`), floating poster action pills, toasts, and `<dialog>` overlays.

### Shadow Vocabulary
- **Surface Rest** (`--shadow-sm`): `0 1px 2px rgba(0, 0, 0, 0.35)` (dark) / `0 1px 2px rgba(22, 22, 20, 0.06)` (light).
- **Card Hover & Popover** (`--shadow-md`): `0 10px 26px rgba(0, 0, 0, 0.48)` (dark) / `0 10px 24px rgba(22, 22, 20, 0.09)` (light).
- **Modal & Mobile Drawer** (`--shadow-lg`): `0 22px 52px rgba(0, 0, 0, 0.68)` (dark) / `0 22px 46px rgba(22, 22, 20, 0.16)` (light).

## Shapes

Sharp architectural framing (`4px` controls/badges/tabs, `6px` panels/poster tiles/ledger, `8px` native `<dialog>` modals). Poster thumbnails preserve a strict `2:3` aspect ratio inside `.poster-box`, separated by a `1px` top border above a permanently visible `.tile-body`.

## Components

### Buttons
- **Shape:** `4px` (`--radius-sm`), `36px` standard height (`30px` `.btn-sm`), `40px+` inside touch card action rows.
- **Primary:** `--accent` background (`#c92c25` dark / `#b42318` light) with crisp `#ffffff` ink; hover darkens (`#ad221c` / `#911b12`).
- **Live (`btn-live`):** `--live-soft` fill, `--live-border` stroke, `--live-text` label; used strictly for `Watch Live`.
- **Secondary / Ghost / Danger:** `--bg-elevated` + `--border-strong` for secondary controls; semantic danger fill/border for destructive confirms.

### Poster Cards (`.media-tile.poster-card` / `.discover-card`)
- **Structure:** Semantic `<button>` / `<a>` `.poster-trigger` fills the `2:3` poster; `.tile-body` renders permanently below with title (`-webkit-line-clamp: 2`) and 1-line metadata.
- **Interaction:** Desktop hover/focus reveals `.poster-hover-info` overview and `.poster-floating-actions` inside `.poster-stage`; `@media (hover: none), (max-width: 920px)` unwraps `.poster-stage` (`display: contents`) so action buttons sit persistently below `.tile-body` at `>= 40px` touch height.

### Status Ledger (`.status-ledger`)
- **Structure:** Full-width horizontal `4`-column hairline strip with vertical dividers (`2x2` on `<= 920px`), replacing multi-card KPI walls.

### Navigation & Segmented Tabs (`.jf-tabs`)
- **Accessibility:** Managed by `Rentarr.initTabGroup` enforcing `role="tab"`/`aria-selected` on tablists, `role="radio"`/`aria-checked` on radiogroups, and Left/Right/Home/End keyboard navigation.

## Do's and Don'ts

### Do:
- **Do** keep `min-width: 0` on every CSS Grid child wrapping `.table-wrap` or monospace inputs so `390px` viewports never horizontally scroll.
- **Do** preserve keyboard focus during background queue/dashboard polling by patching `tr[data-queue-id]` cells in place and skipping DOM rebuilds when `Rentarr.isInteractionActive(...)` is true.
- **Do** launch playback directly into `#shared-player-dialog` (`Rentarr.openPlayerModal`) from Dashboard and Downloads so live streams are 1 click away.
- **Do** apply `Role="tab"`/`aria-selected` and `[hidden] { display: none !important; }` consistently across dynamic badges and controls.

### Don't:
- **Don't** bring back soft `#0c0e13` + `#e5a00d` amber *arr/Jellyfin styling, `.jf-` rounded SaaS KPI card walls, eyebrow kickers, one-sided colored box borders, gradient text, or `font-weight: 550`.
- **Don't** put hover-only actions inside `overflow: hidden` `.poster-box` without `@media (hover: none)` `.poster-stage` touch unwrapping.
- **Don't** make `Request` primary over `Add` in Discover for solo self-hosters.
