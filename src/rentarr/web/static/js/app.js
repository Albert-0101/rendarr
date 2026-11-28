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
  }

  document.addEventListener("DOMContentLoaded", initShell);

  return { api, toast, formatBytes, formatSpeed, formatEta, esc, statusBadge };
})();
