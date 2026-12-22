"""Prefijo público de la aplicación cuando se publica detrás de un proxy.

Apache envía ``X-Forwarded-Prefix`` (por ejemplo ``/escaner-pc-portable``) al
servir la aplicación bajo un subdirectorio. Solo se confía en esa cabecera
cuando la solicitud llega desde un proxy local (loopback), y siempre se valida
como ruta interna segura antes de usarla en redirecciones o HTML.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping

APP_BASE_PATH_TOKEN = "__APP_BASE_PATH__"
MAX_PREFIX_LENGTH = 255
_SEGMENT = re.compile(r"^[A-Za-z0-9._~-]+$")


def is_trusted_proxy(client_host: str | None) -> bool:
    """Indica si ``client_host`` es un proxy local (127.0.0.0/8 o ::1)."""
    raw = (client_host or "").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def normalize_prefix(raw: str | None) -> str:
    """Normaliza un prefijo de publicación o devuelve ``""`` si no es seguro.

    Acepta rutas internas como ``/escaner-pc-portable`` o ``/escaner-pc-portable/``
    y las devuelve sin barra final. Rechaza esquemas, URLs externas, ``..``,
    caracteres de control, query/fragmento y segmentos codificados.
    """
    if not raw:
        return ""
    value = raw.strip()
    if not value or value == "/":
        return ""
    if len(value) > MAX_PREFIX_LENGTH or not value.startswith("/"):
        return ""
    if value.startswith("//") or any(ch in value for ch in "\\?#%"):
        return ""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return ""
    segments = value.rstrip("/").split("/")[1:]
    if not segments:
        return ""
    for segment in segments:
        if segment in ("", ".", "..") or not _SEGMENT.fullmatch(segment):
            return ""
    return "/" + "/".join(segments)


def public_prefix(headers: Mapping[str, str], client_host: str | None) -> str:
    """Obtiene el prefijo público desde ``X-Forwarded-Prefix`` si es confiable."""
    if not is_trusted_proxy(client_host):
        return ""
    raw = headers.get("X-Forwarded-Prefix")
    if raw is None:
        for key, value in headers.items():
            if key.lower() == "x-forwarded-prefix":
                raw = value
                break
    return normalize_prefix(raw)


def join_prefix(prefix: str, path: str) -> str:
    """Construye una ruta local absoluta respetando ``prefix``."""
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path.startswith("//")
        or any(ch in path for ch in "\\\r\n\0")
    ):
        raise ValueError("Ruta interna no válida")
    if not prefix:
        return path
    return prefix + path


def strip_prefix(prefix: str, path: str) -> str:
    """Quita el prefijo de una ruta recibida para enrutar de forma uniforme."""
    if prefix and (path == prefix or path.startswith(prefix + "/")):
        return path[len(prefix):] or "/"
    return path


def render_html(html: str, prefix: str) -> str:
    """Inyecta el prefijo validado en las plantillas HTML de la aplicación."""
    return html.replace(APP_BASE_PATH_TOKEN, prefix)
