param(
    [switch]$ForceDependencies,
    [string]$PythonPath,
    # The voice loop in this console, with no sentinel and no desktop interface (the old behaviour of this script).
    [switch]$Foreground,
    [switch]$NoDesktop
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot
$Config = Join-Path $ProjectRoot "config.win.json"

function Find-JarvisPython {
    # An interpreter that can already run Jarvis. Checking takes a second; installing takes minutes and gigabytes,
    # so the installer only runs when none of these works.
    # shortcut: jarvis-m002-venv is where this PC's environment was built; set JARVIS_PYTHON for any other place.
    $candidates = @(
        $PythonPath,
        $env:JARVIS_PYTHON,
        (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
        (Join-Path $env:LOCALAPPDATA "jarvis-m002-venv\Scripts\python.exe")
    )
    foreach ($python in $candidates) {
        if (-not $python -or -not (Test-Path $python)) { continue }
        & $python -c "import importlib.util as u, sys; sys.exit(0 if all(u.find_spec(m) for m in ('sounddevice', 'faster_whisper', 'psutil')) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { return $python }
    }
    return $null
}

function Test-Sentinel {
    $port = (Get-Content $Config -Raw | ConvertFrom-Json).daemon.control_port
    $client = New-Object Net.Sockets.TcpClient
    try { $client.Connect("127.0.0.1", $port); return $true } catch { return $false } finally { $client.Dispose() }
}

$python = if ($ForceDependencies) { $null } else { Find-JarvisPython }
if (-not $python) {
    $bootstrapArgs = @{}
    if ($ForceDependencies) { $bootstrapArgs["ForceDependencies"] = $true }
    if ($PythonPath) { $bootstrapArgs["PythonPath"] = $PythonPath }
    & ".\bootstrap.ps1" @bootstrapArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $python = Find-JarvisPython
    if (-not $python) { Write-Host "[JARVIS][ERROR] No hay un entorno de Python que pueda ejecutar Jarvis." -ForegroundColor Red; exit 1 }
}

$env:COQUI_TOS_AGREED = "1"
if ($Foreground) {
    $env:PYTHONPATH = Join-Path $ProjectRoot "src"
    & $python -m jarvis --config $Config run
    exit $LASTEXITCODE
}

if (Test-Sentinel) {
    Write-Host "[JARVIS] El centinela ya estaba en marcha." -ForegroundColor Cyan
} else {
    # pythonw: no console to keep open, and closing a terminal does not take Jarvis with it.
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"
    if (-not (Test-Path $pythonw)) { $pythonw = $python }
    Start-Process $pythonw -ArgumentList "`"$(Join-Path $ProjectRoot 'scripts\jarvis_daemon.pyw')`"", "--config", "`"$Config`"" -WorkingDirectory $ProjectRoot -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-Sentinel)) {
        if ((Get-Date) -gt $deadline) {
            Write-Host "[JARVIS][ERROR] El centinela no responde. Registro: $env:LOCALAPPDATA\jarvis\logs\daemon.log" -ForegroundColor Red
            exit 1
        }
        Start-Sleep -Milliseconds 500
    }
    Write-Host "[JARVIS] Centinela en marcha: dos palmadas o el atajo para activarlo." -ForegroundColor Cyan
}

if (-not $NoDesktop) {
    $desktop = Join-Path $ProjectRoot "desktop"
    $running = Get-CimInstance Win32_Process -Filter "Name='electron.exe'" | Where-Object { $_.CommandLine -like "*$desktop*" -and $_.CommandLine -notlike "*--user-data-dir=*" }
    $electron = Get-ChildItem (Join-Path $env:LOCALAPPDATA "jarvis\electron-runtime") -Filter electron.exe -Recurse -Depth 1 -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1
    if ($running) {
        Write-Host "[JARVIS] La interfaz ya estaba abierta." -ForegroundColor Cyan
    } elseif ($electron -and (Test-Path (Join-Path $ProjectRoot "ui\dist\index.html"))) {
        Start-Process $electron.FullName -ArgumentList "`"$desktop`""
        Write-Host "[JARVIS] Interfaz abierta." -ForegroundColor Cyan
    } else {
        Write-Host "[JARVIS] Interfaz no instalada (falta el runtime de Electron o ui\dist); el centinela funciona sin ella." -ForegroundColor Yellow
    }
}
exit 0
