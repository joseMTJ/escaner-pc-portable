"""Generación de PDF por debajo de un límite de tamaño."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

A4_WIDTH_IN = 8.27  # 210 mm


def _resolution(img: Image.Image) -> float:
    """DPI que hace que la página del PDF mida ~A4 de ancho.

    600 px -> ~72 DPI (igual que antes) y 2000 px -> ~242 DPI, así el PDF se
    imprime a tamaño real en vez de salir gigante.
    """
    return max(72.0, max(img.size) / A4_WIDTH_IN)


def _save_bytes(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=_resolution(img), quality=quality)
    return buf.getvalue()


def create_pdf_under_limit(
    jpg_bytes: bytes, output_path: Path, max_kb: int = 500
) -> tuple[bool, float]:
    """Escribe un PDF de una sola página a partir de un JPEG, por debajo de ``max_kb``.

    Optimizado: intenta calidades moderadas primero (85, 75) para minimizar ciclos de CPU.
    """
    img = Image.open(io.BytesIO(jpg_bytes)).convert("RGB")
    w, h = img.size

    # 1) Como jpg_bytes ya suele ser <= max_kb, probar calidades estándar primero (85, 75)
    for quality in (85, 75, 92, 60):
        data = _save_bytes(img, quality)
        size_kb = len(data) / 1024
        if size_kb <= max_kb:
            output_path.write_bytes(data)
            return True, size_kb

    # 2) Si aún supera max_kb, reducir escala progresivamente conservando buena calidad
    best_data = b""
    for scale in (0.75, 0.50, 0.35):
        cur = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        for quality in (80, 60, 40):
            data = _save_bytes(cur, quality)
            best_data = data
            size_kb = len(data) / 1024
            if size_kb <= max_kb:
                output_path.write_bytes(data)
                return True, size_kb

    if best_data:
        output_path.write_bytes(best_data)
    size = output_path.stat().st_size / 1024 if output_path.exists() else 0.0
    return False, size
