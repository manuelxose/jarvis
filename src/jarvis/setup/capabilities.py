"""Capability Registry.

Everything Jarvis can do for its owner is one ``register`` call here. Onboarding and the
Configuration Center build their capability stages from this list, so a capability added in a
future release is explained, offered and health-checked without touching the configurator.
A disabled capability blocks its tools in the gateway (``desktop.disabled_tools``), starts no
service and installs no component.
"""

from __future__ import annotations

import shutil
from typing import Any, Callable, Optional

REGISTRY: dict[str, dict[str, Any]] = {}
STATUSES = ("functional", "partial", "planned")
RISKS = ("low", "medium", "high")


def register(capability: dict[str, Any]) -> None:
    """Add a capability. Missing descriptive fields are an error: nothing is offered unexplained."""
    required = ("id", "group", "name", "description", "examples", "status", "components", "permissions", "network",
                "data_access", "cost", "risk", "tools")
    missing = [key for key in required if key not in capability]
    if missing or capability["status"] not in STATUSES or capability["risk"] not in RISKS:
        raise ValueError(f"capability {capability.get('id')!r} is incomplete: {missing}")
    REGISTRY[capability["id"]] = {"hardware": "", "demo": None, "config": [], "check": None, "default": True, **capability}


def _which(*names: str) -> Callable[[dict[str, Any]], tuple[bool, str]]:
    def check(_facts: dict[str, Any]) -> tuple[bool, str]:
        missing = [name for name in names if not shutil.which(name)]
        return (not missing, "disponible" if not missing else "no se encuentra: " + ", ".join(missing))
    return check


def _runtime(_facts: dict[str, Any]) -> tuple[bool, str]:
    python = (_facts.get("runtime") or {}).get("python")
    return (bool(python), "motor de Jarvis instalado" if python else "se activará al terminar la instalación")


# group -> (stage title, plain introduction). One onboarding stage per group.
GROUPS = {
    "computer": ("Control del ordenador", "Puedo manejar su ordenador por usted: abrir y cerrar aplicaciones, ordenar ventanas, ajustar el sonido o buscar archivos."),
    "web": ("Navegación web", "Puedo abrir páginas, buscar información y leerle lo que encuentro, en un navegador separado del suyo."),
    "agents": ("Agentes autónomos", "Para trabajos largos puedo encargar la tarea a un ayudante especializado que trabaja por su cuenta y me entrega el resultado."),
    "development": ("Desarrollo de software", "Si programa, puedo abrir sus proyectos, lanzar pruebas y encargar cambios de código."),
    "automation": ("Automatizaciones", "Puedo repetir tareas por usted: a una hora, cuando ocurre algo o cuando me lo pida."),
}

register({
    "id": "apps_windows", "group": "computer", "name": "Aplicaciones y ventanas",
    "description": "Abrir y cerrar aplicaciones, enfocar, minimizar, mover ventanas entre monitores y guardar disposiciones.",
    "examples": ["«Jarvis, abre Spotify»", "«Jarvis, mueve Chrome al monitor dos»", "«Jarvis, guarda esta disposición como trabajo»"],
    "status": "functional", "components": ["core"], "permissions": ["Enviar órdenes a las ventanas de su sesión"],
    "network": "No necesita Internet", "data_access": "Títulos de las ventanas abiertas y aplicaciones instaladas",
    "cost": "Sin coste", "risk": "low", "check": _runtime,
    "tools": ["open_application", "app_close", "window_*", "windows_list", "virtual_desktop", "apps_installed", "monitors_list"],
    "demo": {"id": "window", "say": "Permítame mostrarle un ejemplo utilizando una ventana de prueba: abriré el Bloc de notas, lo moveré y lo cerraré.",
             "reversible": True},
})
register({
    "id": "audio_media", "group": "computer", "name": "Sonido y multimedia",
    "description": "Subir y bajar el volumen, silenciar y controlar la música que esté sonando.",
    "examples": ["«Jarvis, sube el volumen»", "«Jarvis, siguiente canción»"],
    "status": "functional", "components": ["core"], "permissions": ["Cambiar el volumen del sistema"], "network": "No necesita Internet",
    "data_access": "Ninguno", "cost": "Sin coste", "risk": "low", "check": _runtime,
    "tools": ["volume_*", "mute", "unmute", "media_*", "audio_devices", "music"],
})
register({
    "id": "files", "group": "computer", "name": "Archivos y carpetas",
    "description": "Buscar, leer, mover, ordenar y archivar ficheros dentro de las carpetas que usted autorice. Borrar siempre pide confirmación.",
    "examples": ["«Jarvis, ordena la carpeta de descargas»", "«Jarvis, busca el contrato de alquiler»"],
    "status": "functional", "components": ["core"], "permissions": ["Leer y modificar archivos en las carpetas autorizadas"],
    "network": "No necesita Internet", "data_access": "Nombres y contenido de los archivos de las carpetas autorizadas",
    "cost": "Sin coste", "risk": "medium", "check": _runtime,
    "tools": ["file", "file_*", "archive", "directory_organize", "clipboard"],
    "config": [{"id": "scopes", "type": "folders", "label": "Carpetas donde puedo trabajar sin preguntarle cada vez",
                "config": "desktop.authorized_scopes", "default": [], "portable": False}],
})
register({
    "id": "system", "group": "computer", "name": "Información y servicios del sistema",
    "description": "Consultar uso de procesador, memoria, disco y red, ver procesos y servicios, y reiniciar los servicios que usted indique.",
    "examples": ["«Jarvis, ¿cómo va el sistema?»", "«Jarvis, ¿qué está usando la gráfica?»"],
    "status": "functional", "components": ["core"], "permissions": ["Leer el estado del sistema", "Terminar procesos (siempre con confirmación)"],
    "network": "No necesita Internet", "data_access": "Nombres de procesos y uso de recursos", "cost": "Sin coste", "risk": "medium", "check": _runtime,
    "tools": ["system_*", "process_*", "gpu_processes", "network_*", "disk_usage", "event_log", "services_list", "startup_apps", "service_restart", "screenshot"],
})
register({
    "id": "ui_automation", "group": "computer", "name": "Manejar aplicaciones por usted",
    "description": "Pulsar botones, escribir y leer dentro de otras aplicaciones mediante las funciones de accesibilidad de Windows y, si hace falta, mirando la ventana.",
    "examples": ["«Jarvis, pulsa Guardar en la ventana de Word»", "«Jarvis, ¿qué pone en la ventana de Ajustes?»"],
    "status": "functional", "components": ["core"], "permissions": ["Usar el ratón y el teclado en su sesión", "Capturar la ventana que usted nombre"],
    "network": "No necesita Internet", "data_access": "El contenido visible de la ventana que usted nombre, solo en ese momento",
    "cost": "Sin coste", "risk": "medium", "check": _runtime, "tools": ["ui_*", "screen_*"],
})
register({
    "id": "browser", "group": "web", "name": "Navegar y leer páginas",
    "description": "Abrir sitios, buscar, leer páginas y rellenar formularios que usted autorice, en un perfil de navegador propio: no ve sus sesiones ni sus contraseñas.",
    "examples": ["«Jarvis, navega a wikipedia.org»", "«Jarvis, léeme la página»"],
    "status": "functional", "components": ["core", "browser"], "permissions": ["Abrir un navegador aislado"],
    "network": "Necesita Internet", "data_access": "Las páginas que usted le pida abrir. Nunca rellena campos de contraseña ni de pago.",
    "cost": "Sin coste", "risk": "medium", "check": _runtime, "tools": ["browser_*", "open_url", "web_search"],
})
register({
    "id": "agents", "group": "agents", "name": "Encargar tareas a agentes",
    "description": "Delegar un trabajo largo (investigar, preparar un informe, cambiar código) en un agente que trabaja en segundo plano. Las tareas que modifican algo esperan su aprobación.",
    "examples": ["«Jarvis, encarga a Hermes que resuma las novedades de esta carpeta»", "«Jarvis, ¿en qué estás?»"],
    "status": "partial", "components": ["core"], "permissions": ["Ejecutar el agente elegido dentro de una carpeta de trabajo aislada"],
    "network": "Depende del agente: los externos envían la tarea a su proveedor", "data_access": "El texto del encargo y la carpeta del proyecto que usted indique",
    "cost": "Los agentes externos consumen su propia cuenta o suscripción", "risk": "high", "check": _runtime, "tools": ["delegate*", "task_*", "hermes*"],
    "default": False,
})
register({
    "id": "dev_tools", "group": "development", "name": "Proyectos, terminal y editor",
    "description": "Abrir proyectos en VS Code, abrir una terminal, lanzar git, npm o pytest en una carpeta autorizada y ver qué repositorios tienen cambios.",
    "examples": ["«Jarvis, abre el proyecto jarvis»", "«Jarvis, ¿qué repositorios tienen cambios?»"],
    "status": "functional", "components": ["core"], "permissions": ["Ejecutar órdenes de desarrollo en las carpetas autorizadas"],
    "network": "No necesita Internet", "data_access": "Sus carpetas de proyectos", "cost": "Sin coste", "risk": "medium",
    "check": _which("git", "code"), "tools": ["run_command", "terminal_open", "vscode_open", "project_*", "repos_status", "workspace"],
    "default": False,
})
register({
    "id": "automations", "group": "automation", "name": "Rutinas y automatizaciones",
    "description": "Rutinas programadas o disparadas por un suceso, creadas por voz, y procedimientos aprendidos viéndole hacerlos. Puede verlas, pausarlas, editarlas y borrarlas.",
    "examples": ["«Jarvis, todos los días a las nueve abre el correo»", "«Jarvis, aprende un procedimiento llamado informe»", "«Jarvis, pausa las automatizaciones»"],
    "status": "functional", "components": ["core"], "permissions": ["Ejecutar sin preguntar solo acciones reversibles; el resto se rechaza si usted no está"],
    "network": "No necesita Internet", "data_access": "Las definiciones de sus rutinas", "cost": "Sin coste", "risk": "medium", "check": _runtime,
    "tools": ["automation_*", "procedure", "notify"],
    "demo": {"id": "automation", "say": "Voy a crear una rutina de prueba que solo muestra un aviso, se la enseño y la borro.", "reversible": True},
})

# Agents the runtime has adapters for; probed, never assumed. status is the adapter's own maturity.
AGENTS = (
    {"id": "hermes", "name": "Hermes (local)", "command": "ollama", "location": "local", "status": "functional",
     "note": "Agente local incluido: trabaja con el modelo de este equipo, sin enviar nada fuera."},
    {"id": "codex", "name": "Codex", "command": "codex", "location": "cloud", "status": "functional", "note": "Agente de programación de OpenAI; usa su propia cuenta."},
    {"id": "claude", "name": "Claude Code", "command": "claude", "location": "cloud", "status": "functional", "note": "Agente de programación de Anthropic; usa su propia cuenta."},
    {"id": "hermes_nous", "name": "Hermes Agent (Nous)", "command": "hermes", "location": "local", "status": "partial", "note": "Agente general; Jarvis le pasa el contexto de forma mediada."},
    {"id": "openclaw", "name": "OpenClaw", "command": "openclaw", "location": "local", "status": "partial", "note": "Necesita su pasarela en marcha; se detecta pero no se instala."},
)


def probe_agents() -> list[dict[str, Any]]:
    """Which agent programs are actually on this computer. Absent ones stay listed as not installed."""
    return [{**agent, "installed": bool(shutil.which(agent["command"]))} for agent in AGENTS]


def describe(facts: Optional[dict[str, Any]] = None, enabled: Optional[dict[str, bool]] = None) -> list[dict[str, Any]]:
    """Every capability as plain data for the interface, with its live health check."""
    rows = []
    for capability in REGISTRY.values():
        ok, detail = capability["check"](facts or {}) if capability["check"] else (True, "")
        rows.append({**{k: v for k, v in capability.items() if k != "check"}, "healthy": ok, "health": detail,
                     "enabled": (enabled or {}).get(capability["id"], capability["default"])})
    return rows


def disabled_tools(enabled: dict[str, bool]) -> list[str]:
    """Tool name patterns the gateway must refuse for the capabilities the owner turned off."""
    blocked: list[str] = []
    for capability in REGISTRY.values():
        if not enabled.get(capability["id"], capability["default"]):
            blocked.extend(capability["tools"])
    keep = {pattern for c in REGISTRY.values() if enabled.get(c["id"], c["default"]) for pattern in c["tools"]}
    return sorted(set(blocked) - keep)


def components(enabled: dict[str, bool]) -> set[str]:
    """Installable components the enabled capabilities need."""
    return {component for c in REGISTRY.values() if enabled.get(c["id"], c["default"]) for component in c["components"]}
