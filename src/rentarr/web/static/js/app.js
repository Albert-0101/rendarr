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
    setTimeout(() => node.remove(), 3800);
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
    const toggleBtn = document.getElementById("mobile-menu-btn");
    const sidebar = document.getElementById("sidebar");
    if (toggleBtn && sidebar) {
      toggleBtn.addEventListener("click", () => sidebar.classList.toggle("open"));
    }

    const topSearchForm = document.getElementById("topbar-search-form");
    if (topSearchForm) {
      topSearchForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const q = document.getElementById("topbar-search-input").value.trim();
        if (q) {
          window.location.href = `/discover?q=${encodeURIComponent(q)}`;
        }
      });
    }

    initOnboarding();
  }

  document.addEventListener("DOMContentLoaded", initShell);

  return { api, toast, formatBytes, formatSpeed, formatEta, esc, statusBadge };
})();
