# Libro de registro — control del ordenador e integración de agentes (JARVIS-C01…C12)

Registro persistente del trabajo: qué se decidió, qué está hecho, con qué pruebas, qué falta y cómo retomarlo.
Arquitectura y contratos: [computer-control.md](computer-control.md). Evidencia medida:
[evidence/computer-control/e2e.json](evidence/computer-control/e2e.json) y
[tool-registry.md](evidence/computer-control/tool-registry.md).

Última actualización: 2026-12-12 · rama `jarvis-control-v2` (hito V2; ver «Hito V2» más abajo y
[computer-control-v2.md](computer-control-v2.md)). La tabla siguiente es la del primer hito; lo que V2 cambió de
ella está en «Hito V2».

## Estado por hito

| Hito | Estado | Qué hay | Qué falta |
|---|---|---|---|
| C01 Auditoría y arquitectura | Hecho | Auditoría del Core, del HUD y del puente; decisión de reutilizar `ToolGateway`, `TaskScheduler`, `EventHub` y el flujo SSE en vez de añadir capas | — |
| C02 Control nativo de Windows | Hecho | `adapters/tools/system.py`: monitores, mover ventanas, disposiciones, apps instaladas, servicios, inicio, registro de eventos, discos, conexiones, audio, info de archivos, archivos comprimidos, duplicados, ordenar carpetas con deshacer | Brillo, Bluetooth, Wi-Fi y energía no se han añadido |
| C03 Computer Use | Hecho (accesibilidad) | `adapters/tools/uia.py`: inspeccionar, pulsar, escribir, leer, teclas, desplazar, arrastrar; indicador visible cuando toma ratón/teclado | Sin proveedor por visión; Cua Driver evaluado y no instalado |
| C04 Navegador | Hecho | `adapters/tools/browser.py` con Playwright sobre Edge/Chrome instalado y perfil propio; contenido marcado como no fiable; campos de contraseña rechazados | Descargas, subida de archivos y varias ventanas |
| C05 Hermes Agent | Hecho | Hermes Agent v1.0.2 instalado con el instalador oficial; adaptador supervisado `HermesNousAgent` contra el formato real `stream-json`; usa el DeepSeek de Jarvis; conjuntos de herramientas limitados a `web,file,todo`; el agente local «Hermes» sigue igual | Su herramienta de archivos no está confinada a la carpeta de la tarea; sesiones reanudables y el modo ACP no se usan |
| C06 Desarrollo | Hecho (sobre lo existente) | Codex y Claude Code ya estaban y se han probado con una sesión real cada uno; se añade `repos_status` | Avisar por voz al terminar una tarea; cada tarea de Claude Code carga ~55 000 tokens de contexto por la configuración global y los plugins del propietario |
| C07 Automatizaciones | Hecho | `application/automations.py`: un planificador, SQLite, idempotente, sobrevive a reinicios; creación por voz | Disparadores por archivo, por red o por calendario |
| C08 Acceso remoto | Parcial | `application/remote_access.py`: emparejado, HMAC, nonce, caducidad, ámbitos, límite de peticiones, corte inmediato; probado por HTTP en loopback | OpenClaw no está configurado: no hay canal desde fuera |
| C09 Memoria y procedimientos | Hecho (procedimientos) | `application/procedures.py`: aprender por demostración y repetir por el gateway | Screenpipe y OpenAdapt no adoptados; sin exportar/borrar memoria desde el HUD |
| C10 Interfaz | Hecho | Módulos «Computer control» y «Automations», eventos reales, puente Electron `plane`, parada en la bandeja | No verificado a mano en la aplicación de escritorio en marcha |
| C11 Rendimiento y seguridad | Hecho | Parada de emergencia global, niveles de riesgo 1–4, `preflight`, latencias medidas | La parada no persiste tras reiniciar el daemon |
| C12 Validación y documentación | Hecho | `scripts/e2e_computer_control.py`, evidencia JSON, esta documentación | Escenarios con voz y palmadas reales |

## Decisiones

1. **Un solo camino de ejecución.** Todo (voz, interfaz, automatización, dispositivo remoto, procedimiento) acaba en `ToolGateway.execute`. No se creó un segundo registro de herramientas.
2. **Dos gateways, una política.** El de sesión confirma por voz; el de fondo no tiene a quién preguntar, así que lo que necesita confirmación se rechaza (y se rechaza ya al crear la automatización).
3. **Parada de emergencia de proceso** (`Halt`), comprobada en cada despacho, que informa de lo que no pudo detener.
4. **Accesibilidad antes que píxeles.** UI Automation en proceso con `comtypes`; ratón y teclado reales solo como último recurso y siempre anunciados.
5. **Navegador con perfil propio.** Nunca el perfil del propietario; nunca cookies ni contraseñas en registros o memoria.
6. **Planificador propio mínimo** (un bucle + una clave única en SQLite) en vez de APScheduler.
7. **Acceso remoto desactivado por defecto**, solo en loopback, emparejado solo desde el terminal, ámbitos como listas explícitas de herramientas.
8. **Procedimientos semánticos**: se graban llamadas a herramientas, no coordenadas.
9. **Agentes externos como procesos hijos supervisados**; ninguno recibe el gateway. Hermes Agent y OpenClaw no son dueños de nada.
10. **Nombres de evento de dos segmentos** (`computer.control_started`) porque lo exige la prueba de paridad con la interfaz.
11. **Perfil transparente intacto**: los módulos nuevos usan los mismos componentes y estilos del Centro de mando.

## Evidencia

Ejecutado el 2026-12-12 en este equipo (Windows 11, Python 3.11.9, un monitor 1920×1080).

| Comprobación | Resultado |
|---|---|
| `python scripts/e2e_computer_control.py --coding-agent` | 21 PASS · 3 PARCIAL · 1 BLOQUEADO · 0 FALLOS |
| Tarea de Claude Code de solo lectura por el planificador (fuera del guion E2E, tras iniciar sesión en la CLI) | completada en 14 s, responde «OK», sin tocar archivos; espera aprobación antes de empezar |
| `python -m unittest tests.test_control_plane` | 17 pruebas, OK |
| Suites de Python afectadas (17 módulos) | 346 pruebas: 345 OK y 1 error en `test_turn_manager` (prueba sensible al tiempo, con la máquina cargada); ese módulo pasa completo al ejecutarlo solo |
| `npx tsc -b` y `npm run build` en `ui/` | sin errores |
| `node --test` de `tray`, `security`, `core-bridge` en `desktop/` | 61 pruebas, OK |
| `npm test` en `desktop/` | 242 de 256; las 14 que fallan están todas en `visual-probe.test.js` y fallan igual sin estos cambios |
| `npm run test:transport` en `ui/` | no arranca: el proceso de Python que lanza la prueba sale con 9009 (no encuentra `python` en ese entorno); ajeno a este trabajo |

Clasificación E2E:

| ID | Estado | Nota |
|---|---|---|
| 01 Dos palmadas | BLOQUEADO | hace falta una persona ante el micrófono |
| 02 Arranque e interfaz | PARCIAL | flujo de eventos y autenticación comprobados; la secuencia audible no se reprodujo |
| 03–09 | PASS | Calculadora, ventanas, documento temporal, recursos reales, ventana de prueba, navegador |
| 10, 11 Hermes | PASS | tarea real aprobada: crea un archivo, lo relee y responde «3» (41 s); 21 instantáneas de la tarea llegan a la interfaz, con el uso de herramientas |
| 12 Git | PASS | estado real de este repositorio |
| 13 Sesión de agente de código | PASS | sesión de Codex de solo lectura, autorizada por el propietario: responde «OK» |
| 14, 15 Automatización y reinicio | PASS | |
| 16, 17 Cancelar y parada | PASS | cancelación reconocida en ~2–4 ms; parada completa en ~95–125 ms (incluye 100 ms de verificación) |
| 18 Operación crítica | PASS | `process_kill` rechazado sin dueño; con dueño pregunta y un «no» deja vivo el proceso de prueba |
| 19, 20 Degradación | PASS | con Hermes ya instalado, la 19 oculta su lanzador al planificador dentro de la prueba |
| 21 Eventos en la interfaz | PASS | 13 tipos de evento publicados por el Core durante la prueba |
| 22 Remoto no autorizado | PASS | |
| 23 Remoto autorizado | PARCIAL | por HTTP en loopback; no a través de OpenClaw |
| 24 Memoria | PASS | |
| 25 Regresión de voz | PARCIAL | 199 pruebas automáticas OK; nada audible |

Latencias medidas (última ejecución): despacho determinista p50 0,09 ms / p95 0,17 ms (objetivo < 100 ms);
herramienta nativa simple p50 1,9 ms / p95 57 ms (objetivo < 500 ms).

## Instalación de Hermes Agent (2026-12-12)

Autorizada por el propietario. Se leyó el instalador oficial (`https://hermes-agent.nousresearch.com/install.ps1`,
enlazado desde el README de `NousResearch/hermes-agent`, SHA-256 `22b86db2…556ecc`) y se ejecutó esa copia con
`-NonInteractive -NoGatewayService -SkipBrowser -SkipComputerUse`. Resultado: `%LOCALAPPDATA%\hermes` (repositorio,
Python 3.14 y Node propios, Git portable en su almacén), `hermes.exe` en `%LOCALAPPDATA%\hermes\bin`, añadido al PATH
de usuario. Sin elevación, sin servicio de inicio, sin navegador ni controlador de computer-use propios.
La sesión se interrumpió mientras el instalador construía su interfaz web; `hermes --version`, `hermes status` y
`hermes chat` funcionan, pero su panel web y su TUI no se han comprobado. Para desinstalar: borrar esa carpeta y
quitar la entrada del PATH de usuario.

## Incidente durante las pruebas (2026-12-11)

Un guion de prueba temprano abrió el Bloc de notas, que restauró la sesión anterior del propietario; `ui_type`
sustituyó el contenido **en memoria** de la pestaña abierta `npm.ps1` y dejó un diálogo «Abrir». El archivo en disco
(`C:\Program Files\nodejs\npm.ps1`) no se modificó. Se canceló el diálogo, se restauró el contenido de la pestaña
desde el disco (comprobado igual, pestaña «No modificado») y se cerró la ventana abierta por la prueba.

Cambios derivados: `ui_type` solo sustituye el contenido con `replace: true` (nivel 3); existe una ventana de
prueba propia (`scripts/ui_fixture.py`) y las pruebas de control de aplicaciones solo actúan sobre ella.

## Hito V2 (2026-12-12)

Veredicto: **PARTIAL**. Lo construido funciona y se ha comprobado en la máquina real; faltan las pruebas que
necesitan a una persona (audio, aprobar una tarea, bandeja) y OpenClaw desde fuera.

### Qué cambió respecto al primer hito

| Fase | Hecho | Commit |
|---|---|---|
| A | La parada de emergencia persiste entre reinicios, caídas y arranques del equipo | `127f837` |
| A | `browser_read` lee encabezados por rol de accesibilidad en todos los marcos; una lectura fallida es un fallo | `3d33bb8` |
| A | Hermes Agent sin herramienta de archivos (`web,todo`); Jarvis adjunta los archivos del ámbito y escribe el resultado | `0f8c96f` |
| A | Los 14 fallos de `visual-probe` eran de la prueba (claves de ruta en Windows), no del producto | `ab78c26` |
| B | Un supervisor con estados explícitos, reinicios acotados de bucles, perro guardián del proceso, instancia única | `bece0b5` |
| D | Brillo, radios, planes de energía, acciones de energía, volumen por aplicación, modos de pantalla, salud del hardware | `c69901a` |
| C | Visión: captura por ventana, OCR de Windows, clic/escritura/espera en bucle cerrado con verificación | `8170e1f` |
| E, F | `agent_task` por el gateway, ámbito remoto `tasks`, puente MCP para OpenClaw, tokens de Hermes | `fc65f61` |
| H | Condiciones, dependencias, disparadores por fin de tarea, vista previa y edición de automatizaciones | `938c5ee` |
| G | Herramienta `memory`: ver, añadir, corregir, borrar (índices incluidos) y exportar | `476897e` |
| I, J | Bienvenida veraz, avisos hablados de tareas, `jarvis_status`, paneles de estado y de visión | `5359113` |
| I | Lista de agentes estable durante el sondeo; la cabecera muestra el estado del supervisor | `ea15794` |

### Aceptación (los 28 escenarios del encargo)

PASS_REAL = comprobado en esta máquina con el sistema real. PASS_AUTOMATED = código real con datos temporales o
pruebas. El «arnés» es `scripts/e2e_computer_control.py`: Core real, herramientas reales sobre el escritorio real,
carpeta de datos temporal y puerto propio; en él el guion aprueba las tareas de agente en lugar del propietario.

| # | Escenario | Resultado | Evidencia |
|---|---|---|---|
| 1 | Arranque con el lanzador de producción | PASS_REAL | `.\run_jarvis.ps1`: centinela e interfaz arriba, `READY` |
| 2 | Demonio y plano de control en marcha | PASS_REAL | `jarvis status`: `READY`, 100 herramientas, 14 componentes |
| 3 | Electron muestra el estado real | PASS_REAL | Capturas en `evidence/computer-control-v2/`: parada activa y su origen, componentes, paso a `LISTO` en vivo |
| 4 | Abrir e inspeccionar una aplicación | PASS_REAL | Arnés E2E-03 (calculadora abierta, vista y cerrada), E2E-07 |
| 5 | Acción real por accesibilidad | PASS_REAL | `screen_click «Aplicar»` por el demonio de producción: mecanismo `accessibility`; arnés E2E-07/08 |
| 6 | Acción visual sobre una aplicación controlada | PASS_REAL | `screen_click «Confirmar»` (botón pintado, sin accesibilidad) por el demonio de producción: mecanismo `ocr` |
| 7 | Verificar el estado resultante | PASS_REAL | La etiqueta pasó a «PINTADO: …» y el panel de inspección marcó `VERIFIED`; una acción sin efecto visible devuelve fallo |
| 8 | Flujo real en el navegador | PASS_REAL | Arnés E2E-09: abrir, leer (marcado no fiable), rellenar, contraseña rechazada, pulsar |
| 9 | Tarea real y acotada de Hermes | PASS_REAL | Arnés E2E-10 con un turno real de DeepSeek; respondió desde el adjunto |
| 10 | Hermes no sale de su ámbito | PASS_REAL (vectores probados) | El canario fuera de la carpeta no llegó a la respuesta, la carpeta quedó intacta, el resultado lo escribió Jarvis. No es una prueba exhaustiva: conserva `web` |
| 11 | Tarea aprobada de Codex | PASS_REAL | Arnés E2E-13: sesión real de solo lectura, respondió |
| 12 | Tarea aprobada de Claude Code | PASS_REAL | Enviada por el camino de producción (dispositivo → demonio → módulo Tasks, «ESPERA APROBACIÓN»), sobrevivió a los reinicios del demonio en SQLite y, con el permiso expreso del propietario, se aprobó con el botón «Aprobar» de la interfaz real: tarea `b97c0f7c0ff4`, Claude Code en solo lectura, completada en 15 s con el resultado pedido («LISTO») |
| 13 | Crear y ejecutar una automatización persistente | PASS_AUTOMATED | Arnés E2E-14 (motor y herramienta reales, base temporal). No se creó ninguna por voz en producción |
| 14 | Reiniciar y comprobar que persiste | PASS_AUTOMATED | Arnés E2E-15; el demonio real se reinició varias veces, pero sin automatizaciones propias |
| 15 | Parada de emergencia durante una ejecución | PASS_AUTOMATED | Arnés E2E-17: operación en curso cancelada, 109–125 ms. En producción la parada se activó tres veces (atajo, dispositivo, terminal) sin nada en curso |
| 16 | Reiniciar y la parada sigue activa | PASS_REAL | Demonio real: parada, reinicio, `EMERGENCY_STOP`, archivo en disco |
| 17 | Levantar la parada explícitamente | PASS_REAL | `jarvis resume` y el botón «Reanudar el control» de la interfaz real (`origin: ui`) |
| 18 | Exportar y borrar memoria desde Electron | PARTIAL | La herramienta `memory` lo hace (pruebas); Electron no tiene esos botones |
| 19 | Paneles separables y opacidad | PARTIAL | Panel «Tasks» separado en su ventana y cerrado (real). Los controles de opacidad existen y tienen pruebas; no se movieron |
| 20 | Bandeja y atajo de emergencia | PARTIAL | `Ctrl+Alt+F12` activó la parada en producción (`origin: hotkey`). La bandeja se creó (`tray-ready`); nadie pulsó su menú |
| 21 | Emparejar y revocar un dispositivo | PASS_REAL | 21 comprobaciones contra el demonio real: ámbitos, firma falsa, repetición, límite de 30/min, revocación inmediata |
| 22 | OpenClaw desde un dispositivo externo | BLOCKED | Sin registrar en OpenClaw y su gateway parado; requiere al propietario. El puente MCP sí funcionó en local contra el demonio real |
| 23 | Avisos hablados | BLOCKED | Sin sesión de audio autorizada; la lógica tiene pruebas |
| 24 | Activación con dos palmadas | PARTIAL | El registro de producción muestra a las 13:41:07 «2 claps: confidence 0.76» tras dos intentos rechazados. No fue una prueba controlada: falta que el propietario confirme que fue él |
| 25 | Arranque y bienvenida completos | PARTIAL | Esa misma activación llegó a `ready` (primer sonido 5 ms, bienvenida a los 10,8 s). Fue con el código anterior a la bienvenida veraz y nadie ha confirmado lo que se oyó |
| 26 | Tareas concurrentes sin perder respuesta de voz | PARTIAL | Concurrencia del planificador con pruebas; el plano de control responde en ~12 ms. No se midió con un agente en marcha en producción ni con voz |
| 27 | Recuperación ante caída y cancelación | PASS_REAL | Proceso del demonio eliminado: el perro guardián lo devolvió a `READY` en 7 s. Cancelación: arnés E2E-16, 1,5 ms |
| 28 | Regresión completa | PARTIAL | Python en Windows: 1176 pruebas, 0 fallos, 2 omitidas (la primera pasada tuvo 2 fallos causados por este hito, el lanzador con perro guardián y variables de entorno internas sin documentar; corregidos y repetida la suite entera). CI de GitHub (Ubuntu): 1176 pruebas, 0 fallos, 6 omitidas, tras corregir dos pruebas de este hito que solo funcionaban en Windows (`40f7782`). Escritorio: 256/256, incluidos los 14 fallos anteriores de `visual-probe`. Transporte de la interfaz: 279/279 (ya sin `JARVIS_PYTHON`: las pruebas eligen `python` en Windows). `tsc` y `vite build` limpios. **Playwright (290 pruebas de interfaz en navegador)**, ya con su Chromium instalado: 228 pasan, 60 se omiten por diseño (medidas una sola vez en 1080p) y las 2 restantes, la captura de la rejilla, pasan tras hacerla determinista (verificadas dos veces por separado; no se repitió la pasada entera después). Para llegar ahí se corrigieron errores antiguos de las pruebas, no del producto: llamaban a `python3`; el Chromium «sin ventana» de Windows pinta por software (28 fotogramas en 10 s en el Centro de mando frente a 2341 con GPU), así que en Windows se usa el Chromium completo con 2 pruebas en paralelo; una prueba de accesibilidad contaba escrituras antes de que el primer pintado terminase; y la rejilla crea 60 reactores WebGL cuando Chromium mantiene 16 contextos, por lo que se compara con el reactor SVG de respaldo. Las capturas de referencia de Windows (151 MB) son locales a cada equipo y no están en git. **Sin comprobar: las capturas de Linux**, que son del 17 de octubre, anteriores al reactor WebGL del 11 de diciembre, y con toda probabilidad están obsoletas |

### Pruebas manuales que faltan (necesitan al propietario)

1. Dos palmadas ante el micrófono; confirmar que la activación de las 13:41 fue suya.
2. Con la parada activa (`jarvis stop`), dar dos palmadas: la bienvenida debe decir que la parada sigue activa y
   no sonar el «todo operativo» grabado. Después «reanuda el control».
3. Decir «¿qué estás haciendo?» y «¿qué ha pasado?».
4. En el Centro de mando, módulo Tasks, pulsar «Aprobar» en la tarea de Claude Code y esperar el aviso al terminar.
5. Menú de la bandeja: parada de emergencia y recuperar.
6. Mover los controles de opacidad en el módulo Desktop.
7. OpenClaw: los cuatro pasos de `computer-control-v2.md` y un mensaje desde otro dispositivo.

## Pendiente

- **OpenClaw**: registrar el puente y arrancar su gateway (pasos en `computer-control-v2.md`); nada ha viajado desde fuera.
- **Interfaz**: botones para corregir, exportar y borrar memoria, y un editor de automatizaciones.
- **Visión**: sin modelo multimodal (no hay proveedor de visión configurado); la lista de aplicaciones excluidas es corta y por nombre.
- Hermes conserva `web`: lo que Jarvis le adjunta podría salir en una petición web. Lo acota la aprobación por tarea.
- Un elemento inexistente del navegador espera 8 s.
- El formato de respuesta de OpenClaw como agente sigue sin verificar.
- Lecturas de GPU: durante las pruebas del primer hito el sistema informó de ~92 °C con la GPU al 0 %; conviene comprobarlo.

## Cómo retomar

0. V2: `git log --oneline main..jarvis-control-v2`. Aceptación real: `python scripts/e2e_computer_control.py --coding-agent --out docs/evidence/computer-control-v2/e2e.json`.
1. `git log --oneline -8` en `jarvis-r01-r06` para ver los commits del primer hito.
2. `python scripts/e2e_computer_control.py` (venv de Jarvis, `PYTHONPATH=src`): no toca datos reales.
3. `python -m unittest tests.test_control_plane` tras cualquier cambio en gateway, automatizaciones, remoto o rutas de voz.
4. Si se añade un evento: `SCHEMAS` en `event_hub.py` **y** su interfaz en `ui/src/protocol/events.ts`.
5. Si se añade una acción de interfaz: `event_stream.py` (`SESSION_ACTIONS` / `AUTOMATION_ACTIONS`), `core-bridge.js`, `preload.js` y `main.js`.
6. Para desactivar todo: `daemon.control_plane: false`.
