/* Panel de la laptop: QR por sala, disparo remoto y galería aislada. */
"use strict";

const appUrl = window.EscanerPaths.url;
const $ = (id) => document.getElementById(id);
const POLL_MS = 3000;
const params = new URLSearchParams(location.search);
const roomId = (params.get("room") || "").trim();
const roomQuery = `room=${encodeURIComponent(roomId)}`;

const esc = (s) =>
  String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));

const pathOf = (name) => name.split("/").map(encodeURIComponent).join("/");

function setStatus(text) {
  $("status").textContent = text;
}

/* --------------------------- conexión / QR --------------------------- */
function initUI() {
  if (!roomId) {
    location.replace(appUrl("/laptop"));
    return;
  }

  $("roomCode").textContent = roomId;
  $("roomInput").value = roomId;

  const phonePath = appUrl(`/phone?${roomQuery}`);
  const phoneUrl = `${location.origin}${phonePath}`;
  $("phoneUrl").textContent = phoneUrl;
  $("phoneLink").href = phonePath;

  const qrBox = $("qr");
  qrBox.innerHTML = "";
  try {
    if (typeof QRCode === "undefined") throw new Error("QRCode no cargado");
    new QRCode(qrBox, {
      text: phoneUrl,
      width: 200,
      height: 200,
      colorDark: "#000000",
      colorLight: "#ffffff",
      correctLevel: QRCode.CorrectLevel.H,
    });
  } catch (e) {
    qrBox.innerHTML =
      `<p class="muted" style="font-size:11px;text-align:center">${esc(phoneUrl)}</p>`;
  }
}

/* ------------------------------- disparo ----------------------------- */
async function trigger(kind, mode = "gray") {
  const filter = $("colorFilter") ? $("colorFilter").value : "natural";
  const isCi = kind === "ci";
  const label =
    isCi ? "CI" :
    kind === "photo" ? "FOTO" :
    mode === "original" ? `ESCANEO (ORIGINAL: ${filter})` : "ESCANEO";
  setStatus(`Pidiendo ${label} al celular…`);
  try {
    const payload = { room: roomId, kind: isCi ? "ci" : kind, mode: isCi ? "ci" : mode };
    if (!isCi && kind === "doc" && mode === "original") payload.filter = filter;
    if (isCi) payload.filter = filter;
    const r = await fetch(appUrl(`/trigger?${roomQuery}`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    setStatus(j.sent
      ? `Orden (${label}) enviada a ${j.sent} celular(es) en sala ${roomId}.`
      : `Ningún celular conectado en la sala ${roomId}. Abre el enlace en el celular.`);
  } catch (e) {
    setStatus("Error: " + e.message);
  }
}

/* ------------------------------- galería ----------------------------- */
async function refresh() {
  if (!roomId) return;
  try {
    const r = await fetch(appUrl(`/files?${roomQuery}`));
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    const files = j.files || [];
    const gallery = $("gallery");
    if (!files.length) {
      gallery.innerHTML = '<p class="muted">Todavía no hay archivos en esta sala.</p>';
      return;
    }
    gallery.innerHTML = files.map((f) => {
      const isPdf = f.name.toLowerCase().endsWith(".pdf");
      const url = appUrl(`/download/${pathOf(f.name)}?${roomQuery}`);
      const thumb = isPdf
        ? ""
        : `<img src="${appUrl(`/thumb/${pathOf(f.name)}?${roomQuery}&t=${f.mtime}`)}" alt="">`;
      const pdfBtn = isPdf
        ? ""
        : `<button class="btn-red" data-act="pdf" data-name="${esc(f.name)}">PDF</button>`;
      return `<div class="item">
        <button class="del" title="Borrar" data-act="del" data-name="${esc(f.name)}">✕</button>
        ${thumb}
        <span class="tag ${isPdf ? "pdf" : ""}">${isPdf ? "PDF" : "JPG"}</span>
        <div class="name" title="${esc(f.name)}">${esc(f.name)}</div>
        <div class="size">${(f.size / 1024).toFixed(0)} KB</div>
        <div class="actions">
          <a href="${url}" target="_blank"><button class="btn-blue">Abrir</button></a>
          ${pdfBtn}
        </div>
      </div>`;
    }).join("");
  } catch (e) {
    setStatus("Error: " + e.message);
  }
}

/* ------------------------------- acciones ---------------------------- */
async function makePdf(name) {
  setStatus("Generando PDF < 500 KB…");
  try {
    const r = await fetch(appUrl(`/make-pdf?${roomQuery}`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ room: roomId, file: name }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    setStatus(`PDF creado: ${j.filename} (${j.size_kb} KB)`);
    refresh();
  } catch (e) {
    setStatus("Error: " + e.message);
  }
}

async function delFile(name) {
  if (!confirm(`¿Borrar "${name}"?`)) return;
  try {
    const r = await fetch(appUrl(`/delete?${roomQuery}`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ room: roomId, file: name }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    setStatus("Borrado: " + name);
    refresh();
  } catch (e) {
    setStatus("Error: " + e.message);
  }
}

async function deleteAll() {
  if (!confirm(`¿Borrar TODOS los archivos de la sala ${roomId}? Esta acción no se puede deshacer.`)) return;
  try {
    const r = await fetch(appUrl(`/delete-all?${roomQuery}`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ room: roomId }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    setStatus(`Borrados ${j.deleted} archivo(s).`);
    refresh();
  } catch (e) {
    setStatus("Error: " + e.message);
  }
}

/* ------------------------------- arranque ---------------------------- */
$("roomForm").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const next = $("roomInput").value.trim();
  if (next) location.href = appUrl(`/laptop?room=${encodeURIComponent(next)}`);
});
$("btnNewRoom").addEventListener("click", () => {
  location.href = appUrl("/laptop");
});

$("btnPhoto").addEventListener("click", () => trigger("photo"));
$("btnDoc").addEventListener("click", () => trigger("doc", "gray"));
$("btnOriginal").addEventListener("click", () => trigger("doc", "original"));
$("btnCI").addEventListener("click", () => trigger("ci", "ci"));
$("btnDeleteAll").addEventListener("click", deleteAll);

$("gallery").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-act]");
  if (!btn) return;
  const name = btn.dataset.name;
  if (btn.dataset.act === "del") delFile(name);
  else if (btn.dataset.act === "pdf") makePdf(name);
});

document.addEventListener("DOMContentLoaded", initUI);
refresh();
setInterval(refresh, POLL_MS);
