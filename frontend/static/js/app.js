const MediQ = (() => {
  const TOKEN_KEY = "mediq_access_token";
  const USER_KEY = "mediq_user";

  function getToken() {
    return localStorage.getItem(TOKEN_KEY);
  }

  function getUser() {
    try {
      const raw = localStorage.getItem(USER_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  function saveSession(authResponse) {
    localStorage.setItem(TOKEN_KEY, authResponse.access_token);
    localStorage.setItem(USER_KEY, JSON.stringify(authResponse.user));
  }

  function logout() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    window.location.href = "/login";
  }

  function roleHome(role) {
    const map = {
      patient: "/book",
      reception: "/reception",
      doctor: "/doctor",
      admin: "/admin",
    };
    return map[role] || "/login";
  }

  function requireAuth(allowedRoles = []) {
    const token = getToken();
    const user = getUser();
    if (!token || !user) {
      window.location.href = "/login";
      return null;
    }
    if (allowedRoles.length > 0 && !allowedRoles.includes(user.role)) {
      window.location.href = roleHome(user.role);
      return null;
    }
    return user;
  }

  async function api(path, options = {}) {
    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    };
    const token = getToken();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const res = await fetch(path, {
      ...options,
      headers,
      body:
        options.body && typeof options.body !== "string"
          ? JSON.stringify(options.body)
          : options.body,
    });

    if (res.status === 401 && !window.location.pathname.startsWith("/login")) {
      logout();
      throw new Error("Session expired. Redirecting to login.");
    }

    const contentType = res.headers.get("content-type") || "";
    const data = contentType.includes("application/json")
      ? await res.json()
      : await res.text();

    if (!res.ok) {
      const msg =
        (data && typeof data === "object" && data.detail) ||
        (typeof data === "string" && data) ||
        `Request failed (${res.status})`;
      throw new Error(msg);
    }
    return data;
  }

  async function loadFacilityConfig() {
    try {
      const cfg = await api("/api/auth/config");
      document.querySelectorAll("[data-facility-name]").forEach((el) => {
        el.textContent = cfg.facility_name;
      });
      document.querySelectorAll("[data-facility-mode]").forEach((el) => {
        el.textContent =
          cfg.facility_mode === "clinic"
            ? "Clinic Mode"
            : "Multi-Specialty Hospital";
      });
      return cfg;
    } catch {
      return null;
    }
  }

  function connectSSE(onEvent, statusDotId = "live-dot", statusLabelId = "live-label") {
    const events = [
      "queue_updated",
      "token_called",
      "delay_reported",
      "doctor_availability",
      "facility_updated",
      "rules_updated",
      "doctor_created",
    ];

    const dot = document.getElementById(statusDotId);
    const label = document.getElementById(statusLabelId);
    const es = new EventSource("/api/stream/queue");

    const setStatus = (state, text) => {
      if (dot) {
        dot.classList.remove("connected", "reconnecting");
        if (state) dot.classList.add(state);
      }
      if (label) label.textContent = text;
    };

    es.onopen = () => setStatus("connected", "Live SSE");
    es.onerror = () => setStatus("reconnecting", "Reconnecting...");

    events.forEach((evtName) => {
      es.addEventListener(evtName, (e) => {
        try {
          const parsed = JSON.parse(e.data);
          onEvent(evtName, parsed.data || {}, parsed);
        } catch {
          onEvent(evtName, {}, null);
        }
      });
    });

    return es;
  }

  function toast(message, type = "info") {
    let container = document.getElementById("toast-container");
    if (!container) {
      container = document.createElement("div");
      container.id = "toast-container";
      document.body.appendChild(container);
    }
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function playChime() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const notes = [659.25, 880.0];
      notes.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.08, ctx.currentTime + idx * 0.16);
        gain.gain.exponentialRampToValueAtTime(
          0.001,
          ctx.currentTime + idx * 0.16 + 0.35
        );
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(ctx.currentTime + idx * 0.16);
        osc.stop(ctx.currentTime + idx * 0.16 + 0.36);
      });
    } catch {
      // Browser autoplay policy may require user interaction first
    }
  }

  function todayISO() {
    const d = new Date();
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${yyyy}-${mm}-${dd}`;
  }

  return {
    getToken,
    getUser,
    saveSession,
    logout,
    roleHome,
    requireAuth,
    api,
    loadFacilityConfig,
    connectSSE,
    toast,
    escapeHtml,
    playChime,
    todayISO,
  };
})();