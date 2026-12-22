/* Utilidades del frontend para construir rutas internas respetando APP_BASE_PATH. */
(function () {
  "use strict";

  const raw = typeof window.APP_BASE_PATH === "string" ? window.APP_BASE_PATH.trim() : "";
  let basePath = "";

  if (raw && raw !== "/") {
    const clean = raw.replace(/\/+$/, "");
    const segments = clean.split("/").slice(1);
    const valid =
      clean.startsWith("/") &&
      !clean.startsWith("//") &&
      !/[\\?#%]/.test(clean) &&
      segments.length > 0 &&
      segments.every((seg) => seg !== "" && seg !== "." && seg !== ".." && /^[A-Za-z0-9._~-]+$/.test(seg));
    if (valid) basePath = clean;
  }

  window.APP_BASE_PATH = basePath;

  function appUrl(path) {
    if (typeof path !== "string" || !path.startsWith("/") || path.startsWith("//")) {
      throw new Error("Ruta interna no válida: " + path);
    }
    return basePath + path;
  }

  function appAsset(rel) {
    const clean = String(rel || "").replace(/^\/+/, "");
    return appUrl("/assets/" + clean);
  }

  window.EscanerPaths = Object.freeze({
    basePath,
    url: appUrl,
    asset: appAsset,
  });
})();
