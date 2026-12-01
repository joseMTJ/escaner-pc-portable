"""Archivos de data/<room_id>/: listar, guardar, borrar, renombrar y miniaturas.

Ninguna función acepta rutas absolutas, ``..`` ni ``room_id`` inválidos; todo se
valida contra ``DATA / room_id``.
Errores: ``ValueError`` (400), ``FileNotFoundError`` (404), ``FileExistsError`` (400).
"""

from __future__ import annotations

import datetime
import io
import re
import secrets
import uuid
from pathlib import Path

from PIL import Image

from . import pdf as pdf_mod
from .config import DATA, DEBUG, TARGET_KB

_SAFE_NAME = re.compile(r"^[\w\-. ]{1,100}$")
_SAFE_ROOM = re.compile(r"^[A-Za-z0-9_-]{3,24}$")
_ROOM_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_THUMB_PX = 96

# Subcarpetas dentro de cada sala: data/<room_id>/Fotos, Documentos y CI
_ROOM_FOLDERS = {"photo": "Fotos", "doc": "Documentos", "ci": "CI"}

_PDF_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96">
<rect width="96" height="96" fill="#7a2e2e"/>
<text x="48" y="56" font-size="28" fill="white" text-anchor="middle"
font-family="Arial">PDF</text></svg>"""


# ---------------------------------------------------------------------------
# Salas y validación de rutas
# ---------------------------------------------------------------------------
def generate_room_id(length: int = 6) -> str:
    """Genera un código corto alfanumérico en mayúsculas sin caracteres ambiguos."""
    return "".join(secrets.choice(_ROOM_ALPHABET) for _ in range(length))


def validate_room_id(room_id: str | None) -> str:
    """Valida ``room_id`` evitando path traversal o nombres reservados."""
    clean = (room_id or "").strip()
    if not clean or clean.startswith("_") or not _SAFE_ROOM.match(clean):
        raise ValueError("Sala (room_id) no válida")
    return clean


def _room_root(room_id: str) -> Path:
    """Devuelve ``DATA / room_id`` validado contra ``DATA``."""
    clean = validate_room_id(room_id)
    data_root = DATA.resolve()
    target = (data_root / clean).resolve()
    if data_root not in target.parents:
        raise ValueError("Sala no permitida")
    return target


def _resolve(room_id: str, name: str) -> Path:
    """Convierte un nombre relativo a ``DATA / room_id`` en ruta absoluta validada."""
    room_root = _room_root(room_id)
    rel = Path(name)
    if not name or rel.is_absolute() or ".." in rel.parts:
        raise ValueError("Ruta no permitida")
    target = (room_root / rel).resolve()
    if room_root not in target.parents:
        raise ValueError("Ruta no permitida")
    return target


def resolve_file(room_id: str, name: str) -> Path:
    """Ruta validada de un archivo existente dentro de ``DATA / room_id``."""
    f = _resolve(room_id, name)
    if not f.is_file():
        raise FileNotFoundError("No encontrado")
    return f


def _folder(room_id: str, folder: str) -> Path:
    """Carpeta de destino dentro de la sala (``Fotos`` o ``Documentos``)."""
    room_root = _room_root(room_id)
    sub = _ROOM_FOLDERS.get(folder)
    dest = (room_root / sub) if sub else _resolve(room_id, folder)
    dest.mkdir(parents=True, exist_ok=True)
    return dest


# ---------------------------------------------------------------------------
# Listado y guardado
# ---------------------------------------------------------------------------
def list_files(room_id: str) -> list[dict]:
    """Archivos de ``data/<room_id>/``, los más recientes primero."""
    room_root = _room_root(room_id)
    files = []
    if not room_root.exists():
        return files
    for f in room_root.rglob("*"):
        if not f.is_file() or f.name == ".gitkeep" or DEBUG in f.parents:
            continue
        st = f.stat()
        files.append(
            {
                "name": f.relative_to(room_root).as_posix(),
                "size": st.st_size,
                "mtime": int(st.st_mtime),
            }
        )
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return files


def save_jpg(room_id: str, folder: str, data: bytes) -> Path:
    """Guarda ``data`` como JPEG en ``data/<room_id>/<carpeta>/``."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = _folder(room_id, folder) / f"{stamp}_{uuid.uuid4().hex[:6]}.jpg"
    path.write_bytes(data)
    return path


def save_pdf(path_jpg: Path, data: bytes) -> Path:
    """Genera el PDF asociado a ``path_jpg`` a partir de los bytes del JPEG."""
    pdf_path = path_jpg.with_suffix(".pdf")
    ok, size = pdf_mod.create_pdf_under_limit(data, pdf_path, TARGET_KB)
    if not ok:
        pdf_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"No se pudo bajar el PDF de {TARGET_KB} KB (último: {size:.0f} KB)"
        )
    return pdf_path


def save_ci_pdf(room_id: str, pdf_bytes: bytes) -> Path:
    """Guarda un PDF de CI ya compuesto en ``data/<room_id>/CI/``."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = _folder(room_id, "ci") / f"CI_{stamp}_{uuid.uuid4().hex[:6]}.pdf"
    path.write_bytes(pdf_bytes)
    return path


# ---------------------------------------------------------------------------
# Borrado y renombrado
# ---------------------------------------------------------------------------
def delete(room_id: str, name: str) -> None:
    """Borra el archivo de la sala y, si es un JPG, su PDF asociado."""
    f = resolve_file(room_id, name)
    f.unlink()
    if f.suffix.lower() in (".jpg", ".jpeg"):
        f.with_suffix(".pdf").unlink(missing_ok=True)


def delete_all(room_id: str) -> int:
    """Borra todos los archivos de ``data/<room_id>/`` (mantiene otras salas)."""
    room_root = _room_root(room_id)
    count = 0
    if not room_root.exists():
        return count
    for f in room_root.rglob("*"):
        if f.is_file() and f.name != ".gitkeep":
            f.unlink()
            count += 1
    return count


def rename(room_id: str, name: str, new_name: str) -> Path:
    """Renombra un archivo de la sala (y su PDF si es JPG) saneando ``new_name``."""
    new_name = (new_name or "").strip()
    if not _SAFE_NAME.match(new_name):
        raise ValueError("Nombre no válido")
    src = resolve_file(room_id, name)
    suffix = Path(new_name).suffix or src.suffix
    dst = src.with_name(Path(new_name).stem + suffix)
    if dst.exists():
        raise FileExistsError("Ya existe ese nombre")
    src.rename(dst)
    if src.suffix.lower() in (".jpg", ".jpeg"):
        old_pdf = src.with_suffix(".pdf")
        if old_pdf.exists():
            old_pdf.rename(dst.with_suffix(".pdf"))
    return dst


# ---------------------------------------------------------------------------
# Miniaturas
# ---------------------------------------------------------------------------
def thumb_bytes(room_id: str, name: str) -> tuple[bytes, str]:
    """Miniatura de 96 px para JPG; SVG con la etiqueta "PDF" para PDF."""
    f = resolve_file(room_id, name)
    if f.suffix.lower() not in (".jpg", ".jpeg"):
        return _PDF_SVG, "image/svg+xml"

    with Image.open(f) as img:
        thumb = img.convert("RGB")
        thumb.thumbnail((_THUMB_PX, _THUMB_PX))
        buf = io.BytesIO()
        thumb.save(buf, format="JPEG", quality=70, optimize=True)
    return buf.getvalue(), "image/jpeg"
