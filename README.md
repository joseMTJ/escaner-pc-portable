# Escáner de Documentos (Escáner PC)

Aplicación web multi-sala para capturar y procesar documentos, apuntes, fotos retrato y cédulas de identidad (CI) desde el navegador del celular hacia una PC (por red local LAN o desplegado en Render).

Sin frameworks pesados ni base de datos: Python 3.12+ (`http.server`), OpenCV, NumPy y Pillow en el backend; HTML/CSS/JS nativo con **IA en el navegador (DocCornerNet LEAN)** + **OpenCV.js** para la detección local de esquinas en el móvil.

---

## Modos de captura

| Modo | Qué hace | Salida |
|---|---|---|
| **Foto** (`photo`) | Recorta alrededor del rostro (Haar Cascade) o hace letterbox centrado si no hay cara, a `600×600` px a color. | JPG ≤ 500 KB |
| **Escaneo gris limpio** (`gray`) | Corrige perspectiva, endereza, normaliza sombras, elimina cuadrícula/renglones y limpia el fondo a blanco (`2800` px lado mayor). | JPG ≤ 500 KB + PDF ≤ 500 KB |
| **Escaneo original** (`original`) | Corrige perspectiva y endereza conservando color (`2800` px lado mayor), con 3 filtros: `natural` (auto brillo/contraste), `clahe` (realce suave) y `clean` (fondo blanco sin cuadrícula). | JPG ≤ 500 KB + PDF ≤ 500 KB |
| **Documento CI** (`ci`) | Flujo guiado en 2 pasos (frente y reverso) optimizado para tarjetas; compone ambas caras centradas en una página A4 (200 DPI). | PDF A4 ≤ 500 KB |

---

## Cómo funciona la detección de esquinas y calidad

1. **Detección híbrida 100 % en el celular:**
   - Al abrir la vista previa en `/phone`, el navegador ejecuta **DocCornerNet LEAN** (`static/assets/ml/doccornernet_lean.ort` sobre un runtime mínimo ONNX WASM) de forma local, sin enviar imágenes al servidor solo para previsualizar.
   - Si OpenCV.js ya terminó de cargar, refina los bordes (±6 px) sobre el gradiente real del papel (`refineFromNormalizedQuad`).
   - Si la IA no encuentra un documento válido o falla, entra automáticamente el detector multi-estrategia OpenCV en `static/assets/detector.js` (máscara LAB/HSV, separación por color del borde, Canny tras borrado morfológico de texto y líneas de Hough).
   - El usuario puede ajustar las 4 esquinas manualmente antes de enviar. Si no se detectan ni se tocan esquinas, el servidor ejecuta `detect_page()` (`app/imaging/document.py`) como respaldo.
2. **Preservación de calidad hasta 500 KB:**
   - El celular sube hasta `UPLOAD_MAX = 3000 px` (`UPLOAD_QUALITY = 0.94`) para conservar nitidez antes del recorte de perspectiva.
   - El servidor procesa hasta `SCAN_PX = 2800 px`, prueba compresión JPEG desde `quality=96` (con submuestreo `4:4:4` en RGB para `quality >= 92`) y genera PDFs probando desde `quality=95` en resolución completa antes de escalar, manteniendo cada archivo `<= 500 KB`.

---

## Arquitectura multi-sala (LAN y servidor central)

- El servidor escucha en `HOST=0.0.0.0` y `PORT=8080` usando `ThreadingHTTPServer`, por lo que una sola instancia puede atender múltiples puestos simultáneos (`PC + celular`).
- Cada navegador que entra a `/laptop` recibe un código de sala único (`/laptop?room=XXXXXX`).
- El QR generado en el panel usa `location.origin` y el prefijo público (`window.APP_BASE_PATH`), emparejando al celular con esa sala (`/phone?room=XXXXXX`).
- Las colas de disparo remoto (`app/phones.py`) y los archivos almacenados (`data/<room_id>/Fotos`, `Documentos`, `CI` en `app/storage.py`) están completamente aislados por sala.

---

## Estructura del proyecto

```text
.
├── app/
│   ├── __init__.py
│   ├── config.py             # Límites (600px/2800px/500KB/30MB), rutas y lan_ip()
│   ├── paths.py              # Prefijo público validado (X-Forwarded-Prefix) y rutas internas
│   ├── pdf.py                # Generación de PDF bajo el límite de KB
│   ├── phones.py             # Colas de long-poll por (room_id, token)
│   ├── server.py             # Servidor HTTP, rutas REST, MIME (.wasm/.mjs) y estáticos
│   ├── storage.py            # Gestión aislada por sala en data/<room_id>/
│   └── imaging/
│       ├── __init__.py
│       ├── ci.py             # Flujo frente/reverso CI y composición PDF A4
│       ├── document.py       # detect_page, warp y pipelines gray/original
│       ├── grid_removal.py   # Normalización de fondo, borrado de cuadrícula y filtros color
│       ├── photo.py          # Modo foto retrato (Haar Cascade / letterbox)
│       └── utils.py          # order_points, jpeg_under_limit, deskew, iluminación
├── static/
│   ├── laptop.html           # Panel de control (QR, sala, disparo, galería y footer)
│   ├── phone.html            # Interfaz móvil (captura, vista previa de esquinas, CI y footer)
│   └── assets/
│       ├── ml/               # Modelo DocCornerNet LEAN (.ort), runtime ORT-Web (.wasm/.mjs) y LICENSE
│       ├── app-path.js       # Helpers de rutas del frontend según APP_BASE_PATH
│       ├── detector.js       # Detector OpenCV.js multi-estrategia + refinamiento de esquinas IA
│       ├── jscanify.min.js   # Asset heredado en caché
│       ├── laptop.js         # Lógica del panel PC
│       ├── opencv.js         # OpenCV 4.7 WASM local
│       ├── phone.js          # Lógica móvil (IA + respaldo OpenCV, arrastre de esquinas y subida)
│       └── style.css         # Estilos oscuros compartidos y footer responsivo
├── tools/
│   ├── test_deploy_paths.py  # Pruebas de rutas directas y bajo prefijo Apache
│   ├── test_frontend_paths.js # Pruebas de rutas frontend y QR con Node.js
│   └── test_grid.py          # Diagnóstico paso a paso de detección y limpieza en data/_debug/
├── render.yaml               # Configuración de despliegue nativo en Python para Render
├── requirements.txt          # opencv-python-headless, numpy, Pillow
└── .env.example              # Referencia de variables (la CLI usa argumentos/HOST/PORT)
```

---

## Ejecución en local (Windows / Linux)

Requisitos: **Python 3.11+** (probado en 3.12).

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

pip install -r requirements.txt
python -m app.server --port 8080
```

Opciones de arranque (`app/server.py`):
- `--host` (por defecto variable `HOST` o `0.0.0.0`)
- `--port` (por defecto variable `PORT` o `8080`)
- `--cert` / `--key` (certificado PEM opcional para servir por HTTPS)

### Probar PC + celular en la misma red Wi-Fi (LAN)
1. Al iniciar, el servidor imprime la URL **LAN** (por ejemplo `http://192.168.1.50:8080/laptop`).
2. Abre esa **URL LAN** en el navegador de la PC para que el QR salga con la IP de la red local.
3. Escanea el QR con el celular (conectado al mismo Wi-Fi) para abrir `/phone?room=...`.
4. Si el celular no conecta en Windows, permite Python / el puerto `8080` en el Firewall de Windows (perfil de red privada).

*(La captura en el celular usa `<input type="file" capture="environment">`, por lo que abre la cámara nativa tanto sobre `http://` en LAN como sobre `https://` en producción).*

---

## Despliegue bajo subdirectorio con Apache (Ubuntu Server)

La aplicación funciona en dos modalidades sin cambiar el puerto `8080`:

- **Directa:** `http://IP_DEL_SERVIDOR:8080/`
- **Bajo Apache:** `http://IP_DEL_SERVIDOR/escaner-pc-portable/`

Apache recorta el prefijo al reenviar al backend y envía `X-Forwarded-Prefix`; el backend valida la cabecera (solo acepta peticiones de proxy local y rutas internas seguras) y la usa en redirecciones y en `window.APP_BASE_PATH` para que HTML, CSS, JavaScript, OpenCV, módulos de IA, API, miniaturas, descargas y el QR del celular conserven el subdirectorio.

Habilitar módulos y configurar el sitio (por ejemplo en `/etc/apache2/sites-enabled/000-default.conf`):

```bash
sudo a2enmod proxy proxy_http headers
```

```apache
ProxyPreserveHost On

<Location "/escaner-pc-portable/">
    RequestHeader set X-Forwarded-Prefix "/escaner-pc-portable"
</Location>

ProxyPass /escaner-pc-portable/ http://127.0.0.1:8080/
ProxyPassReverse /escaner-pc-portable/ http://127.0.0.1:8080/
```

Validar y recargar Apache:

```bash
sudo apache2ctl configtest
sudo systemctl reload apache2
```

El código y el entorno virtual permanecen en `/opt/escaner-pc-portable-main`; no se copian archivos a `/var/www/html` ni se modifica el portal principal. El servicio `escaner-pc-portable.service` sigue escuchando en `0.0.0.0:8080`.

### Actualizar el servidor Ubuntu desde la rama `ubuntu-dply`

```bash
sudo -u josemtj git -C /opt/escaner-pc-portable-main fetch origin
sudo -u josemtj git -C /opt/escaner-pc-portable-main checkout ubuntu-dply
sudo -u josemtj git -C /opt/escaner-pc-portable-main pull --ff-only origin ubuntu-dply
sudo systemctl restart escaner-pc-portable.service
```

Pruebas de regresión de ambas modalidades:

```bash
python tools/test_deploy_paths.py
node tools/test_frontend_paths.js
```

---

## Despliegue en Render

El repositorio incluye [render.yaml](render.yaml) configurado con el runtime nativo de Python (`runtime: python`, `plan: free`, `healthCheckPath: /health`):
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `python -m app.server`
- **Variables:** `PYTHON_VERSION=3.12.8`, `HOST=0.0.0.0` (Render asigna `PORT` automáticamente).

---

## Endpoints principales

- **Páginas y estáticos:** `GET /`, `GET /laptop`, `GET /phone`, `GET /assets/<archivo>`, `GET /health`
- **Salas y archivos:** `GET /files?room=...`, `GET /download/<ruta>?room=...`, `GET /thumb/<ruta>?room=...`
- **Sincronización y subida:** `GET /phone/poll/<token>?room=...`, `POST /trigger`, `POST /upload`, `POST /upload-ci`
- **Gestión:** `POST /make-pdf`, `POST /delete`, `POST /delete-all`, `POST /rename`

---

## Diagnóstico de recorte y limpieza

Para inspeccionar paso a paso cómo el backend detecta y limpia una imagen real, ejecuta:

```bash
python tools/test_grid.py ruta/a/tu_foto.jpg
```

Guarda en `data/_debug/` las etapas intermedias (`00_detect`, `01_gray`, `02_warped`, `03_norm`, `04_no_lines`, `05_gray`, `06_bw`) e imprime estadísticas en consola.

---

## Limitaciones conocidas

- **Almacenamiento efímero en Render Free:** sin volumen persistente externo, los archivos en `data/<room_id>/` se pierden cuando el contenedor se reinicia o redespliega.
- **Sin autenticación:** diseñado para redes locales de confianza o acceso por código de sala; si se expone públicamente conviene protegerlo detrás de un proxy o añadir autenticación.
- **Suspensión en móvil:** si el navegador del celular se suspende o está reconectando el long-poll en el instante del disparo desde la laptop, puede ser necesario volver a pulsar el botón o iniciar la captura directo desde el celular.
- **Alcance de escaneo:** cada escaneo normal genera una página JPG + PDF (el modo CI genera 1 PDF A4 con frente y reverso); no incluye OCR ni PDFs multi-página arbitrarios.
