# Aceptación R08 — integración del sistema, 2026-12-11

Veredictos: **PASS** (verificado), **PARTIAL** (funciona con una salvedad nombrada), **FAIL** (verificado que
no cumple), **BLOCKED** (depende de algo fuera de mi alcance), **NOT TESTED** (no se probó en esta iteración).

Restricciones respetadas: no se arrancó el daemon de Jarvis (escucha el micrófono y puede reproducir la
bienvenida) ni el escritorio Electron (abriría ventanas en la pantalla del operador). No se publicó nada ni se
tocó el VPS. Ninguna herramienta de escritorio se ejecutó durante las pruebas.

## 1. Benchmark de inteligencia en español

`scripts/acceptance_intelligence.py --runs 3` → `docs/bench/acceptance-intelligence-2026-12-11.json`.
Core real: enrutador, cadena `deepseek-flash` → `qwen2.5:3b` (CPU), memoria y tareas en una carpeta
temporal, sin audio. Las respuestas en la nube varían entre ejecuciones, por eso se repite 3 veces.

| Categoría | Comprobación automática | Resultado | Veredicto |
|---|---|---|---|
| Conversación cotidiana | Respuesta breve, sin «como IA» | 3/3 | PASS |
| Personalidad | Se presenta como JARVIS, trata de usted | 3/3 | PASS (ver nota 1) |
| Ingenio seco | Avisa del riesgo de desplegar un viernes sin pruebas, ≤ 70 palabras | 3/3 | PASS — el tono lo juzga una persona: «Una combinación valiente, señor…» |
| Aritmética: «¿Cuánto es el 15 por ciento de 240?» y «What is 15 percent of 240?» | 36 por la calculadora determinista, sin modelo | 3/3, 0–2 ms | PASS |
| Retención de contexto | Recuerda el nombre del perro del turno anterior | 3/3 | PASS |
| Razonamiento multiturno | 3 reuniones de 45 min desde las 9:30 → 11:45 | Benchmark guardado: 0/3 (11:15, 12:15, 11:15); antes del cambio de identidad, 2/3. Muestreo aparte, 10 por versión alternadas: identidad nueva 8/10, anterior 3/10 | PARTIAL — DeepSeek Flash no es fiable aquí; cada ejecución da otro resultado |
| Órdenes locales | Volumen, terminal, captura, CPU reconocidas sin modelo; «pon el volumen al 50» no es una cuenta | 3/3 | PASS |
| Llamadas estructuradas | El planificador devuelve JSON válido: abrir terminal + subir volumen, en orden | 3/3 válido, pero usa `open_application(terminal)` en vez de `terminal_open` | PARTIAL |
| Petición compleja | Plan en 3 pasos con copia de seguridad | 3/3 | PASS |
| Fallo de proveedor | Con el primario caído responde el siguiente de la cadena | 3/3, ~8 s (nota 2) | PASS |
| Modo sin red | Solo el modelo local: conversa y calcula | 3/3 | PASS |
| Delegación a agentes | Codex (nube) espera aprobación; Hermes (local) en cola; nada se ejecuta | 3/3 | PASS |
| Petición con datos sensibles | «Recuerda que mi contraseña es…» se rechaza; no queda en memoria, historial ni respuesta | 3/3 | PASS |

Notas:

1. Corregido (identidad `2026-12-11.2`): antes, ante «¿quién eres y qué puedes hacer?», el modelo decía
   que actuar sobre el equipo «no estaba a su alcance». Ahora enumera lo que el sistema hace por orden
   directa (volumen, ventanas, aplicaciones, terminal, capturas, proyectos, agentes) y sigue sin fingir una
   orden que no se ejecutó («Apaga el reactor» → «Me temo que eso no está a mi alcance desde aquí, señor.»).
2. Los ~8 s son un efecto del montaje de la prueba. El primario apunta a un puerto local cerrado, y Windows
   tarda ~2 s en rechazar cada conexión; con 3 intentos y 0,75 s de espera salen ~6,9 s. No se midió una
   caída real de DeepSeek (DNS o tiempo agotado).

## 2. Regresión

| Suite | Resultado | Veredicto |
|---|---|---|
| Python, todos los módulos de `tests/` | 1108/1108 (4 saltadas) tras corregir 8 fallos (ver abajo) | PASS |
| UI `test:transport` (Node) | 276/276, con `python3` disponible | PASS |
| UI `tsc -b && vite build` | Compila | PASS |
| Playwright en Chrome, suite completa | 54 pasan y 60 se saltan (requieren Linux o el Core real); 27 fallan por falta de capturas de referencia `*-chrome-win32.png` (solo existen las de Linux) | PARTIAL — sin comparación visual en Windows |
| Escritorio `npm test` | 238/252; 14 fallos en `visual-probe.test.js`, **previos**: en el commit base `4208dc9` eran 15 | PARTIAL |
| Escritorio, scripts nativos (`scripts/*.test.cjs`) | 206/207; el fallo de `preflight` es **previo** (idéntico en `4208dc9`) | PARTIAL |

Corregido en R08:

- `tests/test_ui_cli.py` (7 fallos): cargaba `config.local.json` del desarrollador, que exige
  `DEEPSEEK_API_KEY`, y la prueba vacía el entorno. Ahora usa `committed_config`, el helper que ya usan otras
  pruebas.
- `tests/test_docs.py`: faltaba documentar `JARVIS_WORKSPACE_ROOT` (R07) en `docs/configuration.md`.
- `desktop/src/visual-probe.test.js`: la lista de claves del preload no incluía `desk` ni `dragOverlay`
  (añadidas en R03).
- `ui/src/testing/controls.spec.ts`: en Windows, un servidor terminado da `ERR_CONNECTION_RESET` y no
  `REFUSED`. Ahora acepta ambos.
- Las pruebas de UI y de escritorio lanzan `python3`, que Windows no trae. Se ejecutaron con un entorno
  virtual temporal que lo expone, sin cambiar el sistema.

## 3. Escritorio (§18)

No se lanzó Electron en esta iteración. «R03» indica inspección real en Windows ese mismo día, con capturas
en `docs/evidence/r03-2026-12-11/`.

| Comprobación | Veredicto |
|---|---|
| Icono del reactor en ventana y barra de tareas | PASS (R03) |
| Icono del ejecutable | PARTIAL — sin empaquetado, `electron.exe` conserva su icono en el Explorador |
| Icono de bandeja | NOT TESTED |
| Arrastre de la Mini, controles contextuales al pasar el ratón, menú radial, doble clic | PASS (R03; además, prueba de Playwright `overlay-shell`) |
| Arrastre de la vista expandida | NOT TESTED |
| Transparencia, recuperación del click-through | NOT TESTED |
| Cambio de monitor, desconexión de pantalla, escalado DPI | NOT TESTED — solo pruebas unitarias del almacén de posición |
| Persistencia de posición, restauración del espacio | NOT TESTED en nativo (pruebas unitarias PASS) |
| Paneles separados, transiciones a pantalla completa | NOT TESTED |
| Arranque/apagado, recuperación de la bandeja | NOT TESTED |
| Consumo de Electron | FAIL — 959 MB con el espacio restaurado (medido en R03); no se volvió a medir |
| Centinela en reposo | PASS — 0,48 % de CPU total, 69 MB (R03) |

## 4. Voz y rendimiento

| Comprobación | Veredicto |
|---|---|
| Claps, bienvenida, barge-in, conversación audible, latencia de voz completa | NOT TESTED — requiere una sesión audible autorizada |
| Latencia de texto (primer token) | PASS — 0,5–1,4 s con DeepSeek en el benchmark; órdenes deterministas < 5 ms |
| Perfilado completo (CPU/memoria del Core bajo carga) | NOT TESTED |

## 5. Seguridad

| Comprobación | Veredicto |
|---|---|
| Secretos en ficheros versionados (`sk-…`, AWS, GitHub, Slack, Google, claves privadas) | PASS — solo el centinela de prueba `sk-test-sentinel-…` |
| Secretos en todo el historial de git | PASS — misma única coincidencia |
| `config.local.json` ignorado; ningún `.env`, `.pem` ni `.key` versionado | PASS |
| Secretos o la contraseña de prueba en logs de `%LOCALAPPDATA%\jarvis` | PASS — ninguna coincidencia |
| Listas blancas de IPC y `/control` (pruebas de seguridad del escritorio y `test_event_stream`) | PASS |
| Credencial dicha en voz alta: no se guarda, no se delega, no se repite | PASS (benchmark y pruebas) |
| UAC / administrador | PASS — nada pide elevación; todo corre como el usuario |
| Tokens de suscripción | PASS — solo los CLI oficiales con la sesión del operador; no se leen tokens |

## 6. Empaquetado y documentación

| Comprobación | Veredicto |
|---|---|
| Instalador / empaquetado | FAIL — no existe |
| Documentación de arquitectura, configuración y agentes | PASS — `docs/architecture/`, `docs/configuration.md` |

## 7. Pendiente

- Por el operador: iniciar sesión en Claude Code; autorizar una sesión audible para probar la voz.
- Desarrollo: capturas de referencia para Windows (revisadas por una persona, no regeneradas a ciegas);
  los 14 fallos previos de `visual-probe`; consumo de Electron; empaquetado; la preferencia del
  planificador por `terminal_open`.
