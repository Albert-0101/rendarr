/* Shared client utilities for Rentarr Web UI */

window.Rentarr = (() => {
  const toastStack = () => {
    let el = document.getElementById("toast-stack");
    if (!el) {
      el = document.createElement("div");
      el.id = "toast-stack";
      el.className = "toast-stack";
      document.body.appendChild(el);
    }
    return el;
  };

  function toast(message, kind = "ok") {
    const node = document.createElement("div");
    node.className = `toast ${kind}`;
    node.textContent = message;
    toastStack().appendChild(node);
    setTimeout(() => node.remove(), 4000);
  }

  async function api(path, options = {}) {
    const cfg = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const resp = await fetch(path, cfg);
    if (resp.status === 204) return null;
    const text = await resp.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = { detail: text };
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
  } = {}) {
    return new Promise((resolve) => {
      const dlg = document.getElementById("confirm-dialog");
      if (!dlg || typeof dlg.showModal !== "function") {
        resolve(window.confirm(message));
        return;
      }
      const titleEl = document.getElementById("confirm-title");
      const msgEl = document.getElementById("confirm-message");
      const okBtn = document.getElementById("confirm-ok-btn");
      const cancelBtn = document.getElementById("confirm-cancel-btn");
      const closeBtn = document.getElementById("confirm-close-btn");

      titleEl.textContent = title;
      msgEl.textContent = message;
      okBtn.textContent = confirmLabel;
      okBtn.className = `btn ${danger ? "btn-danger" : "btn-primary"}`;

      const cleanup = (result) => {
        okBtn.removeEventListener("click", onOk);
        cancelBtn.removeEventListener("click", onCancel);
        closeBtn.removeEventListener("click", onCancel);
        dlg.removeEventListener("cancel", onDialogCancel);
        if (dlg.open) dlg.close();
        resolve(result);
      };

      const onOk = () => cleanup(true);
      const onCancel = () => cleanup(false);
      const onDialogCancel = (e) => {
        e.preventDefault();
        cleanup(false);
      };

      okBtn.addEventListener("click", onOk);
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

  function relativeTime(isoString) {
    if (!isoString) return "Never";
    const then = new Date(isoString).getTime();
    if (Number.isNaN(then)) return String(isoString);
    const diffSec = Math.round((Date.now() - then) / 1000);
    if (Math.abs(diffSec) < 45) return "Just now";
    const diffMin = Math.round(diffSec / 60);
    if (Math.abs(diffMin) < 60) return diffMin > 0 ? `${diffMin}m ago` : `in ${-diffMin}m`;
    const diffHr = Math.round(diffMin / 60);
    if (Math.abs(diffHr) < 24) return diffHr > 0 ? `${diffHr}h ago` : `in ${-diffHr}h`;
    const diffDay = Math.round(diffHr / 24);
    if (Math.abs(diffDay) < 14) return diffDay > 0 ? `${diffDay}d ago` : `in ${-diffDay}d`;
    return new Date(isoString).toLocaleDateString();
  }

  function esc(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function statusBadge(status) {
    const map = {
      available: "badge-ok",
      imported: "badge-ok",
      completed: "badge-ok",
      approved: "badge-info",
      processing: "badge-info",
      downloading: "badge-info",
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

  function emptyState({ title, description, actionHtml = "", iconSvg = "" }) {
    const icon = iconSvg || `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><circle cx="12" cy="12" r="9"/><line x1="9" y1="10" x2="15" y2="10"/><line x1="9" y1="14" x2="13" y2="14"/></svg>`;
    return `
      <div class="empty-state">
        <div class="empty-state-icon" aria-hidden="true">${icon}</div>
        <h3>${esc(title)}</h3>
        <p>${description}</p>
        ${actionHtml}
      </div>
    `;
  }

  function applyTheme(theme) {
    const next = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("rentarr-theme", next);
    } catch {}
    const sun = document.getElementById("theme-icon-sun");
    const moon = document.getElementById("theme-icon-moon");
    if (sun && moon) {
      sun.hidden = next !== "dark";
      moon.hidden = next === "dark";
    }
    window.dispatchEvent(new CustomEvent("rentarr:theme-change", { detail: { theme: next } }));
  }

  function initTheme() {
    const current = document.documentElement.dataset.theme === "light" ? "light" : "dark";
    applyTheme(current);
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.addEventListener("click", () => {
        const now = document.documentElement.dataset.theme === "light" ? "dark" : "light";
        applyTheme(now);
      });
    }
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
      const ver = document.getElementById("sidebar-version");
      if (ver && status.version) ver.textContent = `v${status.version}`;
    } catch {
      // ignore background status badge errors
    }
  }

  async function initOnboarding() {
    const dlg = document.getElementById("onboarding-dialog");
    if (!dlg || typeof dlg.showModal !== "function") return;
    try {
      const state = await api("/api/system/onboarding");
      if (!state.needs_onboarding) return;

      document.getElementById("ob-movie-dir").value = state.movie_directory || "";
      document.getElementById("ob-series-dir").value = state.series_directory || "";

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

      const finishSetup = (msg) => {
        dlg.close();
        toast(msg);
        window.dispatchEvent(new CustomEvent("rentarr:onboarding-complete"));
        refreshNavBadges();
        if (["/", "/indexers", "/downloads", "/settings"].includes(window.location.pathname)) {
          setTimeout(() => window.location.reload(), 450);
        }
      };

      document.getElementById("ob-skip-btn").addEventListener("click", async () => {
        const skipBtn = document.getElementById("ob-skip-btn");
        skipBtn.disabled = true;
        try {
          await api("/api/system/onboarding/skip", { method: "POST" });
          finishSetup("Added default indexers and built-in torrent downloader");
        } catch (err) {
          toast(err.message, "error");
          skipBtn.disabled = false;
        }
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

  function initShell() {
    initTheme();

    const toggleBtn = document.getElementById("mobile-menu-btn");
    const closeBtn = document.getElementById("sidebar-close-btn");
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebar-backdrop");

    const setSidebarOpen = (open) => {
      if (!sidebar || !backdrop) return;
      sidebar.classList.toggle("open", open);
      backdrop.classList.toggle("open", open);
    };

    if (toggleBtn) toggleBtn.addEventListener("click", () => setSidebarOpen(true));
    if (closeBtn) closeBtn.addEventListener("click", () => setSidebarOpen(false));
    if (backdrop) backdrop.addEventListener("click", () => setSidebarOpen(false));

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

      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          setSidebarOpen(false);
        }
        if (
          e.key === "/" &&
          !e.ctrlKey &&
          !e.metaKey &&
          !e.altKey &&
          !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)
        ) {
          e.preventDefault();
          topSearchInput.focus();
          topSearchInput.select();
        }
      });
    }

    refreshNavBadges();
    initOnboarding();
  }

  document.addEventListener("DOMContentLoaded", initShell);

  return {
    api,
    toast,
    confirm,
    formatBytes,
    formatSpeed,
    formatEta,
    relativeTime,
    esc,
    statusBadge,
    starIcon,
    emptyState,
    applyTheme,
    refreshNavBadges,
  };
})();
