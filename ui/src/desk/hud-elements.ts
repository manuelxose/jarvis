/** The readouts of the ambient HUD. Each can be hidden from the Desktop module; ids are stored in the shell state. */
export const HUD_ELEMENTS = [
  { id: 'clock', name: 'Reloj' },
  { id: 'state', name: 'Estado del asistente' },
  { id: 'host', name: 'Procesador, memoria y gráfica' },
  { id: 'voice', name: 'Nivel de voz' },
  { id: 'runs', name: 'Ejecuciones en curso' },
  { id: 'last', name: 'Última actividad' },
] as const
