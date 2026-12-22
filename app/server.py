"""Servidor HTTP del Escáner PC (multi-usuario por salas aisladas).

Solo transporte HTTP: el procesamiento vive en ``app/imaging`` y los archivos en
``app/storage``. Arranque: ``python -m app.server [--port 8080] [--cert ... --key ...]``.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import ssl
import tempfile
import time
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlparse

from . import config, paths, phones, storage
from .imaging import ci as ci_mod, document, photo

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".wasm": "application/wasm",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
    ".ico": "image/x-icon",
}


def _mime(path: Path) -> str:
    return MIME.get(path.suffix.lower(), "application/octet-stream")


class Handler(BaseHTTPRequestHandler):
    server_version = "EscanerPC/3.0"
    endpoint = "-"

    # -------------------------- respuestas --------------------------
    def _send(self, code: int, data: bytes, ctype: str, extra: dict | None = None,
              cache: str = "no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", cache)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location: str):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _prefix(self) -> str:
        host = self.client_address[0] if self.client_address else None
        return paths.public_prefix(self.headers, host)

    def _redirect_local(self, path: str, **params: str):
        target = paths.join_prefix(self._prefix(), path)
        if params:
            target = f"{target}?{urlencode(params)}"
        self._redirect(target)

    def send_json(self, code: int, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        try:
            data = json.loads(body or b"{}")
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def _parse_multipart(self, length: int) -> tuple[dict[str, str], dict[str, bytes]]:
        """100% binary-safe streaming multipart parser using SpooledTemporaryFile.
        Preserves raw JPEG/PNG bytes without email/MIME line ending modifications.
        """
        ctype = self.headers.get("Content-Type", "")
        boundary = None
        for param in ctype.split(";"):
            param = param.strip()
            if param.lower().startswith("boundary="):
                boundary = param[9:].strip('"\'')
                break

        if not boundary:
            raise ValueError("No se encontró boundary en Content-Type")

        chunk_size = 64 * 1024
        with tempfile.SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b") as fp:
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, chunk_size))
                if not chunk:
                    break
                fp.write(chunk)
                remaining -= len(chunk)
            fp.seek(0)
            body = fp.read()

        b_boundary = b"--" + boundary.encode("ascii")
        parts = body.split(b_boundary)
        fields: dict[str, str] = {}
        files: dict[str, bytes] = {}

        for part in parts:
            if not part or part == b"--\r\n" or part == b"--\r\n\r\n" or part.startswith(b"--"):
                continue
            if b"\r\n\r\n" not in part:
                continue
            headers_blob, content = part.split(b"\r\n\r\n", 1)
            if content.endswith(b"\r\n"):
                content = content[:-2]

            headers_str = headers_blob.decode("latin-1", errors="replace")
            name = None
            filename = None
            for line in headers_str.split("\r\n"):
                if line.lower().startswith("content-disposition:"):
                    for item in line.split(";"):
                        item = item.strip()
                        if item.lower().startswith("name="):
                            name = item[5:].strip('"\'')
                        elif item.lower().startswith("filename="):
                            filename = item[9:].strip('"\'')

            if name:
                if filename or name in ("file", "front", "back"):
                    files[name] = content
                    if filename:
                        fields[f"{name}_filename"] = filename
                else:
                    fields[name] = content.decode("utf-8", errors="replace")

        return fields, files

    def _query_room(self, query: str) -> str | None:
        vals = parse_qs(query).get("room")
        return vals[0] if vals else None

    def _require_room(self, query: str, payload: dict | None = None) -> str:
        raw = (payload or {}).get("room") or self._query_room(query)
        return storage.validate_room_id(raw)

    def log_message(self, fmt, *args):
        print(f"{self.endpoint} -> {fmt % args}")

    def do_OPTIONS(self):
        self.endpoint = "OPTIONS"
        self._send(200, b"", "text/plain")

    # ---------------------------- GET ------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = paths.strip_prefix(self._prefix(), parsed.path)
        query = parsed.query
        try:
            if path in ("/", "/laptop"):
                return self._laptop(query)
            if path == "/phone":
                return self._static("phone.html")
            if path.startswith("/assets/"):
                return self._asset(path[len("/assets/"):])
            if path == "/health":
                return self._health()
            if path == "/files":
                room_id = self._require_room(query)
                return self.send_json(200, {
                    "room": room_id,
                    "files": storage.list_files(room_id),
                    "folder": str(config.DATA / room_id),
                })
            if path.startswith("/download/"):
                room_id = self._require_room(query)
                return self._download(room_id, path[len("/download/"):])
            if path.startswith("/thumb/"):
                room_id = self._require_room(query)
                return self._thumb(room_id, path[len("/thumb/"):])
            if path.startswith("/phone/poll/"):
                room_id = self._require_room(query)
                return self._poll(room_id, path[len("/phone/poll/"):])
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except FileNotFoundError:
            return self.send_json(404, {"error": "No encontrado"})
        except Exception as e:  # noqa: BLE001 - el cliente necesita un JSON
            print(f"{self.endpoint} EXCEPCIÓN: {e}")
            return self.send_json(500, {"error": str(e)})
        return self.send_json(404, {"error": "Ruta no encontrada"})

    def _laptop(self, query: str):
        raw_room = self._query_room(query)
        try:
            room_id = storage.validate_room_id(raw_room)
        except ValueError:
            room_id = storage.generate_room_id()
            self.endpoint = "GET /laptop (redirect)"
            return self._redirect_local("/laptop", room=room_id)
        if raw_room != room_id:
            self.endpoint = "GET /laptop (redirect)"
            return self._redirect_local("/laptop", room=room_id)
        return self._static("laptop.html")

    def _static(self, name: str):
        self.endpoint = f"GET /{name[:-5]}"
        path = config.STATIC / name
        if not path.is_file():
            return self.send_json(404, {"error": f"Falta {name}"})
        if path.suffix.lower() == ".html":
            html = paths.render_html(path.read_text(encoding="utf-8"), self._prefix())
            data = html.encode("utf-8")
        else:
            data = path.read_bytes()
        self._send(200, data, _mime(path))

    def _asset(self, rel: str):
        self.endpoint = f"GET /assets/{rel}"
        target = (config.STATIC / "assets" / unquote(rel)).resolve()
        assets = (config.STATIC / "assets").resolve()
        if assets not in target.parents or not target.is_file():
            return self.send_json(404, {"error": "No encontrado"})
        # opencv.js, jscanify y los archivos de IA (ml/) se cachean 1 semana; el resto
        # no se cachea para que los cambios en laptop.js/phone.js/style.css lleguen al instante.
        long_cache = target.name in ("opencv.js", "jscanify.min.js") or target.parent.name == "ml"
        cache = "public, max-age=604800" if long_cache else "no-store"
        self._send(200, target.read_bytes(), _mime(target), cache=cache)

    def _health(self):
        self.endpoint = "GET /health"
        port = self.server.server_address[1]
        scheme = "https" if isinstance(self.connection, ssl.SSLSocket) else "http"
        self.send_json(200, {
            "ok": True,
            "folder": str(config.DATA),
            "port": port,
            "scheme": scheme,
        })

    def _download(self, room_id: str, rel: str):
        self.endpoint = "GET /download"
        f = storage.resolve_file(room_id, unquote(rel))
        self._send(200, f.read_bytes(), _mime(f), {
            "Content-Disposition": f'attachment; filename="{f.name}"',
        })

    def _thumb(self, room_id: str, rel: str):
        self.endpoint = "GET /thumb"
        data, ctype = storage.thumb_bytes(room_id, unquote(rel))
        self._send(200, data, ctype)

    def _poll(self, room_id: str, token: str):
        self.endpoint = "GET /phone/poll"
        token = token.rsplit("/", 1)[-1]
        if not token:
            raise ValueError("Falta token de celular")
        q = phones.register(room_id, token)
        try:
            return self.send_json(200, {"cmd": q.get(timeout=25)})
        except queue.Empty:
            return self.send_json(200, {"cmd": None})
        finally:
            phones.unregister(room_id, token, q)

    # ---------------------------- POST -----------------------------
    def do_POST(self):
        parsed = urlparse(self.path)
        path = paths.strip_prefix(self._prefix(), parsed.path)
        query = parsed.query
        routes = {
            "/trigger": self._trigger,
            "/upload": self._upload,
            "/upload-ci": self._upload_ci,
            "/make-pdf": self._make_pdf,
            "/delete": self._delete,
            "/delete-all": self._delete_all,
            "/rename": self._rename,
        }
        handler = routes.get(path)
        if handler is None:
            self.endpoint = f"POST {path}"
            return self.send_json(404, {"error": "Ruta no encontrada"})
        try:
            return handler(query)
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except FileNotFoundError:
            return self.send_json(404, {"error": "No encontrado"})
        except FileExistsError as e:
            return self.send_json(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001 - el cliente necesita un JSON
            print(f"{self.endpoint} EXCEPCIÓN: {e}")
            return self.send_json(500, {"error": str(e)})

    def _trigger(self, query: str):
        self.endpoint = "POST /trigger"
        data = self._read_json()
        room_id = self._require_room(query, data)
        kind = data.get("kind", "doc")
        if kind not in ("photo", "doc"):
            kind = "doc"
        mode = data.get("mode", config.DEFAULT_SCAN_MODE)
        if mode not in config.SCAN_MODES:
            mode = config.DEFAULT_SCAN_MODE

        cmd = {"action": "capture", "kind": kind}
        if kind == "doc":
            cmd["mode"] = mode
            if mode == "original":
                color_filter = data.get("filter", "natural")
                if color_filter not in ("natural", "clahe", "clean"):
                    color_filter = "natural"
                cmd["filter"] = color_filter
        sent = phones.push(room_id, cmd)
        return self.send_json(200, {
            "ok": True, "room": room_id, "sent": sent, "kind": kind,
            "mode": mode if kind == "doc" else None,
        })

    def _upload(self, query: str):
        self.endpoint = "POST /upload"
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > config.MAX_UPLOAD:
            return self.send_json(413, {"error": "Archivo vacío o > 30 MB"})

        fields, files = self._parse_multipart(length)
        file_bytes = files.get("file")
        room_id = self._require_room(query, fields)
        if not file_bytes:
            return self.send_json(413, {"error": "Falta el campo file o está vacío"})

        filename = fields.get("file_filename") or "captura.jpg"
        upload = (filename, file_bytes)

        kind = fields.get("kind", "doc")
        if kind not in ("photo", "doc"):
            kind = "doc"
        mode = fields.get("mode", config.DEFAULT_SCAN_MODE)
        if mode not in config.SCAN_MODES:
            mode = config.DEFAULT_SCAN_MODE
        color_filter = fields.get("filter", "natural")
        if color_filter not in ("natural", "clahe", "clean"):
            color_filter = "natural"

        corners = None
        raw_corners = (fields.get("corners") or "").strip()
        if raw_corners:
            try:
                parsed = json.loads(raw_corners)
                if isinstance(parsed, list) and len(parsed) == 4:
                    corners = parsed
            except json.JSONDecodeError:
                corners = None

        data = upload[1]
        print(f"[upload:{room_id}] original={len(data)} bytes kind={kind} "
              f"mode={mode} corners={'sí' if corners else 'no'}")

        started = time.perf_counter()
        if kind == "photo":
            processed, err = photo.process_photo(
                data, config.TARGET_PX, config.TARGET_KB
            )
        elif mode == "original":
            processed, err = document.process_document_original(
                data, config.SCAN_PX, config.TARGET_KB, corners=corners,
                color_filter=color_filter,
            )
        else:
            processed, err = document.process_document_gray(
                data, config.SCAN_PX, config.TARGET_KB, corners=corners
            )
        elapsed_ms = (time.perf_counter() - started) * 1000
        if err or not processed:
            return self.send_json(500, {"error": f"Procesando: {err}"})
        print(f"[upload:{room_id}] procesado={len(processed) / 1024:.1f} KB en {elapsed_ms:.0f} ms")

        jpg_path = storage.save_jpg(room_id, kind, processed)
        pdf_name = None
        if kind == "doc":
            try:
                pdf_name = storage.save_pdf(jpg_path, processed).name
                print(f"[upload:{room_id}] PDF={pdf_name}")
            except RuntimeError as e:
                print(f"[upload:{room_id}] PDF omitido: {e}")

        return self.send_json(200, {
            "ok": True,
            "room": room_id,
            "filename": jpg_path.name,
            "pdf": pdf_name,
            "bytes": len(processed),
            "kb": round(len(processed) / 1024, 1),
            "kind": kind,
            "mode": mode if kind == "doc" else None,
        })

    def _make_pdf(self, query: str):
        self.endpoint = "POST /make-pdf"
        data = self._read_json()
        room_id = self._require_room(query, data)
        rel = data.get("file", "")
        if not rel:
            return self.send_json(400, {"error": "Falta 'file'"})
        src = storage.resolve_file(room_id, rel)
        if src.suffix.lower() not in (".jpg", ".jpeg"):
            return self.send_json(400, {"error": "Solo .jpg/.jpeg"})
        pdf_path = storage.save_pdf(src, src.read_bytes())
        size = pdf_path.stat().st_size / 1024
        print(f"[make-pdf:{room_id}] {pdf_path.name} {size:.1f} KB")
        return self.send_json(200, {"ok": True, "filename": pdf_path.name,
                                    "size_kb": round(size, 1)})

    def _delete(self, query: str):
        self.endpoint = "POST /delete"
        data = self._read_json()
        room_id = self._require_room(query, data)
        rel = data.get("file", "")
        if not rel:
            return self.send_json(400, {"error": "Falta 'file'"})
        storage.delete(room_id, rel)
        return self.send_json(200, {"ok": True})

    def _delete_all(self, query: str):
        self.endpoint = "POST /delete-all"
        data = self._read_json()
        room_id = self._require_room(query, data)
        return self.send_json(200, {"ok": True, "deleted": storage.delete_all(room_id)})

    def _rename(self, query: str):
        self.endpoint = "POST /rename"
        data = self._read_json()
        room_id = self._require_room(query, data)
        rel, new_name = data.get("file", ""), data.get("new_name", "")
        if not rel or not new_name:
            return self.send_json(400, {"error": "Faltan datos"})
        dst = storage.rename(room_id, rel, new_name)
        return self.send_json(200, {"ok": True, "new_name": dst.name})

    def _upload_ci(self, query: str):
        """Recibe frente + reverso del CI en un solo multipart y genera el PDF A4."""
        self.endpoint = "POST /upload-ci"
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > config.MAX_UPLOAD * 2:
            return self.send_json(413, {"error": "Archivo vacío o demasiado grande"})

        fields, files = self._parse_multipart(length)
        room_id = self._require_room(query, fields)
        front = files.get("front")
        back = files.get("back")
        if not front or not back:
            return self.send_json(400, {"error": "Se necesitan los campos 'front' y 'back'"})

        color_filter = fields.get("filter", "natural")
        if color_filter not in ("natural", "clahe", "clean"):
            color_filter = "natural"

        corners_front = None
        corners_back = None
        try:
            raw_cf = (fields.get("corners_front") or "").strip()
            if raw_cf:
                parsed = json.loads(raw_cf)
                if isinstance(parsed, list) and len(parsed) == 4:
                    corners_front = parsed
            raw_cb = (fields.get("corners_back") or "").strip()
            if raw_cb:
                parsed = json.loads(raw_cb)
                if isinstance(parsed, list) and len(parsed) == 4:
                    corners_back = parsed
        except json.JSONDecodeError:
            pass

        print(f"[upload-ci:{room_id}] front={len(front)} B back={len(back)} B filter={color_filter}")
        started = time.perf_counter()

        front_bytes, err = ci_mod.process_ci_side(front, corners_front, color_filter)
        if err or not front_bytes:
            return self.send_json(500, {"error": f"Frente CI: {err}"})

        back_bytes, err = ci_mod.process_ci_side(back, corners_back, color_filter)
        if err or not back_bytes:
            return self.send_json(500, {"error": f"Reverso CI: {err}"})

        pdf_bytes, size_kb = ci_mod.compose_ci_pdf(front_bytes, back_bytes, config.TARGET_KB)
        elapsed_ms = (time.perf_counter() - started) * 1000
        print(f"[upload-ci:{room_id}] PDF={size_kb:.1f} KB en {elapsed_ms:.0f} ms")

        pdf_path = storage.save_ci_pdf(room_id, pdf_bytes)
        return self.send_json(200, {
            "ok": True,
            "room": room_id,
            "filename": pdf_path.name,
            "size_kb": round(size_kb, 1),
        })


def main() -> None:
    default_host = os.environ.get("HOST", "0.0.0.0")
    default_port = int(os.environ.get("PORT", "8080"))

    parser = argparse.ArgumentParser(description="Servidor del Escáner PC (Salas)")
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--cert", help="certificado PEM para HTTPS (opcional)")
    parser.add_argument("--key", help="clave PEM para HTTPS (opcional)")
    args = parser.parse_args()

    config.ensure_dirs()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)

    scheme = "http"
    if args.cert and args.key:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(args.cert, args.key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        scheme = "https"

    print("=" * 60)
    print("Escáner PC activo (modo multi-sala)")
    print(f"  Escuchando: {scheme}://{args.host}:{args.port}")
    print(f"  LAN:        {scheme}://{config.lan_ip()}:{args.port}/laptop")
    print(f"  Archivos:   {config.DATA}/<room_id>/")
    print(f"  Límites:    foto {config.TARGET_PX}px · escaneo {config.SCAN_PX}px · "
          f"{config.TARGET_KB} KB · subida máx "
          f"{config.MAX_UPLOAD // (1024 * 1024)} MB")
    print(f"  Modos:      {' / '.join(config.SCAN_MODES)}")
    print("=" * 60)

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
