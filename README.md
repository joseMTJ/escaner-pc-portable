# Escáner PC

Escáner doméstico por LAN: el celular saca una foto con Chrome, la manda al
servidor Python (laptop, PC o el propio Android con Termux), y el servidor
procesa con OpenCV y guarda JPG/PDF de menos de 500 KB.

Dos modos:

| Modo | Qué hace | Salida |
|------|----------|--------|
| **Foto** | Recorta alrededor del rostro (Haar Cascade) y compone 600×600 a color; si no encuentra cara, hace letterbox centrado. | JPG ≤ 500 KB |
| **Escaneo** | Detecta la hoja por color, corrige la perspectiva, endereza, borra la cuadrícula del cuaderno y realza la imagen. El recorte se revisa en el móvil antes de enviar. Dos acabados: **gris limpio** (apuntes) y **B/N** (fotocopia). | JPG ≤ 500 KB + PDF ≤ 500 KB |

Sin frameworks, sin base de datos: solo Python 3.11+, `http.server`, OpenCV,
NumPy y Pillow. El frontend es HTML/CSS/JS nativo servido por el mismo backend.

## Estructura

```
escaner-pc/
├── README.md
├── requirements.txt
├── .gitignore
├── .env.example
├── run.sh
├── run.ps1
├── iniciar.bat            arranque portable en Windows (doble clic)
├── setup_portable.ps1     reconstruye python-embedded/ desde cero
│
├── app/
│   ├── __init__.py
│   ├── config.py          límites, rutas de data/ y static/, lan_ip()
│   ├── server.py          HTTP + rutas (nada de OpenCV aquí)
│   ├── storage.py         listado, guardado, borrado, renombrado, miniaturas
│   ├── phones.py          colas de long-poll por celular
│   ├── pdf.py             PDF por debajo del límite de KB
│   │
│   └── imaging/
│       ├── __init__.py
│       ├── utils.py       helpers (order_points, JPEG, luz, resize)
│       ├── photo.py       modo foto: rostro + 600×600
│       ├── document.py    modo escaneo: contorno + warp
│       └── grid_removal.py  cuadrícula + binarización (aquí se itera)
│
├── static/
│   ├── laptop.html
│   ├── phone.html
│   └── assets/
│       ├── laptop.js
│       ├── phone.js       captura, vista previa del recorte y subida
│       ├── style.css
│       ├── opencv.js      OpenCV 4.7 para el navegador (~9 MB, local)
│       └── jscanify.min.js  detección de papel en el móvil (MIT)
│
├── tools/
│   ├── test_grid.py
│   └── doctor.py          comprueba el entorno y mide tiempos
│
├── python-embedded/       Python 3.12 + OpenCV 4.x para Windows (portable)
│
└── data/
    ├── Fotos/
    ├── Documentos/
    └── _debug/
```

Los archivos que produce el escáner viven en `data/` (no en `~/Pictures`).

## Instalación

### Windows

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
.\run.ps1            # o: python -m app.server --port 8080
```

### Windows portable (sin instalar Python)

La carpeta `python-embedded/` ya trae Python 3.12, OpenCV 4.x, NumPy y Pillow.
Doble clic en `iniciar.bat`: entra en la carpeta del proyecto, usa ese Python y
arranca en `http://127.0.0.1:8080/laptop`. Funciona desde cualquier acceso
directo porque el `.bat` hace `cd /d "%~dp0"`.

Si extraes solo el RAR de código (sin `python-embedded/`), ejecuta una vez
`setup_portable.ps1` para reconstruir el runtime.

`setup_portable.ps1` reconstruye el runtime desde cero. `requirements.txt` fija
`opencv-python<5` a propósito: OpenCV 5 elimina `CascadeClassifier` y cambia la
forma de `HoughLinesP`, y este código usa la API de OpenCV 4.

### Linux

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
bash run.sh          # o: python3 -m app.server --port 8080
```

### Termux (Android) — el objetivo principal

El servidor corre en el propio celular y el navegador del mismo celular lo abre
por `127.0.0.1` (ahí la cámara sí funciona, ver más abajo).

```bash
pkg update && pkg upgrade -y
pkg install python
pkg install x11-repo          # opencv-python vive en este repo de Termux
pkg install opencv-python     # NO uses pip install opencv-python: compila y falla
pip install Pillow            # numpy y cv2 ya vienen de los paquetes de Termux
python tools/doctor.py        # dice si todo está listo y cuánto tarda tu CPU
bash run.sh
```

Deja el servidor vivo mientras lo uses:

```bash
termux-wake-lock              # evita que Android suspenda Termux
```

Y en Ajustes de Android → Apps → Termux → Batería: **sin restricciones** (si no,
Doze mata el proceso a los pocos minutos con la pantalla apagada).

Si `pkg install opencv-python` no está disponible en tu mirror, la alternativa
que suele funcionar es `pkg install opencv` (misma API de Python) o, en último
caso, `pip install opencv-python-headless` (necesita compilar: cmake, ninja y
bastante tiempo).

## Uso

1. Arranca el servidor (`bash run.sh [puerto]`).
2. En la PC abre `http://127.0.0.1:8080/laptop`.
3. Escanea el QR con el celular (misma Wi-Fi) → abre `/phone`.
4. Desde la laptop pulsa **Pedir foto**, **Pedir escaneo (gris limpio)** o
   **Pedir escaneo B/N**; el celular se ilumina, vibra y abre la cámara. También
   puedes capturar desde el celular sin que la laptop lo pida.
5. En el celular, tras capturar un escaneo, revisa el recorte: la app detecta la
   hoja y dibuja las 4 esquinas; arrástralas si hace falta y pulsa **Usar esta
   foto**. La foto 600×600 se envía directa, sin revisión.
6. Los archivos aparecen en la galería de `/laptop`: abrir, borrar, renombrar,
   generar PDF o **Borrar todo**.

### Recorte y modos de escaneo

- La detección se hace **en el móvil** con `jscanify` sobre `opencv.js` servido
  localmente: encuentra el papel y pinta el cuadrilátero en la vista previa.
- Si la detección falla, quedan las esquinas por defecto: se pueden arrastrar y
  solo entonces se envían al servidor. Si no se tocan, el servidor decide (y
  puede caer al recorte automático por color).
- El móvil envía `corners` como 4 pares `[x, y]` normalizados (0–1) y el
  servidor los valida; si no son válidos los ignora y detecta por su cuenta.
- **Gris limpio** (`mode=gray`): fondo blanco, contraste suave y trazos completos.
  Es el modo para leer tu letra.
- **B/N** (`mode=bw`): Sauvola + limpieza de motas, aspecto de fotocopia. Mejor
  para impresos y formularios.
- No hay vista previa en vivo de la cámara: `getUserMedia` exige HTTPS, y la
  captura usa `<input capture>` sobre HTTP. La revisión ocurre sobre la foto ya
  tomada, que es donde de verdad importa.

### Servidor en el celular (Termux)

1. En el celular: `bash run.sh` dentro de Termux.
2. Abre `http://127.0.0.1:8080/laptop` en Chrome. El QR mostrará la IP de la LAN;
   ignóralo si vas a usar el mismo teléfono.
3. Pulsa **Pedir foto** o **Pedir escaneo**: el aviso, la vibración y la cámara
   ocurren en el mismo dispositivo (el long-poll contra sí mismo funciona igual).
4. Opcional: desde la laptop, abre `http://<ip-del-celular>:8080/laptop` para ver
   y descargar los escaneos. La captura sigue haciéndose en el celular.

### Cámara y HTTPS

La captura usa `<input type="file" accept="image/*" capture="environment">`, que
**no requiere contexto seguro**: abre la app de cámara de Android desde HTTP sin
más. Por eso, sirviendo desde el propio celular, no hace falta certificado.

Solo necesitarías HTTPS si algún día cambias la captura a `getUserMedia` (vista
previa en vivo dentro de la página) o quieres capturar desde otro dispositivo:

```bash
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 \
  -subj "/CN=escaner.local" -addext "subjectAltName=IP:192.168.1.50"
python -m app.server --cert cert.pem --key key.pem
```

## Diagnóstico del entorno y del escaneo

`tools/doctor.py` comprueba la instalación (versiones, haarcascades, escritura en
`data/`) y mide cuánto tarda un escaneo en este dispositivo. Es el primer comando
a ejecutar en Termux:

```bash
python tools/doctor.py
```

`tools/test_grid.py` guarda las etapas intermedias para ver dónde se rompe el
pipeline cuando la hoja tiene cuadrícula:

```bash
python tools/test_grid.py foto_del_cuaderno.jpg
```

Escribe en `data/_debug/`:

```
<nombre>_00_detect.jpg    foto con el cuadrilátero detectado (o "sin deteccion")
<nombre>_01_gray.jpg      gris original
<nombre>_02_warped.jpg    tras detectar la hoja y corregir perspectiva
<nombre>_03_norm.jpg      papel normalizado (sombra corregida)
<nombre>_04_no_lines.jpg  tras quitar la cuadrícula
<nombre>_05_gray.jpg      resultado gris limpio
<nombre>_06_bw.jpg        resultado B/N
```

y por consola imprime `shape`, `min`, `max` y `mean` de cada etapa, las esquinas
detectadas, cuántos píxeles se marcaron como cuadrícula y el porcentaje de tinta.

Interpretación rápida:

- `00_detect` con el marco desplazado o `sin deteccion` → el recorte falló; usa
  las esquinas manuales en el móvil o revisa `app/imaging/document.py`.
- `03_norm` con media nevada o sombras → el fondo del papel no se estimó bien.
- `04_no_lines` con trazos cortados → `INK_MAX` demasiado alto o `LIGHT_MAX`
  demasiado bajo en `app/imaging/grid_removal.py`.
- `05_gray` gris o con manchas → `levels()` / `unsharp()` demasiado suaves.
- `06_bw` con motas o letras rotas → `sauvola(k=...)` o `SPECK_AREA`.

## Deploy en Hugging Face Spaces (Docker)

Esta aplicación puede correr en Hugging Face Spaces usando Docker:

1. Crea un nuevo Space en Hugging Face y selecciona **Docker** como SDK.
2. Asegúrate de que el Dockerfile y los archivos del proyecto estén en la raíz.
3. El Space expondrá la aplicación en el puerto 7860 (por defecto en Hugging Face).
4. El `Dockerfile` actual ya escucha en el puerto 8080. Es posible que necesites ajustar la variable de entorno `PORT` en la configuración del Space o modificar el Dockerfile para que coincida.
5. Hugging Face Spaces suele requerir que el servidor escuche en el puerto 7860.

Para adaptarlo, modifica `Dockerfile`:
```dockerfile
# Cambia EXPOSE 8080 por 7860
EXPOSE 7860
# Cambia el comando de inicio para usar el puerto 7860
# O asegúrate de que app/server.py tome el puerto de la variable de entorno PORT
```
El código actual en `app/server.py` ya lee `PORT` de las variables de entorno, así que simplemente configura `PORT=7860` en las variables de entorno del Space.

---

Migrar solo `app/server.py` a FastAPI, sin tocar `storage.py`, `imaging/*` ni
`static/*`: los handlers ya trabajan con bytes y devuelven JSON, así que basta
exponerlos como endpoints (`/health`, `/files`, `/upload`, ...) y servir
`static/` con `StaticFiles`. Ventajas: validación de multipart, documentación
automática y `--reload`. No es necesario para el uso doméstico.

## Limitaciones

- El recorte de la hoja depende de que el papel contraste con el fondo (mesa
  oscura, hoja blanca). Fondos claros o papel arrugado pueden fallar.
- La detección de rostro usa Haar Cascade: rápido y sin modelos extra, pero
  falla con poca luz, perfiles o caras muy pequeñas.
- No hay autenticación: pensado para una red local de confianza. No lo expongas
  a Internet sin añadir al menos un token o basic auth.
- El long-poll entrega la orden solo al celular que esté esperando en ese
  instante; si el móvil está reconectando, la orden puede perderse (pulsa otra vez).
- En Termux, si Android aplica Doze el servidor deja de responder con la pantalla
  apagada: usa `termux-wake-lock` y quita la optimización de batería a Termux.
- Un escaneo = una página. No hay multi-página ni OCR.
