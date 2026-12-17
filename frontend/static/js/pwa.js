(() => {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
    });
  }

  const isStandalone = () =>
    window.matchMedia("(display-mode: standalone)").matches ||
    window.navigator.standalone === true;

  if (isStandalone()) return;

  const ua = navigator.userAgent.toLowerCase();
  const isIOS =
    /iphone|ipad|ipod/.test(ua) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

  let deferredPrompt = null;
  let installBtn = null;

  function ensureInstallButton() {
    if (installBtn) return installBtn;
    installBtn = document.createElement("button");
    installBtn.type = "button";
    installBtn.id = "mediq-install-btn";
    installBtn.textContent = "Install MediQ App";
    Object.assign(installBtn.style, {
      position: "fixed",
      right: "16px",
      bottom: "16px",
      zIndex: "9999",
      background: "#0d9488",
      color: "#ffffff",
      border: "none",
      borderRadius: "999px",
      padding: "0.7rem 1.15rem",
      fontSize: "0.9rem",
      fontWeight: "700",
      boxShadow: "0 8px 24px rgba(15, 23, 42, 0.25)",
      cursor: "pointer",
    });
    installBtn.addEventListener("click", async () => {
      if (!deferredPrompt) return;
      deferredPrompt.prompt();
      await deferredPrompt.userChoice;
      deferredPrompt = null;
      installBtn.remove();
      installBtn = null;
    });
    document.body.appendChild(installBtn);
    return installBtn;
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    if (document.body) ensureInstallButton();
    else window.addEventListener("DOMContentLoaded", ensureInstallButton, { once: true });
  });

  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    if (installBtn) {
      installBtn.remove();
      installBtn = null;
    }
  });

  // iOS Safari does not support beforeinstallprompt — show a one-time dismissible tip
  if (isIOS && !localStorage.getItem("mediq_ios_hint_dismissed")) {
    const showHint = () => {
      const bar = document.createElement("div");
      Object.assign(bar.style, {
        position: "fixed",
        left: "12px",
        right: "12px",
        bottom: "12px",
        zIndex: "9999",
        background: "#0f172a",
        color: "#f8fafc",
        borderRadius: "12px",
        padding: "0.75rem 0.9rem",
        fontSize: "0.84rem",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "0.75rem",
        boxShadow: "0 8px 24px rgba(15, 23, 42, 0.35)",
      });
      bar.innerHTML = `<span>Install <strong>MediQ</strong>: tap <strong>Share</strong> → <strong>Add to Home Screen</strong>.</span>`;
      const close = document.createElement("button");
      close.type = "button";
      close.textContent = "×";
      Object.assign(close.style, {
        background: "transparent",
        color: "#94a3b8",
        border: "none",
        fontSize: "1.25rem",
        lineHeight: "1",
        cursor: "pointer",
      });
      close.addEventListener("click", () => {
        localStorage.setItem("mediq_ios_hint_dismissed", "1");
        bar.remove();
      });
      bar.appendChild(close);
      document.body.appendChild(bar);
    };
    if (document.body) showHint();
    else window.addEventListener("DOMContentLoaded", showHint, { once: true });
  }
})();