"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.resolve(__dirname, "..");
const ASSETS = path.join(ROOT, "static", "assets");
const appPathSrc = fs.readFileSync(path.join(ASSETS, "app-path.js"), "utf8");
const laptopSrc = fs.readFileSync(path.join(ASSETS, "laptop.js"), "utf8");
const phoneSrc = fs.readFileSync(path.join(ASSETS, "phone.js"), "utf8");

function loadPaths(rawBase) {
  const sandbox = { console, APP_BASE_PATH: rawBase };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(appPathSrc, sandbox, { filename: "app-path.js" });
  return sandbox;
}

function runLaptop(rawBase) {
  const fetched = [];
  const qr = [];
  const domListeners = {};
  const elements = {};
  const files = [{ name: "Documentos/a b.jpg", size: 2048, mtime: 123 }];

  function el(id) {
    if (!elements[id]) {
      elements[id] = {
        id,
        textContent: "",
        value: "",
        innerHTML: "",
        href: "",
        hidden: false,
        disabled: false,
        dataset: {},
        classList: { add() {}, remove() {} },
        _listeners: {},
        addEventListener(type, fn) { this._listeners[type] = fn; },
        click() {},
      };
    }
    return elements[id];
  }

  const sandbox = {
    console,
    APP_BASE_PATH: rawBase,
    URLSearchParams,
    encodeURIComponent,
    decodeURIComponent,
    location: {
      search: "?room=ABC123",
      origin: "http://192.168.36.129",
      href: "http://192.168.36.129/laptop?room=ABC123",
      replace(url) { this.replaced = url; },
    },
    QRCode: function (box, opts) { qr.push({ box, ...opts }); },
    fetch: async (url) => {
      fetched.push(url);
      if (url.includes("/files")) return { ok: true, json: async () => ({ files }) };
      return {
        ok: true,
        json: async () => ({ ok: true, sent: 1, filename: "x.pdf", size_kb: 10, deleted: 1 }),
      };
    },
    setInterval: () => 0,
    setTimeout,
    clearTimeout,
    confirm: () => true,
    document: {
      getElementById: el,
      addEventListener(type, fn) { domListeners[type] = fn; },
    },
  };
  sandbox.QRCode.CorrectLevel = { H: "H" };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(appPathSrc, sandbox, { filename: "app-path.js" });
  vm.runInContext(laptopSrc, sandbox, { filename: "laptop.js" });
  return { sandbox, elements, fetched, qr, domListeners };
}

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

(async () => {
  const prefixCases = [
    ["", ""],
    ["/", ""],
    ["/escaner-pc-portable", "/escaner-pc-portable"],
    ["/escaner-pc-portable/", "/escaner-pc-portable"],
    ["/apps/escaner/v1/", "/apps/escaner/v1"],
    ["//evil.example", ""],
    ["https://evil.example", ""],
    ["/a/../b", ""],
    ["/a?x=1", ""],
    ["/a%2fb", ""],
    ["/a\\b", ""],
  ];
  for (const [raw, expected] of prefixCases) {
    const ctx = loadPaths(raw);
    assert.equal(ctx.APP_BASE_PATH, expected, `base para ${JSON.stringify(raw)}`);
    assert.equal(ctx.EscanerPaths.basePath, expected);
  }

  const prefixed = loadPaths("/escaner-pc-portable");
  assert.equal(
    prefixed.EscanerPaths.url("/files?room=ABC123"),
    "/escaner-pc-portable/files?room=ABC123",
  );
  assert.equal(
    prefixed.EscanerPaths.asset("ml/scanic-mlDetector.js"),
    "/escaner-pc-portable/assets/ml/scanic-mlDetector.js",
  );
  assert.equal(prefixed.EscanerPaths.asset("/opencv.js"), "/escaner-pc-portable/assets/opencv.js");
  assert.throws(() => prefixed.EscanerPaths.url("//evil.example/x"));
  assert.throws(() => prefixed.EscanerPaths.url("https://evil.example/x"));

  const direct = loadPaths("");
  assert.equal(direct.EscanerPaths.url("/laptop?room=ABC123"), "/laptop?room=ABC123");
  assert.equal(direct.EscanerPaths.asset("ml/scanic-mlDetector.js"), "/assets/ml/scanic-mlDetector.js");

  for (const [rawBase, base] of [["", ""], ["/escaner-pc-portable", "/escaner-pc-portable"]]) {
    const t = runLaptop(rawBase);
    assert.equal(typeof t.domListeners.DOMContentLoaded, "function");
    t.domListeners.DOMContentLoaded();
    await flush();
    await flush();

    const expectedPhoneUrl = `http://192.168.36.129${base}/phone?room=ABC123`;
    assert.equal(t.elements.roomCode.textContent, "ABC123");
    assert.equal(t.qr.length, 1);
    assert.equal(t.qr[0].text, expectedPhoneUrl);
    assert.equal(t.elements.phoneUrl.textContent, expectedPhoneUrl);
    assert.equal(t.elements.phoneLink.href, `${base}/phone?room=ABC123`);
    assert.ok(t.fetched.includes(`${base}/files?room=ABC123`));
    assert.ok(t.fetched.every((u) => u.startsWith(`${base}/`)), `fetch sin prefijo: ${t.fetched}`);

    const galleryHtml = t.elements.gallery.innerHTML;
    assert.ok(
      galleryHtml.includes(`${base}/download/Documentos/a%20b.jpg?room=ABC123`),
      galleryHtml,
    );
    assert.ok(
      galleryHtml.includes(`${base}/thumb/Documentos/a%20b.jpg?room=ABC123&t=123`),
      galleryHtml,
    );

    await t.elements.btnPhoto._listeners.click();
    await flush();
    assert.ok(t.fetched.includes(`${base}/trigger?room=ABC123`));

    const clickGallery = (act) => t.elements.gallery._listeners.click({
      target: {
        closest: () => ({ dataset: { act, name: "Documentos/a b.jpg" } }),
      },
    });

    clickGallery("pdf");
    await flush();
    assert.ok(t.fetched.includes(`${base}/make-pdf?room=ABC123`));

    clickGallery("del");
    await flush();
    assert.ok(t.fetched.includes(`${base}/delete?room=ABC123`));

    await t.elements.btnDeleteAll._listeners.click();
    await flush();
    assert.ok(t.fetched.includes(`${base}/delete-all?room=ABC123`));
    assert.ok(t.fetched.every((u) => u.startsWith(`${base}/`)), `fetch sin prefijo: ${t.fetched}`);
  }

  for (const [name, src] of [["laptop.js", laptopSrc], ["phone.js", phoneSrc]]) {
    assert.doesNotMatch(src, /fetch\(\s*[`"']\//, `${name} usa fetch con ruta raíz`);
    assert.doesNotMatch(src, /import\(\s*[`"']\//, `${name} importa un módulo con ruta raíz`);
    assert.doesNotMatch(
      src,
      /location\.(?:replace\s*\(|assign\s*\(|href\s*=\s*)[`"']\//,
      `${name} navega con ruta raíz`,
    );
  }
  assert.ok(phoneSrc.includes('const ML_ASSET_BASE = appAsset("ml/")'));
  assert.ok(phoneSrc.includes('import(appAsset("ml/scanic-mlDetector.js"))'));
  for (const route of ["/upload?", "/phone/poll/", "/upload-ci?"]) {
    assert.ok(phoneSrc.includes(`appUrl(\`${route}`), `phone.js no prefija ${route}`);
  }

  console.log("OK: rutas frontend y QR verificados en modo directo y con prefijo");
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
