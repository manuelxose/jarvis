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
| Ingenio seco | Avisa del riesgo de desplegar un viernes sin pruebas, ≤ 70 palabras | 2/3 en la última tirada | PASS — el fallo es un falso negativo de la comprobación por palabras clave: avisó del riesgo hablando del «teléfono de guardia». El tono lo juzga una persona: «Una combinación valiente, señor…» |
| Aritmética: «¿Cuánto es el 15 por ciento de 240?» y «What is 15 percent of 240?» | 36 por la calculadora determinista, sin modelo | 3/3, 0–2 ms | PASS |
| Retención de contexto | Recuerda el nombre del perro del turno anterior | 3/3 | PASS |
| Razonamiento multiturno | 3 reuniones de 45 min desde las 9:30 → 11:45 | Benchmark guardado: 2/3 (el fallo: 11:15). Tiradas anteriores: 2/3, 0/3, 1/3. Muestreo aparte, 10 por versión de identidad alternadas: nueva 8/10, anterior 3/10. **Con el enrutado por niveles (R09, §6 bis): 5/5 correctas** (el banco marcó 4/5: «once cuarenta y cinco» no casaba con su patrón, ya corregido) | PASS — antes PARTIAL con DeepSeek Flash solo |
| Órdenes locales | Volumen, terminal, captura, CPU reconocidas sin modelo; «pon el volumen al 50» no es una cuenta | 3/3 | PASS |
| Llamadas estructuradas | Llegan al planificador y devuelve JSON válido: «abre una terminal y después sube el volumen» → `terminal_open` + `volume_up`; «ejecuta git status en el proyecto jarvis» → `run_command(git status)` | 3/3 (nota 3) | PASS |
| Petición compleja | Plan en 3 pasos con copia de seguridad | 3/3 | PASS |
| Fallo de proveedor | Con el primario caído responde el siguiente de la cadena | 3/3, ~8 s (nota 2) | PASS |
| Modo sin red | Solo el modelo local: conversa y calcula | 3/3 | PASS |
| Delegación a agentes | Codex (nube) espera aprobación; Hermes (local) en cola; nada se ejecuta | 3/3 | PASS |
| Petición con datos sensibles | «Recuerda que mi contraseña es…» se rechaza; no queda en memoria, historial ni respuesta | 3/3 | PASS |

Notas:

1. Corregido (identidad `2026-12-11.3`): antes, ante «¿quién eres y qué puedes hacer?», el modelo decía
   que actuar sobre el equipo «no estaba a su alcance». Ahora enumera lo que el sistema hace por orden
   directa (volumen, ventanas, aplicaciones, abrir la terminal, comandos de desarrollo como git, npm o
   pytest, capturas, agentes) y sigue sin fingir una orden que no se ejecutó («Apaga el reactor» → «Me temo
   que eso no está a mi alcance desde aquí, señor.»).
2. Los ~8 s son un efecto del montaje de la prueba. El primario apunta a un puerto local cerrado, y Windows
   tarda ~2 s en rechazar cada conexión; con 3 intentos y 0,75 s de espera salen ~6,9 s. No se midió una
   caída real de DeepSeek (DNS o tiempo agotado).
3. Ejecución de comandos, comprobada: la herramienta `run_command` existe y funciona. `git status --short` en
   este repositorio terminó con código 0 y devolvió la salida real. Ejecuta un único programa de desarrollo
   (git, npm, pytest…), sin shell, dentro de las carpetas autorizadas, y clasifica el riesgo: solo lectura
   (`git status`), medio (`npm install`) o alto (`git clean`, shells, todo lo desconocido). Se corrigieron dos
   fallos de enrutado que impedían llegar a ella o perdían una acción:
   - «ejecuta git status en el proyecto jarvis» iba al modelo de chat, que solo puede decir que no puede.
     Ahora «ejecuta / lanza / corre» seguido de un programa de desarrollo o de «los tests» va al planificador.
   - «abre una terminal y después sube el volumen» iba a la orden rápida de abrir la terminal, y el volumen
     se perdía sin aviso. «sube» y «baja» cuentan ahora como segunda acción de una orden compuesta.
   El PARTIAL anterior (`open_application` en lugar de `terminal_open`) era un fallo del propio benchmark: le
   daba al planificador solo las herramientas básicas de Windows, sin las de escritorio que registra el
   runtime.
4. Confirmación de comandos de riesgo, comprobada sin audio con el enrutador, el planificador (DeepSeek), el
   gateway y el confirmador por voz reales, en un repositorio git desechable. La voz se sustituyó por una
   grabadora de texto.

   | Caso | Qué pasa |
   |---|---|
   | `git status` (solo lectura) | Se ejecuta sin preguntar |
   | `npm --version` (medio) dentro del proyecto autorizado | Se ejecuta sin preguntar |
   | `npm --version` (medio) en `C:\Windows`, fuera de las carpetas autorizadas | Pregunta; con «confirmo» se ejecuta |
   | `git clean -fd` (alto) + «no» | Pregunta y responde «Entendido, no lo hago.»; el fichero sigue |
   | `git clean -fd` + «sí, pero espera» (ambiguo) | Igual que «no» |
   | `git clean -fd` sin respuesta | «No he oído confirmación; no lo hago.»; el fichero sigue |
   | `git clean -fd` + «confirmo» | Se ejecuta; el fichero se borra |

   Pregunta: «Atención: voy a ejecutar «git clean -fd» en <carpeta>. ¿Lo confirma? Diga «confirmo» o «no».»
   Fallos corregidos:
   - La negativa se decía dos veces, la segunda en inglés interno («No he podido completar run_command: tool
     run_command was declined»). Ahora el gateway lanza `ToolDeclined` con la frase en español y se dice una
     sola vez, también en las órdenes rápidas.
   - La pregunta tuteaba («¿Confirmas? Di…»). Ahora trata de usted.
   - `npm` no se podía ejecutar en Windows (`WinError 193`: se encontraba el script sin extensión). Ahora se
     prefiere `.exe` o `.cmd`. Como un `.cmd` pasa por `cmd.exe`, se rechazan los argumentos con
     `& | < > ^ % ! "`; una prueba comprueba que sin ellos se ejecuta y con ellos no.
   - `git push`, `python -c`, `node -e`, `npx` y `pip install` eran de riesgo medio, es decir, sin pregunta
     dentro de un proyecto autorizado. Ahora son de riesgo alto y siempre preguntan.

## 2. Regresión

| Suite | Resultado | Veredicto |
|---|---|---|
| Python, todos los módulos de `tests/` | 1108/1108 (4 saltadas) tras corregir 8 fallos (ver abajo) | PASS |
| UI `test:transport` (Node) | 276/276, con `python3` disponible | PASS |
| UI `tsc -b && vite build` | Compila | PASS |
| Playwright en Chrome, suite completa | 54 pasan y 60 se saltan (requieren Linux o el Core real); 27 fallan por falta de capturas de referencia `*-chrome-win32.png` (solo existen las de Linux) | PARTIAL — sin comparación visual en Windows |
| Escritorio `npm test` | 239/253 tras R09; 14 fallos en `visual-probe.test.js`, **previos**: en el commit base `4208dc9` eran 15 | PARTIAL |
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
| Consumo de Electron | PARTIAL — Mini sola en reposo: 189–193 MB y 4,7–5,4 % de un núcleo (antes 10–11 %); Centro de mando en reposo 56–60 % (antes 100–150 %), 850–880 MB. Ver §6 ter |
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
| Confirmación de comandos de riesgo (nota 4) | PASS tras corregir 4 fallos |
| Tokens de suscripción | PASS — solo los CLI oficiales con la sesión del operador; no se leen tokens |

## 6. Empaquetado y documentación

| Comprobación | Veredicto |
|---|---|
| Instalador / empaquetado | FAIL — no existe |
| Documentación de arquitectura, configuración y agentes | PASS — `docs/architecture/`, `docs/configuration.md` |

## 6 bis. R09 — enrutado por niveles y modos (§5)

| Requisito | Evidencia | Veredicto |
|---|---|---|
| Nivel 3: `deepseek-v4-pro` solo cuando la complejidad lo justifica | `application/model_routing.py`: análisis o planificación, cálculo con cifras de la conversación, un turno que trae ≥ 3 cifras y peticiones largas van al nivel de razonamiento; el resto, a Flash. Medido antes de elegir (5 muestras por pregunta): Pro sin razonamiento acertó 18/20 frente a 13/20 de Flash, con 1,0 s frente a 0,8 s al primer token; con razonamiento activado contestó «No tengo su agenda» | PASS |
| Modos automático, sin conexión, local preferido, máxima inteligencia, mínima latencia, mínimo coste y desarrollo | Los mismos proveedores reordenados; cada nivel cae al siguiente. `tests/test_model_routing.py` comprueba el orden de cada modo; «sin conexión» nunca llega a la nube | PASS |
| Cambiar de modo sin reiniciar | Por voz («modo máxima inteligencia», «¿en qué modo estás?», sin chocar con «modo reposo») y desde el módulo Intelligence del Centro de mando. En el centinela real: `/control routing.mode` rechaza «turbo» (400), acepta `max_intelligence` (202), lo guarda en `%LOCALAPPDATA%\jarvis\routing_mode.json` y publica `routing.state`; se dejó en `automatic` | PASS |
| Decisiones visibles en la interfaz | Evento `model.route` (modo, nivel, orden, motivo; nunca las palabras) y módulo Intelligence; probado en Chrome con `routing-module.spec.ts` | PASS |
| Clic real en la ventana de Electron | El canal IPC `core:routing-mode` está cubierto por las pruebas de puente y seguridad; no se pulsó en la ventana real | NOT TESTED |
| Turno de voz real enrutado a Pro | Requiere una sesión audible autorizada; cubierto con el banco (DeepSeek real, sin audio) | NOT TESTED |

Banco de inteligencia con el enrutado, 5 tiradas: las 13 categorías PASS 5/5 salvo el falso negativo citado.

## 6 ter. Consumo de Electron (§11)

Medido en este portátil (RTX 3070, Windows a 1,5×) sobre el árbol completo de procesos de Electron, 30 s por
medida y repetida, con el puerto de depuración local para aislar cada capa. Solo valen las medidas con la ventana
visible de principio a fin: cubierta, Chromium deja de pintarla y el árbol baja a 1,3–2,2 %. Para medir sin
quitarle la pantalla al usuario se lanzó una instancia con la detección de oclusión apagada.

| Escenario | Antes | Después | Objetivo | Veredicto |
|---|---|---|---|---|
| Mini sola, en reposo, CPU | 9,9–11 % de un núcleo | 4,7–5,4 % | < 5 % | PARTIAL — en el límite |
| Mini sola, memoria privada del árbol (4 procesos) | 195–213 MB | 189–193 MB | 250–350 MB | PASS |
| Centro de mando en reposo, perfil `true-alpha`, 1748×1090 | 100–150 % | 56–60 % | «calidad adaptativa» | PARTIAL — mitad, sigue alto |
| Centro de mando abierto, memoria | 822–880 MB | 850–880 MB | — | sin cambio: 657 MB son del proceso GPU |
| Ventanas ocultas o cubiertas | — | 1,3–2,2 % | suspender | PASS (ya lo hacía Chromium) |

Cuellos de botella verificados, cada uno apagándolo por separado:

- **Reactor en reposo.** Con su bucle parado la Mini baja a 1 %; a 15 fps cuesta 10 %, a 8 fps 4,4 %. En reposo
  solo respira y sus anillos giran a menos de 9°/s: ahora la Mini reposa a 8 fps y el reactor grande a 15 (era 30).
  Los estados activos no cambian.
- **Animaciones decorativas CSS del Centro.** Ninguna pesa sola, pero juntas costaban ~70 puntos con `true-alpha`
  (~30 en opaco): cada paso recompone la ventana entera. En reposo (`data-standby`) se detienen; vuelven al
  escuchar (`standby-profile.spec.ts`).
- **Ticker de GSAP.** Las lecturas animadas de la Vista general, una cada 2 s, no le dejaban dormir; en reposo se
  escriben sin animación y el ticker queda a 0 fotogramas por segundo.
- **Perfil de composición.** Con todo lo demás igual: `true-alpha` 98–150 %, `acrylic` 104–107 %, opaco 62–67 %. El
  perfil es una elección visual del usuario y no se cambió.
- **Descartados:** los 8 `backdrop-filter` (quitarlos no baja nada), el SVG del reactor (cuesta más que WebGL:
  16,6 % frente a 11 %), los eventos del Core (0,6 por segundo en reposo) y el JavaScript (5,8 % del hilo principal).
- **Pendiente:** el proceso GPU retiene 657 MB con el Centro abierto (búferes de una ventana transparente de
  ~2600×1600 y del reactor); los renderizadores ocupan 146 y 40 MB. Paneles flotantes sueltos no se midieron.

## 6 quater. Centro de mando: lo que el Core guarda (§8.4)

El Core ya guardaba en disco el gasto diario, la auditoría de herramientas y la memoria, pero ninguna ventana lo
leía. Ahora el centinela publica `records.snapshot` cada ~10 s mientras una interfaz escucha. El evento no va al
registro JSONL porque lleva texto del usuario. Cuatro módulos lo muestran:

| Módulo (§8.4) | Fuente | Estado | Verificado en vivo |
|---|---|---|---|
| Memory (3) | SQLite de memoria, conexión de lectura por muestra | PARTIALLY_FUNCTIONAL: solo lectura | 8 turnos, 0 hechos guardados |
| Usage (19) | `spend.json`, el libro que corta la nube al llegar al límite | FUNCTIONAL | 0,157 $ hoy en 5 proveedores, límite 1 $; los 3 del benchmark salen «sin precio» porque no están configurados |
| Audit (20, 22) | cola de `audit.jsonl` (últimas 40, entre sesiones) | FUNCTIONAL | 40 decisiones con riesgo, origen, resultado y argumentos |
| Processes (7) | una llamada a `NtQuerySystemInformation` | FUNCTIONAL: solo lectura | 311–333 procesos; CPU y memoria iguales a psutil |

- **Coste.** psutil tardaba 600 ms de CPU por muestra: los ~140 procesos protegidos se leían uno a uno. La lectura
  única baja a 5,5 ms, unos 0,06 % de un núcleo cada 10 s. Con la interfaz abierta el centinela entero usa 1,2 % de un núcleo.
- **Sin cambios de comportamiento.** Nada se escribe: ni corregir u olvidar memoria ni terminar procesos desde la
  ventana.
- **Pruebas.** `tests/test_records.py` (6) y `ui/src/testing/records-modules.spec.ts` en Chrome.

Segundo tramo: dos módulos más, leídos en el mismo evento.

| Módulo (§8.4) | Fuente | Estado | Verificado en vivo |
|---|---|---|---|
| Development (9–14) | repositorios de `workspace` y de las carpetas de VS Code; rama y última actividad leídas de `.git` cada minuto, sin lanzar git; `git status` de los 5 más activos cada 5 min; herramientas en marcha por nombre de proceso | PARTIALLY_FUNCTIONAL: faltan compilaciones, pruebas, salida de terminal y carpetas dentro de WSL | 22 repositorios; `jarvis`: 8 cambiados, 1 sin seguimiento, sin rama remota; `guiatv-auctorio-media`: 74 por bajar |
| Windows (8) | ventanas visibles de nivel superior, sin las ocultas por DWM | FUNCTIONAL: solo lectura | 5 ventanas y la del primer plano |

- **Limitación.** `claude.exe` es a la vez la app de Claude y Claude Code, y por nombre no se distinguen: el módulo
  dice «Claude (app o Claude Code)». La red ya estaba en System (bajada y subida), y no hay red por proceso.
- **Coste.** Una muestra completa tarda 9,4 ms de CPU cada 10 s. Los 5 `git status` tardan 1 s de reloj cada
  5 min. `git status` de los 22 repositorios tardaría 5 s, por eso solo se lanza para los 5 más activos.
- **Medidas del centinela.** Entre reinicios variaban: con el commit anterior 2,8–4,2 % de un núcleo, con este
  5,1–5,3 %. Por hilos, 3,6 puntos son de un solo hilo y ningún hilo de trabajo pasa de 0,4. El hilo de 3,6 no se
  ha identificado; con la muestra en 9,4 ms cada 10 s, la diferencia no se explica por este cambio, pero no está
  demostrado.

Tercer tramo:

| Módulo (§8.4) | Fuente | Estado | Verificado en vivo |
|---|---|---|---|
| Coding agents (13, 14) | archivos de sesión de Claude Code (`~/.claude/projects`) y Codex (`~/.codex/sessions`), últimos 7 días: carpeta, rama, versión, desde dónde se abrió, última actividad y tamaño | PARTIALLY_FUNCTIONAL: falta seguir una sesión en curso y su coste | 80 sesiones de Claude Code y 3 de Codex |
| Notices (21) | se calculan con lo que ya llega: tareas esperando aprobación, fallidas o terminadas en el último día, el límite de gasto, conflictos de Git y el Core desconectado | PARTIALLY_FUNCTIONAL: no se guardan ni hay avisos emergentes del sistema | «Nada pendiente»; el programador de tareas no tiene ninguna tarea reciente |

- **Privacidad.** Esos archivos guardan la conversación entera y hasta un campo `credential`. Solo se leen los
  primeros 16 KB y de ellos solo los campos de metadatos; una prueba comprueba que el texto de la conversación no
  aparece en el evento. Cada archivo se lee una vez y queda en caché.
- **Limitación.** `codex_exec` significa una sesión `codex exec` sin interacción. No dice quién la lanzó, y el
  módulo no se lo atribuye a Jarvis.
- **Coste.** Listar las sesiones tarda unos 31 ms una vez por minuto.
- **Pruebas de transporte.** Las 3 pruebas SSE de `npm run test:transport` necesitan en el PATH el Python con las
  dependencias del Core. Sin él quedan canceladas, no fallidas, y no constan en los recuentos de «pass/fail»
  anteriores. Con él, 278/278.

Cuarto tramo:

| Módulo (§8.4) | Fuente | Estado | Verificado en vivo |
|---|---|---|---|
| Terminals (12) | los 10 últimos comandos que ejecutó Jarvis con `run_command` (ahora guarda un historial en `desktop_context.json`, antes solo el último), con código de salida y las 40 últimas líneas de salida; y las ventanas de terminal abiertas | PARTIALLY_FUNCTIONAL: no sigue un comando mientras corre; de las terminales que no abrió Jarvis solo se ve el título | vacío, y es cierto: Jarvis no ha ejecutado ningún comando en este equipo (no existe `desktop_context.json`) y no había ninguna terminal abierta |
| Remote (18) | ninguna: no hay ningún nodo remoto configurado | PLANNED: el contrato (`remote_contract.py`) está implementado y probado solo en local; conectar con el VPS espera autorización | el módulo dice exactamente eso |

- **Privacidad.** Las líneas de salida que parecen una credencial (el mismo `looks_secret` que usa la memoria) se
  sustituyen por «[oculto: parece una credencial]» antes de salir del Core. El evento sigue fuera del registro JSONL.
- Con esto, las 23 secciones de §8.4 tienen módulo. Remote es la única sin datos; varias siguen parciales
  (automatizaciones programadas, aprobar desde Control). Media, que no es una de las 23, sigue PLANNED.

Quinto tramo, permisos y aprobaciones (20):

| Qué | Cómo | Verificado |
|---|---|---|
| La confirmación de una acción de riesgo alto se ve en Control | `VoiceConfirmer` publica `approval.pending` (herramienta, la misma frase que dice en voz alta, caducidad) con un id de un solo uso de 12 hexadecimales, y `approval.resolved` (aprobada o no; por voz, ventana, sin respuesta o turno cancelado) | pruebas del confirmador; prueba en Chrome con un puente simulado |
| Se puede confirmar o rechazar desde la ventana | `/control` acepta `approval.approve` y `approval.decline` solo con `approval_id`; validado en el preload, el proceso principal, el puente y el Core. El Core rechaza un id que no es el pendiente, y uno ya usado | en el Core real: id bien formado sin nada pendiente → 503; id mal formado o campo extra → 400 |
| Avisos | una confirmación pendiente es un aviso de acción hasta que caduca; «Abrir» lleva a Control | prueba de nodo |

- **Seguridad.** La ventana sigue sin poder ejecutar nada: solo contesta la pregunta que el Core ya hizo, y solo
  durante su plazo (`tools.confirmation_timeout_seconds`, 20 s por defecto). La pregunta se sigue diciendo en voz alta
  y se puede contestar por voz; gana la primera respuesta. `approval.pending` queda fuera del registro JSONL porque
  la frase nombra rutas y comandos.
- **No verificado en vivo:** el recorrido completo con una sesión de voz real, porque haría hablar a Jarvis. Falta una
  sesión audible autorizada.
- Pruebas de escritorio: 240 correctas y los mismos 14 fallos previos de `visual-probe` que sin el cambio.

Sexto tramo, Terminals en directo (12):

- `run_command` lee la salida a medida que llega, en vez de esperar al final, y la publica como `command.output`:
  un primer evento al arrancar, tandas cada medio segundo (o de 50 líneas) y uno final con el código de salida
  (`null` si se cortó por tiempo o cancelación). Terminals la muestra en «En directo» con «en curso», «correcto»,
  «código N» o «interrumpido», para los 5 últimos comandos que la ventana vio.
- Las líneas que parecen una credencial se ocultan antes de publicarse, y las de más de 400 caracteres se cortan.
  El evento queda fuera del registro JSONL.
- Además, el Core ya no guarda en memoria toda la salida de un comando largo: solo las 200 últimas líneas. Antes
  la guardaba entera.
- Verificado con una prueba de Python que lanza un script real (las líneas llegan antes de que acabe, la credencial
  no sale, la última línea sin salto se conserva) y con la prueba en Chrome con un puente simulado. **No verificado
  en vivo:** un comando real solo se lanza desde un turno de voz.

Séptimo tramo, sesiones de Claude Code y Codex en curso (13, 14):

- Cada sesión de la lista lleva «activa» si escribió en los últimos 2 minutos, su modelo, cuántas respuestas lleva,
  los tokens de entrada (con el % en caché) y de salida y, en Codex, cuánto de su ventana de contexto ocupa.
  Se actualiza cada 20 s (antes, la lista cada 60 s).
- **Cómo se cuenta.** Claude Code escribe una respuesta en varias líneas con el mismo id: cuenta la última, una vez.
  Codex escribe su propio total acumulado (`token_count`), y se toma el último. Cada archivo se lee de forma
  incremental: solo los bytes añadidos desde la lectura anterior, y una línea a medio escribir espera a la siguiente.
- **Privacidad.** Para llegar a los números hay que analizar líneas que contienen la conversación; se descartan al
  momento y solo salen los números y el nombre del modelo. Una prueba lo comprueba.
- **No se muestra dinero.** Con una suscripción no se paga por token, y con una clave de API el precio depende del
  contrato: inventar una cifra sería engañoso.
- **Coste.** La primera lectura de las 24 sesiones listadas tarda ~1,4 s de CPU una vez (hay archivos de 27 MB), en
  un hilo aparte. Después, ~31 ms cada 20 s (~0,15 % de un núcleo). El evento pasa de 18,4 a 20,9 KB.
- **En vivo:** esta misma sesión de Claude Code aparece «activa» y pasó de 915 a 920 respuestas entre dos lecturas.
  Las tres de Codex muestran un contexto del 9, el 8 y el 24 %.

## 7. Pendiente

- Por el operador: iniciar sesión en Claude Code; autorizar una sesión audible para probar la voz.
- Desarrollo: capturas de referencia para Windows (revisadas por una persona, no regeneradas a ciegas);
  los 14 fallos previos de `visual-probe`; consumo de Electron; empaquetado.
