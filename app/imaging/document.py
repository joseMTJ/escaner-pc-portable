"""Modo ESCANEO: detecta la hoja, corrige perspectiva, endereza y limpia.

Detección (``detect_page``)
---------------------------
Se generan candidatos por dos vías y se quedan con el que mejor puntúa:

1. **Máscara de papel**: el papel es claro y poco saturado. Se combina Otsu
   sobre luminancia, el canal de saturación y los bordes de Canny; del mayor
   componente se saca el cuadrilátero. Esta vía es la que distingue la hoja de
   la cuadrícula que tiene *dentro*.
2. **Cuatro líneas** (Hough): se cortan las rectas horizontales/verticales más
   externas. Funciona cuando el contorno no se cierra (dedos, espiral, hoja que
   sale del encuadre).

Cada candidato se puntúa por:
  * **cobertura de borde** (el perímetro cae sobre un gradiente fuerte);
  * **contraste dentro/fuera** (el papel suele ser más claro que la mesa);
  * **área** y forma (ángulos 55-125°, lados opuestos parecidos).

El contraste dentro/fuera es lo que evita el error clásico: engancharse a las
líneas de la cuadrícula, que también son rectas y con gradiente, pero no separan
papel de fondo.

El resultado se puede corregir desde el móvil: el cliente envía las 4 esquinas
normalizadas (0-1) y aquí se saltan la detección por completo.
"""

from __future__ import annotations

import math

import cv2
import numpy as np
from PIL import Image

from . import grid_removal
from .utils import deskew, estimate_skew, jpeg_under_limit, order_points, resize_max_side, rotate

MIN_AREA_RATIO = 0.15      # la hoja ocupa al menos el 15 % de la foto
MAX_SIDE_RATIO = 1.70      # lados opuestos: más desigualdad = no es una hoja
MAX_ASPECT = 2.60          # descarta tiras y cuadriláteros imposibles
MAX_TOP_ANGLE = 50.0
SHRINK = 0.006             # recorta 0.6 % hacia dentro: evita el borde del fondo
MAX_DETECT_SIDE = 1000     # detección sobre copia reducida (velocidad)
MIN_COVERAGE = 0.45        # fracción del perímetro que debe caer sobre un borde
EDGE_THRESHOLD = 40.0      # gradiente mínimo para considerar "borde de la hoja"
MIN_DELTA = 4.0            # contraste mínimo dentro-fuera si el borde es flojo


# ---------------------------------------------------------------------------
# Geometría
# ---------------------------------------------------------------------------
def _line(p1, p2) -> np.ndarray:
    """Recta en coordenadas homogéneas que pasa por dos puntos."""
    x1, y1 = p1
    x2, y2 = p2
    return np.cross([x1, y1, 1.0], [x2, y2, 1.0])


def _intersection(line_a: np.ndarray, line_b: np.ndarray):
    point = np.cross(line_a, line_b)
    if abs(point[2]) < 1e-6:
        return None
    return point[0] / point[2], point[1] / point[2]


def _shrink(rect: np.ndarray, ratio: float) -> np.ndarray:
    center = rect.mean(axis=0)
    return center + (rect - center) * (1.0 - ratio)


def _sides(rect: np.ndarray) -> tuple[float, float]:
    widths = (np.linalg.norm(rect[1] - rect[0]), np.linalg.norm(rect[2] - rect[3]))
    heights = (np.linalg.norm(rect[3] - rect[0]), np.linalg.norm(rect[2] - rect[1]))
    return float(np.mean(widths)), float(np.mean(heights))


def _interior_angles(rect: np.ndarray) -> list[float]:
    angles = []
    for i in range(4):
        p = rect[i]
        a = rect[(i - 1) % 4]
        b = rect[(i + 1) % 4]
        v1, v2 = a - p, b - p
        denom = float(np.linalg.norm(v1) * np.linalg.norm(v2))
        if denom < 1e-6:
            return [0.0]
        cos = float(np.dot(v1, v2) / denom)
        angles.append(math.degrees(math.acos(max(-1.0, min(1.0, cos)))))
    return angles


# ---------------------------------------------------------------------------
# Candidatos
# ---------------------------------------------------------------------------
def _extreme_quad(points: np.ndarray) -> np.ndarray:
    """Cuatro esquinas a partir del casco convexo (sin approxPolyDP)."""
    pts = points.reshape(-1, 2).astype("float32")
    s = pts.sum(axis=1)
    d = pts[:, 0] - pts[:, 1]
    return np.array(
        [pts[np.argmin(s)], pts[np.argmax(d)], pts[np.argmax(s)], pts[np.argmin(d)]],
        dtype="float32",
    )


def _quad_from_mask(mask: np.ndarray) -> np.ndarray | None:
    """Cuadrilátero del mayor componente con forma de hoja."""
    h, w = mask.shape[:2]
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < h * w * 0.12:
        return None

    hull = cv2.convexHull(contour)
    hull_area = cv2.contourArea(hull)
    if hull_area <= 0 or cv2.contourArea(contour) / hull_area < 0.82:
        return None

    peri = cv2.arcLength(hull, True)
    approx = cv2.approxPolyDP(hull, 0.025 * peri, True)
    if len(approx) == 4:
        return approx.reshape(4, 2).astype("float32")
    if len(approx) < 4:
        return None
    return _extreme_quad(hull)


def _paper_masks(img: np.ndarray) -> list[np.ndarray]:
    """Máscaras candidatas de "esto es papel"."""
    h, w = img.shape[:2]
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    lightness = cv2.GaussianBlur(lab[:, :, 0], (5, 5), 0)
    saturation = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 1]

    _, bright = cv2.threshold(
        lightness, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    # Otsu puede devolver el lado contrario si la escena es oscura.
    if bright[h // 2, w // 2] == 0:
        bright = cv2.bitwise_not(bright)

    size = max(11, int(min(h, w) / 28))
    if size % 2 == 0:
        size += 1
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))

    filled = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, kernel, iterations=2)
    filled = cv2.morphologyEx(filled, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    neutral = ((saturation < 95) * 255).astype(np.uint8)
    neutral = cv2.morphologyEx(neutral, cv2.MORPH_CLOSE, kernel, iterations=2)
    paper = cv2.bitwise_and(filled, neutral)

    edges = cv2.Canny(lightness, 40, 120)
    edges = cv2.morphologyEx(
        edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2
    )
    return [paper, filled, edges]


def _hough_quad(img: np.ndarray) -> np.ndarray | None:
    """Cuadrilátero a partir de las cuatro rectas más externas."""
    h, w = img.shape[:2]
    gray = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    edges = cv2.dilate(cv2.Canny(gray, 30, 90), np.ones((3, 3), np.uint8), 1)

    segments = cv2.HoughLinesP(
        edges, 1, np.pi / 180.0, threshold=60,
        minLineLength=int(0.22 * min(h, w)), maxLineGap=15,
    )
    if segments is None:
        return None

    horizontal: list[tuple[float, tuple, tuple]] = []
    vertical: list[tuple[float, tuple, tuple]] = []
    # OpenCV 4 devuelve (N,1,4) y OpenCV 5 devuelve (N,4).
    for x1, y1, x2, y2 in segments.reshape(-1, 4):
        angle = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180.0
        if angle < 20 or angle > 160:
            slope = 0.0 if x2 == x1 else (y2 - y1) / (x2 - x1)
            horizontal.append((y1 + slope * (w / 2.0 - x1), (x1, y1), (x2, y2)))
        elif 70 < angle < 110:
            slope = 0.0 if y2 == y1 else (x2 - x1) / (y2 - y1)
            vertical.append((x1 + slope * (h / 2.0 - y1), (x1, y1), (x2, y2)))

    if len(horizontal) < 2 or len(vertical) < 2:
        return None

    top = min(horizontal, key=lambda t: t[0])
    bottom = max(horizontal, key=lambda t: t[0])
    left = min(vertical, key=lambda t: t[0])
    right = max(vertical, key=lambda t: t[0])
    if bottom[0] - top[0] < h * 0.3 or right[0] - left[0] < w * 0.3:
        return None

    corners = [
        _intersection(_line(*top[1:]), _line(*left[1:])),
        _intersection(_line(*top[1:]), _line(*right[1:])),
        _intersection(_line(*bottom[1:]), _line(*right[1:])),
        _intersection(_line(*bottom[1:]), _line(*left[1:])),
    ]
    if any(c is None for c in corners):
        return None
    return np.array(corners, dtype="float32")


# ---------------------------------------------------------------------------
# Puntuación
# ---------------------------------------------------------------------------
def _border_coverage(mag: np.ndarray, rect: np.ndarray,
                     samples: int = 80, band: float = 3.0) -> float:
    """Fracción del perímetro de ``rect`` que cae sobre un gradiente fuerte."""
    h, w = mag.shape[:2]
    blocks = []
    for i in range(4):
        p, q = rect[i].astype("float32"), rect[(i + 1) % 4].astype("float32")
        d = q - p
        length = float(np.hypot(*d))
        if length < 10:
            return 0.0
        unit = d / length
        normal = np.array([-unit[1], unit[0]], dtype="float32")

        t = np.linspace(0.05, 0.95, samples, dtype="float32")[:, None]
        base = p + d * t
        offsets = np.linspace(-band, band, 5, dtype="float32")[None, :, None]
        points = (base[:, None, :] + normal[None, None, :] * offsets).reshape(-1, 2)
        blocks.append(points)

    points = np.vstack(blocks)
    xs = np.clip(np.round(points[:, 0]).astype(int), 0, w - 1)
    ys = np.clip(np.round(points[:, 1]).astype(int), 0, h - 1)
    peaks = mag[ys, xs].reshape(-1, 5).max(axis=1)
    return float((peaks >= EDGE_THRESHOLD).mean())


def _inside_outside(gray: np.ndarray, rect: np.ndarray) -> float:
    """Cuánto más claro es el interior del cuadrilátero que su exterior (0-255)."""
    h, w = gray.shape[:2]
    inset = max(4.0, 0.012 * min(h, w))
    inside_vals: list[np.ndarray] = []
    outside_vals: list[np.ndarray] = []

    for i in range(4):
        p, q = rect[i].astype("float32"), rect[(i + 1) % 4].astype("float32")
        d = q - p
        length = float(np.hypot(*d))
        if length < 10:
            return 0.0
        normal = np.array([-d[1], d[0]], dtype="float32") / length  # hacia dentro
        t = np.linspace(0.15, 0.85, 24, dtype="float32")[:, None]
        base = p + d * t
        for sign, bucket in ((1.0, inside_vals), (-1.0, outside_vals)):
            pts = base + normal[None, :] * inset * sign
            xs = np.round(pts[:, 0]).astype(int)
            ys = np.round(pts[:, 1]).astype(int)
            valid = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
            if valid.any():
                bucket.append(gray[ys[valid], xs[valid]])

    if not inside_vals or not outside_vals:
        return 0.0
    return float(np.mean(np.concatenate(inside_vals))
                 - np.mean(np.concatenate(outside_vals)))


def _score(gray: np.ndarray, mag: np.ndarray, quad: np.ndarray) -> float:
    """Puntuación del candidato. -1 = no es una hoja."""
    h, w = gray.shape[:2]
    if quad is None or not np.isfinite(quad).all():
        return -1.0

    rect = order_points(quad)
    x0, y0 = rect.min(axis=0)
    x1, y1 = rect.max(axis=0)
    # Un cuadrilátero que ocupa todo el encuadre no es un recorte.
    if (x1 - x0) >= 0.995 * w and (y1 - y0) >= 0.995 * h:
        return -1.0

    width, height = _sides(rect)
    if width < 80 or height < 80:
        return -1.0
    if max(width, height) / min(width, height) > MAX_ASPECT:
        return -1.0

    widths = (np.linalg.norm(rect[1] - rect[0]), np.linalg.norm(rect[2] - rect[3]))
    heights = (np.linalg.norm(rect[3] - rect[0]), np.linalg.norm(rect[2] - rect[1]))
    if max(widths) / max(1.0, min(widths)) > MAX_SIDE_RATIO:
        return -1.0
    if max(heights) / max(1.0, min(heights)) > MAX_SIDE_RATIO:
        return -1.0

    angles = _interior_angles(rect)
    if len(angles) != 4 or min(angles) < 55 or max(angles) > 125:
        return -1.0

    area_ratio = abs(cv2.contourArea(rect)) / float(h * w)
    if area_ratio < MIN_AREA_RATIO or area_ratio > 0.99:
        return -1.0
    if not cv2.isContourConvex(rect.astype("int32")):
        return -1.0

    dx = rect[1][0] - rect[0][0]
    dy = rect[1][1] - rect[0][1]
    if abs(math.degrees(math.atan2(dy, dx))) >= MAX_TOP_ANGLE:
        return -1.0

    coverage = _border_coverage(mag, rect)
    if coverage < MIN_COVERAGE:
        return -1.0
    delta = _inside_outside(gray, rect)
    if delta < MIN_DELTA and coverage < 0.65:
        return -1.0

    area_score = min(max((area_ratio - MIN_AREA_RATIO) / 0.55, 0.0), 1.0)
    delta_score = min(max(delta / 45.0, 0.0), 1.0)
    return 0.5 * coverage + 0.3 * delta_score + 0.2 * area_score


# ---------------------------------------------------------------------------
# Detección
# ---------------------------------------------------------------------------
def detect_page(img: np.ndarray) -> np.ndarray | None:
    """Cuadrilátero de la hoja a escala de la imagen original, o ``None``."""
    h, w = img.shape[:2]
    scale = MAX_DETECT_SIDE / float(max(h, w))
    if scale >= 1.0:
        small = img
    else:
        small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))),
                           interpolation=cv2.INTER_AREA)

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    smooth = cv2.GaussianBlur(gray, (5, 5), 0)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    mag[:3, :] = mag[-3:, :] = 0.0     # el borde del encuadre no es un borde real
    mag[:, :3] = mag[:, -3:] = 0.0

    candidates: list[np.ndarray] = []
    for mask in _paper_masks(small):
        quad = _quad_from_mask(mask)
        if quad is not None:
            candidates.append(quad)
    hough = _hough_quad(small)
    if hough is not None:
        candidates.append(hough)

    best, best_score = None, -1.0
    for quad in candidates:
        score = _score(gray, mag, quad)
        if score > best_score:
            best, best_score = quad, score

    if best is None:
        return None
    return best / (scale if scale < 1.0 else 1.0)


# ---------------------------------------------------------------------------
# Recorte y proceso
# ---------------------------------------------------------------------------
def warp(img: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Vista cenital del cuadrilátero ``pts`` (ligeramente recortado)."""
    rect = order_points(_shrink(order_points(pts), SHRINK))

    width = max(int(np.linalg.norm(rect[1] - rect[0])),
                int(np.linalg.norm(rect[2] - rect[3])))
    height = max(int(np.linalg.norm(rect[3] - rect[0])),
                 int(np.linalg.norm(rect[2] - rect[1])))
    if width < 100 or height < 100:
        return img

    dst = np.array([[0, 0], [width - 1, 0],
                    [width - 1, height - 1], [0, height - 1]], dtype="float32")
    matrix = cv2.getPerspectiveTransform(rect, dst)
    warped = cv2.warpPerspective(img, matrix, (width, height),
                                 borderValue=(255, 255, 255))

    # Margen proporcional: quita la línea oscura que a veces deja el borde.
    trim = max(2, int(min(width, height) * 0.004))
    if warped.shape[0] > trim * 3 and warped.shape[1] > trim * 3:
        warped = warped[trim:-trim, trim:-trim]
    return warped


def _corners_to_pixels(corners, w: int, h: int) -> np.ndarray | None:
    """Convierte 4 esquinas normalizadas (0-1) del cliente en píxeles."""
    try:
        arr = np.asarray(corners, dtype="float32")
    except (TypeError, ValueError):
        return None
    if arr.shape != (4, 2) or not np.isfinite(arr).all():
        return None
    if arr.min() < -0.001 or arr.max() > 1.001:
        return None
    pts = arr * np.array([w, h], dtype="float32")
    if abs(cv2.contourArea(order_points(pts))) < 0.05 * w * h:
        return None
    return pts


def _prepare_warped(image_bytes: bytes, corners=None) -> tuple[np.ndarray | None, str | None]:
    """Decodifica la imagen, detecta la hoja (si no hay esquinas) y corrige perspectiva."""
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None, "No se pudo decodificar la imagen"

    h, w = img.shape[:2]
    quad = _corners_to_pixels(corners, w, h) if corners else None
    if quad is None:
        quad = detect_page(img)

    warped = warp(img, quad) if quad is not None else img
    return warped, None


def process_document_gray(
    image_bytes: bytes,
    target_size: int = 2000,
    max_kb: int = 500,
    corners=None,
) -> tuple[bytes | None, str | None]:
    """Escaneo en gris limpio: fondo blanco, trazos completos y sin cuadrícula."""
    warped, err = _prepare_warped(image_bytes, corners)
    if err or warped is None:
        return None, err

    gray = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    gray = resize_max_side(gray, target_size)
    gray, _ = deskew(gray)
    final = grid_removal.enhance_gray(gray)
    return jpeg_under_limit(Image.fromarray(final), max_kb), None


def process_document_original(
    image_bytes: bytes,
    target_size: int = 2000,
    max_kb: int = 500,
    corners=None,
    color_filter: str = "natural",
) -> tuple[bytes | None, str | None]:
    """Escaneo original a color con filtro seleccionable (natural, clahe, clean)."""
    warped, err = _prepare_warped(image_bytes, corners)
    if err or warped is None:
        return None, err

    color = resize_max_side(warped, target_size)
    angle = estimate_skew(cv2.cvtColor(color, cv2.COLOR_BGR2GRAY))
    if 0.3 <= abs(angle) <= 10.0:
        color = rotate(color, angle)
    final_bgr = grid_removal.enhance_color(color, color_filter)
    final_rgb = cv2.cvtColor(final_bgr, cv2.COLOR_BGR2RGB)
    return jpeg_under_limit(Image.fromarray(final_rgb), max_kb), None


def process_document(
    image_bytes: bytes,
    target_size: int = 2000,
    max_kb: int = 500,
    mode: str = "gray",
    corners=None,
    color_filter: str = "natural",
) -> tuple[bytes | None, str | None]:
    """Despacha al flujo correspondiente según ``mode`` (``"gray"`` u ``"original"``)."""
    if mode == "original":
        return process_document_original(
            image_bytes, target_size, max_kb, corners, color_filter=color_filter
        )
    return process_document_gray(image_bytes, target_size, max_kb, corners)
