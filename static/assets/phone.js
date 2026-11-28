/* Página del celular: captura, revisión del recorte y subida. */
"use strict";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const roomId = (params.get("room") || "").trim();
const roomQuery = `room=${encodeURIComponent(roomId)}`;
const token = Math.random().toString(36).slice(2) + Date.now().toString(36);
const POLL_RETRY_MS = 500;
const CV_TIMEOUT_MS = 15000;
const DETECT_MAX = 900;       // lado mayor para detectar esquinas en el móvil
const UPLOAD_MAX = 2000;      // lado mayor antes de subir al servidor
const UPLOAD_QUALITY = 0.92;  // calidad JPEG en la redimensión previa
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
function detectQuad(img) {
  if (typeof jscanify === "undefined") return null;

  const scale = Math.min(
    1,
    DETECT_MAX / Math.max(img.naturalWidth, img.naturalHeight)
  );
  const w = Math.max(1, Math.round(img.naturalWidth * scale));
  const h = Math.max(1, Math.round(img.naturalHeight * scale));

  const scratch = document.createElement("canvas");
  scratch.width = w;
  scratch.height = h;
  scratch.getContext("2d").drawImage(img, 0, 0, w, h);

  const mat = cv.imread(scratch);
  let contour = null;
  try {
    const scanner = new jscanify();
    contour = scanner.findPaperContour(mat);
    // findPaperContour ya liberó el MatVector: puede devolver un Mat vacío.
    if (!contour || !contour.data32S || contour.data32S.length < 8) return null;

    const p = scanner.getCornerPoints(contour);
    const pts = [p.topLeftCorner, p.topRightCorner, p.bottomRightCorner, p.bottomLeftCorner];
    if (pts.some((q) => !q || !Number.isFinite(q.x) || !Number.isFinite(q.y))) return null;
    return pts.map((q) => [q.x / w, q.y / h]);
  } catch (e) {
    return null;
  } finally {
    if (contour) contour.delete();
    mat.delete();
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

  const ready = await waitForCv();
  if (!view || view.img !== img) return;

  const quad = ready ? detectQuad(img) : null;
  if (validateQuad(quad)) {
    view.quad = quad;
    view.detected = true;
    $("previewHint").textContent = "Esquinas detectadas. Arrástralas si hace falta.";
  } else if (!ready) {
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

    const r = await fetch(`/upload?${roomQuery}`, { method: "POST", body: fd });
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
  if ((pendingKind || "doc") === "photo") {
    await upload();
    return;
  }
  await openPreview(file);
}

/* ---------------------------- long-poll ----------------------------- */
async function waitForCommand() {
  if (!roomId) return;
  try {
    const r = await fetch(`/phone/poll/${token}?${roomQuery}`, { cache: "no-store" });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    $("dot").classList.add("on");
    $("conn").textContent = "Conectado con la laptop";

    if (j.cmd && j.cmd.action === "capture") {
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
  if (next) location.href = `/phone?room=${encodeURIComponent(next)}`;
});

if (!roomId) {
  $("cardRoom").hidden = false;
  $("cardConn").hidden = true;
  $("cardButtons").hidden = true;
} else {
  $("roomLabel").textContent = roomId;
  waitForCommand();
}
