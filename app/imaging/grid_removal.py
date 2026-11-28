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


def enhance_color(bgr: np.ndarray) -> np.ndarray:
    """Escaneo a color (original): misma limpieza de fondo y nitidez que ``enhance_gray``."""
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


def clean_and_binarize(gray: np.ndarray) -> np.ndarray:
    """Escaneo B/N tipo fotocopia: Sauvola sobre el papel ya normalizado."""
    norm = normalize_document(gray)
    cleared = remove_rules(norm)
    boosted = unsharp(levels(cleared), 0.5)
    return remove_specks(sauvola(boosted, k=0.18), SPECK_AREA)
