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


def _save(img: Image.Image, output_path: Path) -> float:
    img.save(output_path, "PDF", resolution=_resolution(img))
    return output_path.stat().st_size / 1024


def create_pdf_under_limit(
    jpg_bytes: bytes, output_path: Path, max_kb: int = 500
) -> tuple[bool, float]:
    """Escribe un PDF de una sola página a partir de un JPEG, por debajo de ``max_kb``.

    Si el JPEG ya entra en el límite no se recomprime. Si no, se reduce la escala
    (1.0 -> 0.3) y la calidad JPEG (85 -> 20) hasta cumplirlo.

    Devuelve ``(ok, tamaño_kb)``.
    """
    img = Image.open(io.BytesIO(jpg_bytes)).convert("RGB")

    if len(jpg_bytes) / 1024 <= max_kb:
        size = _save(img, output_path)
        if size <= max_kb:
            return True, size

    scale = 1.0
    while scale >= 0.3:
        w, h = img.size
        cur = (
            img
            if scale == 1.0
            else img.resize(
                (max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS
            )
        )
        quality = 85
        while quality >= 20:
            buf = io.BytesIO()
            cur.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() / 1024 <= max_kb * 0.85:
                buf.seek(0)
                size = _save(Image.open(buf).convert("RGB"), output_path)
                if size <= max_kb:
                    return True, size
            quality -= 5
        scale -= 0.1

    size = output_path.stat().st_size / 1024 if output_path.exists() else 0.0
    return False, size
