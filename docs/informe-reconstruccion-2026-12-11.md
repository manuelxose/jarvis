# Informe — reconstrucción de JARVIS, iteración del 2026-12-11

## 1. Resumen ejecutivo

Esta iteración ataca los defectos que más se notaban en el uso diario y deja medido todo lo demás:

- **Inteligencia:** DeepSeek Flash es ahora el cerebro conversacional (primer token ~0,5–0,7 s), con
  Qwen 2.5 3B local como respaldo sin red. La aritmética ya no la hace ningún modelo: «el 15 % de 240» → 36,
  exacto, en 3 ms.
- **Memoria:** las conversaciones y los hechos («recuerda que…») persisten en SQLite y vuelven tras un
  reinicio. Antes la tienda existía, pero nunca se escribía en ella.
- **Identidad:** una sola especificación versionada, compartida por todos los modelos y por Hermes.
- **Escritorio:** el reactor es el icono de la aplicación; la Mini se arrastra de verdad (verificado en
  Windows), sin los botones gigantes, con doble clic para expandir y menú radial con clic derecho; la vista
  expandida y el módulo Conversación muestran intercambios reales en lugar de una conversación inventada.

No se ha completado el encargo entero: de los hitos R01–R08 quedan partes grandes sin hacer (ver §11).
La aceptación de R08, con su veredicto por punto, está en `docs/aceptacion-r08-2026-12-11.md`.

## 2. Arquitectura antes / después

| Pieza | Antes | Después |
|---|---|---|
| Conversación | `qwen2.5:3b` en CPU, único proveedor | `deepseek-flash` → `qwen2.5:3b` (cadena con respaldo, tope diario 1 $) |
| Aritmética | La inventaba el modelo | Herramienta determinista `calculate` |
| Memoria | 6 intercambios en RAM; SQLite sin escrituras | 6 en RAM + episodios y hechos en SQLite/FTS5, recuperados por relevancia |
| Persona | Prompt en `_transport.py`; Hermes con «Eres Jarvis, asistente en español.» | `jarvis/identity.py` versionado, usado por ambos |
| Eventos de UI | Sin texto de la conversación | `conversation.turn` (fuera del log JSONL en disco) |
| Mini | Arrastre por `-webkit-app-region` (fallaba), botones «Expand»/«Open center» | Arrastre desde el proceso principal, controles de 22 px al pasar el ratón, doble clic, menú radial |
| Icono | Electron genérico | Reactor real (`desktop/assets/jarvis.ico`, 16–256 px) + `AppUserModelID` |
| Centro de mando | Conversación/Memoria/Desarrollo/Medios con datos de ejemplo | Conversación real; los otros tres dicen honestamente que no están conectados |

Detalle y evidencias: `docs/architecture/adr-2026-12-11-inteligencia-hibrida.md`.

## 3. Modelos elegidos y por qué

- **`deepseek-flash`, sin razonamiento:** mejor equilibrio medido entre latencia (TTFT p50 702 ms) y calidad
  (acierta, tiene ingenio, no repite ejemplos). Verificado que `thinking: disabled` apaga el razonamiento.
- **`qwen2.5:3b` en CPU, respaldo:** responde sin red; falla razonamiento simple, por eso no es el principal.
  En CPU porque la GPU (8 GB) ya tiene ~5 GB ocupados por la voz clonada.
- **`deepseek-v4-pro`, sin razonamiento, nivel 3 (R09):** 18/20 en preguntas de varios pasos frente a 13/20 de Flash, TTFT p50 1,0 s; solo para turnos que lo necesitan, según el modo de enrutado.

## 4. Reparto local / nube

Local: claps, reconocimiento de voz (faster-whisper en CUDA), voz clonada, herramientas de Windows,
cálculo, memoria, respaldo conversacional. Nube: solo el texto de la conversación más, como mucho, 6
recuerdos relevantes por turno (filtrados por la tienda, que además rechaza lo que parece una credencial).

## 5. Integración de suscripciones

| Integración | Estado |
|---|---|
| DeepSeek API | PASS — configurada y usada |
| Codex (CLI 0.164, sesión ChatGPT del operador) | PASS — tarea real de solo lectura por el planificador: esperó aprobación, respondió bien en 31 s, informó de tokens y guardó la sesión para reanudar |
| Claude Code (CLI 2.1.309) | BLOCKED — instalado, pero `claude auth status` dice sin sesión; el adaptador lo detecta y lo muestra así. Requiere que el operador ejecute `claude` y /login |
| Hermes | PARTIAL — tarea real completada en 28,8 s con el hijo local (`mistral:7b-instruct`, lento). Es el agente propio de Jarvis, **no** Hermes Agent de Nous, que no está instalado |
| OpenClaw (2026.6.10) | PARTIAL — con el Gateway arrancado solo para la prueba (su tarea programada está **deshabilitada** y no se tocó), un turno real llegó al agente `main` en una sesión propia `jarvis-<id>` y sin `--deliver`. Falló en OpenClaw: la cuenta ChatGPT, por la vía de OpenClaw, rechaza `openai/gpt-5.5` y también `openai/gpt-6-luna` (probado con permiso cambiando su modelo predeterminado y su catálogo; luego se restauró la configuración original). OpenClaw no permite cambiar el modelo por ejecución. El fallo llegó a la tarea tal cual. Formato de respuesta correcta sin verificar |
| Sistema de tareas | PASS — SQLite, 9 estados, dependencias, aprobación, pausa/reanudación, recuperación tras reinicio, worktree por tarea que escribe |
| VPS Contabo | PARTIAL — contrato implementado y probado en local (`remote_contract.py`); nada desplegado ni tocado en el VPS |

Detalle de R07 (agentes, responsabilidades, contrato remoto): `docs/architecture/agents-and-tasks.md`.
Captura del módulo Tareas (prueba de Playwright con un Core simulado): `docs/evidence/r07-2026-12-11/modulo-tareas.png`.

## 6. Capturas (app real en Windows, `docs/evidence/r03-2026-12-11/`)

`mini-reposo.jpg` (solo reactor y lectura), `mini-hover.jpg` (controles discretos), `mini-menu-radial.jpg`,
`mini-expandida.jpg` (estado real, sin conversación inventada), `barra-de-tareas.jpg` (icono del reactor).

## 7. Consumo medido

| Proceso | Medida | Objetivo | Veredicto |
|---|---|---|---|
| Centinela en reposo | 0,48 % de la CPU total (9,5 % de un núcleo), 69 MB | < 1 % total | PASS |
| Worker de voz en reposo | 0,003 % CPU, 260 MB RAM | — | — |
| Árbol de Electron, espacio restaurado (Mini + 3 paneles + Centro oculto), 8 procesos | 959 MB, ~53 % de un núcleo | Mini sola 250–350 MB, < 5 % de un núcleo | FAIL — no se midió la Mini sola; el coste lo dominan los paneles flotantes y el Centro oculto |
| Mini sola en reposo, tras perfilar (R10) | 189–193 MB, 4,7–5,4 % de un núcleo (antes 10–11 %) | 250–350 MB, < 5 % | PARTIAL — memoria dentro; CPU en el límite |
| Centro de mando en reposo, `true-alpha` (R10) | 56–60 % de un núcleo (antes 100–150 %), 850–880 MB | — | PARTIAL — ver `docs/aceptacion-r08-2026-12-11.md` §6 ter |
| VRAM | 5,2 / 8 GB | — | — |

## 8. Latencia

Texto (turno real por la cadena configurada, sin audio): primer token 0,52–0,58 s, turno completo
0,71–0,90 s; comandos deterministas 3–9 ms. **Latencia de voz completa (fin de habla → primer audio):
NOT TESTED** — requiere una sesión audible autorizada; no se reprodujo audio en esta iteración.

## 9. Pruebas

| Suite | Resultado |
|---|---|
| `tests.test_calculator_and_memory` (nueva) | PASS — 4/4 |
| Python afectadas (enrutado, turnos, memoria, protocolo, observabilidad, herramientas, adaptadores, Hermes, privacidad, daemon, degradado, gateway) | PASS — 239/239 |
| `desktop` security/bootstrap/tray | PASS — 133/133 |
| `desktop` suite completa | PARTIAL — 15 fallos **previos** (sondas visuales/controlador, idénticos sin mis cambios) |
| Playwright `overlay-shell.spec.ts` (Chrome instalado) | PASS — 5/5, incluida la nueva prueba de arrastre/doble clic/menú radial |
| Playwright `command-center.spec.ts` | PARTIAL — pasa en Chrome; las líneas base de captura son de Linux y las de Conversación/Memoria/Desarrollo/Medios hay que regenerarlas allí |
| `controls.spec.ts`, `event-stream.spec.ts` | PASS en R08 con un `python3` disponible; `controls` acepta ahora `ERR_CONNECTION_RESET` (Windows) |
| Validación visual en Windows (arrastre, menú radial, doble clic, icono en barra de tareas) | PASS — inspección real |
| Turno de extremo a extremo sin audio (cálculo, charla, memoria tras reinicio) | PASS |
| Voz: claps, bienvenida, barge-in, conversación audible | NOT TESTED en esta iteración |
| `tests.test_tasks_and_agents` (R07, nueva) | PASS — 17/17: planificador, recuperación, worktree real, parsers de Codex/Claude, «encarga a…», contrato remoto |
| Python afectadas por R07 (daemon, flujo de eventos, turnos, enrutado, runtime, Hermes) | PASS — 228/228 + 56/56 tras el último cambio |
| `desktop` core-bridge/security/bootstrap | PASS — 173/173 (canal `core:task` nuevo) |
| Playwright `tasks-module.spec.ts` (Chrome) | PASS — 1/1 |
| Tarea real Codex y Hermes por el planificador | PASS — ver §5 |
| R08: regresión completa y benchmark de inteligencia en español (13 categorías × 3) | Ver `docs/aceptacion-r08-2026-12-11.md`: 13 PASS tras R09 (el razonamiento multiturno era PARTIAL con Flash solo) |

## 10. Seguridad

- La clave de DeepSeek no se escribe en ningún fichero: `config.local.json` (ignorado) usa `${DEEPSEEK_API_KEY}`.
- `calculate` no usa `eval`: AST con lista blanca de operadores, exponentes acotados (prueba de inyección incluida).
- El texto de la conversación viaja al escritorio por el puente autenticado existente y **no** se escribe en `logs/events.jsonl`.
- El nuevo IPC `overlay:drag` pasa por `owned()` y solo acepta `'start' | 'end'`; la prueba de seguridad lo enumera.
- Agentes: el texto de la petición va por stdin (o como un único argumento de un proceso sin shell); los CLI de npm se lanzan como `node <script>` para que `cmd.exe` nunca interprete una petición. No se leen ni reutilizan tokens: solo los CLI oficiales con la sesión del operador.
- Toda tarea de un agente en la nube, y toda tarea que escriba, espera la aprobación del operador en el HUD. Las que escriben trabajan en un worktree y rama `jarvis/task-<id>` propios: el checkout del operador no se toca. Claude Code lee en modo `plan` y escribe en `acceptEdits` (sin shell); Codex usa su sandbox `read-only` o `workspace-write`.
- El canal `/control` acepta ahora `task.approve|cancel|pause|resume` solo con un id de 12 hexadecimales, validado en el preload, en el proceso principal, en el puente y en el Core. Las peticiones de tareas no se escriben en `logs/events.jsonl` y una credencial no se delega.
- La memoria rechaza contenidos con aspecto de credencial; «recuerda que mi password es…» responde que no lo guarda, y esa frase tampoco entra en el historial de sesión (que viaja a la nube en turnos posteriores) ni en el evento `conversation.turn` de la interfaz.

## 11. Limitaciones pendientes (honestas)

- Modelos Qwen 3.5 2B/4B y `gemma3:4b` (no‑Qwen): **medidos** (`docs/bench/llm-2026-12-11-local.json`).
  Ninguno acierta «3 reuniones de 45 min desde las 9:30» y los rápidos necesitan la GPU de la voz, así que
  el respaldo local sigue siendo `qwen2.5:3b` en CPU. Qwen 3.5 0,8B y 9B no se midieron.
- R07: Claude Code bloqueado hasta que el operador inicie sesión en su CLI; OpenClaw sin respuesta correcta mientras su cuenta rechace el modelo configurado; Hermes Agent de Nous no instalado (el «Hermes» es el agente local propio). Sin automatizaciones programadas (cron/disparadores): el planificador ejecuta tareas pedidas, no horarios. Sin aviso por voz al terminar una tarea. Transporte del VPS (WireGuard/Tailscale) y despliegue: pendientes de autorización.
- Centro de mando: no rehecho; 23 módulos pedidos, varios siguen «planned». Paneles flotantes sin cambios.
- Entrada de texto en la HUD: no hecha (el Core no tiene aún un comando de turno por texto).
- Electron: la Mini en reposo queda en el límite del 5 %; el Centro de mando en reposo sigue en ~58 % con `true-alpha` y el proceso GPU retiene 657 MB con él abierto (§6 ter de la aceptación).
- Empaquetado e instalador: no existen; el icono se aplica a las ventanas y a la barra de tareas, pero
  `electron.exe` del runtime conserva su icono en el Explorador.
- Voz de extremo a extremo y su latencia: sin medir.
- Ningún cambio surte efecto en el Jarvis que está corriendo hasta reiniciarlo (no lo he reiniciado para no
  reproducir música ni audio sin permiso).

## 12. Git

Rama `jarvis-r01-r06` (incluye R07 y R08), commits locales sin publicar. `.serena/` (preexistente, sin seguimiento) no se toca.

## 13. Cómo lanzarlo

```powershell
.\run_jarvis.ps1
```

Si Jarvis ya estaba en marcha, reinícielo primero para cargar DeepSeek, la memoria y la nueva interfaz:

```powershell
$env:PYTHONPATH='src'; & "$env:LOCALAPPDATA\jarvis-m002-venv\Scripts\python.exe" -m jarvis restart
```

Iconos (solo si cambia el reactor; necesita el servidor de la UI en el puerto 5173):

```powershell
node desktop/scripts/build-icons.mjs
```
