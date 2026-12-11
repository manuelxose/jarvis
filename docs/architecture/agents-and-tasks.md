# Agentes y tareas (R07) — 2026-12-11

Un solo Core, un solo planificador. Los agentes son recursos de ejecución, no personalidades: lo que dicen
al operador pasa por la respuesta de Jarvis («Tarea preparada para Codex…») y el HUD muestra su estado real.

## Qué hay instalado (medido)

| Agente | Instalado | Sesión | Cómo lo usa Jarvis | Facturación |
|---|---|---|---|---|
| Codex | CLI 0.164 (npm) | ChatGPT, iniciada | `codex exec --json -s read-only\|workspace-write -C <dir> -` | Suscripción, CLI oficial |
| Claude Code | CLI 2.1.309 | **sin sesión** | `claude -p --output-format stream-json --permission-mode plan\|acceptEdits` | Suscripción o API según el login; hoy no disponible |
| Hermes | agente propio (`jarvis.adapters.hermes.agent_child`) | — | proceso hijo, Ollama local, sin herramientas | Local |
| OpenClaw | 2026.6.10 (npm), Gateway como tarea programada **deshabilitada** | Gateway detenido; su modelo `openai/gpt-5.5` lo rechaza el proveedor | `openclaw agent --json --agent <predeterminado> --session-id jarvis-<id> --message …`, nunca `--deliver` | Lo que tenga configurado OpenClaw |
| Hermes Agent (Nous) | no | — | no integrado | — |

## Responsabilidades (sin solapes)

- **Codex y Claude Code:** trabajo sobre repositorios. Lectura (revisar, explicar, auditar) o escritura en un
  worktree propio. Siempre con aprobación del operador, porque envían código a la nube.
- **Hermes (local):** investigación y planificación en texto, sin herramientas y sin salir del PC. No necesita
  aprobación. Lento con el modelo actual (`mistral:7b-instruct`, ~29 s).
- **OpenClaw:** integraciones persistentes y canales (mensajería, su propio cron). Jarvis solo le pide un turno
  y recoge la respuesta; no le duplica el planificador ni la memoria, y no entrega nada a canales.
- **Jarvis Core:** el único planificador de tareas de Jarvis, la memoria canónica y los permisos.

Nunca se lanzan dos agentes para la misma tarea: cada tarea tiene un solo agente.

## Sistema de tareas (`src/jarvis/application/tasks.py`)

- SQLite (WAL) en `%LOCALAPPDATA%\jarvis\tasks.db`. Campos: id, petición, agente, proveedor, proyecto, alcance,
  ubicación, dependencias, marcas de tiempo, progreso, cancelación, resultado, error, uso, sesión del agente.
- Estados: `waiting_approval → queued → preparing → running → completed | failed | cancelled`, más `paused`
  y `recovering`. Las transiciones no válidas se rechazan.
- Paralelo hasta 2 tareas. Una tarea que escribe recibe `git worktree add -b jarvis/task-<id>` en
  `%LOCALAPPDATA%\jarvis\worktrees\<id>`: el checkout del operador no se toca y dos agentes nunca escriben el
  mismo árbol. Integrar esa rama es decisión del operador.
- Pausa y reanudación solo donde el agente lo permite de verdad (Codex `exec resume`, Claude `--resume`);
  Hermes y OpenClaw lo declaran como no soportado y el HUD no ofrece el botón.
- Tras un reinicio: lo que estaba en curso pasa a `recovering`; se reanuda si el agente guarda sesión, y si no,
  falla con el motivo.
- Voz o texto: «encarga a Codex que revise los tests en el proyecto jarvis». «En el proyecto X» busca
  `X` en `JARVIS_WORKSPACE_ROOT` (por defecto `~/Documents/workspace`). Verbos de cambio (arregla, implementa,
  añade…) piden escritura en worktree.
- HUD: módulo **Tasks** del Command Center (agentes, tareas, Aprobar/Cancelar/Pausar/Reanudar) por el evento
  `tasks.snapshot` y el canal `/control` autenticado.

## Contrato de ejecución remota (`src/jarvis/application/remote_contract.py`)

Implementado y probado solo en local; **nada desplegado en el VPS**.

- Envío autenticado con HMAC-SHA256 sobre el cuerpo canónico; marca de tiempo (±120 s) y nonce de un solo uso.
- Idempotencia por `job_id`: reenviar tras un corte devuelve el mismo trabajo; otro cuerpo con el mismo id es
  conflicto.
- Permisos acotados: solo `codex`, `claude`, `hermes` y alcances `read_only`/`workspace_write`; nunca
  herramientas de escritorio. Cuotas de concurrencia y de tiempo de ejecución.
- Cancelación, estado y auditoría en JSONL que guarda hashes, no la petición.
- Transporte previsto: túnel WireGuard o Tailscale (ninguno instalado hoy), nunca un puerto público.
  Se elige y despliega solo con autorización expresa.

En el PC se quedan siempre: micrófono, palmadas, voz clonada, control de Windows, escritorio, memoria canónica
y permisos.
