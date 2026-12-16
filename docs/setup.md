# Setup, onboarding and the Configuration Center

One state machine decides what Jarvis asks, installs and enables. The guided
setup, the voice answers and the permanent Configuration Center are three
views of it; none of them holds logic of its own.

## Pieces

| Piece | Where | Role |
| --- | --- | --- |
| Engine | `src/jarvis/setup/` (stdlib only) | Stages, hardware discovery, model catalogue and recommendation, capability registry, install plan with checkpoints, calibration, profiles. |
| Service | `python -m jarvis.setup.service` | JSON lines on stdio. A closed list of named operations (`OPS`); long jobs report `<name>.done` events. |
| Bridge | `desktop/src/setup-bridge.js` | Spawns the service and forwards operations. Started on first use; restarted on the next call if it dies. |
| Screen | `ui/src/desk/setup/` (module `setup`) | Renders whatever stage the engine returns. Guide while setup is unfinished, Configuration Center afterwards. |
| Installer | `desktop/package.json` → `build`, `desktop/scripts/stage-runtime.cjs` | Per-user NSIS installer with Electron, the UI, the Python sources, CPython 3.11 and `uv`. |

On a normal run the shell asks the service for `state`; when `finished` is
false it opens the Setup panel. The same panel is in the module list
afterwards.

## The voice of the guide

The guide speaks with the Windows voice until a cloned voice exists, because
nothing else is installed yet. Once the voice in use is a cloned one (the
owner's choice in the Voice step, or the configuration already in force), the
screen asks the service to speak (`voice.say`): the service keeps one narrator
process with the model loaded (`python -m jarvis.setup.demo narrate`) and
returns the audio. If there is no cloned voice, or it fails, the screen falls
back to the Windows voice.

Measured on the development computer with the installed copy (2026-12-16,
profile `owner-1.7b`): 112 s for the first sentence, model load included, and
4.4 s for the next one (4.8 s of audio). The screen says the voice is loading.

The narrator loads its own copy of the voice model: about 4.7 GB of VRAM for
the 1.7B model, about 2.5 GB for the 0.6B in x-vector mode. It leaves after
three idle minutes and whenever an audition, a benchmark or a check starts.
Known limit: it does not check whether Jarvis is running. Two copies of the
1.7B do not fit in 8 GB, so opening the guide while Jarvis is speaking can make
either of them slow or fail.

## Trust boundary

- The renderer sends an operation **name** and a plain JSON object. It never
  sends a command, an executable or a path to run. The bridge checks the name
  against the list the service announced (`ready.ops`) and caps the payload at
  256 KB; the service validates every argument again.
- `setup:call` is refused to the overlay and to any frame the shell does not
  own (`owned(event)` in `main.js`).
- Secrets go to Windows Credential Manager (`secret.set`); they are never
  written to `settings.json`, to an exported profile or to a log.
- Destructive operations need a word typed by the owner (`BORRAR`,
  `RESTABLECER`), checked by the service, not by the screen.
- Cloning a voice needs the consent checkbox; the service refuses without it.
- Only local models can be measured from the screen. Measuring a cloud model
  costs money and is refused by the service.
- Model output never reaches the install plan: the plan is built from the
  owner's stored decisions and the pinned lines of `requirements.txt`.
- Microphone and camera permissions stay denied in the renderer. The
  microphone test and voice answers run in the service with the Windows
  recognizer, on this computer.

## Data

`JARVIS_DATA_DIR`, or `%LOCALAPPDATA%\jarvis`:

- `settings.json` — decisions, versioned, written atomically, with `.bak`.
- `config/config.json`, `persona.json` — generated from the decisions.
- `runtime/venv` — the runtime's own Python environment, built by `uv`.

## Building the installer

```powershell
cd desktop
npm install
npm run dist
```

`npm run dist` builds the UI, stages CPython 3.11 and `uv` into
`desktop/build/python` (uv downloads a relocatable CPython and verifies its
checksum) and writes `desktop/release/Jarvis-Setup-<version>.exe`.

Installed layout (`resources/`): `app.asar` (shell), `ui/dist`, `src/jarvis`,
`scripts/jarvis_daemon.pyw`, `config.win.json` (the shipped defaults),
`requirements*.txt`, `python/` (CPython 3.11 and `uv.exe`). The setup service runs on the bundled Python, and the runtime venv
is created from it, so the first run needs no Python on the computer. The
packages of the runtime and the models are still downloaded during setup.

Known limits:

- The installer is **not code-signed**: Windows SmartScreen warns on first
  run. Signing needs a certificate the project does not have.
- It has not been run on a clean virtual machine.
- An installer started from a folder marked with a Low integrity label (a
  sandboxed build folder, for instance) cannot write to `%TEMP%`, `AppData` or
  the registry: it fails with "Error writing temporary file" (exit code 2) or,
  with `TEMP` moved, ends with exit code 0 and installs nothing. `icacls` shows
  the label. Copy the installer to an ordinary folder and run it there.
- `Jarvis.exe` keeps Electron's version metadata unless `rcedit` runs, which
  needs symlink privilege on the build machine.

## What a clean installation found (2026-12-12)

Two installs into an empty data folder, through the real service, on the
development computer (RTX 3070 Laptop 8 GB, 16 GB RAM):

1. `faster-whisper` 1.0.3 imports `requests` without declaring it: listening
   failed after a clean install. `requests` is now pinned.
2. `pycaw` and `playwright` were used by the code and missing from
   `requirements.txt`.
3. A runtime that works with reduced function was reported as failed.
4. The clean test borrowed the developer's venv; with `JARVIS_DATA_DIR` set,
   only that folder's runtime counts.

After the fixes: install in about one minute (models already on disk), 0
failed checks, 3 degraded (agents off, network not probed), 4 left to the
owner (claps, wake word, emergency key, live microphone).

## What running the installer found (2026-12-14)

`Jarvis-Setup-0.1.0.exe` installed silently for the current user on the
development computer (Windows 11, no administrator rights asked): 2063 files,
458 MB, Desktop and Start-menu shortcuts, uninstall entry, bundled Python
3.11.16 and uv. Installing again over it worked. The installed app, started
with its own profile and data folder, launched the setup service on the
bundled Python and opened the guide by itself.

1. `config.win.json` was missing from the package: the first "Continuar" of
   the guide failed with "No such file or directory". It is now shipped, and a
   test checks the list.
2. The guide opened at 420x520, the size of an unplaced panel. It now opens at
   960x760.

Not exercised on the installed copy: the installation step of the guide
(runtime, models, start with Windows), the uninstaller, and a computer that
never had Jarvis.

## Not built

- Voice commands that change settings while Jarvis runs ("Jarvis, cambia tu
  voz"): the Configuration Center is the only way to reconfigure.
- Clap, wake-word and persona tests inside the screen: the owner runs them.
- Automatic application updates of the desktop shell.
