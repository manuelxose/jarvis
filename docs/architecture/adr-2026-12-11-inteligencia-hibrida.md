# ADR 2026-12-11 — Inteligencia híbrida, memoria persistente y compañero de escritorio

Estado: aceptada e implementada (rama `jarvis-r01-r06`). Sustituye la decisión implícita de «un solo
modelo local de 3B en CPU para todo».

## Contexto medido (no supuesto)

| Recurso | Valor medido el 2026-12-11 |
|---|---|
| CPU | Intel i7-12700H, 14 núcleos / 20 hilos |
| RAM | 15,7 GB instalados; 4,8 GB libres con el uso habitual |
| GPU | RTX 3070 Laptop, 8 GB VRAM; ~5,0–5,2 GB ya ocupados (voz clonada residente + escritorio) |
| Otros adaptadores | Iris Xe, 2 × DisplayLink, 3 monitores |
| Modelos Ollama instalados | `qwen2.5:3b-instruct`, `mistral:7b-instruct`; descargados con permiso: `qwen3.5:2b`, `qwen3.5:4b`, `gemma3:4b` |
| Proveedores en la nube | `DEEPSEEK_API_KEY` presente; `/models` devuelve `deepseek-flash` y `deepseek-v4-pro` |

Banco de pruebas: `scripts/llm_bench.py` (mismo prompt de identidad para todos, 2 ejecuciones en caliente
por pregunta). Datos crudos y respuestas: `docs/bench/llm-2026-12-11.json` y, para los modelos descargados después, `docs/bench/llm-2026-12-11-local.json` (Qwen 3.5 con `think: false`).

| Candidato | TTFT p50 | Total típico | «3 reuniones de 45 min desde las 9:30» | Juicio |
|---|---|---|---|---|
| `deepseek-flash` (sin razonamiento) | 702 ms | 0,75–1,3 s | 11:45 ✔ | Ingenioso, preciso, sin repetir ejemplos |
| `deepseek-v4-pro` (razonamiento) | 3 153 ms | 2–6,6 s | 11:45 ✔ | Muy bueno; demasiado lento para voz por defecto |
| `qwen2.5:3b` CPU | 210 ms | 0,6–4,4 s | 11:15 ✘ | Repite literalmente el ejemplo del prompt; consejo técnico erróneo |
| `qwen2.5:3b` GPU | 46 ms | 0,2–2,2 s | 11:00 ✘ | Igual de flojo; además compite por VRAM con la voz |
| `qwen3.5:2b` GPU | 144 ms | 1,2–2,0 s | 8:30 ✘ | Inventa reuniones y viajes; charla incoherente («la casa tiene vida propia») |
| `qwen3.5:4b` GPU | 321 ms | 1,3–2,4 s | 11:00 ✘ | Buen tono, pero inventa riesgos técnicos genéricos |
| `qwen3.5:4b` CPU | 5 034 ms | 3–15,7 s | «11:15» ✘ | Demasiado lento para voz |
| `gemma3:4b` GPU (no‑Qwen) | 343 ms | 0,7–0,8 s | 10:15 ✘ | Breve y en el personaje, pero copia el ejemplo del prompt y lo entrecomilla; 3,4 GB de VRAM no caben junto a la voz |

Precio oficial (página de DeepSeek, tarifa pico, la conservadora): Flash 0,30 $/M entrada, 1,20 $/M salida.

## Decisión

1. **Nivel 0 — determinista.** Nueva herramienta `calculate` (`src/jarvis/adapters/tools/calculator.py`):
   porcentajes, + − × ÷, potencias y raíces, evaluadas con `Fraction` sobre el AST (sin `eval`).
   El enrutador solo la elige si **toda** la frase es aritmética, así «pon el volumen al 50» sigue siendo una orden.
   «¿Cuánto es el 15 por ciento de 240?» → «El resultado es 36.» en ~3 ms, sin modelo.
2. **Nivel 2 — conversación en la nube:** `deepseek-flash` con `thinking: {type: disabled}` como primer
   proveedor (`config.local.json`, ignorado por git; la clave se lee de `${DEEPSEEK_API_KEY}`), tope diario 1 $.
3. **Nivel 1 — respaldo local:** `qwen2.5:3b` en CPU se mantiene detrás en la cadena: Jarvis sigue
   respondiendo sin red. En CPU porque la GPU está ocupada por la voz clonada (medido).
4. **Memoria persistente:** la tienda SQLite+FTS5 existía pero nadie escribía en ella. Ahora cada
   intercambio conversacional se guarda, «recuerda que…» guarda un hecho a largo plazo, y la búsqueda
   descarta palabras vacías (antes «que», «de», «el» habrían recuperado turnos al azar).
5. **Identidad única:** `src/jarvis/identity.py` (versionada) alimenta el prompt de voz y el del hijo de
   Hermes, que antes usaba «Eres Jarvis, asistente en español.».
6. **Evento `conversation.turn`:** el Core publica cada intercambio (texto dicho, respuesta, proveedor).
   Se excluye del registro JSONL en disco; la Mini expandida y el módulo Conversación lo muestran.
7. **Escritorio:** icono derivado del render real del reactor (`desktop/scripts/build-icons.mjs` →
   `desktop/assets/jarvis.ico`), `AppUserModelID` estable, y arrastre de la Mini movido al proceso
   principal (ver «Arrastre» abajo).

## Arrastre de la Mini: por qué no `-webkit-app-region`

La ventana Mini alterna `setIgnoreMouseEvents` para dejar pasar los clics fuera del reactor. En Windows,
una región `drag` es área no cliente: al entrar en ella el renderer pierde el ratón, la interoperabilidad
lo interpreta como «salir», vuelve a ignorar el ratón… y el arrastre falla. Ahora el renderer distingue
clic / doble clic / arrastre (umbral de 4 px) y envía `overlay:drag start|end`; el proceso principal mueve
la ventana con el cursor en su sondeo de 16 ms ya existente, ajusta a los bordes del área de trabajo
(16 px) y guarda la posición una sola vez al soltar (antes escribía el fichero de estado en cada `move`).

## Descartado / pendiente

- **Qwen 3.5 2B/4B y `gemma3:4b`:** medidos; ninguno acierta la pregunta de razonamiento y los que van
  rápidos necesitan la GPU que ocupa la voz. El respaldo sigue siendo `qwen2.5:3b` en CPU (210 ms). No se
  midieron Qwen 3.5 0,8B (aún más pequeño) ni 9B (no cabe en la VRAM libre).
- **Nivel 3 (`deepseek-v4-pro`) en el enrutador:** medido y disponible, pero aún no hay ruta que lo elija.
- **Modos de enrutado (offline, mínima latencia…), Codex, Claude Code, OpenClaw, VPS:** no implementados.
