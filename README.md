# Violeta - Crossfade Studio

![version](https://img.shields.io/badge/version-2.0.0-blue)
![CI](https://github.com/Usuariojhp/Violeta_Dj/actions/workflows/ci.yml/badge.svg)
![python](https://img.shields.io/badge/python-3.9%2B-green)
![license](https://img.shields.io/github/license/Usuariojhp/Violeta_Dj)

Reproductor de audio inteligente para **Linux** y **Android (Termux)** con arquitectura de doble consola MPV (Deck A / Deck B), crossfade continuo en tiempo real, detección automática de toda la biblioteca del dispositivo, navegación por carpetas, favoritos, carátulas, letras sincronizadas, locución por voz sintetizada, interfaz web instalable (PWA), control remoto por Telegram y **cerebro IA con Auto-DJ armónico, moods y comandos por voz**.

---

## Características

* **Detección total del almacenamiento:** escaneo recursivo de `/sdcard`, `~/Música`, `~/Descargas`, etc., omitiendo rutas de sistema. Caché del índice (`.library_cache.json`) con TTL y `--rescan` para forzar actualización.
* **Crossfade continuo real:** doble consola MPV para transiciones sin silencios, con curvas equal-power (sin bache de volumen) y cambio instantaneo si se pone en 0 s.
* **Avance automático ágil:** el salto de canción a canción respeta el crossfade configurado y arranca en el outro analizado, para que la siguiente llegue al máximo justo al terminar la anterior.
* **Navegación por carpetas o canción individual**, búsqueda por ámbito (todas / interno / externo), pista o carpeta al azar, radio infinita, temporizador de sueño, cola/historial y letras `.lrc` en la terminal.
* **Favoritos, volumen maestro y crossfade configurables**, persistentes entre sesiones.
* **Carátulas reales** extraídas con `mutagen` desde los archivos (caché en `covers/`).
* **Letras con resaltado sincronizado (LRC)** vía `syncedlyrics` (cacheadas en `lyrics/`), con búsqueda perezosa al cambiar de pista.
* **Interfaz web glassmorphism** optimizada para móvil y escritorio, con buscador con resaltado, filtro de favoritos, ecualizador animado y reanudación de la última pista. **Instalable como app (PWA)** desde el navegador.
* **Interfaz de consola (CLI)** minimalista: solo lo que suena y lo que sigue, buscador `/` con ámbitos, favoritos, aleatorio, radio infinita, temporizador y letras `.lrc`.
* **Locución inteligente:** intervenciones breves con voz neuronal (`Edge-TTS` online o `Piper` offline), pre-generada para la canción siguiente mientras suena la actual para evitar esperas.
* **Control remoto por Telegram:** `/play /next /vol 80 /xf 4.5 /voz /shuffle ...` desde el teléfono.
* **Launcher unificado** `start_violeta.sh` (web + bot en tmux con auto-reinicio y wake-lock).
* **Cerebro IA (Violeta):** Auto-DJ armónico con mezcla Camelot, moods (chill/energico/fiesta/enfoque), pedidos en lenguaje natural, comandos por voz (STT via Groq), MCP para agentes.

---

## Arquitectura / Módulos

| Archivo | Función |
| --- | --- |
| `web_dj.py` | Motor del reproductor + servidor web/API (controla MPV), PWA, carátulas, letras, favoritos, Telegram. |
| `ai_dj.py` | Interfaz de terminal (explorador, buscador, cola, historial, favoritos, Auto-DJ, voz). |
| `dj_mixer.py` | Doble deck MPV (Deck A/B), crossfade con lock anti-carrera, volumen 0-150, ducking. |
| `dj_commentator.py` | Generación de la voz de Violeta (Edge-TTS / Piper). Delega en cerebro LLM con fallback. |
| `dj_state.py` | Persistencia de estado (favoritos, shuffle, crossfade, volumen, última pista + posición). |
| `music_scanner.py` | Escaneo de la biblioteca + metadatos con `mutagen` + caché TTL (`.library_cache.json`). |
| `dj_brain.py` | Cerebro LLM multi-proveedor (Google AI Studio / Groq / OpenRouter, todos gratis). Fallback a plantillas. |
| `set_engine.py` | Auto-DJ: mezcla armónica (Camelot), curva de energía por mood, variedad de artistas. |
| `track_intel.py` | Enriquece pistas con BPM, tonalidad (librosa opcional) y energía heurística. |
| `voice_command.py` | Comandos por voz: mic -> STT (Groq Whisper). Opcional. |
| `dj_mcp.py` | Servidor MCP (stdio) que expone el reproductor como tools para agentes (opencode, Claude Code). |
| `dj_state.py` | Persistencia de estado (favoritos, shuffle, crossfade, volumen, última pista + posición). |
| `pwa_assets.py` | Genera iconos PNG y manifest para PWA instalable. |
| `start_violeta.sh` | Launcher tmux (web + bot), auto-reinicio, wake-lock, IP. |

---

## Estructura de proyectos

```
~/violeta/          Violeta (DJ): web_dj.py, ai_dj.py, dj_*.py, music_scanner.py,
                    pwa_assets.py, start_violeta.sh, covers/, lyrics/, pwa_icons/, README.md
~/telegram_bot/     Bot de Telegram: telegram_bot_interactive.py, bot_control.sh,
                    bot.env, bot.log (+ variantes antiguas)
~/tik-tok-downloader/   Proyecto independiente
```

---

## Instalación y Uso

### En Linux (PC)

```bash
git clone https://github.com/TU_USUARIO/violeta.git
cd violeta

# Dependencias del sistema
sudo apt install mpv ffmpeg        # Ubuntu / Debian
# sudo dnf install mpv ffmpeg      # Fedora

# Dependencias Python
pip install -e '.[audio]'   # librosa + syncedlyrics (opcional, para BPM/key reales y letras)
pip install -e '.[voz]'     # sounddevice (opcional, para comandos por voz)

# Interfaz web (puerto 5000 por defecto)
python3 web_dj.py

# O terminal interactivo
python3 ai_dj.py
```

Abre el navegador en `http://localhost:5000`.

**Flags útiles:** `--offline` (sin LLM, solo plantillas + Piper), `--enrich-audio` (analiza BPM y tonalidad de toda la biblioteca de una vez, en paralelo; lento la 1ra vez), `--port=5001`. Con `DJ_SCAN_ROOTS=/ruta1:/ruta2` limitas el escaneo.

### El cerebro (opcional pero recomendado)

Copiá `.env.example` a `.env` y completá **una** key (todas gratuitas).
El `.env` se lee solo al arrancar, sin exportar variables. Los nombres viejos
`VIOLETA_LLM_PROVIDER` / `VIOLETA_LLM_MODEL` siguen funcionando como alias.

| Proveedor | Key | Notas |
| --- | --- | --- |
| `DJ_LLM_PROVIDER=google` | `GOOGLE_API_KEY` | [AI Studio](https://aistudio.google.com/apikey), sin tarjeta |
| `DJ_LLM_PROVIDER=groq` | `GROQ_API_KEY` | [Groq](https://console.groq.com/keys), rápido; también habilita la voz |
| `DJ_LLM_PROVIDER=openrouter` | `OPENROUTER_API_KEY` | [OpenRouter](https://openrouter.ai/keys), modelos `:free` |

Sin keys el reproductor funciona igual (locuciones por plantillas + Piper).

### La voz de Violeta

Por defecto habla con **Edge-TTS** (Microsoft, gratis, sin key) usando
`es-MX-DaliaNeural`. Se puede cambiar sin tocar código:

| Variable | Default | Para qué |
| --- | --- | --- |
| `DJ_TTS_VOICE` | `es-MX-DaliaNeural` | voz de la locutora |
| `DJ_TTS_RATE` | `+0%` | ritmo; `+8%` suena más de radio |
| `DJ_TTS_TIMEOUT` | `6` | segundos antes de caer a Piper offline |

Voces en español probadas (`pip install -U "edge-tts>=7.4"`; con versiones
viejas Microsoft devuelve 403 y todo cae a Piper):

| Voz | Acento |
| --- | --- |
| `es-MX-DaliaNeural` | México, femenina (default) |
| `es-ES-ElviraNeural` | España, femenina |
| `es-AR-ElenaNeural` | Argentina, femenina |
| `es-CO-SalomeNeural` | Colombia, femenina |
| `es-PE-CamilaNeural` | Perú, femenina |
| `es-US-PalomaNeural` | EE. UU. latino, femenina |
| `es-MX-JorgeNeural` / `es-ES-AlvaroNeural` | masculinas |

Hay muestras listas para escuchar en `voices/samples/` (misma frase, normal y
`_rapido`), por ejemplo: `mpv voices/samples/Dalia_Mexico.mp3`.

Si no hay internet, usa **Piper** local con `voices/es_ES-sharvard-medium.onnx`.

Extras: `pip install -e '.[audio]'` (BPM/key reales), `pip install -e '.[voz]'` (comandos por voz), `pip install -e '.[dev]'` (tests).

### Control por agente (opencode / Claude Code)

Con `web_dj.py` corriendo, abrí opencode en esta carpeta, reinicialo (para que cargue el MCP) y elegí el agente `violeta`. Podes pedirle:

> "Armame una hora de rock sin repetir bandas"
> "Pone algo tranqui para enfocar"
> "Salta esta, decime que suena"

Las herramientas disponibles: `dj_status`, `dj_library`, `dj_queue`, `dj_mood`, `dj_enqueue`, `dj_ask`, `dj_say`, `dj_skip`, `dj_prev`, `dj_toggle_pause`, `dj_play_all`, `dj_brain`.

---

### En Android (con Termux)

1. Abre **Termux**, ejecuta `bash /sdcard/violeta/install_termux.sh` y concede `termux-setup-storage` si hace falta.

**Paquetes en Termux (según lo que quieras usar):**

| Paquete | Habilita |
| :--- | :--- |
| `python`, `mpv` | Lo mínimo: reproducción, doble deck, crossfade, bass swap, ducking, reinicio de mpv y cola. |
| `ffmpeg` | Normalización LUFS, y la decodificación para clave por audio, intro/outro y BPM de respaldo. |
| `python-numpy` (o `pip install numpy`) | Clave por croma, marcas de intro/outro y estimación de BPM sin librosa (junto con ffmpeg). |
| `pip install -e .` | Dependencias de Python del proyecto (mutagen para tags, requests, edge-tts, piper-tts). |

```bash
pkg install ffmpeg python-numpy     # suma clave por audio, marcas y LUFS
pip install -e .                    # deps de Python (mutagen, requests, ...)
```

Sin `ffmpeg` o `numpy` no se rompe nada: la clave queda en `None`, no hay marcas de intro/outro y el modo `beat` cae a `bass`. `librosa` es opcional y no se recomienda en Android (pesada; solo mejora el BPM).

2. Arranca todo el sistema con el launcher:

```bash
bash violeta/start_violeta.sh start
```

3. Abre la URL indicada (por defecto `http://localhost:8000` desde el propio teléfono).

> 📌 **PWA:** en el navegador móvil usa "Añadir a pantalla de inicio" para dejar Violeta como app. La instalación completa requiere HTTPS (LAN es HTTP); los iconos, manifest y modo standalone ya funcionan.

---

## Operación diaria (Termux)

### `start_violeta.sh` — DJ web

| Comando | Efecto |
| :--- | :--- |
| `bash violeta/start_violeta.sh start` | Arranca el DJ web en tmux (sesión `violeta`) con auto-reinicio, genera iconos PWA y asegura el bot. |
| `bash violeta/start_violeta.sh stop` | Detiene el DJ (el bot sigue). |
| `bash violeta/start_violeta.sh restart` | Reinicia todo. |
| `bash violeta/start_violeta.sh status` | Estado de sesiones. |
| `bash violeta/start_violeta.sh logs` | Logs del DJ en vivo (Ctrl+C para salir). |
| `bash violeta/start_violeta.sh attach` | Consola del DJ (Ctrl+B luego D para salir). |
| `bash violeta/start_violeta.sh ip` | IP local y URL. |

El puerto se controla con `VIOLETA_PORT` (por defecto `8000`).

### `telegram_bot/bot_control.sh` — Bot de Telegram

`start | stop | restart | status | logs | attach | clearlogs` — gestiona el bot independiente (sesión tmux `tg_bot`), que se reinicia solo si cae.

---

## Interfaz Web

* **Controles centrales:** Play/Pausa, Siguiente, Anterior, ±10 s, barra de progreso con `seek`.
* **Pills:** Shuffle, Reproducir todo, Voz de Violeta (on/off).
* **Volumen** deslizador 0–150 (persistente).
* **Crossfade** configurable (0 / 3 / 4.5 / 6 / 8 s).
* **Favoritos:** estrella por canción + filtro "Favs" con contador.
* **Letra:** botón que abre modal con la letra sincronizada (LRC) y resalta la línea según la posición real.
* **Buscador** con resaltado `<mark>` y áreas de canciones/carpetas.
* **Carátulas** reales junto a cada pista y en el vinilo girando.
* **Panel de Violeta:** chat, botones de mood (chill/energico/fiesta/enfoque), comando de voz.
* Cada 6 s autoguarda estado y se reanuda la última pista al reiniciar.
* Si mpv se cae (crash, OOM, kill), el deck se reinicia solo y reanuda la pista en la posición donde iba.

---

## Control remoto por Telegram

El bot (sesión `tg_bot`) también controla el reproductor. Requiere que el DJ esté encendido (`bash violeta/start_violeta.sh start`). Detecta el puerto automáticamente.

| Comando | Efecto |
| :--- | :--- |
| `/dj` | Estado actual + ayuda. |
| `/now` | Estado actual. |
| `/play` | Pausar / reanudar. |
| `/next` · `/prev` | Canción siguiente / anterior. |
| `/vol 80` | Volumen (0–150). |
| `/xf 4.5` | Crossfade en segundos. |
| `/voz` | Voz de Violeta on/off. |
| `/shuffle` | Modo aleatorio on/off. |

> El bot sigue haciendo su función original: envíale cualquier enlace (YouTube, TikTok, Instagram...) para descargarlo.

---

## Controles en Modo Terminal (`ai_dj.py`)

| Tecla | Acción |
| :---: | :--- |
| `ESPACIO` | Pausar / Reanudar |
| `N` | Siguiente pista (crossfade) |
| `B` | Pista anterior |
| `S` | Shuffle on/off |
| `V` | Voz de Violeta on/off |
| `X` | Ciclar crossfade (0 / 3 / 4.5 / 6 / 8 s) |
| `f` | Marcar / desmarcar favorito |
| `F` | Reproducir solo favoritos |
| `r` | Pista al azar dentro del ámbito |
| `R` | Carpeta al azar dentro del ámbito |
| `p` | Radio infinita on/off (sigue con pistas parecidas) |
| `k` | Mezcla: `fade` > `bass` > `beat` (bass swap + beatmatch) |
| `d` | Temporizador de sueño (15 / 30 / 45 / 60 / 90 min / off) |
| `Tab` | Cambiar ámbito: todas > interno > externo |
| `i` / `u` / `g` | Ámbito interno / externo / todas |
| `E` | Modo explorador (navegación por carpetas) |
| `C` | Vista de cola (con `↑`/`↓` se elige, `J`/`K` se mueve, `Enter` reproduce) |
| `H` | Vista de historial |
| `/` | Buscador (escribe, `↑`/`↓` elige, `Enter` reproduce, `Tab` cambia ámbito, `Esc` cancela) |
| `A` | Auto-DJ: arma set armonico de 45 min |
| `M` | Cambiar mood (chill > energico > fiesta > enfoque) |
| `Z` | Comando de voz (requiere `GROQ_API_KEY`) |
| `T` | Reproducir todo el ámbito activo |
| `.` / `>` | Adelantar 10 s |
| `,` / `<` | Retroceder 10 s |
| `↑` / `↓` | Siguiente / anterior (en modo normal) · elegir en la cola |
| `J` / `K` | En la cola: mover la pista elegida abajo / arriba |
| `→` / `←` | Adelantar / retroceder 10 s (en modo normal) |
| `?` | Ayuda |
| `Q` | Salir |

Si hay un archivo `.lrc` junto al audio, la terminal muestra la línea de letra
sincronizada en el panel de reproducción. Ese panel también muestra BPM, clave
Camelot y el modo de mezcla activo (`fade` / `bass` / `beat`) cuando están
disponibles, y marca en la barra de progreso el fin de la intro (amarillo) y el
inicio del outro (rosa), que es donde el mixer dispara el fundido automático.

### Modo explorador (`E`)

`↑`/`↓` se mueven entre carpetas, `→` expande a las canciones de la carpeta, `↓`/`↑` navegan pistas, `Enter` reproduce, `←`, `B` o `Esc` vuelven al nivel anterior y `E` sale del explorador. En la vista principal `B` es pista anterior.

---

## Crossfade, bass swap y beatmatch

El mixer usa dos decks MPV reales, así que hay solapamiento de audio entre
pistas (nunca silencio). El modo se cambia con `k` y se guarda en
`dj_state.json`:

| Modo | Qué hace |
| :--- | :--- |
| `fade` | Crossfade equal-power (cos/sin), sin bache de volumen. |
| `bass` | Fade + **bass swap**: la entrante arranca con los graves atenuados (-18 dB) y en la mitad del fundido los graves pasan a ella. |
| `beat` | Todo lo anterior + **beatmatch**: ajusta el tempo de la entrante (hasta ±4 %, más allá suena con artefactos) y la hace entrar en un beat alineado con la que sale: la entrante se carga pausada en la fase correcta y se despausa justo en el beat de la saliente. Ya sonando, el mixer mide el residuo del buffer de MPV con `audio-pts` (no con `time-pos`, que avanza a saltos) y lo cierra con un micro *pitch bend* de hasta ±3 % durante ~4 s, mientras la entrante todavía está muda. Al terminar el fundido el tempo natural vuelve con un *pitch bend* lento (~10 s), imperceptible. |

Encima del modo, el mixer decide *cuándo* y *por dónde* mezclar:

* **Disparo en el outro.** El avance automático no espera al último segundo:
  analiza hasta los últimos 150 s de la pista (energía RMS) y arranca el
  fundido cuando empieza el outro, para que el mix ocurra en la parte musical.
  También detecta fades finales cortos y descarta "outros" en la primera
  mitad, que en realidad serían puentes tranquilos.
* **Entrada después de la intro.** Si la entrante tiene una intro clara, se
  entra en el primer beat firme (hasta 20 s) sin romper la alineación de beats.
* **Clave armónica.** Si la pista que sale y la que entra tienen claves
  Camelot incompatibles, el fundido se acorta a 3 s para que el choque quede
  tapado por el ritmo.

Cuando Violeta habla, **baja los dos decks al 15 %** (≈ -16 dB) y sube la voz un
10 % sobre el volumen maestro, así se entiende incluso si hay un crossfade en
curso. Al terminar, la música vuelve suavemente a su nivel.

El volumen maestro va de **0 a 150** (el deslizador de la web). La ganancia de
normalización y el volumen maestro se aplican dentro de la cadena de filtros,
**antes del limitador** (`alimiter`): al subir el maestro el limitador controla
los picos y el sonido gana volumen sin recortar de golpe. El nivel propio del
deck (`volume` de MPV) nunca pasa de 100, así el crossfade y el ducking no
pueden saturar la salida.

El **volumen se normaliza por pista con LUFS** (EBU R128, `ebur128` de
ffmpeg), igual que Spotify: objetivo `-14 LUFS`, topes de `-14` a `+6 dB` y
sin pasar el pico real a `-1 dBFS` (evita clipping). La medición se hace en
segundo plano y queda cacheada; si llega tarde (pista ya avanzada) la
ganancia se aplica en la siguiente reproducción, para no cambiar el volumen
a mitad de canción.

El BPM se detecta con **librosa** si está instalado; si no, se estima con
numpy + ffmpeg. Si ninguno está disponible (Termux mínimo), el modo `beat`
cae automáticamente a `bass`. La primera vez que suena una pista puede no
tener BPM todavía; a partir de la siguiente transición ya está cacheado
(el terminal preanaliza la próxima).

La **tonalidad** (para la mezcla armónica) se estima sin dependencias
nuevas: se lee el tag `initialkey`/`TKEY` si existe y, si no, se calcula el
croma de dos tramos con numpy + ffmpeg (rechaza ruido y resultados
ambiguos). Se analiza en segundo plano al vuelo, así que no hace falta
pasar `--enrich-audio`; ese flag solo adelanta el análisis de toda la
biblioteca.

---

## Persistencia y datos (dentro de `violeta/`)

| Elemento | Contenido |
| :--- | :--- |
| `dj_state.json` | Favoritos, shuffle, crossfade, modo de mezcla, volumen, última pista + posición. |
| `.library_cache.json` | Índice del escaneo (TTL). |
| `covers/` | Carátulas extraídas (servidas por `/api/cover`). |
| `lyrics/` | Letras LRC cacheadas por `_lyrics_for`. |
| `pwa_icons/` | Iconos de la PWA. |
| `voices/` | Voces Piper locales (modo offline). |
| `~/.cache/violeta/gain.json` | Sonoridad LUFS, pico y ganancia por pista. |
| `~/.cache/violeta/beats.json` | BPM y primer beat detectados por pista. |

---

## Notas de rendimiento

* El avance **automático** entre canciones usa el crossfade configurado (con `X` o en web, 8 s por defecto en el estado actual); si a la saliente le queda menos música que el fundido, se acorta automáticamente para no mezclar sobre silencio.
* La voz de la **siguiente** canción se sintetiza en segundo plano mientras suena la actual (`_prefetch_next_announce`) y se reutiliza al avanzar, evitando esperas por red.
* El BPM y la sonoridad de las próximas 2 pistas se preanalizan en segundo plano: el beatmatch y la normalización ya están listos cuando suenan (sin cambios de volumen a mitad de pista).
* Las letras se buscan bajo demanda y quedan cacheadas.
* El Auto-DJ rearma la cola automáticamente cuando se termina el set (si `auto_dj=True` y hay mood activo).

---

## Licencia

Este proyecto está bajo la licencia **MIT** — ver el archivo [LICENSE](LICENSE).

Puedes usar, copiar, modificar y distribuir libremente el código, incluido con fines comercionales, siempre que se conserve el aviso de copyright y la licencia.