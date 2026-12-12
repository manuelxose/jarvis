// Stages what the installer ships besides Electron: a standalone CPython 3.11 (for the setup service and as the base of the
// runtime venv) and uv (which builds that venv). Both come from uv itself, which verifies the checksum of the Python it fetches.
// Output: desktop/build/python/{python.exe, uv.exe, ...}. Run by `npm run dist`.
'use strict'
const fs = require('node:fs'), path = require('node:path')
const { execFileSync } = require('node:child_process')

const PYTHON = '3.11'
const build = path.join(__dirname, '..', 'build'), stage = path.join(build, 'python-stage'), out = path.join(build, 'python')
const run = (file, args) => execFileSync(file, args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] }).trim()

function main() {
  const uv = fs.realpathSync(run(process.platform === 'win32' ? 'where' : 'which', ['uv']).split(/\r?\n/)[0])
  fs.mkdirSync(stage, { recursive: true })
  // Managed and relocatable (python-build-standalone); an installed system Python is not.
  execFileSync(uv, ['python', 'install', PYTHON, '--install-dir', stage, '--no-bin', '--no-registry'], { stdio: 'inherit' })
  const found = fs.readdirSync(stage).filter(name => name.startsWith(`cpython-${PYTHON}`) && fs.existsSync(path.join(stage, name, 'python.exe'))).sort().pop()
  if (!found) throw new Error(`uv did not leave a CPython ${PYTHON} in ${stage}`)
  fs.rmSync(out, { recursive: true, force: true })
  fs.cpSync(fs.realpathSync(path.join(stage, found)), out, { recursive: true, filter: source => !/[\\/](__pycache__|test|idlelib|tkinter|turtledemo)$/.test(source) && !/[\\/]tcl$/.test(source) })
  fs.copyFileSync(uv, path.join(out, 'uv.exe'))
  const version = run(path.join(out, 'python.exe'), ['-c', 'import sys, json, sqlite3, ssl, ctypes; print(sys.version.split()[0])'])
  if (!version.startsWith(PYTHON + '.')) throw new Error(`staged Python is ${version}, expected ${PYTHON}`)
  console.log(`staged CPython ${version} and ${run(path.join(out, 'uv.exe'), ['--version'])} in ${out}`)
}

main()
