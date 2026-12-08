"""Configuración central: límites, rutas del proyecto y utilidades de red."""

from __future__ import annotations

import socket
from pathlib import Path

# Límites del producto. No cambiar sin actualizar README y frontend.
TARGET_PX = 600          # modo FOTO: retrato cuadrado 600x600 (no tocar)
SCAN_PX = 2800           # modo ESCANEO: lado mayor real (~240 DPI en A4)
TARGET_KB = 500
MAX_UPLOAD = 30 * 1024 * 1024

# Modos de escaneo: "gray" = fondo blanco con trazos completos (apuntes),
# "original" = misma limpieza y nitidez conservando los colores del documento,
# "ci" = modo cedula de identidad (dos caras, PDF A4).
SCAN_MODES = ("gray", "original", "ci")
DEFAULT_SCAN_MODE = "gray"

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
FOTOS = DATA / "Fotos"
DOCS = DATA / "Documentos"
DEBUG = DATA / "_debug"
STATIC = ROOT / "static"

# Carpeta de destino por tipo de captura.
FOLDERS = {"photo": FOTOS, "doc": DOCS}


def lan_ip() -> str:
    """Devuelve la IP de la LAN (la que el celular debe abrir en el navegador)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def ensure_dirs() -> None:
    """Crea data/ y _debug/ si no existen (las salas se crean bajo demanda)."""
    for d in (DATA, DEBUG):
        d.mkdir(parents=True, exist_ok=True)
