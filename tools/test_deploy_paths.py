"""Pruebas de integración de rutas en ejecución directa y bajo subprefijo.

Simula el comportamiento de Apache (ProxyPass que quita el prefijo y
RequestHeader que envía X-Forwarded-Prefix) contra el servidor real.
"""

from __future__ import annotations

import http.client
import io
import json
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

from app import config, paths, storage
from app.server import Handler

PREFIX = "/escaner-pc-portable"


class QuietHandler(Handler):
    def log_message(self, fmt, *args):
        pass


def build_multipart(fields: dict[str, str], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "----EscanerTest" + secrets.token_hex(8)
    out = io.BytesIO()
    for name, value in fields.items():
        out.write(f"--{boundary}\r\n".encode("ascii"))
        out.write(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"))
        out.write(str(value).encode("utf-8"))
        out.write(b"\r\n")
    for name, filename, content, ctype in files:
        out.write(f"--{boundary}\r\n".encode("ascii"))
        out.write(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode("ascii")
        )
        out.write(f"Content-Type: {ctype}\r\n\r\n".encode("ascii"))
        out.write(content)
        out.write(b"\r\n")
    out.write(f"--{boundary}--\r\n".encode("ascii"))
    return out.getvalue(), f"multipart/form-data; boundary={boundary}"


def sample_jpeg() -> bytes:
    img = Image.new("RGB", (900, 900), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle((180, 360, 720, 600), fill=(40, 40, 40))
    draw.rectangle((280, 220, 620, 300), fill=(90, 110, 160))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


class PrefixUnitTests(unittest.TestCase):
    def test_normalize_prefix(self):
        self.assertEqual(paths.normalize_prefix(None), "")
        self.assertEqual(paths.normalize_prefix(""), "")
        self.assertEqual(paths.normalize_prefix("/"), "")
        self.assertEqual(paths.normalize_prefix("/escaner-pc-portable"), "/escaner-pc-portable")
        self.assertEqual(paths.normalize_prefix("/escaner-pc-portable/"), "/escaner-pc-portable")
        self.assertEqual(paths.normalize_prefix(" /apps/escaner/ "), "/apps/escaner")
        for bad in (
            "https://evil.example",
            "//evil.example",
            "/a/../b",
            "/a/./b",
            "/a//b",
            "/a?x=1",
            "/a#frag",
            "/a%2fb",
            "/a\\b",
            '/a"b',
            "/a\nb",
            "/a b",
        ):
            self.assertEqual(paths.normalize_prefix(bad), "", bad)

    def test_header_trust_and_validation(self):
        headers = {"X-Forwarded-Prefix": "/escaner-pc-portable/"}
        self.assertEqual(paths.public_prefix(headers, "127.0.0.1"), PREFIX)
        self.assertEqual(paths.public_prefix(headers, "::1"), PREFIX)
        self.assertEqual(paths.public_prefix(headers, "::ffff:127.0.0.1"), PREFIX)
        self.assertEqual(paths.public_prefix(headers, "203.0.113.20"), "")
        self.assertEqual(
            paths.public_prefix({"x-forwarded-prefix": "/otro"}, "127.0.0.1"),
            "/otro",
        )
        self.assertEqual(
            paths.public_prefix({"X-Forwarded-Prefix": "https://evil.example"}, "127.0.0.1"),
            "",
        )

    def test_join_prefix_rejects_external_or_unsafe(self):
        self.assertEqual(paths.join_prefix("", "/laptop"), "/laptop")
        self.assertEqual(paths.join_prefix(PREFIX, "/laptop?room=ABC"), f"{PREFIX}/laptop?room=ABC")
        self.assertEqual(paths.join_prefix(PREFIX, "/"), f"{PREFIX}/")
        for bad in ("https://evil.example", "//evil.example", "laptop", "/a\\b", "/a\nb"):
            with self.assertRaises(ValueError, msg=bad):
                paths.join_prefix(PREFIX, bad)

    def test_render_html(self):
        html = '<script>window.APP_BASE_PATH = "__APP_BASE_PATH__";</script>'
        self.assertEqual(
            paths.render_html(html, PREFIX),
            f'<script>window.APP_BASE_PATH = "{PREFIX}";</script>',
        )
        self.assertEqual(paths.render_html(html, ""), '<script>window.APP_BASE_PATH = "";</script>')


class DeploymentPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp_data = Path(cls.tmp.name) / "data"
        cls._orig = (config.DATA, config.DEBUG, storage.DATA, storage.DEBUG)
        config.DATA = tmp_data
        config.DEBUG = tmp_data / "_debug"
        storage.DATA = tmp_data
        storage.DEBUG = tmp_data / "_debug"
        config.ensure_dirs()

        from http.server import ThreadingHTTPServer

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.jpeg = sample_jpeg()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        config.DATA, config.DEBUG, storage.DATA, storage.DEBUG = cls._orig
        cls.tmp.cleanup()

    def call(self, mode, method, path, *, headers=None, body=None):
        hdrs = dict(headers or {})
        sent_path = path
        if mode == "apache":
            self.assertTrue(path == PREFIX or path.startswith(PREFIX + "/"), path)
            sent_path = path[len(PREFIX):] or "/"
            hdrs.setdefault("X-Forwarded-Prefix", PREFIX)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request(method, sent_path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    def url_for(self, mode, path):
        return path if mode == "direct" else PREFIX + path

    def json_call(self, mode, path, payload):
        body = json.dumps(payload).encode("utf-8")
        return self.call(
            mode,
            "POST",
            self.url_for(mode, path),
            headers={"Content-Type": "application/json"},
            body=body,
        )

    def new_room(self, tag):
        return (tag + secrets.token_hex(3)).upper()

    def test_direct_and_prefixed_flows(self):
        for mode in ("direct", "apache"):
            with self.subTest(mode=mode):
                self._run_flow(mode)

    def _run_flow(self, mode):
        # Redirección inicial conservando (o no) el prefijo
        status, headers, _ = self.call(mode, "GET", self.url_for(mode, "/"))
        self.assertEqual(status, 302)
        loc = headers["location"]
        expected_prefix = "" if mode == "direct" else PREFIX
        self.assertRegex(loc, rf"^{re.escape(expected_prefix)}/laptop\?room=[A-Z0-9]{{6}}$")
        room_from_redirect = loc.rsplit("=", 1)[1]

        # /laptop sin sala también redirige con prefijo
        status, headers, _ = self.call(mode, "GET", self.url_for(mode, "/laptop"))
        self.assertEqual(status, 302)
        self.assertTrue(headers["location"].startswith(f"{expected_prefix}/laptop?room="))

        # /laptop con sala inválida redirige con una sala generada
        status, headers, _ = self.call(mode, "GET", self.url_for(mode, "/laptop?room=x"))
        self.assertEqual(status, 302)
        self.assertTrue(headers["location"].startswith(f"{expected_prefix}/laptop?room="))

        room = self.new_room("FLOW")
        # HTML laptop y phone con configuración inyectada y assets prefijados
        for page, assets in (
            (
                "laptop",
                ["style.css?v=4", "app-path.js", "laptop.js?v=2"],
            ),
            (
                "phone",
                ["style.css?v=4", "app-path.js", "opencv.js", "detector.js?v=2", "phone.js?v=4"],
            ),
        ):
            status, headers, body = self.call(
                mode, "GET", self.url_for(mode, f"/{page}?room={room}")
            )
            self.assertEqual(status, 200)
            self.assertIn("text/html", headers["content-type"])
            html = body.decode("utf-8")
            self.assertNotIn("__APP_BASE_PATH__", html)
            self.assertIn(f'window.APP_BASE_PATH = "{expected_prefix}";', html)
            for asset in assets:
                self.assertIn(f'"{expected_prefix}/assets/{asset}"', html)
                if mode == "apache":
                    self.assertNotIn(f'href="/assets/{asset}', html)
                    self.assertNotIn(f'src="/assets/{asset}', html)

        # Recursos estáticos, OpenCV y módulos de IA
        asset_paths = [
            ("/assets/style.css", "text/css"),
            ("/assets/app-path.js", "javascript"),
            ("/assets/laptop.js", "javascript"),
            ("/assets/phone.js", "javascript"),
            ("/assets/detector.js", "javascript"),
            ("/assets/opencv.js", "javascript"),
            ("/assets/ml/scanic-mlDetector.js", "javascript"),
            ("/assets/ml/scanic-ort.wasm.min.js", "javascript"),
            ("/assets/ml/ort-wasm-simd-threaded.mjs", "javascript"),
            ("/assets/ml/ort-wasm-simd-threaded.wasm", "application/wasm"),
            ("/assets/ml/doccornernet_lean.ort", "application/octet-stream"),
        ]
        for asset, ctype in asset_paths:
            status, headers, body = self.call(mode, "GET", self.url_for(mode, asset))
            self.assertEqual(status, 200, asset)
            self.assertIn(ctype, headers["content-type"], asset)
            self.assertGreater(len(body), 0, asset)

        # Health, files y trigger
        status, _, body = self.call(mode, "GET", self.url_for(mode, "/health"))
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

        status, _, body = self.call(mode, "GET", self.url_for(mode, f"/files?room={room}"))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["files"], [])

        status, _, body = self.json_call(mode, f"/trigger?room={room}", {"room": room, "kind": "photo"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

        # Comunicación long-poll celular <-> trigger laptop
        token = "tok" + secrets.token_hex(4)
        poll_result = {}

        def do_poll():
            poll_result["value"] = self.call(
                mode, "GET", self.url_for(mode, f"/phone/poll/{token}?room={room}")
            )

        poll_thread = threading.Thread(target=do_poll)
        poll_thread.start()
        sent = 0
        for _ in range(80):
            status, _, body = self.json_call(
                mode, f"/trigger?room={room}", {"room": room, "kind": "doc", "mode": "gray"}
            )
            self.assertEqual(status, 200)
            sent = json.loads(body)["sent"]
            if sent:
                break
            time.sleep(0.05)
        poll_thread.join(timeout=5)
        self.assertFalse(poll_thread.is_alive(), "long-poll no respondió")
        self.assertEqual(sent, 1)
        self.assertEqual(poll_result["value"][0], 200)
        cmd = json.loads(poll_result["value"][2])["cmd"]
        self.assertEqual(cmd["action"], "capture")

        # Subida de archivo (modo foto), listado, miniatura, descarga y PDF
        body, ctype = build_multipart(
            {"room": room, "kind": "photo"},
            [("file", "prueba.jpg", self.jpeg, "image/jpeg")],
        )
        status, _, resp_body = self.call(
            mode,
            "POST",
            self.url_for(mode, f"/upload?room={room}"),
            headers={"Content-Type": ctype},
            body=body,
        )
        self.assertEqual(status, 200, resp_body.decode("utf-8", "replace"))
        uploaded = json.loads(resp_body)
        self.assertTrue(uploaded["ok"])
        self.assertTrue(uploaded["filename"].lower().endswith(".jpg"))

        status, _, resp_body = self.call(mode, "GET", self.url_for(mode, f"/files?room={room}"))
        self.assertEqual(status, 200)
        files = json.loads(resp_body)["files"]
        self.assertEqual(len(files), 1)
        rel = files[0]["name"]
        self.assertTrue(rel.endswith(uploaded["filename"]))
        rel_url = quote(rel, safe="/")

        status, headers, thumb = self.call(
            mode, "GET", self.url_for(mode, f"/thumb/{rel_url}?room={room}")
        )
        self.assertEqual(status, 200)
        self.assertIn("image/jpeg", headers["content-type"])
        self.assertGreater(len(thumb), 0)

        status, headers, download = self.call(
            mode, "GET", self.url_for(mode, f"/download/{rel_url}?room={room}")
        )
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["content-disposition"])
        self.assertTrue(download.startswith(b"\xff\xd8"))

        status, _, resp_body = self.json_call(
            mode, f"/make-pdf?room={room}", {"room": room, "file": rel}
        )
        self.assertEqual(status, 200, resp_body.decode("utf-8", "replace"))
        pdf_name = json.loads(resp_body)["filename"]
        self.assertTrue(pdf_name.lower().endswith(".pdf"))

        status, _, resp_body = self.call(mode, "GET", self.url_for(mode, f"/files?room={room}"))
        files = json.loads(resp_body)["files"]
        pdf_rel = next(f["name"] for f in files if f["name"].endswith(pdf_name))
        pdf_url = quote(pdf_rel, safe="/")
        status, headers, pdf_bytes = self.call(
            mode, "GET", self.url_for(mode, f"/download/{pdf_url}?room={room}")
        )
        self.assertEqual(status, 200)
        self.assertIn("application/pdf", headers["content-type"])
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        status, headers, pdf_thumb = self.call(
            mode, "GET", self.url_for(mode, f"/thumb/{pdf_url}?room={room}")
        )
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", headers["content-type"])

        # Renombrar, borrar y borrar todo
        status, _, resp_body = self.json_call(
            mode,
            f"/rename?room={room}",
            {"room": room, "file": rel, "new_name": "escaneo_prueba"},
        )
        self.assertEqual(status, 200, resp_body.decode("utf-8", "replace"))
        self.assertEqual(json.loads(resp_body)["new_name"], "escaneo_prueba.jpg")
        renamed_rel = rel.rsplit("/", 1)[0] + "/escaneo_prueba.jpg"

        status, _, resp_body = self.json_call(
            mode, f"/delete?room={room}", {"room": room, "file": renamed_rel}
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(resp_body)["ok"])
        status, _, resp_body = self.call(mode, "GET", self.url_for(mode, f"/files?room={room}"))
        self.assertEqual(json.loads(resp_body)["files"], [])

        status, _, resp_body = self.json_call(mode, f"/delete-all?room={room}", {"room": room})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(resp_body)["ok"])

    def test_hostile_header_cannot_redirect_externally(self):
        for header in (
            "https://evil.example",
            "//evil.example",
            "/a/../b",
            '/x"><script>alert(1)</script>',
        ):
            status, headers, _ = self.call(
                mode="direct",
                method="GET",
                path="/",
                headers={"X-Forwarded-Prefix": header},
            )
            self.assertEqual(status, 302)
            self.assertTrue(headers["location"].startswith("/laptop?room="), header)
            self.assertNotIn("evil", headers["location"])
            status, headers, body = self.call(
                mode="direct",
                method="GET",
                path="/laptop?room=ABC123",
                headers={"X-Forwarded-Prefix": header},
            )
            self.assertEqual(status, 200)
            html = body.decode("utf-8")
            self.assertIn('window.APP_BASE_PATH = "";', html)
            self.assertNotIn("<script>alert", html)

    def test_trailing_slash_header_matches_prefix(self):
        status, headers, body = self.call(
            mode="direct",
            method="GET",
            path="/",
            headers={"X-Forwarded-Prefix": PREFIX + "/"},
        )
        self.assertEqual(status, 302)
        self.assertTrue(headers["location"].startswith(f"{PREFIX}/laptop?room="))

    def test_backend_accepts_already_prefixed_path_with_header(self):
        # Tolerancia si el proxy no recorta el prefijo antes de reenviar.
        status, headers, body = self.call(
            mode="direct",
            method="GET",
            path=f"{PREFIX}/laptop?room=ABC123",
            headers={"X-Forwarded-Prefix": PREFIX},
        )
        self.assertEqual(status, 200)
        self.assertIn(f'window.APP_BASE_PATH = "{PREFIX}";', body.decode("utf-8"))

    def test_frontend_node_suite(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js no disponible")
        result = subprocess.run(
            [node, str(ROOT / "tools" / "test_frontend_paths.js")],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
