/** The only daemon actions exposed by the command center. */
export type ControlAction = 'activate' | 'sleep'

export const CONTROL_LABELS: Record<ControlAction, { label: string; title: string; consequence: string }> = {
  activate: { label: 'Activar', title: 'Activar a Jarvis', consequence: 'Abre una sesión de voz, como con dos palmadas: Jarvis lanza el arranque configurado y empieza a escuchar.' },
  sleep: { label: 'Dormir', title: 'Mandar a Jarvis a dormir', consequence: 'Cierra la sesión de voz en curso. Jarvis vuelve al reposo.' },
}
