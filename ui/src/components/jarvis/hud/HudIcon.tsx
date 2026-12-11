/** Line icons drawn for this interface on a 24-unit grid. Decorative: the text beside them is the name. */
const PATHS = {
  helmet: 'M12 1.8c5 0 8 2.9 8 7.7v5.2l-2.3 5.5-2.9 2H9.2l-2.9-2L4 14.7V9.5C4 4.7 7 1.8 12 1.8Z M7 5.2l1.7 3.3h6.6L17 5.2 M7 5.2 5.7 9.3v5l2.2 5.2h8.2l2.2-5.2v-5L17 5.2 M7 11.7h3.7l-.5 1.3H7.5Z M17 11.7h-3.7l.5 1.3h2.7Z M9.7 22v-3.2l.8-1.6h3l.8 1.6V22',
  overview: 'M12 2.5a9.5 9.5 0 1 0 0 19 9.5 9.5 0 0 0 0-19Z M5.4 8.4h13.2L12 19Z M12 9.9a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z',
  conversation: 'M3 12h2 M7 8.5v7 M10.3 4.5v15 M13.7 7v10 M17 9.5v5 M19 12h2',
  memory: 'M7 6.5h10v11H7Z M10 9.5h4v5h-4Z M9 3.5v3 M12 3.5v3 M15 3.5v3 M9 17.5v3 M12 17.5v3 M15 17.5v3 M4 9h3 M4 12h3 M4 15h3 M17 9h3 M17 12h3 M17 15h3',
  system: 'M4 17.5a9 9 0 1 1 16 0 M12 14.5l4-5.5 M12 13a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z M4.8 11.5l1.8.6 M12 5.5v2 M19.2 11.5l-1.8.6',
  agents: 'M12 3l3.4 2v4L12 11 8.6 9V5Z M6 13l3.4 2v4L6 21l-3.4-2v-4Z M18 13l3.4 2v4L18 21l-3.4-2v-4Z M9.4 10.2 7.5 13.4 M14.6 10.2l1.9 3.2 M9.4 17h5.2',
  development: 'M8 6l-5.5 6L8 18 M16 6l5.5 6L16 18 M13.8 4l-3.6 16',
  media: 'M12 2.5l8.2 4.75v9.5L12 21.5l-8.2-4.75v-9.5Z M9.8 8.3v7.4l6-3.7Z',
  hermes: 'M12 21V9 M12 9 7 4 M12 9l5-5 M7 4H4v3 M17 4h3v3 M8 15h8 M9.5 18h5',
  control: 'M5 3l13 8-6 1.6L9.5 19Z M13.5 14l4.5 6',
  desktop: 'M3.5 5.5h12v9h-12Z M8.5 9.5h12v9h-12Z M3.5 8h12',
  settings: 'M12 8.2a3.8 3.8 0 1 0 0 7.6 3.8 3.8 0 0 0 0-7.6Z M12 2.5v3.2 M12 18.3v3.2 M2.5 12h3.2 M18.3 12h3.2 M5.3 5.3l2.2 2.2 M16.5 16.5l2.2 2.2 M18.7 5.3l-2.2 2.2 M7.5 16.5l-2.2 2.2',
} as const

export type HudIconName = keyof typeof PATHS

export function HudIcon({ name, size = 24 }: { name: HudIconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.3} strokeLinejoin="round" strokeLinecap="round" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} />
    </svg>
  )
}
