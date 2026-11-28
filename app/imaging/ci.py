"""Procesamiento y composición de PDF para CI (Cédula de Identidad).

Flujo:
  1. Cada cara (frente/reverso) pasa por ``process_ci_side``: el mismo pipeline
     que el modo "original" (warp + auto brillo/contraste + nitidez) pero limitado
     a ``CI_PX`` píxeles de lado mayor para mantener el aspecto de tarjeta.
  2. ``compose_ci_pdf`` coloca ambas caras en una página A4 centradas con márgenes
     iguales arriba, entre ellas y abajo.
"""

from __future__ import annotations

import io
import math

import cv2
import numpy as np
from PIL import Image

from . import grid_removal
from .document import _prepare_warped
from .utils import estimate_skew, jpeg_under_limit, resize_max_side, rotate

# Resolución de trabajo para cada cara del CI.
# A 150 DPI una tarjeta CR80 (85.6×54 mm) queda en ~505×318 px,
# 1200 px de lado mayor da ~230 DPI: suficiente para texto pequeño.
CI_PX = 1200
CI_JPEG_QUALITY = 92  # calidad de cada cara antes de ensamblar el PDF

# Medidas A4 en mm e índice de resolución del PDF
A4_W_MM = 210.0
A4_H_MM = 297.0
PDF_DPI = 150  # resolución del canvas A4 en píxeles


def _mm_to_px(mm: float, dpi: int = PDF_DPI) -> int:
    return max(1, round(mm / 25.4 * dpi))


def process_ci_side(
    image_bytes: bytes,
    corners=None,
    color_filter: str = "natural",
) -> tuple[bytes | None, str | None]:
    """Procesa una cara del CI: warp, auto-brillo/contraste, nitidez, color."""
    warped, err = _prepare_warped(image_bytes, corners)
    if err or warped is None:
        return None, err

    color = resize_max_side(warped, CI_PX)
    angle = estimate_skew(cv2.cvtColor(color, cv2.COLOR_BGR2GRAY))
    if 0.3 <= abs(angle) <= 10.0:
        color = rotate(color, angle)

    final_bgr = grid_removal.enhance_color(color, color_filter)
    final_rgb = cv2.cvtColor(final_bgr, cv2.COLOR_BGR2RGB)
    buf = io.BytesIO()
    Image.fromarray(final_rgb).save(buf, format="JPEG", quality=CI_JPEG_QUALITY, optimize=True)
    return buf.getvalue(), None


def compose_ci_pdf(
    front_bytes: bytes,
    back_bytes: bytes,
    max_kb: int = 500,
) -> tuple[bytes, float]:
    """Compone un PDF A4 con el frente arriba y el reverso abajo, centrado con márgenes iguales.

    El aspecto real del CI se conserva; ambas caras se escalan al mismo ancho.
    Devuelve ``(pdf_bytes, tamaño_kb)``.
    """
    front_img = Image.open(io.BytesIO(front_bytes)).convert("RGB")
    back_img = Image.open(io.BytesIO(back_bytes)).convert("RGB")

    # Canvas A4 en píxeles
    cw = _mm_to_px(A4_W_MM)
    ch = _mm_to_px(A4_H_MM)
    canvas = Image.new("RGB", (cw, ch), (255, 255, 255))

    # Margen horizontal: 25 mm a cada lado → tarjetas visiblemente más pequeñas que la hoja
    margin_x_mm = 25.0
    margin_x = _mm_to_px(margin_x_mm)
    card_w = cw - 2 * margin_x  # ancho disponible para la tarjeta

    def _fit(img: Image.Image) -> Image.Image:
        """Escala la imagen para que quepa en ``card_w`` manteniendo el aspecto."""
        ratio = card_w / img.width
        new_h = max(1, round(img.height * ratio))
        return img.resize((card_w, new_h), Image.LANCZOS)

    front_fit = _fit(front_img)
    back_fit = _fit(back_img)

    # Separación vertical mínima garantizada entre las dos caras: 20 mm
    min_gap_px = _mm_to_px(20.0)

    # Márgenes verticales: espacio sobrante / 3 (arriba, entre tarjetas, abajo)
    # pero el gap central nunca baja de min_gap_px.
    total_cards_h = front_fit.height + back_fit.height
    spare = ch - total_cards_h
    if spare < min_gap_px * 3:
        # Si las tarjetas son demasiado altas, las achicamos para garantizar el gap
        scale = (ch - min_gap_px * 3) / total_cards_h
        scale = max(0.3, scale)  # nunca encoger por debajo del 30 %
        front_fit = front_fit.resize(
            (max(1, round(front_fit.width * scale)), max(1, round(front_fit.height * scale))),
            Image.LANCZOS,
        )
        back_fit = back_fit.resize(
            (max(1, round(back_fit.width * scale)), max(1, round(back_fit.height * scale))),
            Image.LANCZOS,
        )
        total_cards_h = front_fit.height + back_fit.height
        spare = ch - total_cards_h

    margin_y = max(min_gap_px, spare // 3)

    # Pegar frente
    x_front = (cw - front_fit.width) // 2
    canvas.paste(front_fit, (x_front, margin_y))

    # Pegar reverso
    y_back = margin_y + front_fit.height + margin_y
    x_back = (cw - back_fit.width) // 2
    canvas.paste(back_fit, (x_back, y_back))

    # Generar PDF
    buf = io.BytesIO()
    canvas.save(buf, format="PDF", resolution=PDF_DPI)
    pdf_bytes = buf.getvalue()
    size_kb = len(pdf_bytes) / 1024

    # Si excede max_kb, reescalar el canvas y regenerar (improbable a 150 DPI)
    if size_kb > max_kb:
        scale = math.sqrt(max_kb / size_kb) * 0.9
        small = canvas.resize(
            (max(1, round(cw * scale)), max(1, round(ch * scale))), Image.LANCZOS
        )
        buf = io.BytesIO()
        small.save(buf, format="PDF", resolution=round(PDF_DPI * scale))
        pdf_bytes = buf.getvalue()
        size_kb = len(pdf_bytes) / 1024

    return pdf_bytes, size_kb
