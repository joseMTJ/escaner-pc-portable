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

MIN_AREA_RATIO = 0.08      # la hoja ocupa al menos el 8 % de la foto
CARD_MIN_AREA_RATIO = 0.05 # tarjetas/CI pueden ocupar desde el 5 %
MAX_SIDE_RATIO = 1.75      # lados opuestos: más desigualdad = no es una hoja
MAX_ASPECT = 2.60          # descarta tiras y cuadriláteros imposibles
MAX_TOP_ANGLE = 55.0
SHRINK = 0.006             # recorta 0.6 % hacia dentro: evita el borde del fondo
MAX_DETECT_SIDE = 900      # detección sobre copia reducida (velocidad)
MIN_COVERAGE = 0.42        # fracción del perímetro que debe caer sobre un borde
EDGE_THRESHOLD = 32.0      # gradiente mínimo para considerar "borde de la hoja"
MIN_CONTRAST = 5.0         # separación mínima dentro-fuera (luminancia o LAB)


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
    return float(point[0] / point[2]), float(point[1] / point[2])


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
def _rotated_extreme_quad(points: np.ndarray) -> np.ndarray:
    """Cuatro esquinas alineadas al ángulo dominante del contorno (soporta giros)."""
    pts = points.reshape(-1, 2).astype("float32")
    (_, _), (_, _), angle = cv2.minAreaRect(pts)
    rad = math.radians(angle)
    c, s = math.cos(rad), math.sin(rad)
    rot = np.column_stack([pts[:, 0] * c + pts[:, 1] * s,
                           -pts[:, 0] * s + pts[:, 1] * c])
    sums = rot.sum(axis=1)
    diffs = rot[:, 0] - rot[:, 1]
    idx = [int(np.argmin(sums)), int(np.argmax(diffs)),
           int(np.argmax(sums)), int(np.argmin(diffs))]
    return pts[idx]


def _reduce_polygon_to_quad(poly: np.ndarray, w: int, h: int) -> np.ndarray | None:
    """Reduce un polígono convexo (>4 vértices) a 4 esquinas por intersección de lados.

    Elimina iterativamente el lado más corto (esquinas redondeadas de un CI o
    esquina tapada por un dedo) intersectando sus dos lados adyacentes.
    """
    pts = poly.reshape(-1, 2).astype("float32").tolist()
    while len(pts) > 4:
        n = len(pts)
        lengths = [
            (math.hypot(pts[(i + 1) % n][0] - pts[i][0],
                        pts[(i + 1) % n][1] - pts[i][1]), i)
            for i in range(n)
        ]
        lengths.sort(key=lambda t: t[0])
        merged = False
        for _, idx in lengths:
            p_prev = pts[(idx - 1) % n]
            p_a = pts[idx]
            p_b = pts[(idx + 1) % n]
            p_next = pts[(idx + 2) % n]
            v1 = (p_a[0] - p_prev[0], p_a[1] - p_prev[1])
            v2 = (p_next[0] - p_b[0], p_next[1] - p_b[1])
            n1 = math.hypot(*v1)
            n2 = math.hypot(*v2)
            if n1 < 1e-3 or n2 < 1e-3:
                continue
            cross_sin = abs(v1[0] * v2[1] - v1[1] * v2[0]) / (n1 * n2)
            if cross_sin > 0.25:
                inter = _intersection(_line(p_prev, p_a), _line(p_b, p_next))
                if inter is not None and -0.4 * w <= inter[0] <= 1.4 * w and -0.4 * h <= inter[1] <= 1.4 * h:
                    i_next = (idx + 1) % n
                    pts[idx] = [inter[0], inter[1]]
                    pts.pop(i_next)
                    merged = True
                    break
        if not merged:
            # Si los lados adyacentes son casi colineales, elimina el vértice con menor área triangular.
            best_i, best_area = 0, float("inf")
            for i in range(n):
                a, b, c = pts[(i - 1) % n], pts[i], pts[(i + 1) % n]
                area = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
                if area < best_area:
                    best_area, best_i = area, i
            pts.pop(best_i)
    return np.array(pts, dtype="float32")


def _quads_from_mask(mask: np.ndarray, min_area_ratio: float) -> list[np.ndarray]:
    """Extrae candidatos cuadriláteros de los mayores componentes de ``mask``."""
    h, w = mask.shape[:2]
    min_area = h * w * max(0.035, min_area_ratio * 0.7)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return []

    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:3]
    quads: list[np.ndarray] = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < min_area:
            break
        hull = cv2.convexHull(contour)
        hull_area = cv2.contourArea(hull)
        if hull_area <= 0 or area / hull_area < 0.72:
            continue

        peri = cv2.arcLength(hull, True)
        found_approx = None
        for eps in (0.015, 0.025, 0.04, 0.06, 0.08):
            approx = cv2.approxPolyDP(hull, eps * peri, True)
            if len(approx) == 4:
                found_approx = approx.reshape(4, 2).astype("float32")
                break
        if found_approx is not None:
            quads.append(found_approx)
            continue

        tight = cv2.approxPolyDP(hull, 0.01 * peri, True)
        if len(tight) > 4:
            reduced = _reduce_polygon_to_quad(tight, w, h)
            if reduced is not None:
                quads.append(reduced)
                continue
        if len(hull) >= 4:
            quads.append(_rotated_extreme_quad(hull))
    return quads


def _border_distance_mask(lab: np.ndarray, close_kernel: np.ndarray) -> np.ndarray:
    """Separa el documento del fondo comparando con el color del borde del encuadre."""
    h, w = lab.shape[:2]
    m = max(4, int(0.03 * min(h, w)))
    border = np.concatenate([
        lab[:m, :].reshape(-1, 3),
        lab[-m:, :].reshape(-1, 3),
        lab[m:-m, :m].reshape(-1, 3),
        lab[m:-m, -m:].reshape(-1, 3),
    ], axis=0)
    bg = np.median(border, axis=0).astype(np.float32)
    diff = lab.astype(np.float32) - bg
    dist = np.sqrt(diff[:, :, 0] ** 2 + 1.5 * (diff[:, :, 1] ** 2 + diff[:, :, 2] ** 2))
    scale_top = max(40.0, float(np.percentile(dist, 98)))
    dist_u8 = np.clip(dist * (255.0 / scale_top), 0, 255).astype(np.uint8)
    dist_u8 = cv2.GaussianBlur(dist_u8, (5, 5), 0)
    _, fg = cv2.threshold(dist_u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, close_kernel, iterations=2)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    return fg


def _candidate_masks(img: np.ndarray, lab: np.ndarray, smooth: np.ndarray) -> tuple[list[np.ndarray], np.ndarray]:
    """Genera máscaras complementarias (papel claro, distancia al borde y Canny sin texto)."""
    h, w = img.shape[:2]
    lightness = cv2.GaussianBlur(lab[:, :, 0], (5, 5), 0)
    saturation = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 1]

    _, bright = cv2.threshold(lightness, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    m = max(4, int(0.04 * min(h, w)))
    border_mean = float(np.mean([
        bright[:m, :].mean(), bright[-m:, :].mean(),
        bright[:, :m].mean(), bright[:, -m:].mean(),
    ]))
    if border_mean > bright[h // 4:3 * h // 4, w // 4:3 * w // 4].mean():
        bright = cv2.bitwise_not(bright)

    size = max(11, int(min(h, w) / 28))
    if size % 2 == 0:
        size += 1
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))

    filled = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, kernel, iterations=2)
    filled = cv2.morphologyEx(filled, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    neutral = ((saturation < 100) * 255).astype(np.uint8)
    neutral = cv2.morphologyEx(neutral, cv2.MORPH_CLOSE, kernel, iterations=2)
    paper = cv2.bitwise_and(filled, neutral)

    border_fg = _border_distance_mask(lab, kernel)

    # Cierre/apertura morfológica en gris: borra letras y cuadrícula interna preservando bordes.
    erase_k = max(9, int(min(h, w) / 42))
    if erase_k % 2 == 0:
        erase_k += 1
    erase_se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erase_k, erase_k))
    closed_gray = cv2.morphologyEx(smooth, cv2.MORPH_CLOSE, erase_se)
    opened_gray = cv2.morphologyEx(smooth, cv2.MORPH_OPEN, erase_se)

    dil3 = np.ones((3, 3), np.uint8)
    close5 = np.ones((5, 5), np.uint8)

    masks = [paper, filled, border_fg]
    for src, lo, hi in (
        (closed_gray, 35, 110),
        (closed_gray, 60, 170),
        (opened_gray, 40, 130),
        (smooth, 30, 100),
    ):
        e = cv2.dilate(cv2.Canny(src, lo, hi), dil3, iterations=1)
        e = cv2.morphologyEx(e, cv2.MORPH_CLOSE, close5, iterations=1)
        masks.append(e)

    return masks, closed_gray


def _cluster_lines(items: list[tuple[float, float, tuple, tuple]], min_gap: float) -> list[tuple[float, float, tuple, tuple]]:
    """Agrupa segmentos paralelos cercanos quedándose con el más largo de cada grupo."""
    if not items:
        return []
    items.sort(key=lambda t: t[0])
    clusters: list[list[tuple[float, float, tuple, tuple]]] = [[items[0]]]
    for item in items[1:]:
        if item[0] - clusters[-1][-1][0] <= min_gap:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    return [max(c, key=lambda t: t[1]) for c in clusters]


def _hough_quads(closed_gray: np.ndarray) -> list[np.ndarray]:
    """Candidatos a partir de rectas externas dominantes (soporta cualquier rotación)."""
    h, w = closed_gray.shape[:2]
    edges = cv2.dilate(cv2.Canny(closed_gray, 30, 95), np.ones((3, 3), np.uint8), 1)
    segments = cv2.HoughLinesP(
        edges, 1, np.pi / 180.0, threshold=50,
        minLineLength=int(0.18 * min(h, w)), maxLineGap=18,
    )
    if segments is None or len(segments) < 4:
        return []

    parsed = []
    hist = np.zeros(18, dtype=np.float32)
    for x1, y1, x2, y2 in segments.reshape(-1, 4):
        length = math.hypot(x2 - x1, y2 - y1)
        if length < 10:
            continue
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180.0
        bin_idx = int((ang % 90.0) / 5.0) % 18
        hist[bin_idx] += length
        parsed.append((ang, length, (x1, y1), (x2, y2)))
    if not parsed:
        return []

    theta0 = (int(np.argmax(hist)) + 0.5) * 5.0
    theta1 = (theta0 + 90.0) % 180.0
    r0 = math.radians(theta0)
    r1 = math.radians(theta1)
    n_a = (-math.sin(r0), math.cos(r0))
    n_b = (-math.sin(r1), math.cos(r1))
    cx, cy = w / 2.0, h / 2.0

    def ang_diff(a: float, b: float) -> float:
        d = abs(a - b) % 180.0
        return min(d, 180.0 - d)

    group_a, group_b = [], []
    for ang, length, p1, p2 in parsed:
        mx = (p1[0] + p2[0]) * 0.5 - cx
        my = (p1[1] + p2[1]) * 0.5 - cy
        if ang_diff(ang, theta0) <= 22.0:
            group_a.append((mx * n_a[0] + my * n_a[1], length, p1, p2))
        elif ang_diff(ang, theta1) <= 22.0:
            group_b.append((mx * n_b[0] + my * n_b[1], length, p1, p2))

    min_gap = 0.035 * min(h, w)
    ca = _cluster_lines(group_a, min_gap)
    cb = _cluster_lines(group_b, min_gap)
    if len(ca) < 2 or len(cb) < 2:
        return []

    a_low, a_high = ca[:2], ca[-2:]
    b_low, b_high = cb[:2], cb[-2:]

    quads: list[np.ndarray] = []
    for t in a_low:
        for b in a_high:
            if b[0] - t[0] < min(h, w) * 0.22:
                continue
            for l in b_low:
                for r in b_high:
                    if r[0] - l[0] < min(h, w) * 0.22:
                        continue
                    lt, lb, ll, lr = _line(t[2], t[3]), _line(b[2], b[3]), _line(l[2], l[3]), _line(r[2], r[3])
                    corners = [
                        _intersection(lt, ll), _intersection(lt, lr),
                        _intersection(lb, lr), _intersection(lb, ll),
                    ]
                    if any(c is None for c in corners):
                        continue
                    quads.append(np.array(corners, dtype="float32"))
    return quads


# ---------------------------------------------------------------------------
# Puntuación y refinamiento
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


def _inside_outside(gray: np.ndarray, lab: np.ndarray, rect: np.ndarray) -> tuple[float, float]:
    """Separación dentro/fuera: devuelve ``(delta_luminancia, distancia_lab)``."""
    h, w = gray.shape[:2]
    inset = max(4.0, 0.014 * min(h, w))
    in_g, out_g, in_l, out_l = [], [], [], []

    for i in range(4):
        p, q = rect[i].astype("float32"), rect[(i + 1) % 4].astype("float32")
        d = q - p
        length = float(np.hypot(*d))
        if length < 10:
            return 0.0, 0.0
        normal = np.array([-d[1], d[0]], dtype="float32") / length  # hacia dentro
        t = np.linspace(0.15, 0.85, 24, dtype="float32")[:, None]
        base = p + d * t
        for sign, bg, bl in ((1.0, in_g, in_l), (-1.0, out_g, out_l)):
            pts = base + normal[None, :] * inset * sign
            xs = np.round(pts[:, 0]).astype(int)
            ys = np.round(pts[:, 1]).astype(int)
            valid = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
            if valid.any():
                bg.append(gray[ys[valid], xs[valid]])
                bl.append(lab[ys[valid], xs[valid]])

    if not in_g or not out_g:
        return 0.0, 0.0
    delta_l = float(np.mean(np.concatenate(in_g)) - np.mean(np.concatenate(out_g)))
    lab_diff = np.mean(np.concatenate(in_l), axis=0) - np.mean(np.concatenate(out_l), axis=0)
    lab_sep = float(np.linalg.norm(lab_diff))
    return delta_l, lab_sep


def _score(gray: np.ndarray, lab: np.ndarray, mag: np.ndarray,
           quad: np.ndarray, min_area_ratio: float = MIN_AREA_RATIO) -> float:
    """Puntuación del candidato. -1 = no es una hoja."""
    h, w = gray.shape[:2]
    if quad is None or not np.isfinite(quad).all():
        return -1.0

    rect = order_points(quad)
    # Permite esquinas ligeramente fuera del borde solo un poco; rechaza disparates lejanos.
    if rect[:, 0].min() < -0.15 * w or rect[:, 0].max() > 1.15 * w:
        return -1.0
    if rect[:, 1].min() < -0.15 * h or rect[:, 1].max() > 1.15 * h:
        return -1.0

    x0, y0 = rect.min(axis=0)
    x1, y1 = rect.max(axis=0)
    if (x1 - x0) >= 0.992 * w and (y1 - y0) >= 0.992 * h:
        return -1.0

    width, height = _sides(rect)
    if width < 60 or height < 60:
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
    if len(angles) != 4 or min(angles) < 50 or max(angles) > 130:
        return -1.0

    area_ratio = abs(cv2.contourArea(rect)) / float(h * w)
    if area_ratio < min_area_ratio or area_ratio > 0.97:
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
    delta_l, lab_sep = _inside_outside(gray, lab, rect)
    if lab_sep < MIN_CONTRAST and abs(delta_l) < MIN_CONTRAST and coverage < 0.72:
        return -1.0

    area_score = min(max((area_ratio - min_area_ratio) / 0.55, 0.0), 1.0)
    contrast_val = max(abs(delta_l), lab_sep * 0.85)
    contrast_score = min(max(contrast_val / 45.0, 0.0), 1.0)
    if delta_l > 4.0:
        contrast_score = min(1.0, contrast_score + 0.08)
    angle_err = sum(abs(a - 90.0) for a in angles) / 160.0
    rect_score = max(0.0, 1.0 - angle_err)

    # Ligera penalización si algún lado cae justo sobre el borde del encuadre.
    edge_hits = 0
    for i in range(4):
        mid = (rect[i] + rect[(i + 1) % 4]) * 0.5
        if mid[0] <= 3 or mid[0] >= w - 4 or mid[1] <= 3 or mid[1] >= h - 4:
            edge_hits += 1
    frame_penalty = 0.04 * edge_hits

    return 0.45 * coverage + 0.30 * contrast_score + 0.18 * area_score + 0.07 * rect_score - frame_penalty


def _refine_quad(mag: np.ndarray, rect: np.ndarray, max_shift: int = 5) -> np.ndarray:
    """Ajusta cada lado hasta ±``max_shift`` px hacia el pico de gradiente más cercano."""
    h, w = mag.shape[:2]
    rect = order_points(rect)
    refined_lines: list[np.ndarray] = []

    for i in range(4):
        p, q = rect[i].astype("float32"), rect[(i + 1) % 4].astype("float32")
        d = q - p
        length = float(np.hypot(*d))
        if length < 20:
            return rect
        normal = np.array([-d[1], d[0]], dtype="float32") / length
        t = np.linspace(0.15, 0.85, 25, dtype="float32")[:, None]
        base = p + d * t

        best_off, best_val = 0, -1.0
        for off in range(-max_shift, max_shift + 1):
            pts = base + normal[None, :] * float(off)
            xs = np.clip(np.round(pts[:, 0]).astype(int), 0, w - 1)
            ys = np.clip(np.round(pts[:, 1]).astype(int), 0, h - 1)
            val = float(mag[ys, xs].mean())
            if val > best_val or (abs(val - best_val) < 1e-3 and abs(off) < abs(best_off)):
                best_val, best_off = val, off

        shift = normal * float(best_off if best_val >= EDGE_THRESHOLD * 0.85 else 0)
        refined_lines.append(_line(p + shift, q + shift))

    corners = [
        _intersection(refined_lines[3], refined_lines[0]),
        _intersection(refined_lines[0], refined_lines[1]),
        _intersection(refined_lines[1], refined_lines[2]),
        _intersection(refined_lines[2], refined_lines[3]),
    ]
    if any(c is None for c in corners):
        return rect
    return order_points(np.array(corners, dtype="float32"))


# ---------------------------------------------------------------------------
# Detección
# ---------------------------------------------------------------------------
def detect_page(img: np.ndarray, *, is_card: bool = False) -> np.ndarray | None:
    """Cuadrilátero de la hoja o tarjeta a escala de la imagen original, o ``None``."""
    h, w = img.shape[:2]
    scale = MAX_DETECT_SIDE / float(max(h, w))
    if scale >= 1.0:
        small = img
    else:
        small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))),
                           interpolation=cv2.INTER_AREA)

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)
    smooth = cv2.GaussianBlur(gray, (5, 5), 0)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    mag[:3, :] = mag[-3:, :] = 0.0     # el borde del encuadre no es un borde real
    mag[:, :3] = mag[:, -3:] = 0.0

    min_area_ratio = CARD_MIN_AREA_RATIO if is_card else MIN_AREA_RATIO
    masks, closed_gray = _candidate_masks(small, lab, smooth)

    candidates: list[np.ndarray] = []
    for mask in masks:
        candidates.extend(_quads_from_mask(mask, min_area_ratio))
    candidates.extend(_hough_quads(closed_gray))

    best, best_score = None, -1.0
    for quad in candidates:
        score = _score(gray, lab, mag, quad, min_area_ratio=min_area_ratio)
        if score > best_score:
            best, best_score = quad, score

    if best is None:
        return None

    refined = _refine_quad(mag, best)
    if _score(gray, lab, mag, refined, min_area_ratio=min_area_ratio) >= best_score:
        best = refined

    sh, sw = small.shape[:2]
    best = order_points(best)
    best[:, 0] = np.clip(best[:, 0], 0.0, float(sw - 1))
    best[:, 1] = np.clip(best[:, 1], 0.0, float(sh - 1))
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


def _prepare_warped(image_bytes: bytes, corners=None, *, is_card: bool = False) -> tuple[np.ndarray | None, str | None]:
    """Decodifica la imagen, detecta la hoja (si no hay esquinas) y corrige perspectiva."""
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None, "No se pudo decodificar la imagen"

    h, w = img.shape[:2]
    quad = _corners_to_pixels(corners, w, h) if corners else None
    if quad is None:
        quad = detect_page(img, is_card=is_card)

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
