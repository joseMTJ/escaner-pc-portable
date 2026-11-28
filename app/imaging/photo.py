"""Modo FOTO: retrato 600x600 a color, centrado en el rostro si se detecta.

NOTA: el pipeline de escaneo vive en ``grid_removal`` (aquí solo la foto).
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from .utils import jpeg_under_limit

# El cascade se carga de forma perezosa: algunas distribuciones de OpenCV
# (p. ej. el paquete de Termux) no incluyen cv2.data/haarcascades, y en ese caso
# el modo foto debe seguir funcionando con letterbox en vez de romper al importar.
_CASCADE = None
_CASCADE_TRIED = False

# El recuadro se abre a 2.8x el ancho de la cara y se desplaza hacia abajo para
# incluir cuello y hombros.
_BOX_FACTOR = 2.8
_HEADROOM = 0.2


def _cascade() -> cv2.CascadeClassifier | None:
    """Haar frontalface, o ``None`` si esta build de OpenCV no trae los XML."""
    global _CASCADE, _CASCADE_TRIED
    if not _CASCADE_TRIED:
        _CASCADE_TRIED = True
        folder = getattr(getattr(cv2, "data", None), "haarcascades", None)
        if folder and hasattr(cv2, "CascadeClassifier"):
            detector = cv2.CascadeClassifier(
                folder + "haarcascade_frontalface_default.xml"
            )
            _CASCADE = None if detector.empty() else detector
    return _CASCADE


def face_detector_available() -> bool:
    """``True`` si hay Haar cascade utilizable en esta instalación."""
    return _cascade() is not None


def _fill_white(img: np.ndarray, size: int) -> np.ndarray:
    """Letterbox centrado sobre lienzo blanco."""
    h, w = img.shape[:2]
    scale = size / float(max(h, w))
    resized = cv2.resize(
        img,
        (max(1, int(w * scale)), max(1, int(h * scale))),
        interpolation=cv2.INTER_AREA,
    )
    canvas = np.full((size, size, 3), 255, dtype=np.uint8)
    y_off = (size - resized.shape[0]) // 2
    x_off = (size - resized.shape[1]) // 2
    canvas[y_off : y_off + resized.shape[0], x_off : x_off + resized.shape[1]] = resized
    return canvas


def crop_around_face(img: np.ndarray, target_size: int = 600) -> np.ndarray:
    """Recorte cuadrado centrado en la cara más grande, o letterbox si no hay cara."""
    h, w = img.shape[:2]
    gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))

    detector = _cascade()
    faces = [] if detector is None else detector.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=6,
        minSize=(int(h * 0.10), int(h * 0.10)),
    )
    if len(faces) == 0:
        return _fill_white(img, target_size)

    x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
    box = int(fw * _BOX_FACTOR)
    cx = x + fw // 2
    cy = y + fh // 2 + int(fh * _HEADROOM)

    x1, y1 = cx - box // 2, cy - box // 2
    src_x1, src_y1 = max(0, x1), max(0, y1)
    src_x2, src_y2 = min(w, x1 + box), min(h, y1 + box)
    if src_x2 <= src_x1 or src_y2 <= src_y1:
        return _fill_white(img, target_size)

    crop = img[src_y1:src_y2, src_x1:src_x2]
    return cv2.resize(crop, (target_size, target_size),
                      interpolation=cv2.INTER_LANCZOS4)


def process_photo(
    image_bytes: bytes, target_size: int = 600, max_kb: int = 500
) -> tuple[bytes | None, str | None]:
    """Devuelve ``(jpeg_bytes, None)`` o ``(None, mensaje_de_error)``."""
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None, "No se pudo decodificar la imagen"

    canvas = crop_around_face(img, target_size)
    pil = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
    return jpeg_under_limit(pil, max_kb), None
