"""Helpers de imagen sin lógica de negocio, reutilizables por los dos flujos."""

from __future__ import annotations

import io

import cv2
import numpy as np
from PIL import Image


def order_points(pts: np.ndarray) -> np.ndarray:
    """Ordena 4 puntos como top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(pts, dtype="float32").reshape(4, 2)
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    d = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(d)]
    rect[3] = pts[np.argmax(d)]
    return rect


def jpeg_under_limit(pil_img: Image.Image, max_kb: int) -> bytes:
    """Codifica a JPEG probando máxima calidad (96 -> 15) hasta cumplir ``max_kb``."""
    data = b""
    is_rgb = pil_img.mode == "RGB"
    for quality in (96, 94, 92, 90, 86, 82, 78, 74, 70, 65, 60, 50, 40, 30, 20, 15):
        buf = io.BytesIO()
        kwargs = {"format": "JPEG", "quality": quality, "optimize": True}
        if is_rgb and quality >= 92:
            kwargs["subsampling"] = 0
        pil_img.save(buf, **kwargs)
        data = buf.getvalue()
        if len(data) / 1024 <= max_kb:
            return data
    return data


def resize_max_side(img: np.ndarray, max_side: int) -> np.ndarray:
    """Reduce la imagen para que su lado mayor mida ``max_side`` (no amplía)."""
    h, w = img.shape[:2]
    scale = max_side / float(max(h, w))
    if scale >= 1.0:
        return img
    return cv2.resize(
        img,
        (max(1, int(w * scale)), max(1, int(h * scale))),
        interpolation=cv2.INTER_AREA,
    )


# ---------------------------------------------------------------------------
# Fondo del papel y niveles
# ---------------------------------------------------------------------------
def paper_background(gray: np.ndarray, ratio: float = 0.08) -> np.ndarray:
    """Estima el tono del papel ignorando el texto (cierre morfológico grande).

    El cierre "come" los trazos oscuros y deja la iluminación de la hoja. Se
    calcula a 1/4 de resolución porque una sombra es de baja frecuencia: mismo
    resultado y ~16 veces más rápido.
    """
    h, w = gray.shape[:2]
    scale = 0.25 if max(h, w) > 1200 else 1.0
    small = (
        cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))),
                   interpolation=cv2.INTER_AREA)
        if scale < 1.0 else gray
    )
    size = max(9, int(min(small.shape[:2]) * ratio))
    if size % 2 == 0:
        size += 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    bg = cv2.GaussianBlur(bg, (0, 0), max(2.0, size / 6.0))
    if scale < 1.0:
        bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.maximum(bg, 1)


def normalize_document(gray: np.ndarray) -> np.ndarray:
    """Divide por el fondo del papel: quita sombras y deja el papel ~255."""
    return cv2.divide(gray, paper_background(gray), scale=255.0)


def levels(gray: np.ndarray, white_point: float = 248.0,
           gamma: float = 1.05) -> np.ndarray:
    """Fija el blanco del papel y da un poco de contraste sin recortar la tinta."""
    x = np.arange(256, dtype=np.float32)
    y = np.clip(x * (255.0 / white_point), 0.0, 255.0)
    y = (y / 255.0) ** gamma * 255.0
    return cv2.LUT(gray, np.clip(y, 0, 255).astype(np.uint8))


def unsharp(gray: np.ndarray, amount: float = 0.6, radius: int = 3) -> np.ndarray:
    """Máscara de enfoque suave para recuperar trazos finos antes de binarizar."""
    blurred = cv2.GaussianBlur(gray, (0, 0), radius)
    sharp = gray.astype(np.float32) + amount * (gray.astype(np.float32)
                                                - blurred.astype(np.float32))
    return np.clip(sharp, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Binarización
# ---------------------------------------------------------------------------
def sauvola(
    gray: np.ndarray, window: int | None = None, k: float = 0.2, r: float = 128.0
) -> np.ndarray:
    """Binarización local de Sauvola (2000): aguanta luz desigual y fondo gris.

    ``window`` en píxeles; si es ``None`` se calcula proporcional al tamaño para
    que funcione igual a 600 px que a 2000 px. Devuelve blanco/negro (0/255).
    """
    if window is None:
        window = int(max(15, min(gray.shape[:2]) * 0.03))
    if window % 2 == 0:
        window += 1

    gray_f = gray.astype(np.float32)
    mean = cv2.boxFilter(gray_f, -1, (window, window), normalize=True,
                         borderType=cv2.BORDER_REFLECT)
    sq_mean = cv2.boxFilter(gray_f * gray_f, -1, (window, window), normalize=True,
                            borderType=cv2.BORDER_REFLECT)
    std = np.sqrt(np.maximum(sq_mean - mean * mean, 0.0))

    threshold = mean * (1.0 + k * (std / r - 1.0))
    return np.where(gray_f > threshold, 255, 0).astype(np.uint8)


def remove_specks(binary: np.ndarray, min_area: int = 8) -> np.ndarray:
    """Elimina componentes de tinta diminutos sin adelgazar los trazos."""
    ink = 255 - binary
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, 8)
    if count <= 1:
        return binary
    tiny = np.zeros(count, np.uint8)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] < min_area:
            tiny[i] = 1
    ink[tiny[labels] == 1] = 0
    return 255 - ink


# ---------------------------------------------------------------------------
# Enderezado
# ---------------------------------------------------------------------------
def estimate_skew(gray: np.ndarray, max_angle: float = 12.0) -> float:
    """Ángulo (grados) que endereza las líneas de texto o de cuadrícula.

    Se prueba a girar la imagen y se elige el ángulo que hace más "picuda" la
    proyección horizontal (varianza de la tinta sumada por filas): el método
    clásico de deskew. No depende de que Hough acierte con suficientes segmentos
    y funciona igual con texto suelto que con cuadrícula, también si hay ruido.
    """
    h, w = gray.shape[:2]
    scale = 800.0 / max(h, w)
    small = gray if scale >= 1.0 else cv2.resize(
        gray, (max(1, int(w * scale)), max(1, int(h * scale))),
        interpolation=cv2.INTER_AREA,
    )
    sh, sw = small.shape[:2]
    ink = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    ink = (ink > 0).astype(np.float32)
    center = (sw / 2.0, sh / 2.0)
    cache: dict[float, float] = {}

    def score(angle: float) -> float:
        key = round(angle, 2)
        if key not in cache:
            matrix = cv2.getRotationMatrix2D(center, key, 1.0)
            rotated = cv2.warpAffine(ink, matrix, (sw, sh),
                                     flags=cv2.INTER_NEAREST, borderValue=0)
            cache[key] = float(np.var(rotated.sum(axis=1)))
        return cache[key]

    coarse = np.arange(-max_angle, max_angle + 1e-9, 2.0)
    best = float(coarse[int(np.argmax([score(a) for a in coarse]))])
    fine = np.arange(best - 2.0, best + 2.0 + 1e-9, 0.25)
    best = float(fine[int(np.argmax([score(a) for a in fine]))])
    return 0.0 if abs(best) < 0.3 else best


def rotate(gray: np.ndarray, angle: float) -> np.ndarray:
    """Rota alrededor del centro replicando bordes (sin esquinas negras)."""
    h, w = gray.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    return cv2.warpAffine(gray, matrix, (w, h), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)


def deskew(gray: np.ndarray, min_angle: float = 0.3, max_angle: float = 10.0
           ) -> tuple[np.ndarray, float]:
    """Endereza la página si está inclinada entre ``min_angle`` y ``max_angle``."""
    angle = estimate_skew(gray)
    if abs(angle) < min_angle or abs(angle) > max_angle:
        return gray, 0.0
    return rotate(gray, angle), angle
