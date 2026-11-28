"""Limpieza del escaneo: líneas de cuaderno, fondo del papel y binarización.

ESTE ES EL PUNTO DE ITERACIÓN si un escaneo sale sucio. ``tools/test_grid.py``
guarda cada etapa en ``data/_debug/`` para ver dónde se rompe.

Cómo se quitan las líneas (y por qué no como antes):

  * El papel se normaliza primero: ``normalize_document`` divide por una
    estimación del fondo, así una sombra no deja media hoja gris.
  * Una línea de cuaderno es un **tramo recto largo y claro**; un trazo de
    boli es corto y **mucho más oscuro**. Se buscan tramos rectos con Hough y
    después se descartan los píxeles de tinta (``INK_MAX``).
  * Se borra **solo el tramo de línea**, no la fila entera. Antes se enmascaraba
    la fila completa y el inpainting difuminaba todo lo que la cruzaba: de ahí
    los cortes en la escritura.
  * En el espacio normalizado el fondo del papel vale ~255, así que pintar la
    línea de blanco equivale a reconstruir el papel, sin inpainting.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from .utils import levels, normalize_document, remove_specks, sauvola, unsharp

# --- Líneas de cuadrícula ---
LIGHT_MAX = 236         # tras normalizar: por debajo de esto hay algo distinto del papel
MIN_LINE_RATIO = 0.16   # tramo recto mínimo = 16 % del lado mayor de la página
INK_MAX = 120           # por debajo de esto es tinta: no se toca
DILATE_KERNEL = (3, 3)

# --- Limpieza final ---
SHARPEN_AMOUNT = 0.45
SPECK_AREA = 8


def rule_mask(norm: np.ndarray) -> np.ndarray:
    """Píxeles que forman parte de una línea larga y clara (cuadrícula).

    Se usan segmentos de Hough en vez de aperturas alineadas con los ejes: una
    línea de cuaderno casi nunca queda perfectamente horizontal tras el warp, y
    una apertura de (1, N) solo encontraría tramos de pocas decenas de píxeles.
    """
    h, w = norm.shape[:2]
    # Tras normalizar, el papel vale ~255: todo lo visiblemente más oscuro es
    # tinta o línea. Hough se queda solo con lo que forma tramos muy largos.
    light = ((norm < LIGHT_MAX) * 255).astype(np.uint8)

    segments = cv2.HoughLinesP(
        light, 1, np.pi / 360.0, threshold=60,
        minLineLength=int(MIN_LINE_RATIO * max(h, w)), maxLineGap=8,
    )
    mask = np.zeros((h, w), np.uint8)
    if segments is None:
        return mask

    # OpenCV 4 devuelve (N,1,4) y OpenCV 5 devuelve (N,4).
    for x1, y1, x2, y2 in segments.reshape(-1, 4):
        dx, dy = abs(x2 - x1), abs(y2 - y1)
        if dx >= 4 * dy or dy >= 4 * dx:      # casi horizontal o casi vertical
            cv2.line(mask, (x1, y1), (x2, y2), 255, 3)

    mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, DILATE_KERNEL))
    mask[norm < INK_MAX] = 0                  # protege la tinta que cruza la línea
    return mask


def remove_rules(norm: np.ndarray) -> np.ndarray:
    """Devuelve el papel normalizado sin las líneas de cuadrícula."""
    mask = rule_mask(norm)
    if cv2.countNonZero(mask) == 0:
        return norm
    cleared = norm.copy()
    cleared[mask > 0] = 255
    return cleared


def enhance_gray(gray: np.ndarray) -> np.ndarray:
    """Escaneo en gris: fondo blanco, trazos completos y sin dientes."""
    norm = normalize_document(gray)
    cleared = remove_rules(norm)
    return unsharp(levels(cleared), SHARPEN_AMOUNT)


def _auto_gamma(l_chan: np.ndarray) -> np.ndarray:
    """Aclara suavemente el canal L si la imagen está oscura (mediana < 175)."""
    med = float(np.median(l_chan))
    if med >= 175.0:
        return l_chan
    gamma = max(0.55, min(0.95, math.log(180.0 / 255.0) / math.log(max(med, 15.0) / 255.0)))
    l_f = np.power(l_chan.astype(np.float32) / 255.0, gamma)
    return np.clip(l_f * 255.0, 0, 255).astype(np.uint8)


def enhance_color_natural(bgr: np.ndarray) -> np.ndarray:
    """Imagen real a color: aclara si está oscura y da un contraste/nitidez suaves."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)

    l_bright = _auto_gamma(l_chan)
    l_f = l_bright.astype(np.float32) / 255.0
    lo, hi = np.percentile(l_f, (1.0, 99.5))
    if hi - lo > 0.15:
        stretched = np.clip((l_f - lo) / (hi - lo) * 255.0, 0, 255).astype(np.uint8)
        l_u8 = cv2.addWeighted(stretched, 0.55, l_bright, 0.45, 0)
    else:
        l_u8 = l_bright

    l_sharp = unsharp(l_u8, 0.25)
    return cv2.cvtColor(cv2.merge((l_sharp, a_chan, b_chan)), cv2.COLOR_LAB2BGR)


def enhance_color_clahe(bgr: np.ndarray) -> np.ndarray:
    """Realce suave de iluminación y contraste local (CLAHE) conservando colores."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    l_bright = _auto_gamma(l_chan)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8)).apply(l_bright)
    blended = cv2.addWeighted(clahe, 0.6, l_bright, 0.4, 0)
    l_sharp = unsharp(blended, 0.3)
    return cv2.cvtColor(cv2.merge((l_sharp, a_chan, b_chan)), cv2.COLOR_LAB2BGR)


def enhance_color_clean(bgr: np.ndarray) -> np.ndarray:
    """Escaneo a color con fondo blanco y eliminación de cuadrícula."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)

    norm_l = normalize_document(l_chan)
    mask = rule_mask(norm_l)
    if cv2.countNonZero(mask) > 0:
        norm_l = norm_l.copy()
        norm_l[mask > 0] = 255
        a_chan = a_chan.copy()
        b_chan = b_chan.copy()
        a_chan[mask > 0] = 128
        b_chan[mask > 0] = 128

    clean_l = unsharp(levels(norm_l), SHARPEN_AMOUNT)
    merged = cv2.merge((clean_l, a_chan, b_chan))
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


def enhance_color(bgr: np.ndarray, variant: str = "natural") -> np.ndarray:
    """Despacha el filtro de color para el modo original (natural, clahe, clean)."""
    if variant == "clahe":
        return enhance_color_clahe(bgr)
    if variant == "clean":
        return enhance_color_clean(bgr)
    return enhance_color_natural(bgr)


def clean_and_binarize(gray: np.ndarray) -> np.ndarray:
    """Escaneo B/N tipo fotocopia: Sauvola sobre el papel ya normalizado."""
    norm = normalize_document(gray)
    cleared = remove_rules(norm)
    boosted = unsharp(levels(cleared), 0.5)
    return remove_specks(sauvola(boosted, k=0.18), SPECK_AREA)
