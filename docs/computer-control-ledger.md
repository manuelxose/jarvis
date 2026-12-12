# Libro de registro — control del ordenador e integración de agentes (JARVIS-C01…C12)

Registro persistente del trabajo: qué se decidió, qué está hecho, con qué pruebas, qué falta y cómo retomarlo.
Arquitectura y contratos: [computer-control.md](computer-control.md). Evidencia medida:
[evidence/computer-control/e2e.json](evidence/computer-control/e2e.json) y
[tool-registry.md](evidence/computer-control/tool-registry.md).

Última actualización: 2026-12-12 · rama `jarvis-r01-r06`.

## Estado por hito

| Hito | Estado | Qué hay | Qué falta |
|---|---|---|---|
| C01 Auditoría y arquitectura | Hecho | Auditoría del Core, del HUD y del puente; decisión de reutilizar `ToolGateway`, `TaskScheduler`, `EventHub` y el flujo SSE en vez de añadir capas | — |
| C02 Control nativo de Windows | Hecho | `adapters/tools/system.py`: monitores, mover ventanas, disposiciones, apps instaladas, servicios, inicio, registro de eventos, discos, conexiones, audio, info de archivos, archivos comprimidos, duplicados, ordenar carpetas con deshacer | Brillo, Bluetooth, Wi-Fi y energía no se han añadido |
| C03 Computer Use | Hecho (accesibilidad) | `adapters/tools/uia.py`: inspeccionar, pulsar, escribir, leer, teclas, desplazar, arrastrar; indicador visible cuando toma ratón/teclado | Sin proveedor por visión; Cua Driver evaluado y no instalado |
| C04 Navegador | Hecho | `adapters/tools/browser.py` con Playwright sobre Edge/Chrome instalado y perfil propio; contenido marcado como no fiable; campos de contraseña rechazados | Descargas, subida de archivos y varias ventanas |
| C05 Hermes Agent | **Bloqueado** | Adaptador supervisado `HermesNousAgent` con sondeo; el agente local «Hermes» de Jarvis sigue igual; DeepSeek intacto | Hermes Agent no está instalado: no se ha ejecutado nunca aquí |
| C06 Desarrollo | Hecho (sobre lo existente) | Codex y Claude Code ya estaban; se añade `repos_status` | Avisar por voz al terminar una tarea |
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
| `python scripts/e2e_computer_control.py` | 18 PASS · 3 PARCIAL · 3 BLOQUEADO · 1 SIN EJECUTAR · 0 FALLOS |
| `python -m unittest tests.test_control_plane` | 15 pruebas, OK |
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
| 10, 11 Hermes | BLOQUEADO | Hermes Agent no está instalado |
| 12 Git | PASS | estado real de este repositorio |
| 13 Sesión de agente de código | SIN EJECUTAR | enviaría una petición a la cuenta de Codex del propietario; `--coding-agent` la lanza |
| 14, 15 Automatización y reinicio | PASS | |
| 16, 17 Cancelar y parada | PASS | cancelación reconocida en ~4 ms; parada completa en ~125 ms (incluye 100 ms de verificación) |
| 18 Operación crítica | PASS | `process_kill` rechazado sin dueño; con dueño pregunta y un «no» deja vivo el proceso de prueba |
| 19, 20 Degradación | PASS | |
| 21 Eventos en la interfaz | PASS | 13 tipos de evento publicados por el Core durante la prueba |
| 22 Remoto no autorizado | PASS | |
| 23 Remoto autorizado | PARCIAL | por HTTP en loopback; no a través de OpenClaw |
| 24 Memoria | PASS | |
| 25 Regresión de voz | PARCIAL | 199 pruebas automáticas OK; nada audible |

Latencias medidas: despacho determinista p50 0,17 ms / p95 0,34 ms (objetivo < 100 ms); herramienta nativa simple
p50 3,6 ms / p95 108 ms (objetivo < 500 ms).

## Incidente durante las pruebas (2026-12-11)

Un guion de prueba temprano abrió el Bloc de notas, que restauró la sesión anterior del propietario; `ui_type`
sustituyó el contenido **en memoria** de la pestaña abierta `npm.ps1` y dejó un diálogo «Abrir». El archivo en disco
(`C:\Program Files\nodejs\npm.ps1`) no se modificó. Se canceló el diálogo, se restauró el contenido de la pestaña
desde el disco (comprobado igual, pestaña «No modificado») y se cerró la ventana abierta por la prueba.

Cambios derivados: `ui_type` solo sustituye el contenido con `replace: true` (nivel 3); existe una ventana de
prueba propia (`scripts/ui_fixture.py`) y las pruebas de control de aplicaciones solo actúan sobre ella.

## Pendiente

- **Instalar Hermes Agent** (decisión del propietario: el instalador es un script remoto). Después: ejecutar una
  tarea, fijar el esquema real de `stream-json` en `HermesNousAgent` y repetir E2E-10/11.
- **Configurar OpenClaw** o un túnel si se quiere acceso desde fuera; repetir E2E-23 por ese canal.
- **Prueba presencial**: palmadas, voz, secuencia de arranque, la parada desde la bandeja y con `Ctrl+Alt+F12`, y
  los dos módulos nuevos en la aplicación de escritorio.
- `browser_read what=headings` devuelve lista vacía en una página simple; un elemento inexistente espera 8 s.
- Persistir la parada de emergencia entre reinicios del daemon.
- Lecturas de GPU: durante las pruebas el sistema informó de ~92 °C con la GPU al 0 %; conviene comprobarlo.

## Cómo retomar

1. `git log --oneline -8` en `jarvis-r01-r06` para ver los commits de este trabajo.
2. `python scripts/e2e_computer_control.py` (venv de Jarvis, `PYTHONPATH=src`): no toca datos reales.
3. `python -m unittest tests.test_control_plane` tras cualquier cambio en gateway, automatizaciones, remoto o rutas de voz.
4. Si se añade un evento: `SCHEMAS` en `event_hub.py` **y** su interfaz en `ui/src/protocol/events.ts`.
5. Si se añade una acción de interfaz: `event_stream.py` (`SESSION_ACTIONS` / `AUTOMATION_ACTIONS`), `core-bridge.js`, `preload.js` y `main.js`.
6. Para desactivar todo: `daemon.control_plane: false`.
