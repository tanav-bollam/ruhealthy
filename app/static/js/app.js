// RUHealthy: small progressive enhancements. Every page works without this file.
(function () {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    // Pickers and filter chips submit their form on change (the Apply button still works).
    document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
      el.addEventListener("change", function () { if (el.form) el.form.requestSubmit(); });
    });

    // Tall segmented bar: size each block by its share (inline style attributes are blocked by CSP,
    // but setting element.style from script is allowed).
    document.querySelectorAll(".seg[data-pct]").forEach(function (seg) {
      seg.style.flexGrow = String(parseFloat(seg.dataset.pct) || 0);
    });

    // Logging out drops cached pages, so a shared browser never shows the previous user's nav offline.
    document.querySelectorAll("form[action$='/logout']").forEach(function (f) {
      f.addEventListener("submit", function () {
        if (window.caches) caches.keys().then(function (ks) { ks.forEach(function (k) { caches.delete(k); }); });
      });
    });

    // "Back" links go back in history when there is somewhere to go back to.
    document.querySelectorAll("[data-back]").forEach(function (a) {
      a.addEventListener("click", function (e) {
        if (history.length > 1 && document.referrer.indexOf(location.origin) === 0) { e.preventDefault(); history.back(); }
      });
    });
  });

  // PWA: register the service worker (served from /sw.js so it controls the whole site).
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () { /* offline support is optional */ });
    });
  }
})();
