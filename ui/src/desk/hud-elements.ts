/** The readouts of the ambient HUD. Each can be hidden from the Desktop module; ids are stored in the shell state. */
export const HUD_ELEMENTS = [
  { id: 'clock', name: 'Clock' },
  { id: 'state', name: 'Assistant state' },
  { id: 'host', name: 'Processor, memory, graphics' },
  { id: 'voice', name: 'Voice level' },
  { id: 'runs', name: 'Active runs' },
  { id: 'last', name: 'Last activity' },
] as const
