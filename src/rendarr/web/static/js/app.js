/* Shared client utilities for Rentarr Web UI */

window.Rendarr = (() => {
  const toastStack = () => {
    let el = document.getElementById("toast-stack");
    if (!el) {
      el = document.createElement("div");
      el.id = "toast-stack";
      el.className = "toast-stack";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      document.body.appendChild(el);
    }
    return el;
  };

  const TOAST_ICONS = {
    error: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`,
    warn: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`,
    info: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>`,
    ok: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>`,
  };

  function toast(message, kind = "ok") {
    const normalized =
      kind === "warning" ? "warn" : kind === "success" ? "ok" : (TOAST_ICONS[kind] ? kind : "ok");
    const node = document.createElement("div");
    node.className = `toast ${normalized}`;
    if (normalized === "error") {
      node.setAttribute("role", "alert");
    }

    const iconSpan = document.createElement("span");
    iconSpan.className = "toast-icon";
    iconSpan.setAttribute("aria-hidden", "true");
    iconSpan.innerHTML = TOAST_ICONS[normalized];

    const msgSpan = document.createElement("span");
    msgSpan.className = "toast-msg";
    msgSpan.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`;

    const timer = setTimeout(() => node.remove(), normalized === "error" ? 9000 : 4500);
    closeBtn.addEventListener("click", () => {
      clearTimeout(timer);
      node.remove();
    });

    node.appendChild(iconSpan);
    node.appendChild(msgSpan);
    node.appendChild(closeBtn);
    toastStack().appendChild(node);
  }

  let loadingDepth = 0;
  let activeLoadingCancel = null;

  function showLoading(message = "Loading...", { onCancel = null } = {}) {
    loadingDepth += 1;
    const overlay = document.getElementById("global-loading-overlay");
    const label = document.getElementById("global-loading-label");
    const cancelBtn = document.getElementById("global-loading-cancel");
    if (label) label.textContent = message;
    activeLoadingCancel = typeof onCancel === "function" ? onCancel : null;
    if (cancelBtn) {
      cancelBtn.hidden = !activeLoadingCancel;
      cancelBtn.onclick = activeLoadingCancel
        ? () => {
            const cb = activeLoadingCancel;
            loadingDepth = 0;
            hideLoading();
            cb();
          }
        : null;
    }
    if (overlay) overlay.hidden = false;
  }

  function hideLoading() {
    loadingDepth = Math.max(0, loadingDepth - 1);
    if (loadingDepth === 0) {
      const overlay = document.getElementById("global-loading-overlay");
      const cancelBtn = document.getElementById("global-loading-cancel");
      activeLoadingCancel = null;
      if (cancelBtn) {
        cancelBtn.hidden = true;
        cancelBtn.onclick = null;
      }
      if (overlay) overlay.hidden = true;
    }
  }

  async function withBusyButton(btn, busyLabel, taskFn) {
    if (!btn || btn.dataset.busy === "1") return null;
    const origHtml = btn.innerHTML;
    const controller = new AbortController();
    btn.dataset.busy = "1";
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
    btn.innerHTML = `<span class="spinner spinner-sm" aria-hidden="true"></span><span>${esc(busyLabel)}</span>`;
    let keepDisabled = false;
    try {
      const res = await taskFn({ signal: controller.signal, abort: () => controller.abort() });
      if (res && res.keepDisabled) keepDisabled = true;
      return res;
    } finally {
      btn.dataset.busy = "0";
      btn.removeAttribute("aria-busy");
      btn.innerHTML = origHtml;
      btn.disabled = keepDisabled;
    }
  }

  async function api(path, options = {}) {
    const cfg = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    let resp;
    try {
      resp = await fetch(path, cfg);
    } catch {
      throw new Error("Could not reach the Rendarr server. Check that it is still running.");
    }
    if (resp.status === 204) return null;
    const text = await resp.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text && resp.status >= 500
        ? { detail: `Server returned an unexpected response (${resp.status}).` }
        : { detail: text };
    }
    if (!resp.ok) {
      const msg = (data && (data.detail || data.message)) || `Request failed (${resp.status})`;
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  }

  function confirm({
    title = "Confirm Action",
    message = "Are you sure you want to continue?",
    confirmLabel = "Delete",
    danger = true,
    requireText = "",
    altLabel = "",
    altTitle = "",
    altValue = "alt",
  } = {}) {
    return new Promise((resolve) => {
      const dlg = document.getElementById("confirm-dialog");
      if (!dlg || typeof dlg.showModal !== "function") {
        if (requireText) {
          resolve(window.prompt(`${message}\n\nType ${requireText} to confirm:`) === requireText);
        } else {
          resolve(window.confirm(message));
        }
        return;
      }
      const titleEl = document.getElementById("confirm-title");
      const msgEl = document.getElementById("confirm-message");
      const okBtn = document.getElementById("confirm-ok-btn");
      const altBtn = document.getElementById("confirm-alt-btn");
      const cancelBtn = document.getElementById("confirm-cancel-btn");
      const closeBtn = document.getElementById("confirm-close-btn");
      const typeWrap = document.getElementById("confirm-type-wrap");
      const typeLabel = document.getElementById("confirm-type-label");
      const typeInput = document.getElementById("confirm-type-input");

      titleEl.textContent = title;
      msgEl.textContent = message;
      okBtn.textContent = confirmLabel;
      okBtn.className = `btn ${danger ? "btn-danger" : "btn-primary"}`;

      if (altBtn) {
        if (altLabel) {
          altBtn.textContent = altLabel;
          altBtn.title = altTitle || "";
          altBtn.hidden = false;
        } else {
          altBtn.hidden = true;
          altBtn.title = "";
        }
      }

      const syncConfirmGate = () => {
        if (!requireText) {
          okBtn.disabled = false;
          return;
        }
        okBtn.disabled = (typeInput?.value || "").trim() !== requireText;
      };

      if (typeWrap && typeInput && typeLabel) {
        if (requireText) {
          typeLabel.textContent = `Type ${requireText} to confirm`;
          typeInput.value = "";
          typeInput.placeholder = requireText;
          typeWrap.hidden = false;
          typeInput.addEventListener("input", syncConfirmGate);
        } else {
          typeWrap.hidden = true;
          typeInput.value = "";
        }
      }
      syncConfirmGate();

      const cleanup = (result) => {
        okBtn.removeEventListener("click", onOk);
        if (altBtn) altBtn.removeEventListener("click", onAlt);
        cancelBtn.removeEventListener("click", onCancel);
        closeBtn.removeEventListener("click", onCancel);
        dlg.removeEventListener("cancel", onDialogCancel);
        if (typeInput) typeInput.removeEventListener("input", syncConfirmGate);
        if (typeWrap) typeWrap.hidden = true;
        if (typeInput) typeInput.value = "";
        if (altBtn) {
          altBtn.hidden = true;
          altBtn.title = "";
        }
        okBtn.disabled = false;
        if (dlg.open) dlg.close();
        resolve(result);
      };

      const onOk = () => cleanup(true);
      const onAlt = () => cleanup(altValue);
      const onCancel = () => cleanup(false);
      const onDialogCancel = (e) => {
        e.preventDefault();
        cleanup(false);
      };

      okBtn.addEventListener("click", onOk);
      if (altBtn && altLabel) altBtn.addEventListener("click", onAlt);
      cancelBtn.addEventListener("click", onCancel);
      closeBtn.addEventListener("click", onCancel);
      dlg.addEventListener("cancel", onDialogCancel);
      dlg.showModal();
    });
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    let val = Number(bytes);
    while (val >= 1024 && i < units.length - 1) {
      val /= 1024;
      i += 1;
    }
    return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function formatSpeed(bytesPerSec) {
    if (!bytesPerSec || bytesPerSec <= 0) return "—";
    return `${formatBytes(bytesPerSec)}/s`;
  }

  function formatEta(seconds) {
    if (seconds === null || seconds === undefined || seconds < 0) return "—";
    if (seconds < 60) return `${seconds}s`;
    const m = Math.floor(seconds / 60);
    if (m < 60) return `${m}m`;
    const h = Math.floor(m / 60);
    return `${h}h ${m % 60}m`;
  }

  function parseUtcDate(isoString) {
    if (!isoString) return null;
    if (isoString instanceof Date) return Number.isNaN(isoString.getTime()) ? null : isoString;
    let raw = String(isoString).trim();
    if (!raw) return null;
    // Backend SQLite/FastAPI timestamps are UTC ISO strings without a trailing Z / offset.
    if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(raw)) {
      raw = raw.replace(" ", "T") + "Z";
    }
    const parsed = new Date(raw);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }

  function formatDateTime(isoString) {
    const d = parseUtcDate(isoString);
    return d ? d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : (isoString ? String(isoString) : "—");
  }

  function relativeTime(isoString) {
    if (!isoString) return "Never";
    const parsed = parseUtcDate(isoString);
    if (!parsed) return String(isoString);
    const diffSec = Math.round((Date.now() - parsed.getTime()) / 1000);
    if (Math.abs(diffSec) < 45) return "Just now";
    const diffMin = Math.round(diffSec / 60);
    if (Math.abs(diffMin) < 60) return diffMin > 0 ? `${diffMin}m ago` : `in ${-diffMin}m`;
    const diffHr = Math.round(diffMin / 60);
    if (Math.abs(diffHr) < 24) return diffHr > 0 ? `${diffHr}h ago` : `in ${-diffHr}h`;
    const diffDay = Math.round(diffHr / 24);
    if (Math.abs(diffDay) < 14) return diffDay > 0 ? `${diffDay}d ago` : `in ${-diffDay}d`;
    return parsed.toLocaleDateString();
  }

  function esc(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function safeHttpUrl(url) {
    const val = String(url || "").trim();
    return /^https?:\/\//i.test(val) ? val : "";
  }

  function releaseTitleHtml(release) {
    const title = esc(release?.title || "");
    const href = safeHttpUrl(release?.info_url);
    if (!href) return title;
    return `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="inline-link" title="Open torrent page">${title} <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="vertical-align:-1px"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg></a>`;
  }

  const REL_DANGEROUS_EXT_RE = /\.(?:exe|msi|bat|cmd|scr|vbs|vbe|ps1|psm1|wsf|wsh|lnk|apk|xapk|aab|ipa|dmg|pkg|deb|rpm|appimage|pif|hta|jar|dll|elf|reg)\b/i;
  const REL_UNRELATED_EXT_RE = /\.(exe|msi|msp|msu|bat|cmd|sh|bash|zsh|csh|ksh|fish|scr|vbs|vbe|ps1|psm1|psd1|lnk|apk|xapk|apks|aab|ipa|dmg|pkg|deb|rpm|appimage|run|bin|com|pif|hta|jar|war|ear|dll|sys|drv|ocx|cpl|reg|inf|py|pyc|pl|rb|php|js|jse|wsf|wsh|elf|so|dylib|app|gadget|cab|pdf|epub|mobi|azw|azw3|fb2|djvu|cbr|cbz|doc|docx|xls|xlsx|ppt|pptx|odt|ods|odp|rtf|txt|md|csv|html|htm|mhtml|chm|mp3|flac|wav|aiff|alac|aac|ogg|oga|m4a|opus|wma|mid|midi|jpg|jpeg|png|gif|bmp|webp|tiff|tif|psd|ai|eps|svg|ico|nsp|xci|nsz|xcz|vpk|cia|3ds|nds|gba|gbc|gb|nes|snes|smc|sfc|n64|z64|cso|pbp|wad|rom|img|vhd|vhdx|vmdk|ova|ovf|torrent|nzb)(?=$|[\s\]\)"'])/i;
  const REL_BIDI_RE = /[\u202a-\u202e\u2066-\u2069]/;
  const REL_KNOWN_EXT_RE = /\.(mkv|mp4|avi|m4v|mov|wmv|ts|webm|mpg|mpeg|flv|vob|iso|zip|rar|7z|srt|ass|ssa|vtt)(?=$|[\s\]\)"'])/i;
  const REL_QUALITY_ORDER = {
    "2160p": 400,
    "4k": 400,
    "uhd": 400,
    "1080p": 300,
    "1080i": 295,
    "720p": 200,
    "480p": 100,
    "576p": 100,
    "sd": 50,
    "unknown": 0,
  };
  const REL_SOURCE_ORDER = {
    "remux": 45,
    "bluray": 35,
    "webdl": 30,
    "web-dl": 30,
    "webrip": 20,
    "hdtv": 10,
    "hdts": 5,
    "cam": -35,
  };

  function isUnrelatedRelease(release) {
    const title = String(release?.title || "");
    if (REL_UNRELATED_EXT_RE.test(title) || REL_DANGEROUS_EXT_RE.test(title) || REL_BIDI_RE.test(title)) {
      return true;
    }
    const reasons = Array.isArray(release?.rejection_reasons) ? release.rejection_reasons : [];
    return reasons.some((reason) => /executable|malware/i.test(String(reason)));
  }

  function extractReleaseExtension(title) {
    const text = String(title || "").trim();
    const mediaMatch = text.match(REL_KNOWN_EXT_RE);
    if (mediaMatch) return `.${mediaMatch[1].toLowerCase()}`;
    const unrelatedMatch = text.match(REL_UNRELATED_EXT_RE);
    if (unrelatedMatch) return `.${unrelatedMatch[1].toLowerCase()}`;
    const dangerMatch = text.match(REL_DANGEROUS_EXT_RE);
    if (dangerMatch) return dangerMatch[0].toLowerCase();
    return "";
  }

  function getReleaseQualityValue(release) {
    const resKey = String(release?.resolution || release?.quality || "Unknown").toLowerCase();
    const base = REL_QUALITY_ORDER[resKey] ?? 0;
    const srcKey = String(release?.source || "").toLowerCase();
    const bonus = REL_SOURCE_ORDER[srcKey] ?? 0;
    return base + bonus;
  }

  function renderReleasesExplorer(container, options = {}) {
    if (!container) return;
    const releases = Array.isArray(options.releases) ? options.releases : [];
    if (!releases.length) {
      container.innerHTML = emptyState(options.emptyState || {
        title: "No releases found",
        description: `Check that at least one enabled indexer matches in <a href="/indexers" class="inline-link">Indexers</a>.`,
      });
      return;
    }

    const onGrab = typeof options.onGrab === "function" ? options.onGrab : null;
    const grabbedKeys = new Set();
    const releaseKey = (r) => `${r.guid || ""}|${r.download_url || ""}|${r.title || ""}`;

    const extCounts = new Map();
    const qualCounts = new Map();
    const idxCounts = new Map();
    for (const r of releases) {
      const extKey = extractReleaseExtension(r.title) || "__none__";
      extCounts.set(extKey, (extCounts.get(extKey) || 0) + 1);
      const qKey = String(r.resolution || r.quality || "Unknown");
      qualCounts.set(qKey, (qualCounts.get(qKey) || 0) + 1);
      const ixName = String(r.indexer_name || "").trim();
      if (ixName) idxCounts.set(ixName, (idxCounts.get(ixName) || 0) + 1);
    }

    const extEntries = Array.from(extCounts.entries()).sort((a, b) => {
      if (a[0] === "__none__") return 1;
      if (b[0] === "__none__") return -1;
      return a[0].localeCompare(b[0]);
    });
    const qualEntries = Array.from(qualCounts.entries()).sort(
      (a, b) => (REL_QUALITY_ORDER[b[0].toLowerCase()] ?? 0) - (REL_QUALITY_ORDER[a[0].toLowerCase()] ?? 0)
    );

    const buildIndexerList = (configured) => {
      const names = new Set(idxCounts.keys());
      if (Array.isArray(configured)) {
        for (const ix of configured) {
          const name = String(ix?.name || "").trim();
          if (name) names.add(name);
        }
      }
      return Array.from(names).sort((a, b) => a.localeCompare(b));
    };

    const seedPresets = [1, 5, 10, 25, 50, 100];
    const sizePresets = [
      { id: "lt500m", label: "< 500 MB" },
      { id: "500m_2g", label: "500 MB – 2 GB" },
      { id: "2g_5g", label: "2 – 5 GB" },
      { id: "5g_15g", label: "5 – 15 GB" },
      { id: "gt15g", label: "15+ GB" },
    ];

    const state = {
      query: "",
      exts: new Set(),
      qualities: new Set(),
      acceptedOnly: false,
      indexers: new Set(),
      seedPreset: null,
      seedCustomEnabled: false,
      seedCustomVal: "",
      sizeRanges: new Set(),
      sizeCustomEnabled: false,
      sizeCustomMin: "",
      sizeCustomMax: "",
      sizeCustomUnit: "GB",
      hideUnrelated: true,
      sortCol: "score",
      sortDir: "desc",
      filtersOpen: false,
    };

    const sizeMatchesPreset = (bytes, range) => {
      const b = Number(bytes || 0);
      const mb = b / (1024 * 1024);
      const gb = b / (1024 * 1024 * 1024);
      if (range === "lt500m") return b > 0 && mb < 500;
      if (range === "500m_2g") return mb >= 500 && gb < 2;
      if (range === "2g_5g") return gb >= 2 && gb < 5;
      if (range === "5g_15g") return gb >= 5 && gb < 15;
      if (range === "gt15g") return gb >= 15;
      return true;
    };

    const sizeMatchesCustom = (bytes) => {
      const mult = state.sizeCustomUnit === "MB" ? 1024 * 1024 : 1024 * 1024 * 1024;
      const minNum = state.sizeCustomMin !== "" ? Number(state.sizeCustomMin) : NaN;
      const maxNum = state.sizeCustomMax !== "" ? Number(state.sizeCustomMax) : NaN;
      const hasMin = Number.isFinite(minNum) && minNum >= 0;
      const hasMax = Number.isFinite(maxNum) && maxNum >= 0;
      if (!hasMin && !hasMax) return true;
      const b = Number(bytes || 0);
      if (hasMin && b < minNum * mult) return false;
      if (hasMax && b > maxNum * mult) return false;
      return true;
    };

    container.innerHTML = `
      <div class="rel-explorer">
        <div class="rel-search-row">
          <div class="rel-search-input-wrap">
            <input type="search" class="input" data-rel-search aria-label="Search within releases" placeholder="${esc(options.searchPlaceholder || "Filter releases by title, codec, group, or extension...")}">
          </div>
          <div class="rel-count-meta">
            <span data-rel-count></span>
            <button type="button" class="rel-exe-pill" data-rel-show-unrelated hidden title="Unrelated non-video extensions are hidden automatically. Click to show them."></button>
            <button type="button" class="btn btn-secondary btn-sm" data-rel-toggle-sidebar aria-expanded="false">Filters</button>
          </div>
        </div>
        <div class="rel-body-layout filters-collapsed" data-rel-layout>
          <aside class="rel-filters-sidebar" aria-label="Release filters">
            <div class="rel-sidebar-head">
              <span>Filters</span>
              <button type="button" class="btn btn-ghost btn-sm" data-rel-reset hidden>Reset</button>
            </div>

            <details class="rel-filter-group" open>
              <summary>File Extension</summary>
              <div class="rel-check-list">
                <label class="rel-check-item" title="Automatically hide unrelated extensions (.exe, .apk, .bat, .sh, scripts, docs, audio, images) unless unchecked">
                  <input type="checkbox" data-rel-hide-unrelated checked>
                  <span class="rel-check-label">Hide unrelated</span>
                </label>
                ${extEntries
                  .map(
                    ([ext, cnt]) => `
                  <label class="rel-check-item">
                    <input type="checkbox" data-rel-ext="${esc(ext)}">
                    <span class="rel-check-label">${ext === "__none__" ? "Folder / No Ext" : esc(ext)}</span>
                    <span class="rel-check-count">${cnt}</span>
                  </label>`
                  )
                  .join("")}
              </div>
            </details>

            <details class="rel-filter-group" open>
              <summary>Indexers</summary>
              <div class="rel-check-list" data-rel-indexer-list></div>
            </details>

            <details class="rel-filter-group" open>
              <summary>Quality</summary>
              <div class="rel-check-list">
                <label class="rel-check-item">
                  <input type="checkbox" data-rel-accepted-only>
                  <span class="rel-check-label">Accepted Only</span>
                </label>
                ${qualEntries
                  .map(
                    ([q, cnt]) => `
                  <label class="rel-check-item">
                    <input type="checkbox" data-rel-quality="${esc(q)}">
                    <span class="rel-check-label">${esc(q)}</span>
                    <span class="rel-check-count">${cnt}</span>
                  </label>`
                  )
                  .join("")}
              </div>
            </details>

            <details class="rel-filter-group" open>
              <summary>Min Seeds</summary>
              <div class="rel-check-list">
                ${seedPresets
                  .map(
                    (n) => `
                  <label class="rel-check-item">
                    <input type="checkbox" data-rel-seed-preset="${n}">
                    <span class="rel-check-label">${n}+ seeds</span>
                  </label>`
                  )
                  .join("")}
                <div class="rel-check-item-inline">
                  <label class="rel-check-item">
                    <input type="checkbox" data-rel-seed-custom>
                    <span class="rel-check-label">Custom</span>
                  </label>
                  <input type="number" min="0" step="1" class="input rel-custom-num rel-seed-num" data-rel-seed-custom-val aria-label="Custom minimum seeders" placeholder="Min #">
                </div>
              </div>
            </details>

            <details class="rel-filter-group" open>
              <summary>Size</summary>
              <div class="rel-check-list">
                ${sizePresets
                  .map(
                    (sp) => `
                  <label class="rel-check-item">
                    <input type="checkbox" data-rel-size-preset="${sp.id}">
                    <span class="rel-check-label">${sp.label}</span>
                  </label>`
                  )
                  .join("")}
                <label class="rel-check-item">
                  <input type="checkbox" data-rel-size-custom>
                  <span class="rel-check-label">Custom</span>
                </label>
                <div class="rel-size-custom-grid">
                  <input type="number" min="0" step="any" class="input rel-custom-num" data-rel-size-min aria-label="Custom minimum size" placeholder="Min">
                  <span class="rel-size-sep" aria-hidden="true">–</span>
                  <input type="number" min="0" step="any" class="input rel-custom-num" data-rel-size-max aria-label="Custom maximum size" placeholder="Max">
                  <button type="button" class="btn btn-secondary rel-unit-btn" data-rel-size-unit title="Toggle MB / GB">GB</button>
                </div>
              </div>
            </details>
          </aside>

          <div class="rel-table-pane">
            <div class="table-wrap">
              <table class="releases-table">
                <thead>
                  <tr>
                    <th class="rel-sortable" data-col="title" aria-sort="none"><button type="button" class="rel-sort-btn" data-rel-sort="title">Release <span class="rel-sort-ind" aria-hidden="true"></span></button></th>
                    <th class="rel-sortable" data-col="indexer" aria-sort="none"><button type="button" class="rel-sort-btn" data-rel-sort="indexer">Indexer <span class="rel-sort-ind" aria-hidden="true"></span></button></th>
                    <th class="rel-sortable" data-col="quality" aria-sort="none"><button type="button" class="rel-sort-btn" data-rel-sort="quality">Quality <span class="rel-sort-ind" aria-hidden="true"></span></button></th>
                    <th class="rel-sortable" data-col="seeders" aria-sort="none"><button type="button" class="rel-sort-btn" data-rel-sort="seeders">Seeds <span class="rel-sort-ind" aria-hidden="true"></span></button></th>
                    <th class="rel-sortable" data-col="size" aria-sort="none"><button type="button" class="rel-sort-btn" data-rel-sort="size">Size <span class="rel-sort-ind" aria-hidden="true"></span></button></th>
                    <th class="rel-sortable" data-col="score" aria-sort="descending"><button type="button" class="rel-sort-btn active" data-rel-sort="score">Score <span class="rel-sort-ind" aria-hidden="true">▼</span></button></th>
                    <th></th>
                  </tr>
                </thead>
                <tbody data-rel-tbody></tbody>
              </table>
            </div>
          </div>
        </div>
      </div>`;

    const layoutEl = container.querySelector("[data-rel-layout]");
    const toggleSidebarBtn = container.querySelector("[data-rel-toggle-sidebar]");
    const searchEl = container.querySelector("[data-rel-search]");
    const hideUnrelatedEl = container.querySelector("[data-rel-hide-unrelated]");
    const showUnrelatedPillEl = container.querySelector("[data-rel-show-unrelated]");
    const resetEl = container.querySelector("[data-rel-reset]");
    const countEl = container.querySelector("[data-rel-count]");
    const tbody = container.querySelector("[data-rel-tbody]");
    const indexerListEl = container.querySelector("[data-rel-indexer-list]");
    const acceptedOnlyEl = container.querySelector("[data-rel-accepted-only]");
    const seedCustomChkEl = container.querySelector("[data-rel-seed-custom]");
    const seedCustomValEl = container.querySelector("[data-rel-seed-custom-val]");
    const sizeCustomChkEl = container.querySelector("[data-rel-size-custom]");
    const sizeMinEl = container.querySelector("[data-rel-size-min]");
    const sizeMaxEl = container.querySelector("[data-rel-size-max]");
    const sizeUnitBtn = container.querySelector("[data-rel-size-unit]");

    const renderIndexerCheckboxes = (configured) => {
      if (!indexerListEl) return;
      const names = buildIndexerList(configured);
      if (!names.length) {
        indexerListEl.innerHTML = '<span class="dim" style="font-size:11.5px">No indexers configured</span>';
        return;
      }
      indexerListEl.innerHTML = names
        .map((name) => {
          const cnt = idxCounts.get(name) || 0;
          const checked = state.indexers.has(name) ? "checked" : "";
          return `
            <label class="rel-check-item">
              <input type="checkbox" data-rel-indexer="${esc(name)}" ${checked}>
              <span class="rel-check-label" title="${esc(name)}">${esc(name)}</span>
              <span class="rel-check-count">${cnt}</span>
            </label>`;
        })
        .join("");

      indexerListEl.querySelectorAll("[data-rel-indexer]").forEach((cb) => {
        cb.addEventListener("change", () => {
          const val = cb.dataset.relIndexer;
          if (cb.checked) state.indexers.add(val);
          else state.indexers.delete(val);
          updateTable();
        });
      });
    };

    const getMinSeeders = () => {
      if (state.seedCustomEnabled) {
        const n = Number(state.seedCustomVal);
        return Number.isFinite(n) && n >= 0 && state.seedCustomVal !== "" ? n : 0;
      }
      return state.seedPreset || 0;
    };

    const activeFilterCount = () => {
      let c = 0;
      if (state.query.trim()) c++;
      if (!state.hideUnrelated) c++;
      c += state.exts.size;
      c += state.qualities.size;
      if (state.acceptedOnly) c++;
      c += state.indexers.size;
      if (state.seedPreset !== null || state.seedCustomEnabled) c++;
      c += state.sizeRanges.size;
      if (state.sizeCustomEnabled) c++;
      return c;
    };

    const updateTable = () => {
      const qLower = state.query.trim().toLowerCase();
      const minSeeds = getMinSeeders();
      const hasSizeFilter = state.sizeRanges.size > 0 || state.sizeCustomEnabled;
      let hiddenUnrelatedCount = 0;

      const filtered = releases.filter((r) => {
        const isUnrelated = isUnrelatedRelease(r);
        if (state.hideUnrelated && isUnrelated) {
          hiddenUnrelatedCount++;
          return false;
        }
        const ext = extractReleaseExtension(r.title) || "__none__";
        if (state.exts.size > 0 && !state.exts.has(ext)) return false;
        if (state.acceptedOnly && !r.accepted) return false;
        const qual = String(r.resolution || r.quality || "Unknown");
        if (state.qualities.size > 0 && !state.qualities.has(qual)) return false;
        if (state.indexers.size > 0 && !state.indexers.has(String(r.indexer_name || ""))) return false;
        if (minSeeds > 0 && Number(r.seeders || 0) < minSeeds) return false;

        if (hasSizeFilter) {
          let matchesAnySize = false;
          for (const preset of state.sizeRanges) {
            if (sizeMatchesPreset(r.size_bytes, preset)) {
              matchesAnySize = true;
              break;
            }
          }
          if (!matchesAnySize && state.sizeCustomEnabled && sizeMatchesCustom(r.size_bytes)) {
            matchesAnySize = true;
          }
          if (!matchesAnySize) return false;
        }

        if (qLower) {
          const haystack = [
            r.title,
            r.indexer_name,
            r.quality,
            r.resolution,
            r.source,
            r.codec,
            r.release_group,
            ext === "__none__" ? "" : ext,
          ]
            .filter(Boolean)
            .join(" ")
            .toLowerCase();
          if (!haystack.includes(qLower)) return false;
        }
        return true;
      });

      const dirMult = state.sortDir === "asc" ? 1 : -1;
      const sorted = [...filtered].sort((a, b) => {
        let cmp = 0;
        switch (state.sortCol) {
          case "title":
            cmp = String(a.title || "").localeCompare(String(b.title || ""));
            break;
          case "indexer":
            cmp = String(a.indexer_name || "").localeCompare(String(b.indexer_name || ""));
            break;
          case "quality":
            cmp = getReleaseQualityValue(a) - getReleaseQualityValue(b);
            break;
          case "seeders":
            cmp = Number(a.seeders || 0) - Number(b.seeders || 0);
            break;
          case "size":
            cmp = Number(a.size_bytes || 0) - Number(b.size_bytes || 0);
            break;
          case "score":
          default:
            cmp = Number(a.score || 0) - Number(b.score || 0);
            break;
        }
        if (cmp !== 0) return cmp * dirMult;
        return (Number(b.score || 0) - Number(a.score || 0)) || (Number(b.seeders || 0) - Number(a.seeders || 0));
      });

      countEl.textContent =
        filtered.length === releases.length
          ? `${releases.length} release(s)`
          : `${filtered.length} of ${releases.length} release(s)`;

      if (state.hideUnrelated && hiddenUnrelatedCount > 0) {
        showUnrelatedPillEl.hidden = false;
        showUnrelatedPillEl.textContent = `${hiddenUnrelatedCount} unrelated hidden · Show`;
      } else {
        showUnrelatedPillEl.hidden = true;
      }

      const fCount = activeFilterCount();
      resetEl.hidden = fCount === 0;
      toggleSidebarBtn.textContent = fCount > 0 ? `Filters (${fCount})` : "Filters";

      container.querySelectorAll("th.rel-sortable").forEach((th) => {
        const col = th.dataset.col;
        const btn = th.querySelector("[data-rel-sort]");
        const ind = th.querySelector(".rel-sort-ind");
        const isActive = col === state.sortCol;
        th.setAttribute("aria-sort", isActive ? (state.sortDir === "asc" ? "ascending" : "descending") : "none");
        if (btn) btn.classList.toggle("active", isActive);
        if (ind) ind.textContent = isActive ? (state.sortDir === "asc" ? "▲" : "▼") : "↕";
      });

      if (!sorted.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:24px">No releases match the active filters.${
          hiddenUnrelatedCount > 0 ? ` (${hiddenUnrelatedCount} unrelated release(s) hidden)` : ""
        }</td></tr>`;
        return;
      }

      tbody.innerHTML = sorted
        .map((r, idx) => {
          const isUnrelated = isUnrelatedRelease(r);
          const reasons = Array.isArray(r.rejection_reasons) ? r.rejection_reasons : [];
          const scoreTitle = reasons.length ? reasons.join("; ") : "Matches quality profile";
          const scoreBadgeCls = isUnrelated ? "badge-danger" : r.accepted ? "badge-ok" : "badge-neutral";
          const grabbed = grabbedKeys.has(releaseKey(r));
          const ext = extractReleaseExtension(r.title);
          const extTag = ext ? ext.slice(1).toUpperCase() : "UNRELATED";
          const unrelatedBadge = isUnrelated ? `<span class="badge badge-danger rel-ext-tag">${esc(extTag)}</span>` : "";

          return `
            <tr>
              <td class="mono release-title-cell">${releaseTitleHtml(r)}${unrelatedBadge}</td>
              <td class="muted" data-label="Indexer">${esc(r.indexer_name)}</td>
              <td data-label="Quality"><span class="badge ${r.accepted ? "badge-ok" : "badge-warn"}">${esc(r.quality)}</span></td>
              <td class="tabular" data-label="Seeds">${Number(r.seeders || 0)}</td>
              <td class="tabular muted" data-label="Size">${formatBytes(r.size_bytes)}</td>
              <td class="tabular rel-score-cell" data-label="Score"><span class="badge ${scoreBadgeCls}" title="${esc(scoreTitle)}">${Number(r.score || 0)}</span></td>
              <td class="release-actions-cell"><button type="button" class="btn btn-primary btn-sm" data-rel-grab="${idx}" ${grabbed ? "disabled" : ""}>${grabbed ? "Queued" : "Grab"}</button></td>
            </tr>`;
        })
        .join("");

      tbody.querySelectorAll("[data-rel-grab]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const rel = sorted[Number(btn.dataset.relGrab)];
          if (!rel || !onGrab) return;
          const result = await onGrab(rel, btn);
          if (result && result.queued) {
            grabbedKeys.add(releaseKey(rel));
          }
        });
      });
    };

    renderIndexerCheckboxes(options.allIndexers);
    if (!Array.isArray(options.allIndexers)) {
      api("/api/indexers")
        .then((list) => {
          if (container.isConnected) renderIndexerCheckboxes(list);
        })
        .catch(() => {});
    }

    toggleSidebarBtn.addEventListener("click", () => {
      state.filtersOpen = !state.filtersOpen;
      layoutEl.classList.toggle("filters-collapsed", !state.filtersOpen);
      toggleSidebarBtn.setAttribute("aria-expanded", String(state.filtersOpen));
    });

    searchEl.addEventListener("input", () => {
      state.query = searchEl.value;
      updateTable();
    });

    hideUnrelatedEl.addEventListener("change", () => {
      state.hideUnrelated = hideUnrelatedEl.checked;
      updateTable();
    });

    showUnrelatedPillEl.addEventListener("click", () => {
      state.hideUnrelated = false;
      hideUnrelatedEl.checked = false;
      updateTable();
    });

    container.querySelectorAll("[data-rel-ext]").forEach((cb) => {
      cb.addEventListener("change", () => {
        const val = cb.dataset.relExt;
        if (cb.checked) {
          state.exts.add(val);
          if (
            val !== "__none__"
            && (REL_UNRELATED_EXT_RE.test(`file${val}`) || REL_DANGEROUS_EXT_RE.test(`file${val}`))
          ) {
            state.hideUnrelated = false;
            hideUnrelatedEl.checked = false;
          }
        } else {
          state.exts.delete(val);
        }
        updateTable();
      });
    });

    acceptedOnlyEl.addEventListener("change", () => {
      state.acceptedOnly = acceptedOnlyEl.checked;
      updateTable();
    });

    container.querySelectorAll("[data-rel-quality]").forEach((cb) => {
      cb.addEventListener("change", () => {
        const val = cb.dataset.relQuality;
        if (cb.checked) state.qualities.add(val);
        else state.qualities.delete(val);
        updateTable();
      });
    });

    const syncSeedCheckboxes = () => {
      container.querySelectorAll("[data-rel-seed-preset]").forEach((cb) => {
        cb.checked = !state.seedCustomEnabled && Number(cb.dataset.relSeedPreset) === state.seedPreset;
      });
      seedCustomChkEl.checked = state.seedCustomEnabled;
    };

    container.querySelectorAll("[data-rel-seed-preset]").forEach((cb) => {
      cb.addEventListener("change", () => {
        const n = Number(cb.dataset.relSeedPreset);
        state.seedCustomEnabled = false;
        state.seedPreset = cb.checked ? n : null;
        syncSeedCheckboxes();
        updateTable();
      });
    });

    seedCustomChkEl.addEventListener("change", () => {
      state.seedCustomEnabled = seedCustomChkEl.checked;
      if (state.seedCustomEnabled) {
        state.seedPreset = null;
        seedCustomValEl.focus();
      }
      syncSeedCheckboxes();
      updateTable();
    });

    seedCustomValEl.addEventListener("input", () => {
      state.seedCustomVal = seedCustomValEl.value;
      if (state.seedCustomVal !== "") {
        state.seedCustomEnabled = true;
        state.seedPreset = null;
      } else {
        state.seedCustomEnabled = false;
      }
      syncSeedCheckboxes();
      updateTable();
    });

    container.querySelectorAll("[data-rel-size-preset]").forEach((cb) => {
      cb.addEventListener("change", () => {
        const id = cb.dataset.relSizePreset;
        if (cb.checked) state.sizeRanges.add(id);
        else state.sizeRanges.delete(id);
        updateTable();
      });
    });

    sizeCustomChkEl.addEventListener("change", () => {
      state.sizeCustomEnabled = sizeCustomChkEl.checked;
      if (state.sizeCustomEnabled && sizeMinEl.value === "" && sizeMaxEl.value === "") {
        sizeMinEl.focus();
      }
      updateTable();
    });

    const onCustomSizeInput = () => {
      state.sizeCustomMin = sizeMinEl.value;
      state.sizeCustomMax = sizeMaxEl.value;
      state.sizeCustomEnabled = state.sizeCustomMin !== "" || state.sizeCustomMax !== "";
      sizeCustomChkEl.checked = state.sizeCustomEnabled;
      updateTable();
    };
    sizeMinEl.addEventListener("input", onCustomSizeInput);
    sizeMaxEl.addEventListener("input", onCustomSizeInput);

    sizeUnitBtn.addEventListener("click", () => {
      state.sizeCustomUnit = state.sizeCustomUnit === "GB" ? "MB" : "GB";
      sizeUnitBtn.textContent = state.sizeCustomUnit;
      if (state.sizeCustomEnabled) updateTable();
    });

    resetEl.addEventListener("click", () => {
      state.query = "";
      state.exts.clear();
      state.qualities.clear();
      state.acceptedOnly = false;
      state.indexers.clear();
      state.seedPreset = null;
      state.seedCustomEnabled = false;
      state.seedCustomVal = "";
      state.sizeRanges.clear();
      state.sizeCustomEnabled = false;
      state.sizeCustomMin = "";
      state.sizeCustomMax = "";
      state.sizeCustomUnit = "GB";
      state.hideUnrelated = true;

      searchEl.value = "";
      hideUnrelatedEl.checked = true;
      acceptedOnlyEl.checked = false;
      seedCustomChkEl.checked = false;
      seedCustomValEl.value = "";
      sizeCustomChkEl.checked = false;
      sizeMinEl.value = "";
      sizeMaxEl.value = "";
      sizeUnitBtn.textContent = "GB";
      container.querySelectorAll(
        "[data-rel-ext], [data-rel-quality], [data-rel-indexer], [data-rel-seed-preset], [data-rel-size-preset]"
      ).forEach((cb) => {
        cb.checked = false;
      });
      updateTable();
    });

    container.querySelectorAll("[data-rel-sort]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const col = btn.dataset.relSort;
        if (state.sortCol === col) {
          state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
        } else {
          state.sortCol = col;
          state.sortDir = col === "title" || col === "indexer" ? "asc" : "desc";
        }
        updateTable();
      });
    });

    updateTable();
  }

  function statusBadge(status) {
    const map = {
      available: "badge-ok",
      imported: "badge-ok",
      completed: "badge-ok",
      approved: "badge-info",
      processing: "badge-info",
      downloading: "badge-live",
      queued: "badge-neutral",
      paused: "badge-warn",
      pending: "badge-warn",
      declined: "badge-danger",
      failed: "badge-danger",
    };
    const cls = map[(status || "").toLowerCase()] || "badge-neutral";
    return `<span class="badge ${cls}">${esc(status)}</span>`;
  }

  function starIcon(size = 12) {
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>`;
  }

  function emptyState({ title, description, actionHtml = "", iconSvg = "", headingTag = "h2" }) {
    const tag = headingTag === "h3" ? "h3" : "h2";
    const icon = iconSvg || `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true"><circle cx="12" cy="12" r="9"/><line x1="9" y1="10" x2="15" y2="10"/><line x1="9" y1="14" x2="13" y2="14"/></svg>`;
    return `
      <div class="empty-state">
        <div class="empty-state-icon" aria-hidden="true">${icon}</div>
        <${tag}>${esc(title)}</${tag}>
        <p>${description}</p>
        ${actionHtml}
      </div>
    `;
  }

  const THEMES = ["dark", "light", "classic-windows", "midnight", "nord", "dracula", "forest"];

  function applyTheme(theme) {
    const next = THEMES.includes(theme) ? theme : "dark";
    document.documentElement.dataset.theme = next;
    const isLightLike = next === "light" || next === "classic-windows";
    try {
      localStorage.setItem("rentarr-theme", next);
      if (!isLightLike) {
        localStorage.setItem("rentarr-last-dark-theme", next);
      }
    } catch {}
    const sun = document.getElementById("theme-icon-sun");
    const moon = document.getElementById("theme-icon-moon");
    if (sun && moon) {
      sun.hidden = isLightLike;
      moon.hidden = !isLightLike;
    }
    const toggleBtn = document.getElementById("theme-toggle-btn");
    if (toggleBtn) {
      const nextLabel = isLightLike ? "Switch to dark theme" : "Switch to Archival Paper theme";
      toggleBtn.setAttribute("aria-label", nextLabel);
      toggleBtn.setAttribute("title", nextLabel);
    }
    window.dispatchEvent(new CustomEvent("rentarr:theme-change", { detail: { theme: next } }));
  }

  let themeTransitionTimer = null;

  function switchThemeWithAnimation(nextTheme, triggerEl = null) {
    const root = document.documentElement;
    const reduced = typeof window.matchMedia === "function"
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (triggerEl) {
      triggerEl.classList.remove("is-switching");
      void triggerEl.offsetWidth;
      triggerEl.classList.add("is-switching");
      setTimeout(() => triggerEl.classList.remove("is-switching"), 460);
    }

    if (reduced) {
      applyTheme(nextTheme);
      return;
    }

    if (triggerEl && typeof triggerEl.getBoundingClientRect === "function") {
      const rect = triggerEl.getBoundingClientRect();
      root.style.setProperty("--theme-toggle-x", `${Math.round(rect.left + rect.width / 2)}px`);
      root.style.setProperty("--theme-toggle-y", `${Math.round(rect.top + rect.height / 2)}px`);
    } else {
      root.style.removeProperty("--theme-toggle-x");
      root.style.removeProperty("--theme-toggle-y");
    }

    if (typeof document.startViewTransition === "function") {
      root.classList.add("theme-view-transition");
      const vt = document.startViewTransition(() => {
        applyTheme(nextTheme);
      });
      vt.finished.finally(() => {
        root.classList.remove("theme-view-transition");
      });
      return;
    }

    root.classList.add("theme-transitioning");
    clearTimeout(themeTransitionTimer);
    applyTheme(nextTheme);
    themeTransitionTimer = setTimeout(() => {
      root.classList.remove("theme-transitioning");
    }, 400);
  }

  function initTheme() {
    const raw = document.documentElement.dataset.theme || "dark";
    const current = THEMES.includes(raw) ? raw : "dark";
    applyTheme(current);
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.addEventListener("click", () => {
        const cur = document.documentElement.dataset.theme;
        const isLightLike = cur === "light" || cur === "classic-windows";
        let targetDark = "dark";
        try {
          const savedDark = localStorage.getItem("rentarr-last-dark-theme");
          if (savedDark && savedDark !== "light" && savedDark !== "classic-windows" && THEMES.includes(savedDark)) {
            targetDark = savedDark;
          }
        } catch {}
        switchThemeWithAnimation(isLightLike ? targetDark : "light", btn);
      });
    }
    document.addEventListener("click", (e) => {
      const themeBtn = e.target.closest("[data-set-theme]");
      if (themeBtn) {
        applyTheme(themeBtn.dataset.setTheme);
      }
      document.querySelectorAll("details.toolbar-more[open], details.inline-actions-more[open]").forEach((d) => {
        if (!d.contains(e.target)) d.open = false;
      });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.querySelectorAll("details.toolbar-more[open], details.inline-actions-more[open]").forEach((d) => {
          d.open = false;
        });
      }
    });
  }

  function initTabGroup(groupEl) {
    if (!groupEl || groupEl.dataset.tabsInit === "1") return;
    groupEl.dataset.tabsInit = "1";
    const groupRole = groupEl.getAttribute("role");
    const itemRole = groupRole === "radiogroup" ? "radio" : "tab";
    const stateAttr = itemRole === "radio" ? "aria-checked" : "aria-selected";

    const syncItems = () => {
      const items = Array.from(groupEl.querySelectorAll("button"));
      const hasActive = items.some((b) => b.classList.contains("active"));
      const groupControls = groupEl.dataset.controls || "";
      items.forEach((btn, idx) => {
        btn.setAttribute("role", itemRole);
        const controls = btn.dataset.controls || groupControls;
        if (controls && itemRole === "tab") {
          btn.setAttribute("aria-controls", controls);
        }
        const isActive = btn.classList.contains("active");
        btn.setAttribute(stateAttr, isActive ? "true" : "false");
        btn.setAttribute("tabindex", (isActive || (!hasActive && idx === 0)) ? "0" : "-1");
      });
    };
    syncItems();

    const obs = new MutationObserver(syncItems);
    obs.observe(groupEl, { attributes: true, attributeFilter: ["class"], subtree: true });

    groupEl.addEventListener("keydown", (e) => {
      const items = Array.from(groupEl.querySelectorAll("button")).filter(b => !b.disabled);
      const idx = items.indexOf(document.activeElement);
      if (idx < 0) return;
      let nextIdx = -1;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") {
        nextIdx = (idx + 1) % items.length;
      } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
        nextIdx = (idx - 1 + items.length) % items.length;
      } else if (e.key === "Home") {
        nextIdx = 0;
      } else if (e.key === "End") {
        nextIdx = items.length - 1;
      }
      if (nextIdx >= 0) {
        e.preventDefault();
        items[nextIdx].focus();
        items[nextIdx].click();
      }
    });
  }

  function initAllTabGroups() {
    document.querySelectorAll('[role="tablist"], [role="radiogroup"]').forEach(initTabGroup);
  }

  function isInteractionActive(containerEl) {
    if (!containerEl) return false;
    return containerEl.contains(document.activeElement);
  }

  async function refreshNavBadges() {
    try {
      const status = await api("/api/system/status");
      const c = status.counts || {};
      const setPill = (id, count) => {
        const el = document.getElementById(id);
        if (!el) return;
        if (count > 0) {
          el.textContent = count > 99 ? "99+" : String(count);
          el.hidden = false;
        } else {
          el.hidden = true;
        }
      };
      setPill("nav-badge-requests", c.requests_pending || 0);
      setPill("nav-badge-downloads", c.queue_active || 0);
      setPill("nav-badge-subtitles", c.missing_subtitles || 0);
      setPill("nav-badge-transcode", c.transcode_active || 0);
      const ver = document.getElementById("sidebar-version");
      if (ver && status.version) ver.textContent = `v${status.version}`;
    } catch {
      // ignore background status badge errors
    }
  }

  let setObStepFn = null;

  async function initOnboarding(forceOpen = false) {
    const dlg = document.getElementById("onboarding-dialog");
    if (!dlg || typeof dlg.showModal !== "function") return;
    if (!forceOpen) {
      try {
        if (sessionStorage.getItem("rendarr-onboarding-dismissed") === "1") return;
      } catch {}
    }
    try {
      const state = await api("/api/system/onboarding");
      if (!forceOpen && !state.needs_onboarding) return;

      document.getElementById("ob-movie-dir").value = state.movie_directory || "";
      document.getElementById("ob-series-dir").value = state.series_directory || "";

      const syncObFfmpeg = (available, instSnap) => {
        const badge = document.getElementById("ob-ffmpeg-badge");
        const cb = document.getElementById("ob-install-ffmpeg");
        const nowBtn = document.getElementById("ob-install-ffmpeg-now");
        const msg = document.getElementById("ob-ffmpeg-msg");
        const installing = instSnap && instSnap.status === "installing";
        if (badge) {
          badge.className = `badge ${available ? "badge-ok" : "badge-neutral"}`;
          badge.textContent = available ? "Installed" : (installing ? "Installing..." : "Not Installed");
        }
        if (cb) {
          cb.disabled = Boolean(available);
          if (available) cb.checked = false;
        }
        if (nowBtn) {
          nowBtn.hidden = Boolean(available);
          nowBtn.disabled = Boolean(installing);
          nowBtn.textContent = installing
            ? `Installing (${Math.round(instSnap.progress || 0)}%)...`
            : "Install FFmpeg Now";
        }
        if (msg) {
          msg.textContent = (instSnap && instSnap.message) || (available ? (state.ffmpeg_path || "Ready for transcoding") : "");
        }
      };
      syncObFfmpeg(Boolean(state.ffmpeg_available), state.ffmpeg_install);

      if (dlg.dataset.wired === "1") {
        if (setObStepFn) setObStepFn(1);
        dlg.showModal();
        return;
      }
      dlg.dataset.wired = "1";

      const step1El = document.getElementById("ob-step-1");
      const step2El = document.getElementById("ob-step-2");
      const stepSub = document.getElementById("ob-step-sub");
      const stepBadge = document.getElementById("ob-step-badge");
      const nextBtn = document.getElementById("ob-next-btn");
      const backBtn = document.getElementById("ob-back-btn");
      const skipBtn = document.getElementById("ob-skip-btn");
      const obSaveBtn = document.getElementById("ob-save-btn");

      setObStepFn = (step) => {
        const isStep2 = step === 2;
        if (step1El) step1El.hidden = isStep2;
        if (step2El) step2El.hidden = !isStep2;
        if (backBtn) backBtn.hidden = !isStep2;
        if (skipBtn) skipBtn.hidden = isStep2;
        if (nextBtn) nextBtn.hidden = isStep2;
        if (obSaveBtn) obSaveBtn.hidden = !isStep2;
        if (stepBadge) stepBadge.textContent = isStep2 ? "2 / 2" : "1 / 2";
        if (stepSub) {
          stepSub.textContent = isStep2
            ? "Step 2 of 2 — Customize release sources, subtitle providers, and torrent downloader."
            : "Step 1 of 2 — Choose where your media lives, or launch immediately with defaults.";
        }
      };

      setObStepFn(1);
      if (nextBtn) nextBtn.addEventListener("click", () => setObStepFn(2));
      if (backBtn) backBtn.addEventListener("click", () => setObStepFn(1));

      const dcType = document.getElementById("ob-dc-type");
      const extBox = document.getElementById("ob-dc-external");
      const dcPort = document.getElementById("ob-dc-port");
      const dcName = document.getElementById("ob-dc-name");
      dcType.addEventListener("change", () => {
        const isBuiltin = dcType.value === "builtin";
        extBox.hidden = isBuiltin;
        if (!isBuiltin) {
          dcPort.value = dcType.value === "transmission" ? "9091" : "8080";
          dcName.value = dcType.value === "transmission" ? "Transmission" : "qBittorrent";
        }
      });

      const obFfmpegNowBtn = document.getElementById("ob-install-ffmpeg-now");
      if (obFfmpegNowBtn) {
        let obFfmpegPoll = null;
        const pollObFfmpeg = async () => {
          try {
            const st = await api("/api/transcode/ffmpeg/install");
            const badge = document.getElementById("ob-ffmpeg-badge");
            const msg = document.getElementById("ob-ffmpeg-msg");
            const cb = document.getElementById("ob-install-ffmpeg");
            const ready = Boolean(st.ffmpeg_available || st.status === "installed");
            const installing = st.status === "installing";
            if (badge) {
              badge.className = `badge ${ready ? "badge-ok" : "badge-neutral"}`;
              badge.textContent = ready ? "Installed" : (installing ? "Installing..." : "Not Installed");
            }
            obFfmpegNowBtn.hidden = ready;
            obFfmpegNowBtn.disabled = installing;
            obFfmpegNowBtn.textContent = installing ? `Installing (${Math.round(st.progress || 0)}%)...` : "Install FFmpeg Now";
            if (cb) {
              cb.disabled = ready;
              if (ready) cb.checked = false;
            }
            if (msg) msg.textContent = st.message || "";
            if (installing && dlg.open) {
              clearTimeout(obFfmpegPoll);
              obFfmpegPoll = setTimeout(pollObFfmpeg, 1500);
            }
          } catch {}
        };
        obFfmpegNowBtn.addEventListener("click", async () => {
          obFfmpegNowBtn.disabled = true;
          try {
            await api("/api/transcode/ffmpeg/install", { method: "POST" });
            await pollObFfmpeg();
          } catch (err) {
            toast(err.message, "error");
            obFfmpegNowBtn.disabled = false;
          }
        });
      }

      const finishSetup = (msg) => {
        dlg.close();
        toast(msg);
        window.dispatchEvent(new CustomEvent("rentarr:onboarding-complete"));
        refreshNavBadges();
        if (["/", "/indexers", "/downloads", "/settings"].includes(window.location.pathname)) {
          setTimeout(() => window.location.reload(), 450);
        }
      };

      const closeBtn = document.getElementById("ob-close-btn");
      const skipOnboarding = async () => {
        if (skipBtn) skipBtn.disabled = true;
        if (closeBtn) closeBtn.disabled = true;
        try {
          await api("/api/system/onboarding/skip", { method: "POST" });
          finishSetup("Added default indexers and built-in torrent downloader");
        } catch (err) {
          toast(err.message, "error");
          if (skipBtn) skipBtn.disabled = false;
          if (closeBtn) closeBtn.disabled = false;
        }
      };
      const dismissOnboardingForSession = () => {
        try {
          sessionStorage.setItem("rendarr-onboarding-dismissed", "1");
        } catch {}
      };
      skipBtn?.addEventListener("click", skipOnboarding);
      closeBtn?.addEventListener("click", () => {
        dismissOnboardingForSession();
        if (dlg.open) dlg.close();
      });
      dlg.addEventListener("cancel", () => {
        dismissOnboardingForSession();
      });

      document.getElementById("onboarding-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const saveBtn = document.getElementById("ob-save-btn");
        saveBtn.disabled = true;
        const ixUrl = document.getElementById("ob-ix-url").value.trim();
        const ixName = document.getElementById("ob-ix-name").value.trim();
        const selectedDc = dcType.value;

        const payload = {
          movie_directory: document.getElementById("ob-movie-dir").value.trim() || null,
          series_directory: document.getElementById("ob-series-dir").value.trim() || null,
          add_default_indexers: document.getElementById("ob-add-default-indexers").checked,
          subtitle_providers: ["opensubtitles", "subdl", "podnapisi"].filter(
            (p) => document.getElementById(`ob-sub-${p}`)?.checked
          ),
          install_ffmpeg: Boolean(document.getElementById("ob-install-ffmpeg")?.checked),
          indexer: ixUrl
            ? {
                name: ixName || "Custom Indexer",
                protocol: document.getElementById("ob-ix-proto").value,
                base_url: ixUrl,
                api_key: document.getElementById("ob-ix-key").value.trim(),
              }
            : null,
          download_client:
            selectedDc === "builtin"
              ? {
                  name: "Built-in Torrent Downloader",
                  client_type: "builtin",
                  host: "localhost",
                  port: 6881,
                }
              : {
                  name: dcName.value.trim() || selectedDc,
                  client_type: selectedDc,
                  host: document.getElementById("ob-dc-host").value.trim() || "localhost",
                  port: Number(dcPort.value || (selectedDc === "transmission" ? 9091 : 8080)),
                  username: document.getElementById("ob-dc-user").value.trim(),
                  password: document.getElementById("ob-dc-pass").value,
                },
        };

        try {
          await api("/api/system/onboarding/complete", {
            method: "POST",
            body: JSON.stringify(payload),
          });
          finishSetup("Setup saved");
        } catch (err) {
          toast(err.message, "error");
          saveBtn.disabled = false;
        }
      });

      dlg.showModal();
    } catch {
      // Non-blocking on pages if onboarding endpoint fails
    }
  }

  let lastPlayerOpts = null;
  let embedMessageListenerBound = false;

  function formatEmbedEpTag(season, episode) {
    return `S${String(season).padStart(2, "0")}E${String(episode).padStart(2, "0")}`;
  }

  function getSortedEmbedEpisodes(embedSeries) {
    const raw = Array.isArray(embedSeries?.episodes) ? embedSeries.episodes : [];
    const curSeason = Number(embedSeries?.season) || 1;
    const seen = new Set();
    return raw
      .filter((ep) => ep && Number(ep.season_number) >= (curSeason === 0 ? 0 : 1) && Number(ep.episode_number) >= 1)
      .sort((a, b) => (a.season_number - b.season_number) || (a.episode_number - b.episode_number))
      .filter((ep) => {
        const key = `${ep.season_number}:${ep.episode_number}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
  }

  function getNextEmbedEpisode(embedSeries) {
    if (!embedSeries) return null;
    const curSeason = Number(embedSeries.season) || 1;
    const curEpisode = Number(embedSeries.episode) || 1;
    const sorted = getSortedEmbedEpisodes(embedSeries);
    if (!sorted.length) {
      return { season_number: curSeason, episode_number: curEpisode + 1, title: "" };
    }
    const curIdx = sorted.findIndex((ep) => ep.season_number === curSeason && ep.episode_number === curEpisode);
    if (curIdx >= 0) {
      return curIdx + 1 < sorted.length ? sorted[curIdx + 1] : null;
    }
    return sorted.find((ep) => ep.season_number > curSeason || (ep.season_number === curSeason && ep.episode_number > curEpisode)) || null;
  }

  function getEmbedEpisodeTitle(embedSeries, season, episode) {
    const sorted = getSortedEmbedEpisodes(embedSeries);
    const match = sorted.find((ep) => ep.season_number === season && ep.episode_number === episode);
    return match?.title && match.title !== "TBA" ? match.title : "";
  }

  function setPlayerStatus(text = "", { kind = "", showRetry = false, showScan = false, showNextEp = false, nextEpLabel = "Next Episode" } = {}) {
    const banner = document.getElementById("sp-status-banner");
    const textEl = document.getElementById("sp-status-text");
    const retryBtn = document.getElementById("sp-retry-btn");
    const scanBtn = document.getElementById("sp-scan-btn");
    const nextEpBtn = document.getElementById("sp-next-ep-btn");
    if (!banner || !textEl) return;
    if (!text) {
      banner.hidden = true;
      banner.className = "player-status-banner";
      textEl.textContent = "";
      if (retryBtn) retryBtn.hidden = true;
      if (scanBtn) scanBtn.hidden = true;
      if (nextEpBtn) nextEpBtn.hidden = true;
      return;
    }
    banner.className = `player-status-banner${kind ? ` ${kind}` : ""}`;
    textEl.textContent = text;
    if (retryBtn) retryBtn.hidden = !showRetry;
    if (scanBtn) scanBtn.hidden = !showScan;
    if (nextEpBtn) {
      nextEpBtn.textContent = nextEpLabel;
      nextEpBtn.hidden = !showNextEp;
    }
    banner.hidden = false;
  }

  function renderEmbedSourceOptions(sources, selectedKey = "") {
    const sourceSelect = document.getElementById("sp-embed-source");
    if (!sourceSelect) return sources[0] || null;
    sourceSelect.innerHTML = sources
      .map((s) => `<option value="${esc(s.url)}" data-key="${esc(s.key || s.label || "")}">${esc(s.label)}</option>`)
      .join("");
    let chosen = sources[0] || null;
    if (selectedKey) {
      const matched = sources.find((s) => (s.key || s.label || "") === selectedKey);
      if (matched) {
        chosen = matched;
        sourceSelect.value = matched.url;
      }
    }
    const { showSwitcher } = getLiveStreamPreferences();
    sourceSelect.hidden = !showSwitcher || sources.length <= 1;
    return chosen;
  }

  function syncEmbedNextToolbarButton() {
    const nextToolbarBtn = document.getElementById("sp-embed-next");
    if (!nextToolbarBtn) return;
    const embedSeries = lastPlayerOpts?.embedSeries;
    const embed = document.getElementById("sp-embed");
    if (!embedSeries || !embed || embed.hidden || embedSeries.ended) {
      nextToolbarBtn.hidden = true;
      return;
    }
    const nextEp = getNextEmbedEpisode(embedSeries);
    if (!nextEp) {
      nextToolbarBtn.hidden = true;
      return;
    }
    nextToolbarBtn.textContent = `Next Episode · ${formatEmbedEpTag(nextEp.season_number, nextEp.episode_number)}`;
    nextToolbarBtn.hidden = false;
  }

  function updateEmbedSeriesTitleAndSubtitle() {
    const embedSeries = lastPlayerOpts?.embedSeries;
    if (!embedSeries) return;
    const epTag = formatEmbedEpTag(embedSeries.season, embedSeries.episode);
    const titleText = `${embedSeries.seriesTitle} · ${epTag}`;
    const epTitle = getEmbedEpisodeTitle(embedSeries, embedSeries.season, embedSeries.episode);
    const subtitleText = epTitle
      ? `${epTitle} · External embed (no local subtitle sync)`
      : "External embed · no local subtitle sync";
    lastPlayerOpts.title = titleText;
    lastPlayerOpts.subtitle = subtitleText;
    const titleEl = document.getElementById("sp-title");
    const subEl = document.getElementById("sp-subtitle");
    if (titleEl) titleEl.textContent = titleText;
    if (subEl) subEl.textContent = subtitleText;
  }

  function showEmbedEndedBanner() {
    const dlg = document.getElementById("shared-player-dialog");
    const embed = document.getElementById("sp-embed");
    const embedSeries = lastPlayerOpts?.embedSeries;
    if (!dlg?.open || !embed || embed.hidden || !embedSeries) return;
    const nextEp = getNextEmbedEpisode(embedSeries);
    embedSeries.ended = true;
    const curTag = formatEmbedEpTag(embedSeries.season, embedSeries.episode);
    if (!nextEp) {
      setPlayerStatus(`Finished ${curTag} — no more episodes`, { kind: "buffering" });
      syncEmbedNextToolbarButton();
      return;
    }
    const nextTag = formatEmbedEpTag(nextEp.season_number, nextEp.episode_number);
    const nextTitle = nextEp.title && nextEp.title !== "TBA" ? ` — ${nextEp.title}` : "";
    setPlayerStatus(`${curTag} ended · Up next: ${nextTag}${nextTitle}`, {
      kind: "next-up",
      showNextEp: true,
      nextEpLabel: "Next Episode",
    });
    syncEmbedNextToolbarButton();
  }

  function advanceEmbedEpisode(targetSeason, targetEpisode, { reloadIframe = true } = {}) {
    const dlg = document.getElementById("shared-player-dialog");
    const embed = document.getElementById("sp-embed");
    const embedSeries = lastPlayerOpts?.embedSeries;
    if (!dlg?.open || !embed || embed.hidden || !embedSeries) return;
    const s = Number(targetSeason);
    const ep = Number(targetEpisode);
    if (!Number.isInteger(s) || s < 0 || !Number.isInteger(ep) || ep < 1) return;

    embedSeries.season = s;
    embedSeries.episode = ep;
    embedSeries.ended = false;
    setPlayerStatus("");
    updateEmbedSeriesTitleAndSubtitle();

    if (typeof embedSeries.buildSources === "function") {
      const nextSources = embedSeries.buildSources(s, ep) || [];
      if (nextSources.length) {
        lastPlayerOpts.embedSources = nextSources;
        const chosen = renderEmbedSourceOptions(nextSources, embedSeries.selectedSourceKey || "");
        if (reloadIframe && chosen?.url) {
          embed.src = chosen.url;
        }
      }
    }
    syncEmbedNextToolbarButton();
  }

  function isEventFromEmbedFrame(event, embed) {
    if (!embed || event.source === window) return false;
    if (embed.contentWindow && event.source) {
      try {
        let cur = event.source;
        for (let depth = 0; depth < 5 && cur; depth += 1) {
          if (cur === embed.contentWindow) return true;
          if (cur === cur.parent) break;
          cur = cur.parent;
        }
      } catch {}
    }
    if (embed.src && event.origin) {
      try {
        if (event.origin === new URL(embed.src).origin) return true;
      } catch {}
    }
    return false;
  }

  function bindEmbedPlayerListeners() {
    if (!embedMessageListenerBound) {
      embedMessageListenerBound = true;
      window.addEventListener("message", (event) => {
        const dlg = document.getElementById("shared-player-dialog");
        const embed = document.getElementById("sp-embed");
        const embedSeries = lastPlayerOpts?.embedSeries;
        if (!dlg?.open || !embed || embed.hidden || !embedSeries) return;
        if (!isEventFromEmbedFrame(event, embed)) return;

        let payload = event.data;
        if (typeof payload === "string") {
          const trimmed = payload.trim();
          if (!trimmed) return;
          if (trimmed.startsWith("{")) {
            try { payload = JSON.parse(trimmed); } catch { return; }
          } else {
            payload = { event: trimmed };
          }
        }
        if (!payload || typeof payload !== "object") return;

        const msgType = String(payload.type || "").toLowerCase();
        const msgData = payload.data && typeof payload.data === "object" ? payload.data : payload;
        const evName = String(
          msgData.event || payload.event || msgData.action || payload.name
          || msgData.state || payload.state || msgData.status || payload.status
          || (msgType !== "player_event" && msgType !== "media_data" ? msgType : "")
        ).toLowerCase();

        if (msgType !== "media_data") {
          const reportedSeason = Number(msgData.season);
          const reportedEpisode = Number(msgData.episode);
          if (
            Number.isInteger(reportedSeason) && reportedSeason > 0
            && Number.isInteger(reportedEpisode) && reportedEpisode > 0
            && (reportedSeason !== embedSeries.season || reportedEpisode !== embedSeries.episode)
          ) {
            advanceEmbedEpisode(reportedSeason, reportedEpisode, { reloadIframe: false });
          }
        }

        const curTime = Number(msgData.currentTime);
        const dur = Number(msgData.duration);
        const isEndedEvent = ["ended", "end", "complete", "completed", "oncomplete", "finish", "finished", "video_ended", "playback_ended"].includes(evName);
        const isNearEnd = ["timeupdate", "pause"].includes(evName) && Number.isFinite(dur) && dur > 10 && Number.isFinite(curTime) && curTime >= dur - 2;

        if (isEndedEvent || isNearEnd) {
          showEmbedEndedBanner();
        } else if (["play", "playing", "seeked"].includes(evName) && embedSeries.ended) {
          if (!Number.isFinite(dur) || dur <= 0 || !Number.isFinite(curTime) || curTime < dur - 3) {
            embedSeries.ended = false;
            setPlayerStatus("");
            syncEmbedNextToolbarButton();
          }
        }
      });
    }

    const handleNextClick = () => {
      const videoNext = lastPlayerOpts?.nextVideoEpisode;
      if (videoNext && videoNext.url) {
        openPlayerModal(videoNext);
        return;
      }
      const embedSeries = lastPlayerOpts?.embedSeries;
      if (!embedSeries) return;
      const nextEp = getNextEmbedEpisode(embedSeries);
      if (!nextEp) return;
      advanceEmbedEpisode(nextEp.season_number, nextEp.episode_number, { reloadIframe: true });
    };

    const nextEpBtn = document.getElementById("sp-next-ep-btn");
    if (nextEpBtn && nextEpBtn.dataset.bound !== "1") {
      nextEpBtn.dataset.bound = "1";
      nextEpBtn.addEventListener("click", handleNextClick);
    }

    const nextToolbarBtn = document.getElementById("sp-embed-next");
    if (nextToolbarBtn && nextToolbarBtn.dataset.bound !== "1") {
      nextToolbarBtn.dataset.bound = "1";
      nextToolbarBtn.addEventListener("click", handleNextClick);
    }
  }

  function closePlayerModal() {
    const dlg = document.getElementById("shared-player-dialog");
    const video = document.getElementById("sp-video");
    const embed = document.getElementById("sp-embed");
    const sourceSelect = document.getElementById("sp-embed-source");
    const nextToolbarBtn = document.getElementById("sp-embed-next");
    if (!dlg || !video) return;
    lastPlayerOpts = null;
    setPlayerStatus("");
    video.pause();
    video.removeAttribute("src");
    video.querySelectorAll("track").forEach(tr => tr.remove());
    video.load();
    video.hidden = false;
    if (embed) {
      embed.removeAttribute("src");
      embed.hidden = true;
    }
    if (sourceSelect) {
      sourceSelect.innerHTML = "";
      sourceSelect.hidden = true;
    }
    if (nextToolbarBtn) {
      nextToolbarBtn.hidden = true;
    }
    if (dlg.open) dlg.close();
  }

  function openPlayerModal({ url, embedUrl, embedSources, title, subtitle = "", mediaType, mediaId, embedSeries = null }) {
    const dlg = document.getElementById("shared-player-dialog");
    const video = document.getElementById("sp-video");
    const embed = document.getElementById("sp-embed");
    const sourceSelect = document.getElementById("sp-embed-source");
    const nextToolbarBtn = document.getElementById("sp-embed-next");
    const subSelect = document.getElementById("sp-sub-select");
    const subSync = document.getElementById("sp-sub-sync");
    const subFetch = document.getElementById("sp-sub-fetch");
    if (!dlg || !video) return;

    const sources = Array.isArray(embedSources) && embedSources.length
      ? embedSources
      : (embedUrl ? [{ label: "Default", url: embedUrl }] : []);
    const isEmbed = sources.length > 0;
    const normalizedEmbedSeries = embedSeries
      ? {
          ...embedSeries,
          season: Number(embedSeries.season) || 1,
          episode: Number(embedSeries.episode) || 1,
          episodes: Array.isArray(embedSeries.episodes) ? embedSeries.episodes : [],
          selectedSourceKey: embedSeries.selectedSourceKey || (sources[0]?.key || sources[0]?.label || ""),
          ended: false,
        }
      : null;

    const currentOpts = { url, embedUrl, embedSources: sources, title, subtitle, mediaType, mediaId, embedSeries: normalizedEmbedSeries };
    lastPlayerOpts = currentOpts;
    setPlayerStatus("");
    const prefs = getPlayerPreferences();
    document.getElementById("sp-title").textContent = title || "Now Playing";
    const subEl = document.getElementById("sp-subtitle");
    if (subEl) {
      const qNote = !isEmbed && prefs.quality && prefs.quality !== "auto" ? `Preferred: ${prefs.quality}` : "";
      subEl.textContent = [subtitle, qNote].filter(Boolean).join(" · ");
    }

    if (isEmbed && embed) {
      video.pause();
      video.removeAttribute("src");
      video.querySelectorAll("track").forEach(tr => tr.remove());
      video.load();
      video.hidden = true;
      embed.hidden = false;
      if (subSelect) {
        subSelect.innerHTML = "";
        subSelect.hidden = true;
      }
      if (subSync) subSync.hidden = true;
      if (subFetch) subFetch.hidden = true;

      if (sourceSelect) {
        if (sourceSelect.dataset.bound !== "1") {
          sourceSelect.dataset.bound = "1";
          sourceSelect.addEventListener("change", () => {
            const opt = sourceSelect.options[sourceSelect.selectedIndex];
            if (lastPlayerOpts?.embedSeries) {
              lastPlayerOpts.embedSeries.selectedSourceKey = opt?.dataset?.key || "";
              lastPlayerOpts.embedSeries.ended = false;
              setPlayerStatus("");
              syncEmbedNextToolbarButton();
            }
            if (embed && sourceSelect.value) {
              embed.src = sourceSelect.value;
            }
          });
        }
      }

      bindEmbedPlayerListeners();
      const chosen = renderEmbedSourceOptions(sources, normalizedEmbedSeries?.selectedSourceKey || "");
      if (normalizedEmbedSeries) {
        updateEmbedSeriesTitleAndSubtitle();
        syncEmbedNextToolbarButton();
        if (!normalizedEmbedSeries.episodes.length && typeof normalizedEmbedSeries.ensureEpisodes === "function") {
          normalizedEmbedSeries.ensureEpisodes()
            .then((loaded) => {
              if (!dlg.open || lastPlayerOpts !== currentOpts || !Array.isArray(loaded) || !loaded.length) return;
              normalizedEmbedSeries.episodes = loaded;
              updateEmbedSeriesTitleAndSubtitle();
              syncEmbedNextToolbarButton();
              if (normalizedEmbedSeries.ended) {
                showEmbedEndedBanner();
              }
            })
            .catch(() => {});
        }
      } else if (nextToolbarBtn) {
        nextToolbarBtn.hidden = true;
      }

      embed.src = (chosen || sources[0]).url;
      dlg.showModal();
      return;
    }

    if (embed) {
      embed.removeAttribute("src");
      embed.hidden = true;
    }
    if (sourceSelect) {
      sourceSelect.innerHTML = "";
      sourceSelect.hidden = true;
    }
    if (nextToolbarBtn) {
      nextToolbarBtn.hidden = true;
    }
    video.hidden = false;
    if (subSelect) subSelect.hidden = false;

    if (video.dataset.spPolishBound !== "1") {
      video.dataset.spPolishBound = "1";
      video.addEventListener("waiting", () => {
        if (!video.getAttribute("src")) return;
        setPlayerStatus("Buffering stream...", { kind: "buffering" });
      });
      video.addEventListener("canplay", () => setPlayerStatus(""));
      video.addEventListener("playing", () => setPlayerStatus(""));
      video.addEventListener("ended", async () => {
        const opts = lastPlayerOpts;
        if (!dlg.open || !opts || opts.mediaType !== "episode" || !opts.mediaId) return;
        try {
          const watchData = await api("/api/watch");
          const allSeries = Array.isArray(watchData?.series) ? watchData.series : [];
          let foundNext = null;
          let foundSeries = null;
          for (const s of allSeries) {
            const eps = Array.isArray(s.playable_episodes) ? s.playable_episodes : [];
            const sorted = [...eps].sort((a, b) => (a.season_number - b.season_number) || (a.episode_number - b.episode_number));
            const curIdx = sorted.findIndex((ep) => ep.id === opts.mediaId);
            if (curIdx >= 0 && curIdx + 1 < sorted.length) {
              foundSeries = s;
              foundNext = sorted[curIdx + 1];
              break;
            }
          }
          if (foundNext && foundNext.stream_url) {
            const code = `S${String(foundNext.season_number).padStart(2, "0")}E${String(foundNext.episode_number).padStart(2, "0")}`;
            const nextOpts = {
              url: foundNext.stream_url,
              title: `${foundSeries.title} · ${code}`,
              subtitle: foundNext.title || "",
              mediaType: "episode",
              mediaId: foundNext.id,
            };
            if (getPlayerPreferences().autoplayNext) {
              toast(`Autoplaying ${foundSeries.title} ${code}`);
              openPlayerModal(nextOpts);
            } else if (lastPlayerOpts === opts) {
              opts.nextVideoEpisode = nextOpts;
              bindEmbedPlayerListeners();
              const nextTitle = foundNext.title ? ` — ${foundNext.title}` : "";
              setPlayerStatus(`Episode ended · Up next: ${code}${nextTitle}`, {
                kind: "next-up",
                showNextEp: true,
                nextEpLabel: "Next Episode",
              });
            }
          }
        } catch {}
      });
      video.addEventListener("error", () => {
        if (!video.getAttribute("src")) return;
        const isLive = Boolean(lastPlayerOpts?.subtitle && /live|download/i.test(lastPlayerOpts.subtitle));
        const msg = isLive
          ? "Stream not ready yet — active torrent downloads need a few sequential pieces before playback starts."
          : "Stream file unavailable on disk. Run Scan Disk to refresh library paths or retry.";
        setPlayerStatus(msg, { kind: "error", showRetry: true, showScan: !isLive });
      });
      const retryBtn = document.getElementById("sp-retry-btn");
      if (retryBtn) {
        retryBtn.addEventListener("click", () => {
          if (!lastPlayerOpts?.url) return;
          setPlayerStatus("Retrying stream...", { kind: "buffering" });
          const sep = lastPlayerOpts.url.includes("?") ? "&" : "?";
          video.src = `${lastPlayerOpts.url}${sep}_t=${Date.now()}`;
          video.load();
          video.play().catch(() => {});
        });
      }
      const scanBtn = document.getElementById("sp-scan-btn");
      if (scanBtn) {
        scanBtn.addEventListener("click", async () => {
          await withBusyButton(scanBtn, "Scanning...", async () => {
            try {
              await api("/api/system/tasks/library_scan/run", { method: "POST" });
              if (lastPlayerOpts?.url) {
                setPlayerStatus("Disk scanned — retrying stream...", { kind: "buffering" });
                const sep = lastPlayerOpts.url.includes("?") ? "&" : "?";
                video.src = `${lastPlayerOpts.url}${sep}_t=${Date.now()}`;
                video.load();
                video.play().catch(() => {});
              }
            } catch (err) {
              toast(err.message, "error");
            }
          });
        });
      }
      dlg.addEventListener("keydown", (e) => {
        if (!dlg.open) return;
        if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
        if (e.key === "[" || e.key === "]") {
          const shift = e.key === "[" ? "-500" : "500";
          const btn = document.querySelector(`#sp-sub-sync [data-sub-shift="${shift}"]`);
          if (btn) {
            e.preventDefault();
            btn.click();
          }
        }
      });
    }

    video.src = url;
    if (mediaType && mediaId) {
      attachPlayerSubtitles({
        videoEl: video,
        selectEl: document.getElementById("sp-sub-select"),
        syncBoxEl: document.getElementById("sp-sub-sync"),
        fetchBtn: document.getElementById("sp-sub-fetch"),
        mediaType,
        mediaId,
      });
    }
    dlg.showModal();
    video.play().catch(() => {});
  }

  function setSidebarGroupExpanded(activeKey) {
    const accordionOn = document.documentElement.dataset.sidebarAccordion === "true";
    const groups = Array.from(document.querySelectorAll(".sidebar .nav-group[data-nav-group]"));
    groups.forEach((group) => {
      const key = group.dataset.navGroup;
      const expanded = activeKey === null ? true : key === activeKey;
      group.classList.toggle("collapsed", !expanded);
      const labelBtn = group.querySelector(".nav-group-label");
      const itemsEl = group.querySelector(".nav-group-items");
      if (labelBtn) {
        if (accordionOn) labelBtn.setAttribute("aria-expanded", expanded ? "true" : "false");
        else labelBtn.removeAttribute("aria-expanded");
      }
      if (itemsEl) itemsEl.inert = !expanded;
    });
  }

  function applySidebarAccordion(enabled) {
    const on = Boolean(enabled);
    if (on) {
      document.documentElement.dataset.sidebarAccordion = "true";
    } else {
      delete document.documentElement.dataset.sidebarAccordion;
    }
    document.querySelectorAll(".sidebar .nav-group[data-nav-group] > .nav-group-label").forEach((btn) => {
      btn.tabIndex = on ? 0 : -1;
    });
    try {
      if (on) {
        localStorage.setItem("rentarr-sidebar-accordion", "true");
      } else {
        localStorage.removeItem("rentarr-sidebar-accordion");
      }
    } catch {}

    if (!on) {
      setSidebarGroupExpanded(null);
      return;
    }

    const activeGroup = document.querySelector(".sidebar .nav-group[data-nav-group]:has(.nav-link.active)");
    let targetKey = activeGroup ? activeGroup.dataset.navGroup : "";
    if (!targetKey) {
      try {
        targetKey = localStorage.getItem("rentarr-sidebar-group") || "";
      } catch {}
    }
    if (!targetKey) {
      const firstGroup = document.querySelector(".sidebar .nav-group[data-nav-group]");
      targetKey = firstGroup ? firstGroup.dataset.navGroup : "";
    }
    setSidebarGroupExpanded(targetKey);
  }

  function initSidebarAccordion() {
    let enabled = false;
    try {
      enabled = localStorage.getItem("rentarr-sidebar-accordion") === "true";
    } catch {}

    document.querySelectorAll(".sidebar .nav-group[data-nav-group] > .nav-group-label").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (document.documentElement.dataset.sidebarAccordion !== "true") return;
        const group = btn.closest(".nav-group[data-nav-group]");
        if (!group) return;
        const key = group.dataset.navGroup;
        const willExpand = group.classList.contains("collapsed");
        setSidebarGroupExpanded(willExpand ? key : "");
        try {
          if (willExpand) {
            localStorage.setItem("rentarr-sidebar-group", key);
          } else {
            localStorage.removeItem("rentarr-sidebar-group");
          }
        } catch {}
      });
    });

    applySidebarAccordion(enabled);
  }

  function applyDensity(density) {
    const val = density === "compact" ? "compact" : "comfortable";
    document.documentElement.dataset.density = val;
    try {
      localStorage.setItem("rentarr-density", val);
    } catch {}
  }

  function initDensity() {
    let saved = "comfortable";
    try {
      saved = localStorage.getItem("rentarr-density") || "comfortable";
    } catch {}
    applyDensity(saved);
  }

  function initLandingRedirect() {
    try {
      if (window.location.pathname !== "/") return;
      if (sessionStorage.getItem("rentarr-landed") === "1") return;
      sessionStorage.setItem("rentarr-landed", "1");
      const target = localStorage.getItem("rentarr-landing-page");
      const allowed = new Set(["/library", "/discover", "/calendar", "/downloads", "/requests"]);
      if (target && allowed.has(target)) {
        window.location.replace(target);
      }
    } catch {}
  }

  function getPlayerPreferences() {
    try {
      return {
        subtitleLang: localStorage.getItem("rentarr-sub-lang") || "",
        quality: localStorage.getItem("rentarr-player-quality") || "auto",
        autoplayNext: localStorage.getItem("rentarr-autoplay-next") === "true",
      };
    } catch {
      return { subtitleLang: "", quality: "auto", autoplayNext: false };
    }
  }

  function getLiveStreamPreferences() {
    try {
      return {
        provider: localStorage.getItem("rentarr-ls-provider") || "auto",
        preferLibrary: localStorage.getItem("rentarr-ls-prefer-library") !== "false",
        showOnCards: localStorage.getItem("rentarr-ls-show-on-cards") !== "false",
        showSwitcher: localStorage.getItem("rentarr-ls-show-switcher") !== "false",
        customUrl: localStorage.getItem("rentarr-ls-custom-url") || "",
      };
    } catch {
      return {
        provider: "auto",
        preferLibrary: true,
        showOnCards: true,
        showSwitcher: true,
        customUrl: "",
      };
    }
  }

  function buildEmbedSources(item, season = null, episode = null) {
    const imdb = item?.imdb_id ? String(item.imdb_id) : "";
    const tmdb = item?.tmdb_id ? String(item.tmdb_id) : "";
    const id = imdb || tmdb;
    if (!id) return [];
    const isSeries = item?.media_type === "series" && season != null && episode != null;
    const s = isSeries ? Number(season) : 1;
    const e = isSeries ? Number(episode) : 1;
    const prefs = getLiveStreamPreferences();
    const sources = [];

    if (isSeries) {
      if (tmdb) {
        sources.push({ key: "vidlink", label: "VidLink", url: `https://vidlink.pro/tv/${encodeURIComponent(tmdb)}/${s}/${e}` });
      }
      sources.push({ key: "2embed", label: "2Embed", url: `https://www.2embed.cc/embedtv/${encodeURIComponent(id)}&s=${s}&e=${e}` });
      sources.push({
        key: "multiembed",
        label: "MultiEmbed",
        url: `https://multiembed.mov/?video_id=${encodeURIComponent(id)}${!imdb && tmdb ? "&tmdb=1" : ""}&s=${s}&e=${e}`,
      });
      sources.push({
        key: "vidsrc",
        label: "VidSrc",
        url: imdb
          ? `https://vidsrc.me/embed/tv?imdb=${encodeURIComponent(imdb)}&season=${s}&episode=${e}`
          : `https://vidsrc.me/embed/tv?tmdb=${encodeURIComponent(tmdb)}&season=${s}&episode=${e}`,
      });
    } else {
      if (tmdb) {
        sources.push({ key: "vidlink", label: "VidLink", url: `https://vidlink.pro/movie/${encodeURIComponent(tmdb)}` });
      }
      sources.push({ key: "2embed", label: "2Embed", url: `https://www.2embed.cc/embed/${encodeURIComponent(id)}` });
      sources.push({
        key: "multiembed",
        label: "MultiEmbed",
        url: `https://multiembed.mov/?video_id=${encodeURIComponent(id)}${!imdb && tmdb ? "&tmdb=1" : ""}`,
      });
      sources.push({
        key: "vidsrc",
        label: "VidSrc",
        url: imdb
          ? `https://vidsrc.me/embed/movie?imdb=${encodeURIComponent(imdb)}`
          : `https://vidsrc.me/embed/movie?tmdb=${encodeURIComponent(tmdb)}`,
      });
    }

    if (prefs.provider && prefs.provider !== "auto") {
      const idx = sources.findIndex((src) => src.key === prefs.provider);
      if (idx > 0) {
        const [picked] = sources.splice(idx, 1);
        sources.unshift(picked);
      }
    }

    if (prefs.customUrl) {
      const custom = prefs.customUrl
        .replace(/\{type\}/g, isSeries ? "tv" : "movie")
        .replace(/\{id\}/g, encodeURIComponent(id))
        .replace(/\{imdb\}/g, encodeURIComponent(imdb || id))
        .replace(/\{tmdb\}/g, encodeURIComponent(tmdb || id))
        .replace(/\{season\}/g, String(s))
        .replace(/\{episode\}/g, String(e));
      sources.unshift({ key: "custom", label: "Custom", url: custom });
    }

    return sources;
  }

  function initShell() {
    initTheme();
    initDensity();
    initSidebarAccordion();
    initLandingRedirect();
    initAllTabGroups();

    const toggleBtn = document.getElementById("mobile-menu-btn");
    const closeBtn = document.getElementById("sidebar-close-btn");
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebar-backdrop");
    const mainArea = document.getElementById("main-area");

    const setSidebarOpen = (open, { restoreFocus = false } = {}) => {
      if (!sidebar || !backdrop) return;
      sidebar.classList.toggle("open", open);
      backdrop.classList.toggle("open", open);
      if (mainArea) {
        mainArea.inert = open;
        mainArea.setAttribute("aria-hidden", open ? "true" : "false");
      }
      if (toggleBtn) toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
      if (open && closeBtn) {
        closeBtn.focus();
      } else if (!open && restoreFocus && toggleBtn) {
        toggleBtn.focus();
      }
    };

    if (toggleBtn) toggleBtn.addEventListener("click", () => setSidebarOpen(true));
    if (closeBtn) closeBtn.addEventListener("click", () => setSidebarOpen(false, { restoreFocus: true }));
    if (backdrop) backdrop.addEventListener("click", () => setSidebarOpen(false, { restoreFocus: true }));

    // Shared player modal wiring
    const spDlg = document.getElementById("shared-player-dialog");
    const spClose = document.getElementById("sp-close");
    if (spClose) spClose.addEventListener("click", closePlayerModal);
    if (spDlg) {
      spDlg.addEventListener("cancel", (e) => {
        e.preventDefault();
        closePlayerModal();
      });
    }

    // Ensure every modal has aria-labelledby + backdrop click-to-close
    document.querySelectorAll("dialog.modal").forEach((dlg, idx) => {
      if (!dlg.hasAttribute("aria-labelledby")) {
        const heading = dlg.querySelector(".modal-title");
        if (heading) {
          if (!heading.id) heading.id = `${dlg.id || "modal-" + idx}-title`;
          dlg.setAttribute("aria-labelledby", heading.id);
        }
      }
      dlg.addEventListener("click", (e) => {
        if (e.target !== dlg || dlg.id === "onboarding-dialog" || dlg.id === "confirm-dialog") return;
        if (dlg.id === "shared-player-dialog") {
          closePlayerModal();
        } else {
          dlg.close();
        }
      });
    });

    const topSearchForm = document.getElementById("topbar-search-form");
    const topSearchInput = document.getElementById("topbar-search-input");
    if (topSearchForm && topSearchInput) {
      topSearchForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const q = topSearchInput.value.trim();
        if (q) {
          window.location.href = `/discover?q=${encodeURIComponent(q)}`;
        }
      });
    }

    const shortcutsDlg = document.getElementById("shortcuts-dialog");
    const openShortcutsDialog = () => {
      if (!shortcutsDlg) return;
      if (!shortcutsDlg.open) shortcutsDlg.showModal();
    };
    document.getElementById("sidebar-shortcuts-btn")?.addEventListener("click", openShortcutsDialog);
    document.getElementById("shortcuts-close-btn")?.addEventListener("click", () => shortcutsDlg?.close());
    document.getElementById("shortcuts-done-btn")?.addEventListener("click", () => shortcutsDlg?.close());

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && sidebar?.classList.contains("open")) {
        setSidebarOpen(false, { restoreFocus: true });
      }
      if (
        e.key === "?" &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        !document.activeElement?.isContentEditable &&
        !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)
      ) {
        if (!document.querySelector("dialog[open]")) {
          e.preventDefault();
          openShortcutsDialog();
          return;
        }
      }
      if (
        e.key === "/" &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        !document.activeElement?.isContentEditable &&
        !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)
      ) {
        const openDialog = document.querySelector("dialog[open]");
        const findVisibleSearch = () => {
          const candidates = document.querySelectorAll('#discover-q, main input[type="search"], .content input[type="search"]');
          return Array.from(candidates).find((el) => !el.closest("dialog:not([open])") && el.offsetParent !== null) || null;
        };
        const targetInput = openDialog
          ? openDialog.querySelector('[data-rel-search], input[type="search"], input:not([type="hidden"]):not([type="checkbox"]):not([disabled])')
          : (topSearchInput || findVisibleSearch());
        if (!targetInput) return;
        e.preventDefault();
        requestAnimationFrame(() => {
          targetInput.focus();
          if (typeof targetInput.select === "function") targetInput.select();
        });
      }
    });

    document.addEventListener("click", (e) => {
      const titleBtn = e.target.closest(".jf-card .tile-title-btn");
      if (!titleBtn) return;
      const card = titleBtn.closest(".jf-card");
      const trigger = card?.querySelector(".poster-trigger");
      if (trigger) trigger.click();
    });

    document.addEventListener("error", (e) => {
      const img = e.target;
      if (!(img instanceof HTMLImageElement)) return;
      if (!img.closest(".poster-box, .jf-hero-poster")) return;
      const wrapper = document.createElement("div");
      wrapper.innerHTML = posterFallbackHtml();
      const fallback = wrapper.firstElementChild;
      if (fallback) img.replaceWith(fallback);
    }, true);

    refreshNavBadges();
    initMobileInstall();
    initOnboarding();
  }

  let deferredInstallPrompt = null;
  let cachedMobileAccess = null;

  function isStandalonePwa() {
    return Boolean(
      (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) ||
      window.navigator.standalone === true
    );
  }

  function isAndroidBrowser() {
    return /Android/i.test(navigator.userAgent || "");
  }

  async function copyText(text, label = "Link") {
    if (!text) return false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const tmp = document.createElement("textarea");
        tmp.value = text;
        tmp.style.position = "fixed";
        tmp.style.opacity = "0";
        document.body.appendChild(tmp);
        tmp.select();
        document.execCommand("copy");
        tmp.remove();
      }
      toast(`${label} copied to clipboard`);
      return true;
    } catch {
      toast(`Could not copy ${label.toLowerCase()}`, "warn");
      return false;
    }
  }

  async function getMobileAccessInfo() {
    if (cachedMobileAccess) return cachedMobileAccess;
    try {
      cachedMobileAccess = await api("/api/system/mobile-access");
    } catch {
      cachedMobileAccess = {
        recommended_url: window.location.origin,
        lan_urls: [window.location.origin],
        qr_svg: "",
        localhost_only: false,
      };
    }
    return cachedMobileAccess;
  }

  function syncMobileInstallUi() {
    const standalone = isStandalonePwa();
    const android = isAndroidBrowser();
    const mobileViewport = Boolean(window.matchMedia && window.matchMedia("(max-width: 920px)").matches);
    let dismissed = false;
    try {
      dismissed = localStorage.getItem("rendarr-install-dismissed") === "1";
    } catch {}

    const sidebarBtn = document.getElementById("sidebar-install-btn");
    if (sidebarBtn) {
      sidebarBtn.hidden = standalone;
      sidebarBtn.textContent = android ? "Install on Android" : "Install on Phone";
    }

    const banner = document.getElementById("android-install-banner");
    const title = document.getElementById("android-install-title");
    const cta = document.getElementById("android-install-cta");
    const sub = document.getElementById("android-install-sub");
    if (banner) {
      const onOverview = window.location.pathname === "/";
      banner.hidden = !onOverview || standalone || dismissed || !(android || (mobileViewport && Boolean(deferredInstallPrompt)));
    }
    if (title) {
      title.textContent = android ? "Install Rendarr on Android" : "Install Rendarr App";
    }
    if (cta && sub) {
      if (deferredInstallPrompt) {
        cta.textContent = "Install App";
        sub.textContent = "Tap Install App for full-screen playback and home screen launch.";
      } else {
        cta.textContent = "How to Install";
        sub.textContent = "Add Rendarr to your Android home screen in 2 quick taps.";
      }
    }

    const installedWrap = document.getElementById("mid-installed-wrap");
    const nativeWrap = document.getElementById("mid-native-install-wrap");
    if (installedWrap) installedWrap.hidden = !standalone;
    if (nativeWrap) nativeWrap.hidden = standalone || !deferredInstallPrompt;

    window.dispatchEvent(new CustomEvent("rendarr:pwa-state", {
      detail: { standalone, android, canPrompt: Boolean(deferredInstallPrompt) },
    }));
  }

  async function triggerPwaInstall() {
    if (!deferredInstallPrompt) {
      await openMobileInstallDialog();
      return false;
    }
    const promptEvent = deferredInstallPrompt;
    deferredInstallPrompt = null;
    syncMobileInstallUi();
    try {
      await promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      if (choice && choice.outcome === "accepted") {
        toast("Installing Rendarr app...");
        const dlg = document.getElementById("mobile-install-dialog");
        if (dlg?.open) dlg.close();
        return true;
      }
    } catch {
      // Fallback to manual instructions if browser rejects prompt
    }
    syncMobileInstallUi();
    return false;
  }

  async function openMobileInstallDialog() {
    const dlg = document.getElementById("mobile-install-dialog");
    if (!dlg || typeof dlg.showModal !== "function") return;
    syncMobileInstallUi();
    if (!dlg.open) dlg.showModal();

    const info = await getMobileAccessInfo();
    const qrFrame = document.getElementById("mid-qr-svg");
    const urlInput = document.getElementById("mid-lan-url");
    const localhostWarn = document.getElementById("mid-localhost-warn");
    if (qrFrame && info.qr_svg) qrFrame.innerHTML = info.qr_svg;
    if (urlInput) urlInput.value = info.recommended_url || window.location.origin;
    if (localhostWarn) localhostWarn.hidden = !info.localhost_only;
  }

  function initMobileInstall() {
    window.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      deferredInstallPrompt = e;
      syncMobileInstallUi();
    });

    window.addEventListener("appinstalled", () => {
      deferredInstallPrompt = null;
      toast("Rendarr installed on your device");
      syncMobileInstallUi();
    });

    const sidebarBtn = document.getElementById("sidebar-install-btn");
    if (sidebarBtn) {
      sidebarBtn.addEventListener("click", () => openMobileInstallDialog());
    }

    const ctaBtn = document.getElementById("android-install-cta");
    if (ctaBtn) {
      ctaBtn.addEventListener("click", () => triggerPwaInstall());
    }

    const dismissBtn = document.getElementById("android-install-dismiss");
    if (dismissBtn) {
      dismissBtn.addEventListener("click", () => {
        try {
          localStorage.setItem("rendarr-install-dismissed", "1");
        } catch {}
        const banner = document.getElementById("android-install-banner");
        if (banner) banner.hidden = true;
      });
    }

    const nativeBtn = document.getElementById("mid-native-install-btn");
    if (nativeBtn) {
      nativeBtn.addEventListener("click", () => triggerPwaInstall());
    }

    const copyBtn = document.getElementById("mid-copy-url-btn");
    if (copyBtn) {
      copyBtn.addEventListener("click", () => {
        const val = document.getElementById("mid-lan-url")?.value || window.location.origin;
        copyText(val, "Mobile URL");
      });
    }

    syncMobileInstallUi();
  }

  async function attachPlayerSubtitles({
    videoEl,
    selectEl,
    statusEl = null,
    fetchBtn = null,
    syncBoxEl = null,
    mediaType,
    mediaId,
  }) {
    if (!videoEl || !selectEl) return;

    if (videoEl._subAbort) {
      videoEl._subAbort.abort();
    }
    const subAbort = new AbortController();
    videoEl._subAbort = subAbort;

    const LANG_ALIASES = {
      en: ["en", "eng"],
      es: ["es", "spa"],
      fr: ["fr", "fre", "fra"],
      de: ["de", "ger", "deu"],
      it: ["it", "ita"],
      pt: ["pt", "por"],
      ja: ["ja", "jpn"],
      ko: ["ko", "kor"],
      zh: ["zh", "chi", "zho"],
      ar: ["ar", "ara"],
      ru: ["ru", "rus"],
      nl: ["nl", "dut", "nld"],
    };

    const langMatches = (trackLang, prefLang) => {
      const a = (trackLang || "").toLowerCase();
      const b = (prefLang || "").toLowerCase();
      if (!a || !b) return false;
      if (a === b) return true;
      for (const group of Object.values(LANG_ALIASES)) {
        if (group.includes(a) && group.includes(b)) return true;
      }
      return false;
    };

    const getSavedPref = () => {
      try {
        return localStorage.getItem("rentarr-sub-lang") || "auto";
      } catch {
        return "auto";
      }
    };

    const savePref = (val) => {
      try {
        localStorage.setItem("rentarr-sub-lang", val);
      } catch {}
    };

    const clearTracks = () => {
      videoEl.querySelectorAll("track").forEach(tr => tr.remove());
    };

    const basePrefix = mediaType === "movie"
      ? `/api/movies/${mediaId}/subtitles`
      : `/api/episodes/${mediaId}/subtitles`;

    let offsetMs = 0;
    let currentTracks = [];
    let currentPrefs = ["en"];
    let activeTrack = null;

    const renderSyncControls = () => {
      if (!syncBoxEl) return;
      if (!currentTracks.length || !activeTrack) {
        syncBoxEl.hidden = true;
        syncBoxEl.innerHTML = "";
        return;
      }
      syncBoxEl.hidden = false;
      const secLabel = offsetMs === 0 ? "0.0s" : `${offsetMs > 0 ? "+" : ""}${(offsetMs / 1000).toFixed(1)}s`;
      syncBoxEl.innerHTML = `
        <button type="button" class="btn btn-ghost btn-sm" data-sub-shift="-500" title="Shift subtitles 0.5s earlier ([)">-0.5s</button>
        <span class="dim tabular" style="font-size:12px;min-width:36px;text-align:center">${secLabel}</span>
        <button type="button" class="btn btn-ghost btn-sm" data-sub-shift="500" title="Shift subtitles 0.5s later (])">+0.5s</button>
        ${offsetMs !== 0 ? `<button type="button" class="btn btn-secondary btn-sm" data-sub-save>Save Sync</button>` : ""}
      `;
    };

    const mountTracks = (tracks, prefs) => {
      currentTracks = tracks;
      currentPrefs = prefs;
      clearTracks();
      const saved = getSavedPref();
      let chosen = null;
      if (saved !== "off" && tracks.length) {
        if (saved !== "auto") {
          chosen = tracks.find(t => langMatches(t.language, saved)) || null;
        }
        if (!chosen) {
          for (const pref of prefs || ["en"]) {
            chosen = tracks.find(t => langMatches(t.language, pref)) || null;
            if (chosen) break;
          }
        }
        if (!chosen) chosen = tracks[0];
      }

      tracks.forEach((t) => {
        const tr = document.createElement("track");
        tr.kind = "subtitles";
        tr.src = offsetMs !== 0 ? `${t.url}?offset_ms=${offsetMs}` : t.url;
        tr.srclang = t.language;
        tr.label = `${t.label} (${t.format.toUpperCase()})`;
        if (chosen && String(chosen.id) === String(t.id)) {
          tr.default = true;
        }
        videoEl.appendChild(tr);
      });

      selectEl.innerHTML = "";
      selectEl.title = "Auto picks your preferred language from local or downloaded subtitle files (not AI-generated).";
      const autoOpt = document.createElement("option");
      autoOpt.value = "auto";
      autoOpt.textContent = chosen
        ? `Auto (${chosen.label})`
        : (tracks.length ? `Auto (${tracks[0].label})` : "Auto (None)");
      autoOpt.title = "Auto-selected from available subtitle files (not AI-generated)";
      selectEl.appendChild(autoOpt);

      const offOpt = document.createElement("option");
      offOpt.value = "off";
      offOpt.textContent = "Subtitles Off";
      selectEl.appendChild(offOpt);

      tracks.forEach((t) => {
        const opt = document.createElement("option");
        opt.value = `track:${t.id}`;
        opt.textContent = `${t.label} (${t.format.toUpperCase()})`;
        selectEl.appendChild(opt);
      });

      selectEl.value = saved === "off" ? "off" : (chosen ? "auto" : "off");
      selectEl.disabled = !tracks.length;

      const applyMode = (selectedValue) => {
        const list = videoEl.textTracks;
        let targetIdx = -1;
        if (selectedValue === "auto") {
          targetIdx = chosen ? tracks.findIndex(t => String(t.id) === String(chosen.id)) : -1;
        } else if (selectedValue.startsWith("track:")) {
          const id = selectedValue.slice(6);
          targetIdx = tracks.findIndex(t => String(t.id) === id);
        }
        activeTrack = targetIdx >= 0 ? tracks[targetIdx] : null;
        for (let i = 0; i < list.length; i += 1) {
          list[i].mode = i === targetIdx ? "showing" : "disabled";
        }
        if (statusEl) {
          if (activeTrack) {
            statusEl.textContent = `Subtitles: ${activeTrack.label}`;
          } else if (tracks.length) {
            statusEl.textContent = "Subtitles: Off";
          } else {
            statusEl.textContent = "No subtitles found";
          }
        }
        renderSyncControls();
      };

      applyMode(selectEl.value);
      videoEl.addEventListener("loadedmetadata", () => applyMode(selectEl.value), { signal: subAbort.signal });

      selectEl.onchange = () => {
        const val = selectEl.value;
        if (val === "off") {
          savePref("off");
        } else if (val === "auto") {
          savePref("auto");
        } else if (val.startsWith("track:")) {
          const tr = tracks.find(t => `track:${t.id}` === val);
          if (tr) savePref(tr.language);
        }
        applyMode(val);
      };
    };

    let subSpinnerEl = selectEl.parentElement ? selectEl.parentElement.querySelector(".player-sub-loading") : null;
    if (!subSpinnerEl && selectEl.parentElement) {
      subSpinnerEl = document.createElement("span");
      subSpinnerEl.className = "player-sub-loading";
      subSpinnerEl.setAttribute("role", "status");
      subSpinnerEl.setAttribute("aria-live", "polite");
      subSpinnerEl.setAttribute("aria-label", "Loading subtitles");
      subSpinnerEl.innerHTML = `<span class="spinner spinner-sm" aria-hidden="true"></span>`;
      subSpinnerEl.hidden = true;
      selectEl.parentElement.insertBefore(subSpinnerEl, selectEl);
    }
    const setSubLoading = (loading, label = "") => {
      if (subSpinnerEl) {
        subSpinnerEl.hidden = !loading;
        subSpinnerEl.title = label || "";
      }
    };

    clearTracks();
    if (syncBoxEl) syncBoxEl.hidden = true;
    selectEl.innerHTML = `<option value="off">Checking torrent folder...</option>`;
    selectEl.disabled = true;
    setSubLoading(true, "Checking torrent folder...");
    if (fetchBtn) fetchBtn.hidden = true;

    let data = { preferred_languages: ["en"], tracks: [] };
    try {
      data = await api(basePrefix);
    } catch {
      // fallback to empty
    }

    if (subAbort.signal.aborted) {
      setSubLoading(false);
      return;
    }

    if (!(data.tracks || []).length && getSavedPref() !== "off") {
      selectEl.innerHTML = `<option value="off">Searching online subtitles...</option>`;
      setSubLoading(true, "Searching online subtitles...");
      try {
        const autoRes = await api(`${basePrefix}/auto`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        if (autoRes && (autoRes.tracks || []).length) {
          data = autoRes;
          const label = autoRes.provider === "addic7ed" ? "Addic7ed" : "OpenSubtitles";
          toast(autoRes.sync_matched ? `Loaded synced subtitles (${label})` : `Loaded subtitles (${label})`);
        }
      } catch {
        // non-blocking if offline or no online match
      }
    }

    setSubLoading(false);
    if (subAbort.signal.aborted) return;

    const tracks = data.tracks || [];
    const prefs = data.preferred_languages || ["en"];
    mountTracks(tracks, prefs);

    if (syncBoxEl) {
      syncBoxEl.onclick = async (e) => {
        const shiftBtn = e.target.closest("[data-sub-shift]");
        if (shiftBtn) {
          const deltaMs = Number(shiftBtn.dataset.subShift);
          offsetMs += deltaMs;
          const deltaSec = deltaMs / 1000;
          const list = videoEl.textTracks;
          for (let i = 0; i < list.length; i += 1) {
            const cues = list[i].cues;
            if (!cues) continue;
            for (let j = 0; j < cues.length; j += 1) {
              cues[j].startTime = Math.max(0, cues[j].startTime + deltaSec);
              cues[j].endTime = Math.max(cues[j].startTime + 0.1, cues[j].endTime + deltaSec);
            }
          }
          videoEl.querySelectorAll("track").forEach((tr, idx) => {
            const t = currentTracks[idx];
            if (t) tr.src = offsetMs !== 0 ? `${t.url}?offset_ms=${offsetMs}` : t.url;
          });
          renderSyncControls();
          return;
        }
        const saveBtn = e.target.closest("[data-sub-save]");
        if (saveBtn && activeTrack && offsetMs !== 0) {
          saveBtn.disabled = true;
          try {
            await api(`${basePrefix}/${activeTrack.id}/sync`, {
              method: "POST",
              body: JSON.stringify({ offset_ms: offsetMs }),
            });
            toast(`Saved subtitle sync (${offsetMs > 0 ? "+" : ""}${(offsetMs / 1000).toFixed(1)}s)`);
            offsetMs = 0;
            mountTracks(currentTracks, currentPrefs);
          } catch (err) {
            toast(err.message, "error");
            saveBtn.disabled = false;
          }
        }
      };
    }

    if (fetchBtn) {
      fetchBtn.hidden = tracks.length > 0;
      fetchBtn.disabled = false;
      fetchBtn.textContent = `Search ${(prefs[0] || "en").toUpperCase()} Online`;
      fetchBtn.onclick = async () => {
        const lang = prefs[0] || "en";
        fetchBtn.disabled = true;
        fetchBtn.setAttribute("aria-busy", "true");
        fetchBtn.innerHTML = `<span class="spinner spinner-sm" aria-hidden="true"></span> Searching...`;
        selectEl.innerHTML = `<option value="off">Searching online subtitles...</option>`;
        selectEl.disabled = true;
        setSubLoading(true, "Searching online subtitles...");
        try {
          const autoRes = await api(`${basePrefix}/auto`, {
            method: "POST",
            body: JSON.stringify({ language: lang }),
          });
          if (autoRes && (autoRes.tracks || []).length) {
            toast(`Loaded ${lang.toUpperCase()} subtitles (${autoRes.provider || "online"})`);
            mountTracks(autoRes.tracks, autoRes.preferred_languages || prefs);
            fetchBtn.hidden = true;
          } else {
            toast("No online subtitles matched this release", "warn");
            mountTracks(tracks, prefs);
            fetchBtn.disabled = false;
            fetchBtn.removeAttribute("aria-busy");
            fetchBtn.textContent = `Search ${lang.toUpperCase()} Online`;
          }
        } catch (err) {
          toast(err.message, "error");
          mountTracks(tracks, prefs);
          fetchBtn.disabled = false;
          fetchBtn.removeAttribute("aria-busy");
          fetchBtn.textContent = `Search ${lang.toUpperCase()} Online`;
        } finally {
          setSubLoading(false);
        }
      };
    }

    return { tracks };
  }

  function bindVideoErrorHandler(videoEl, labelFn) {
    if (!videoEl || videoEl.dataset.errBound === "1") return;
    videoEl.dataset.errBound = "1";
    videoEl.addEventListener("error", () => {
      if (!videoEl.getAttribute("src")) return;
      const title = typeof labelFn === "function" ? labelFn() : "media stream";
      toast(`Failed to load ${title}. Check that the file exists or the download has started.`, "error");
    });
  }

  function posterFallbackHtml() {
    return `<div class="poster-fallback" aria-hidden="true"><svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/></svg></div>`;
  }

  document.addEventListener("DOMContentLoaded", initShell);

  function renderErrorBanner(container, message, { onRetry = null, retryLabel = "Retry" } = {}) {
    if (!container) return null;
    const existing = container.querySelector(".inline-alert-error");
    if (existing) existing.remove();
    const banner = document.createElement("div");
    banner.className = "inline-alert inline-alert-error";
    banner.setAttribute("role", "alert");

    const msgSpan = document.createElement("span");
    msgSpan.className = "inline-alert-msg";
    msgSpan.textContent = String(message || "Request failed");

    const actions = document.createElement("div");
    actions.className = "inline-alert-actions";

    if (typeof onRetry === "function") {
      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn btn-secondary btn-sm";
      retryBtn.textContent = retryLabel;
      retryBtn.addEventListener("click", () => {
        banner.remove();
        onRetry();
      });
      actions.appendChild(retryBtn);
    }

    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "btn btn-ghost btn-sm";
    dismissBtn.setAttribute("aria-label", "Dismiss error");
    dismissBtn.textContent = "Dismiss";
    dismissBtn.addEventListener("click", () => banner.remove());
    actions.appendChild(dismissBtn);

    banner.appendChild(msgSpan);
    banner.appendChild(actions);
    container.prepend(banner);
    return banner;
  }

  async function confirmLargeDownload(
    title,
    sizeBytes,
    reasons = [],
    { hasNext = false, nextCandidate = null } = {},
  ) {
    const detailLines = (reasons || []).map(r => `• ${r}`).join("\n");
    const sizeText = sizeBytes ? ` (${formatBytes(sizeBytes)})` : "";
    const msg = `"${title}"${sizeText} exceeds your download size threshold:\n\n${detailLines}\n\nDo you still want to download this file?`;
    const nextSize = nextCandidate?.size_bytes ? ` (${formatBytes(nextCandidate.size_bytes)})` : "";
    const altTitle = nextCandidate?.title ? `Try next best: ${nextCandidate.title}${nextSize}` : "";
    return confirm({
      title: "Large Download Confirmation",
      message: msg,
      confirmLabel: "Download Anyway",
      danger: false,
      altLabel: hasNext ? "Grab Next Best" : "",
      altTitle,
      altValue: "next",
    });
  }

  async function grabReleaseWithGuard(payload, { signal = null } = {}) {
    const sizeBytes = Number(payload?.size_bytes || 0);
    if (sizeBytes > 0) {
      try {
        const guard = await api(
          `/api/system/download-guard?size_bytes=${encodeURIComponent(sizeBytes)}&media_type=${encodeURIComponent(payload.media_type || "movie")}`,
          signal ? { signal } : {},
        );
        if (guard?.needs_confirmation) {
          const decision = await confirmLargeDownload(payload.title || "Release", sizeBytes, guard.reasons || []);
          if (decision !== true) return { cancelled: true };
        }
      } catch (err) {
        if (err.name === "AbortError") throw err;
      }
    }
    const data = await api("/api/indexers/grab", {
      method: "POST",
      body: JSON.stringify(payload),
      ...(signal ? { signal } : {}),
    });
    return { cancelled: false, data };
  }

  async function autoGrabWithGuard(searchUrl, { signal = null } = {}) {
    const sep = searchUrl.includes("?") ? "&" : "?";
    const res = await api(`${searchUrl}${sep}check_size=true`, {
      method: "POST",
      ...(signal ? { signal } : {}),
    });
    if (res?.confirmation_required && res?.candidate) {
      let queue = [res.candidate, ...(Array.isArray(res.next_candidates) ? res.next_candidates : [])];
      let initialReasons = res.reasons || [];
      let isFirst = true;

      while (queue.length > 0) {
        const cand = queue[0];
        const rest = queue.slice(1);
        let needsConfirm = isFirst;
        let reasons = initialReasons;

        if (!isFirst) {
          const sizeBytes = Number(cand.size_bytes || 0);
          if (sizeBytes > 0) {
            try {
              const guard = await api(
                `/api/system/download-guard?size_bytes=${encodeURIComponent(sizeBytes)}&media_type=${encodeURIComponent(cand.media_type || "movie")}`,
                signal ? { signal } : {},
              );
              needsConfirm = Boolean(guard?.needs_confirmation);
              reasons = guard?.reasons || [];
            } catch (err) {
              if (err.name === "AbortError") throw err;
              needsConfirm = false;
            }
          } else {
            needsConfirm = false;
          }
        }
        isFirst = false;

        if (needsConfirm) {
          const decision = await confirmLargeDownload(
            cand.title || "Release",
            cand.size_bytes || 0,
            reasons,
            { hasNext: rest.length > 0, nextCandidate: rest[0] || null },
          );
          if (decision === "next") {
            queue = rest;
            continue;
          }
          if (decision !== true) {
            return { grabbed: false, cancelled: true };
          }
        }

        await api("/api/indexers/grab", {
          method: "POST",
          body: JSON.stringify(cand),
          ...(signal ? { signal } : {}),
        });
        return { grabbed: true, cancelled: false };
      }
      return { grabbed: false, cancelled: false };
    }
    return { grabbed: Boolean(res?.grabbed), cancelled: false };
  }

  function clearBrowserPreferences() {
    const keys = [
      "rentarr-theme",
      "rentarr-density",
      "rentarr-sidebar-accordion",
      "rentarr-sidebar-group",
      "rentarr-landing-page",
      "rentarr-sub-lang",
      "rentarr-player-quality",
      "rentarr-autoplay-next",
      "rentarr-ls-provider",
      "rentarr-ls-custom-url",
      "rentarr-ls-prefer-library",
      "rentarr-ls-show-on-cards",
      "rentarr-ls-show-switcher",
      "rentarr-android-install-dismissed",
      "rendarr-install-dismissed",
      "rentarr-last-dark-theme",
      "rendarr-lib-tab",
      "rendarr-lib-view",
    ];
    try {
      keys.forEach((k) => localStorage.removeItem(k));
    } catch {}
    applyTheme("dark", { animate: false });
    applyDensity("comfortable");
    applySidebarAccordion(false);
  }

  return {
    api,
    toast,
    renderErrorBanner,
    showLoading,
    hideLoading,
    withBusyButton,
    confirm,
    grabReleaseWithGuard,
    autoGrabWithGuard,
    formatBytes,
    formatSpeed,
    formatEta,
    parseUtcDate,
    formatDateTime,
    relativeTime,
    esc,
    posterFallbackHtml,
    releaseTitleHtml,
    renderReleasesExplorer,
    statusBadge,
    starIcon,
    emptyState,
    applyTheme,
    applyDensity,
    applySidebarAccordion,
    clearBrowserPreferences,
    getPlayerPreferences,
    getLiveStreamPreferences,
    buildEmbedSources,
    refreshNavBadges,
    attachPlayerSubtitles,
    bindVideoErrorHandler,
    openPlayerModal,
    closePlayerModal,
    isInteractionActive,
    copyText,
    getMobileAccessInfo,
    openMobileInstallDialog,
    openOnboardingWizard: () => initOnboarding(true),
    triggerPwaInstall,
    isStandalonePwa,
    isAndroidBrowser,
  };
})();
window.Rentarr = window.Rendarr;
