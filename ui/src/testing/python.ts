// Windows installs `python`, not `python3`; JARVIS_PYTHON names the project's own interpreter.
export const PYTHON = process.env.JARVIS_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3')
