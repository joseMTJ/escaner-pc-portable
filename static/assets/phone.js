/* Página del celular: captura, revisión del recorte y subida. */
"use strict";

const { url: appUrl, asset: appAsset } = window.EscanerPaths;
const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const roomId = (params.get("room") || "").trim();
const roomQuery = `room=${encodeURIComponent(roomId)}`;
const token = Math.random().toString(36).slice(2) + Date.now().toString(36);
const POLL_RETRY_MS = 500;
const CV_TIMEOUT_MS = 15000;
const DETECT_MAX = 900;       // lado mayor para detectar esquinas en el móvil
const UPLOAD_MAX = 3000;      // lado mayor antes de subir al servidor
const UPLOAD_QUALITY = 0.94;  // calidad JPEG en la redimensión previa
const HANDLE_HIT = 30;        // radio de toque de cada esquina (px de canvas)
const DEFAULT_QUAD = [[0.04, 0.04], [0.96, 0.04], [0.96, 0.96], [0.04, 0.96]];

const canvas = $("preview");
const ctx = canvas.getContext("2d");

let pendingKind = null;
let pendingMode = "gray";
let pendingFilter = "natural";
let view = null;              // {file, url, img, quad, detected, touched, busy}
let dragging = -1;

function setStatus(text, isAlert = false) {
  const el = $("status");
  el.textContent = text;
  el.className = isAlert ? "status alert" : "status";
}

function clearAlert() {
  document.body.classList.remove("alert");
  $("cardButtons").classList.remove("alert");
}

/* --------------------------- elegir captura -------------------------- */
function pick(kind, mode = "gray") {
  if (view && view.busy) return;
  resetPreview();
  pendingKind = kind;
  pendingMode = mode;
  pendingFilter = $("colorFilter") ? $("colorFilter").value : "natural";
  clearAlert();
  if (kind === "doc") warmMlDetector();
  setStatus("Abriendo cámara…", false);
  $("cam").click();
}

function resetPreview() {
  if (view && view.url) URL.revokeObjectURL(view.url);
  view = null;
  dragging = -1;
  $("cardPreview").hidden = true;
  $("cam").value = "";
}

/* --------------------------- esperar OpenCV -------------------------- */
function waitForCv(timeout = CV_TIMEOUT_MS) {
  return new Promise((resolve) => {
    const started = performance.now();
    const tick = () => {
      if (typeof cv !== "undefined" && cv && cv.Mat) return resolve(true);
      if (performance.now() - started > timeout) return resolve(false);
      setTimeout(tick, 120);
    };
    tick();
  });
}

/* ------------------------ detección de la hoja ----------------------- */
const ML_ASSET_BASE = appAsset("ml/");
let mlModulePromise = null;
let mlWarmPromise = null;

function loadMlDetector() {
  if (!mlModulePromise) {
    mlModulePromise = import(appAsset("ml/scanic-mlDetector.js")).catch((e) => {
      mlModulePromise = null;
      throw e;
    });
  }
  return mlModulePromise;
}

function warmMlDetector() {
  if (mlWarmPromise) return mlWarmPromise;
  mlWarmPromise = loadMlDetector()
    .then((m) => m.initializeMl({ assetBaseUrl: ML_ASSET_BASE }))
    .catch(() => { mlWarmPromise = null; });
  return mlWarmPromise;
}

async function detectWithMl(img, isCard = false) {
  try {
    const { detectDocumentMl } = await loadMlDetector();
    const res = await detectDocumentMl(img, { assetBaseUrl: ML_ASSET_BASE, minScore: 0.45 });
    if (!res || !res.success || !res.corners) return null;
    const nw = img.naturalWidth || img.width;
    const nh = img.naturalHeight || img.height;
    if (!nw || !nh) return null;
    const { topLeft, topRight, bottomRight, bottomLeft } = res.corners;
    const rawQuad = [
      [topLeft.x / nw, topLeft.y / nh],
      [topRight.x / nw, topRight.y / nh],
      [bottomRight.x / nw, bottomRight.y / nh],
      [bottomLeft.x / nw, bottomLeft.y / nh],
    ];
    if (typeof DocumentDetector !== "undefined" && DocumentDetector.refineFromNormalizedQuad) {
      const cvReady = typeof cv !== "undefined" && cv && cv.Mat ? cv : null;
      return DocumentDetector.refineFromNormalizedQuad(cvReady, img, rawQuad, { isCard });
    }
    return validateQuad(rawQuad) ? rawQuad : null;
  } catch (e) {
    return null;
  }
}

async function detectQuad(img, isCard = false) {
  const mlQuad = await detectWithMl(img, isCard);
  if (validateQuad(mlQuad)) {
    return { quad: mlQuad, source: "ia" };
  }

  const ready = await waitForCv();
  if (!ready || typeof DocumentDetector === "undefined") {
    return { quad: null, source: null, cvReady: ready };
  }
  try {
    const cvQuad = DocumentDetector.detectFromImage(cv, img, { isCard });
    if (validateQuad(cvQuad)) {
      return { quad: cvQuad, source: "cv" };
    }
    return { quad: null, source: null, cvReady: true };
  } catch (e) {
    return { quad: null, source: null, cvReady: true };
  }
}

function validateQuad(q) {
  if (!Array.isArray(q) || q.length !== 4) return false;
  let area = 0;
  for (let i = 0; i < 4; i++) {
    const [x1, y1] = q[i];
    const [x2, y2] = q[(i + 1) % 4];
    if (!Number.isFinite(x1) || !Number.isFinite(y1)) return false;
    if (x1 < -0.02 || x1 > 1.02 || y1 < -0.02 || y1 > 1.02) return false;
    area += x1 * y2 - x2 * y1;
  }
  return Math.abs(area / 2) >= 0.05;
}

/* ------------------------------ dibujo ------------------------------- */
function draw() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!view) return;
  ctx.drawImage(view.img, 0, 0, canvas.width, canvas.height);

  const q = view.quad;
  if (!q) return;
  const pts = q.map(([x, y]) => [x * canvas.width, y * canvas.height]);
  const color = view.detected ? "#22c55e" : "#fbbf24";

  ctx.beginPath();
  pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
  ctx.closePath();
  ctx.fillStyle = "rgba(34,197,94,.12)";
  ctx.fill();
  ctx.lineWidth = Math.max(2, canvas.width / 280);
  ctx.strokeStyle = color;
  ctx.stroke();

  const r = Math.max(7, canvas.width / 70);
  for (const [x, y] of pts) {
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = "#fff";
    ctx.fill();
    ctx.lineWidth = Math.max(2, r / 4);
    ctx.strokeStyle = color;
    ctx.stroke();
  }
}

function canvasPoint(ev) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: ((ev.clientX - rect.left) * canvas.width) / rect.width,
    y: ((ev.clientY - rect.top) * canvas.height) / rect.height,
  };
}

/* ----------------------------- vista previa -------------------------- */
async function openPreview(file) {
  if (view && view.url) URL.revokeObjectURL(view.url);

  const url = URL.createObjectURL(file);
  const img = new Image();
  img.src = url;
  try {
    if (img.decode) await img.decode();
    else await new Promise((res, rej) => { img.onload = res; img.onerror = rej; });
  } catch (e) {
    URL.revokeObjectURL(url);
    setStatus("❌ No se pudo leer la foto", true);
    return;
  }

  view = {
    file,
    url,
    img,
    quad: DEFAULT_QUAD.map((p) => p.slice()),
    detected: false,
    touched: false,
    busy: false,
  };

  const scale = Math.min(1, DETECT_MAX / Math.max(img.naturalWidth, img.naturalHeight));
  canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
  $("cardPreview").hidden = false;
  $("previewHint").textContent = "Detectando la hoja…";
  draw();

  const res = await detectQuad(img, false);
  if (!view || view.img !== img) return;

  if (res.quad) {
    view.quad = res.quad;
    view.detected = true;
    $("previewHint").textContent =
      res.source === "ia"
        ? "Esquinas detectadas (IA). Arrástralas si hace falta."
        : "Esquinas detectadas. Arrástralas si hace falta.";
  } else if (res.cvReady === false) {
    $("previewHint").textContent =
      "Sin detección automática. Ajusta las esquinas o envía la foto completa.";
  } else {
    $("previewHint").textContent =
      "No se detectó la hoja. Arrastra las esquinas o envía la foto completa.";
  }
  draw();
}

/* ------------------------------ subida ------------------------------- */
function setBusy(busy) {
  for (const id of ["btnPhoto", "btnDoc", "btnOriginal", "btnUse", "btnRetry"]) {
    $(id).disabled = busy;
  }
}

async function prepareUploadFile(file, existingImg = null) {
  let img = existingImg;
  let tempUrl = null;
  try {
    if (!img) {
      tempUrl = URL.createObjectURL(file);
      img = new Image();
      img.src = tempUrl;
      if (img.decode) await img.decode();
      else await new Promise((res, rej) => { img.onload = res; img.onerror = rej; });
    }

    const w = img.naturalWidth;
    const h = img.naturalHeight;
    const maxDim = Math.max(w, h);
    if (!maxDim || maxDim <= UPLOAD_MAX) return file;

    const scale = UPLOAD_MAX / maxDim;
    const out = document.createElement("canvas");
    out.width = Math.max(1, Math.round(w * scale));
    out.height = Math.max(1, Math.round(h * scale));
    out.getContext("2d").drawImage(img, 0, 0, out.width, out.height);

    const blob = await new Promise((res) => out.toBlob(res, "image/jpeg", UPLOAD_QUALITY));
    if (!blob || blob.size >= file.size) return file;
    return blob;
  } catch (e) {
    return file;
  } finally {
    if (tempUrl) URL.revokeObjectURL(tempUrl);
  }
}

async function upload() {
  const kind = pendingKind || "doc";
  const rawFile = (view && view.file) || $("cam").files[0];
  if (!rawFile) return;

  const mode = kind === "photo" ? "gray" : pendingMode;
  const label =
    kind === "photo" ? "FOTO" : mode === "original" ? "ESCANEO (ORIGINAL)" : "ESCANEO";

  // Solo se envían esquinas si la detección salió bien o el usuario las movió.
  let corners = null;
  if (kind === "doc" && view && view.quad && (view.detected || view.touched)) {
    corners = view.quad.map(([x, y]) => [+x.toFixed(4), +y.toFixed(4)]);
  }

  setStatus(`Optimizando ${label}…`, false);
  setBusy(true);

  try {
    const existingImg = view && view.file === rawFile ? view.img : null;
    const file = await prepareUploadFile(rawFile, existingImg);
    setStatus(`Subiendo ${label}… ${(file.size / 1024 / 1024).toFixed(2)} MB`, false);

    const fd = new FormData();
    fd.append("room", roomId);
    fd.append("file", file, rawFile.name || "captura.jpg");
    fd.append("kind", kind);
    if (kind === "doc") {
      fd.append("mode", mode);
      if (mode === "original") fd.append("filter", pendingFilter || "natural");
      if (corners) fd.append("corners", JSON.stringify(corners));
    }

    const r = await fetch(appUrl(`/upload?${roomQuery}`), { method: "POST", body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);

    let msg = `✅ ${j.filename} (${j.kb} KB)`;
    if (j.pdf) msg += ` · PDF: ${j.pdf}`;
    setStatus(msg, false);
    resetPreview();
    pendingKind = null;
  } catch (e) {
    setStatus("❌ Error: " + e.message, true);
  } finally {
    setBusy(false);
  }
}

async function onFile() {
  const file = $("cam").files[0];
  if (!file) return;
  if (ciStep > 0) { await ciOpenPreview(file); return; }   // modo CI
  if ((pendingKind || "doc") === "photo") { await upload(); return; }
  await openPreview(file);
}

/* ---------------------------- long-poll ----------------------------- */
async function waitForCommand() {
  if (!roomId) return;
  try {
    const r = await fetch(appUrl(`/phone/poll/${token}?${roomQuery}`), { cache: "no-store" });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    $("dot").classList.add("on");
    $("conn").textContent = "Conectado con la laptop";

    if (j.cmd && j.cmd.action === "capture") {
      if (j.cmd.kind === "ci") {
        // Modo escaneo CI — flujo de dos pasos
        pendingFilter = j.cmd.filter || ($("colorFilter") ? $("colorFilter").value : "natural");
        if ($("cardCI").hidden) enterCIMode(pendingFilter);
        if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
        document.body.classList.add("alert");
        $("ciStatus").textContent = "🔔 La laptop pide escanear el CI.";
      } else {
        if (view && !view.busy) resetPreview();
        pendingKind = j.cmd.kind || "doc";
        pendingMode = j.cmd.mode || "gray";
        pendingFilter = j.cmd.filter || ($("colorFilter") ? $("colorFilter").value : "natural");
        if ($("colorFilter") && j.cmd.filter) $("colorFilter").value = j.cmd.filter;
        $("cam").click(); // algunos navegadores lo permiten; si no, se avisa abajo

        if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
        document.body.classList.add("alert");
        $("cardButtons").classList.add("alert");

        const tipo =
          pendingKind === "photo" ? "FOTO" : pendingMode === "original" ? "ESCANEO (ORIGINAL)" : "ESCANEO";
        setStatus(`🔔 La laptop pide ${tipo}. Toca aquí para abrir la cámara.`, true);

        const btn =
          pendingKind === "photo" ? $("btnPhoto") : pendingMode === "original" ? $("btnOriginal") : $("btnDoc");
        const original = btn.innerHTML;
        btn.innerHTML = `👇 TOCA AQUÍ PARA ${tipo}`;
        setTimeout(() => {
          if (btn.innerHTML.includes("TOCA AQUÍ")) btn.innerHTML = original;
        }, 10000);
      }
    }
  } catch (e) {
    $("dot").classList.remove("on");
    $("conn").textContent = "Reconectando…";
  }
  setTimeout(waitForCommand, POLL_RETRY_MS);
}

/* --------------------- arrastre de las esquinas --------------------- */
canvas.addEventListener("pointerdown", (ev) => {
  if (!view || view.busy || !view.quad) return;
  const p = canvasPoint(ev);
  let best = -1;
  let bestDist = HANDLE_HIT;
  view.quad.forEach(([x, y], i) => {
    const d = Math.hypot(x * canvas.width - p.x, y * canvas.height - p.y);
    if (d < bestDist) {
      bestDist = d;
      best = i;
    }
  });
  if (best < 0) return;
  dragging = best;
  try {
    canvas.setPointerCapture(ev.pointerId);
  } catch (e) {
    // puntero ya liberado: el arrastre sigue funcionando con pointermove
  }
  ev.preventDefault();
});

canvas.addEventListener("pointermove", (ev) => {
  if (dragging < 0 || !view) return;
  const p = canvasPoint(ev);
  view.quad[dragging] = [
    Math.min(1, Math.max(0, p.x / canvas.width)),
    Math.min(1, Math.max(0, p.y / canvas.height)),
  ];
  view.touched = true;
  $("previewHint").textContent = "Recorte manual. Suelta y pulsa «Usar esta foto».";
  draw();
  ev.preventDefault();
});

for (const type of ["pointerup", "pointercancel"]) {
  canvas.addEventListener(type, () => { dragging = -1; });
}

/* ------------------------------ arranque ---------------------------- */
$("btnPhoto").addEventListener("click", () => pick("photo"));
$("btnDoc").addEventListener("click", () => pick("doc", "gray"));
$("btnOriginal").addEventListener("click", () => pick("doc", "original"));
$("btnUse").addEventListener("click", () => upload());
$("btnRetry").addEventListener("click", () => {
  if (view && view.busy) return;
  resetPreview();
  $("cam").click();
});
$("cam").addEventListener("change", onFile);
$("roomForm").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const next = $("roomInput").value.trim();
  if (next) location.href = appUrl(`/phone?room=${encodeURIComponent(next)}`);
});

/* ========================= CI FLOW ========================= */
let ciStep = 0;          // 0=inactivo, 1=cara, 2=reverso
let ciFrontFile = null;
let ciFrontCorners = null;
let ciBackFile = null;
let ciBackCorners = null;
let ciDragging = -1;
let ciView = null;       // {file, url, img, quad, detected, touched}

const ciCanvas = $("ciCanvas");
const ciCtx = ciCanvas ? ciCanvas.getContext("2d") : null;

function enterCIMode(filterVal) {
  ciStep = 1;
  ciFrontFile = null; ciFrontCorners = null;
  ciBackFile = null;  ciBackCorners = null;
  ciView = null;
  warmMlDetector();
  if (filterVal && $("colorFilter")) $("colorFilter").value = filterVal;
  $("cardButtons").hidden = true;
  $("cardPreview").hidden = true;
  $("cardCI").hidden = false;
  $("ciPreviewWrap").hidden = true;
  $("ciActions").hidden = true;
  $("ciStepLabel").textContent = "Paso 1/2 — Fotografía la CARA del CI";
  $("ciHint").textContent = "Coloca el CI sobre fondo oscuro.";
  $("ciStatus").textContent = "";
  $("btnCICapture").disabled = false;
  $("btnCICancel").disabled = false;
}

function exitCIMode() {
  if (ciView && ciView.url) URL.revokeObjectURL(ciView.url);
  ciView = null; ciStep = 0;
  $("cardCI").hidden = true;
  $("cardButtons").hidden = false;
  clearAlert();
}

async function ciOpenPreview(file) {
  if (ciView && ciView.url) URL.revokeObjectURL(ciView.url);
  const url = URL.createObjectURL(file);
  const img = new Image();
  img.src = url;
  try {
    if (img.decode) await img.decode();
    else await new Promise((res, rej) => { img.onload = res; img.onerror = rej; });
  } catch {
    URL.revokeObjectURL(url);
    $("ciStatus").textContent = "❌ No se pudo leer la foto";
    return;
  }
  ciView = { file, url, img, quad: DEFAULT_QUAD.map(p => p.slice()), detected: false, touched: false };
  const scale = Math.min(1, DETECT_MAX / Math.max(img.naturalWidth, img.naturalHeight));
  ciCanvas.width  = Math.max(1, Math.round(img.naturalWidth  * scale));
  ciCanvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
  $("ciPreviewWrap").hidden = false;
  $("ciActions").hidden = false;
  $("ciHint").textContent = "Detectando esquinas del CI…";
  ciDraw();

  const res = await detectQuad(img, true);
  if (!ciView || ciView.img !== img) return;
  if (res.quad) {
    ciView.quad = res.quad; ciView.detected = true;
    $("ciHint").textContent =
      res.source === "ia"
        ? "Esquinas detectadas (IA). Ajusta si hace falta."
        : "Esquinas detectadas. Ajusta si hace falta.";
  } else {
    $("ciHint").textContent = "No se detectó el CI. Ajusta las esquinas manualmente.";
  }
  ciDraw();
}

function ciDraw() {
  if (!ciCtx || !ciView) return;
  ciCtx.clearRect(0, 0, ciCanvas.width, ciCanvas.height);
  ciCtx.drawImage(ciView.img, 0, 0, ciCanvas.width, ciCanvas.height);
  const q = ciView.quad;
  if (!q) return;
  const pts = q.map(([x, y]) => [x * ciCanvas.width, y * ciCanvas.height]);
  const color = ciView.detected ? "#22c55e" : "#fbbf24";
  ciCtx.beginPath();
  pts.forEach(([x, y], i) => i ? ciCtx.lineTo(x, y) : ciCtx.moveTo(x, y));
  ciCtx.closePath();
  ciCtx.fillStyle = "rgba(124,58,237,.12)"; ciCtx.fill();
  ciCtx.lineWidth = Math.max(2, ciCanvas.width / 280);
  ciCtx.strokeStyle = color; ciCtx.stroke();
  const r = Math.max(7, ciCanvas.width / 70);
  for (const [x, y] of pts) {
    ciCtx.beginPath(); ciCtx.arc(x, y, r, 0, Math.PI * 2);
    ciCtx.fillStyle = "#fff"; ciCtx.fill();
    ciCtx.lineWidth = Math.max(2, r / 4); ciCtx.strokeStyle = color; ciCtx.stroke();
  }
}

// Arrastre de esquinas en el canvas CI
ciCanvas && ciCanvas.addEventListener("pointerdown", ev => {
  if (!ciView || !ciView.quad) return;
  const rect = ciCanvas.getBoundingClientRect();
  const px = (ev.clientX - rect.left) * ciCanvas.width  / rect.width;
  const py = (ev.clientY - rect.top)  * ciCanvas.height / rect.height;
  let best = -1, bestDist = HANDLE_HIT;
  ciView.quad.forEach(([x, y], i) => {
    const d = Math.hypot(x * ciCanvas.width - px, y * ciCanvas.height - py);
    if (d < bestDist) { bestDist = d; best = i; }
  });
  if (best < 0) return;
  ciDragging = best;
  try { ciCanvas.setPointerCapture(ev.pointerId); } catch {}
  ev.preventDefault();
});
ciCanvas && ciCanvas.addEventListener("pointermove", ev => {
  if (ciDragging < 0 || !ciView) return;
  const rect = ciCanvas.getBoundingClientRect();
  ciView.quad[ciDragging] = [
    Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width)),
    Math.min(1, Math.max(0, (ev.clientY - rect.top)  / rect.height)),
  ];
  ciView.touched = true; ciDraw(); ev.preventDefault();
});
["pointerup", "pointercancel"].forEach(t =>
  ciCanvas && ciCanvas.addEventListener(t, () => { ciDragging = -1; }));

async function ciConfirm() {
  if (!ciView) return;
  const corners = (ciView.detected || ciView.touched)
    ? ciView.quad.map(([x, y]) => [+x.toFixed(4), +y.toFixed(4)])
    : null;

  if (ciStep === 1) {
    ciFrontFile    = await prepareUploadFile(ciView.file, ciView.img);
    ciFrontCorners = corners;
    ciStep = 2;
    if (ciView.url) URL.revokeObjectURL(ciView.url);
    ciView = null;
    $("ciPreviewWrap").hidden = true;
    $("ciActions").hidden = true;
    $("ciStepLabel").textContent = "Paso 2/2 — Fotografía el REVERSO del CI";
    $("ciHint").textContent = "Dale la vuelta al CI y fotografía el reverso.";
    $("ciStatus").textContent = "✅ Cara guardada. Ahora fotografía el reverso.";
    $("cam").value = "";
  } else {
    ciBackFile    = await prepareUploadFile(ciView.file, ciView.img);
    ciBackCorners = corners;
    await uploadCI();
  }
}

async function uploadCI() {
  $("ciStatus").textContent = "⏳ Generando PDF del CI…";
  for (const id of ["btnCIUse","btnCIRetry","btnCICapture","btnCICancel"]) $$(id).disabled = true;
  try {
    const filter = $("colorFilter") ? $("colorFilter").value : "natural";
    const fd = new FormData();
    fd.append("room",  roomId);
    fd.append("front", ciFrontFile, "ci_front.jpg");
    fd.append("back",  ciBackFile,  "ci_back.jpg");
    fd.append("filter", filter);
    if (ciFrontCorners) fd.append("corners_front", JSON.stringify(ciFrontCorners));
    if (ciBackCorners)  fd.append("corners_back",  JSON.stringify(ciBackCorners));
    const r = await fetch(appUrl(`/upload-ci?${roomQuery}`), { method: "POST", body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    $("ciStatus").textContent = `✅ PDF generado: ${j.filename} (${j.size_kb} KB)`;
    setTimeout(exitCIMode, 3000);
  } catch (e) {
    $("ciStatus").textContent = "❌ Error: " + e.message;
    for (const id of ["btnCIUse","btnCIRetry","btnCICapture","btnCICancel"]) $$(id).disabled = false;
  }
}

// Helper: $(id) puede devolver null si el elemento no existe aún;
// para los botones CI usamos $$ que sólo accede cuando ya existe.
function $$(id) { return document.getElementById(id); }

$("btnCIStart") && $("btnCIStart").addEventListener("click", () =>
  enterCIMode($("colorFilter") ? $("colorFilter").value : "natural"));
$("btnCICapture") && $("btnCICapture").addEventListener("click", () => {
  $("cam").value = "";
  $("cam").click();
});
$("btnCIUse")    && $("btnCIUse").addEventListener("click", ciConfirm);
$("btnCIRetry")  && $("btnCIRetry").addEventListener("click", () => {
  if (ciView && ciView.url) URL.revokeObjectURL(ciView.url);
  ciView = null;
  $("ciPreviewWrap").hidden = true;
  $("ciActions").hidden = true;
  $("ciStatus").textContent = "";
  $("cam").value = "";
  $("cam").click();
});
$("btnCICancel") && $("btnCICancel").addEventListener("click", exitCIMode);

if (!roomId) {
  $("cardRoom").hidden = false;
  $("cardConn").hidden = true;
  $("cardButtons").hidden = true;
} else {
  $("roomLabel").textContent = roomId;
  waitForCommand();
  setTimeout(warmMlDetector, 600);
}
