#!/usr/bin/env python3
"""Comprueba que este dispositivo puede correr el Escáner PC y cuánto tarda.

Uso:
    python tools/doctor.py

Pensado para Termux: dice si OpenCV/Pillow están disponibles, si existen los
haarcascades, si data/ se puede escribir y cuántos milisegundos cuesta procesar
un escaneo en este hardware.
"""

from __future__ import annotations

import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from app.config import DEBUG, ensure_dirs  # noqa: E402
from app.imaging import document, photo  # noqa: E402

FAILS = 0


def line(label: str, value: str) -> None:
    print(f"  {label:<14} {value}")


def fail(label: str, value: str) -> None:
    global FAILS
    FAILS += 1
    line(label, f"✗ {value}")


def check_data_dir() -> None:
    try:
        ensure_dirs()
        probe = DEBUG / ".doctor_probe"
        probe.write_bytes(b"ok")
        probe.unlink()
        line("data/", "escribible")
    except OSError as e:
        fail("data/", f"no escribible ({e})")


def grid_page() -> np.ndarray:
    """Hoja a cuadros con texto, en perspectiva, para medir el pipeline real."""
    page = np.full((900, 700, 3), 250, np.uint8)
    for x in range(0, 700, 46):
        cv2.line(page, (x, 0), (x, 900), (198, 205, 210), 2)
    for y in range(0, 900, 46):
        cv2.line(page, (0, y), (700, y), (198, 205, 210), 2)
    for i in range(7):
        cv2.putText(page, f"linea escrita {i + 1}", (46, 120 + i * 100),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (25, 25, 30), 2)
    canvas = np.full((1100, 1000, 3), 45, np.uint8)
    src = np.float32([[0, 0], [699, 0], [699, 899], [0, 899]])
    dst = np.float32([[200, 140], [800, 110], [850, 980], [150, 1020]])
    matrix = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(page, matrix, (1000, 1100), borderValue=(45, 45, 45))
    mask = cv2.warpPerspective(np.full((900, 700), 255, np.uint8), matrix, (1000, 1100))
    canvas[mask > 0] = warped[mask > 0]
    return canvas


def benchmark_doc() -> None:
    ok, buf = cv2.imencode(".jpg", grid_page(), [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        fail("escaneo", "no se pudo codificar la imagen de prueba")
        return
    payload = buf.tobytes()
    for mode in ("gray", "original"):
        started = time.perf_counter()
        data, err = document.process_document(payload, mode=mode)
        ms = (time.perf_counter() - started) * 1000
        if err or not data:
            fail(f"escaneo {mode}", f"falló ({err})")
            continue
        verdict = "cómodo" if ms < 1500 else "aceptable" if ms < 4000 else "lento"
        line(f"escaneo {mode}", f"{ms:.0f} ms y {len(data) / 1024:.1f} KB ({verdict})")


def benchmark_photo() -> None:
    grad = np.tile(np.linspace(40, 220, 480, dtype=np.uint8), (360, 1))
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(grad, cv2.COLOR_GRAY2BGR))
    if not ok:
        fail("foto", "no se pudo codificar la imagen de prueba")
        return
    started = time.perf_counter()
    data, err = photo.process_photo(buf.tobytes())
    ms = (time.perf_counter() - started) * 1000
    if err or not data:
        fail("foto", f"falló ({err})")
        return
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    line("foto", f"{ms:.0f} ms, {img.shape[1]}x{img.shape[0]}, "
                 f"{len(data) / 1024:.1f} KB")


def main() -> int:
    print("Escáner PC — diagnóstico del entorno")
    line("python", f"{platform.python_version()} ({platform.system()} "
                   f"{platform.machine()})")
    line("opencv", cv2.__version__)
    line("numpy", np.__version__)
    line("pillow", Image.__version__)
    line("haarcascades", "sí" if photo.face_detector_available()
         else "no (modo foto usará letterbox)")

    check_data_dir()
    benchmark_photo()
    benchmark_doc()

    print()
    if FAILS:
        print(f"{FAILS} problema(s). Revisa las líneas con ✗.")
        return 1
    print("Entorno válido: el servidor puede correr aquí.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
