/* ============================================================
   Site configuration — the only file you edit per deployment.

   Local development: leave API_BASE empty. The page talks to the
   FastAPI server on http://localhost:8000 automatically.

   Production: either
     a) set API_BASE to your Render URL, e.g.
        "https://orbit-api.onrender.com", or
     b) leave it empty and let vercel.json proxy /api/* to Render.

   Nothing secret belongs here. This file is public.
   ============================================================ */
(function () {
  var API_BASE = "";

  var isLocal = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
  if (!API_BASE && isLocal) API_BASE = "http://localhost:8000";

  window.__ORBIT_API__ = API_BASE.replace(/\/+$/, "");
})();
