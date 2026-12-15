import { useEffect, useRef, useState } from 'react'
import type { DesktopSettings } from '../../../shell/jarvis-desktop'
import { Panel } from '../../../components/layout/Panel'
import { Badge } from '../../../components/foundations/Badge'
import { Button } from '../../../components/foundations/Button'

const SHORTCUT_LABEL: Record<DesktopSettings['shortcuts'][number]['action'], string> = {
  toggleOverlay: 'Mostrar u ocultar el modo compacto', toggleCommandCenter: 'Mostrar u ocultar el Centro de mando', toggleHud: 'Mostrar u ocultar el HUD ambiental',
  commandPalette: 'Abrir la paleta de órdenes', recover: 'Recuperar la interfaz',
}

export function SettingsWorkspace() {
  const bridge = window.jarvisDesktop?.settings
  const [settings, setSettings] = useState<DesktopSettings | null>(null)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const active = useRef(false)
  const busy = useRef(false)

  useEffect(() => {
    if (!bridge) return
    active.current = true
    let live = true, notified = false, expired = false
    const unavailable = () => { if (live && !notified) setMessage('Ajustes de escritorio no disponibles. Pruebe a abrir Ajustes de nuevo.') }
    const timer = window.setTimeout(() => { expired = true; if (!notified) unavailable() }, 2000)
    let unsubscribe: (() => void) | undefined
    try {
      unsubscribe = bridge.onChanged(value => { if (live) { notified = true; setSettings(value); setMessage('') } })
      void bridge.get().then(value => {
        if (!live || notified || expired) return
        if (value) { setSettings(value); setMessage('') } else unavailable()
      }).catch(unavailable).finally(() => window.clearTimeout(timer))
    } catch { queueMicrotask(unavailable); window.clearTimeout(timer) }
    return () => { live = false; active.current = false; window.clearTimeout(timer); unsubscribe?.() }
  }, [bridge])

  async function toggleLogin() {
    if (!bridge || !settings || busy.current) return
    busy.current = true
    setPending(true)
    setMessage('')
    // Bound the wait; never display an optimistic OS preference.
    let timer: number | undefined
    try {
      const result = await Promise.race([
        bridge.setLaunchAtLogin(!settings.launchAtLogin),
        new Promise<null>(resolve => { timer = window.setTimeout(() => resolve(null), 2000) }),
      ])
      if (!active.current) return
      if (result) {
        setSettings(result)
        setMessage(result.launchAtLogin !== settings.launchAtLogin ? 'Preferencia de inicio de sesión guardada.' : 'La preferencia de inicio de sesión no ha cambiado. Revise los registros de arranque del escritorio.')
      } else setMessage('Preferencia de inicio de sesión no disponible. Inténtelo de nuevo.')
    } catch { if (active.current) setMessage('Preferencia de inicio de sesión no disponible. Inténtelo de nuevo.') }
    finally { window.clearTimeout(timer); busy.current = false; if (active.current) setPending(false) }
  }

  return (
    <>
    {bridge && <Panel title="Escritorio">
      <Button type="button" role="switch" aria-checked={settings?.launchAtLogin ?? false} disabled={!settings || pending} onClick={() => { void toggleLogin() }}>
        Abrir Jarvis al iniciar sesión
      </Button>
      <p>Desactivado por defecto. Si se activa, Jarvis arranca oculto en la bandeja.</p>
      {settings && <ul>{settings.shortcuts.map(shortcut => <li key={shortcut.action}>
        {SHORTCUT_LABEL[shortcut.action]}: <code>{shortcut.accelerator}</code>{' '}
        <Badge tone={shortcut.registered ? 'info' : undefined}>{shortcut.registered ? 'Registrado' : 'No disponible'}</Badge>
      </li>)}</ul>}
      <p>Aquí los atajos son de solo lectura. Se configuran en <code>window-state.json</code>, en la carpeta userData del escritorio; después hay que reiniciar la aplicación.</p>
      {message && <p role="status">{message}</p>}
    </Panel>}
    </>
  )
}
