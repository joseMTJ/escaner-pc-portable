#!/usr/bin/env python3
"""Diagnóstico del pipeline de escaneo: guarda cada etapa en data/_debug/.

Uso:
    python tools/test_grid.py foto_del_cuaderno.jpg

Sirve para ver EN QUÉ PASO se rompe el resultado (recorte mal, cuadrícula que
no se va, fondo gris, texto comido...) antes de tocar ``grid_removal.py``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

from app.config import DEBUG, ensure_dirs  # noqa: E402
from app.imaging import grid_removal  # noqa: E402
from app.imaging.document import detect_page, warp  # noqa: E402
from app.imaging.utils import normalize_document  # noqa: E402


def describe(label: str, img) -> None:
    """Una línea por etapa: forma, rango y media de intensidad."""
    if img.ndim == 2:
        rows, cols = img.shape
        print(
            f"  {label:<14} shape={rows}x{cols}x1 dtype={img.dtype} "
            f"min={int(img.min()):3d} max={int(img.max()):3d} "
            f"mean={float(img.mean()):6.1f}"
        )
    else:
        rows, cols, ch = img.shape
        print(
            f"  {label:<14} shape={rows}x{cols}x{ch} dtype={img.dtype} "
            f"min={int(img.min()):3d} max={int(img.max()):3d} "
            f"mean={float(img.mean()):6.1f}"
        )


def draw_detection(img, pts):
    """Copia con el cuadrilátero detectado dibujado (o aviso si no hay)."""
    canvas = img.copy()
    if pts is None:
        cv2.putText(canvas, "sin deteccion", (20, 40), cv2.FONT_HERSHEY_SIMPLEX,
                    1.0, (0, 0, 255), 2)
        return canvas
    cv2.polylines(canvas, [pts.astype(int).reshape(-1, 1, 2)], True, (0, 200, 0), 3)
    for i, point in enumerate(pts.astype(int)):
        cv2.circle(canvas, tuple(point), 7, (0, 0, 255), -1)
        cv2.putText(canvas, str(i + 1), tuple(point + 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
    return canvas


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Guarda las etapas del escaneo en data/_debug/ y muestra "
                    "estadísticas por etapa."
    )
    parser.add_argument("image", type=Path, help="foto del documento a analizar")
    args = parser.parse_args()

    if not args.image.is_file():
        print(f"No existe la imagen: {args.image}", file=sys.stderr)
        return 1

    img = cv2.imread(str(args.image), cv2.IMREAD_COLOR)
    if img is None:
        print(f"No se pudo decodificar: {args.image}", file=sys.stderr)
        return 1

    ensure_dirs()
    stem = args.image.stem
    written: list[Path] = []

    pts = detect_page(img)
    detected = draw_detection(img, pts)
    written.append(DEBUG / f"{stem}_00_detect.jpg")
    cv2.imwrite(str(written[-1]), detected, [cv2.IMWRITE_JPEG_QUALITY, 90])

    print("Etapas:")
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    describe("01 gray", gray)

    warped = warp(img, pts) if pts is not None else img
    gray_warped = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    describe("02 warped", gray_warped)
    if pts is None:
        print("  contorno:     NO detectado (se usa la imagen completa)")
    else:
        corners = ", ".join(f"({int(x)},{int(y)})" for x, y in pts)
        print(f"  contorno:     detectado -> {corners}")

    norm = normalize_document(gray_warped)
    describe("03 norm", norm)
    print(f"  lineas:       {cv2.countNonZero(grid_removal.rule_mask(norm))} px "
          f"marcados como cuadricula")

    stages = {
        "01_gray": gray,
        "02_warped": gray_warped,
        "03_norm": norm,
        "04_no_lines": grid_removal.remove_rules(norm),
        "05_gray": grid_removal.enhance_gray(gray_warped),
        "06_bw": grid_removal.clean_and_binarize(gray_warped),
    }
    describe("04 no_lines", stages["04_no_lines"])
    describe("05 gray", stages["05_gray"])
    describe("06 bw", stages["06_bw"])
    ink = float((stages["06_bw"] == 0).mean()) * 100
    print(f"  tinta:        {ink:.1f}% de píxeles negros en el B/N")

    for suffix, stage in stages.items():
        path = DEBUG / f"{stem}_{suffix}.jpg"
        cv2.imwrite(str(path), stage, [cv2.IMWRITE_JPEG_QUALITY, 90])
        written.append(path)

    print(f"\nEscrito en {DEBUG}:")
    for path in written:
        print(f"  {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
