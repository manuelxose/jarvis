import { useMemo, useState } from 'react'
import { Dialog as BaseDialog } from '@base-ui/react/dialog'
import dialogStyles from './Dialog.module.css'
import styles from './CommandPalette.module.css'

export interface Command {
  id: string
  label: string
  run: () => void
}

interface CommandPaletteProps {
  commands: Command[]
  open: boolean
  onOpenChange: (open: boolean) => void
}

/** Fuzzy rank: 0 starts with the query, 1 contains it, 2 has its characters in order, -1 no match. */
function rank(label: string, query: string): number {
  const text = label.toLowerCase()
  const at = text.indexOf(query)
  if (at >= 0) return at === 0 ? 0 : 1
  let matched = 0
  for (const char of text) if (char === query[matched]) matched++
  return matched === query.length ? 2 : -1
}

/** Commands run in this window since it opened, newest first: with an empty query they lead the list. */
let recent: string[] = []

/** Global keyboard-accessible command palette. Open state is owned by the caller so a Ctrl/Cmd+K shortcut can drive it. */
export function CommandPalette({ commands, open, onOpenChange }: CommandPaletteProps) {
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)

  const filtered = useMemo(() => {
    const needle = query.toLowerCase().trim()
    const order = (c: Command) => (recent.includes(c.id) ? recent.indexOf(c.id) : recent.length)
    return commands
      .map((command, index) => ({ command, index, score: needle ? rank(command.label, needle) : order(command) }))
      .filter((entry) => entry.score >= 0)
      .sort((a, b) => a.score - b.score || a.index - b.index)
      .map((entry) => entry.command)
  }, [commands, query])

  function run(command: Command) {
    recent = [command.id, ...recent.filter((id) => id !== command.id)].slice(0, 6)
    command.run()
    handleOpenChange(false)
  }

  function handleOpenChange(next: boolean) {
    if (!next) {
      setQuery('')
      setActiveIndex(0)
    }
    onOpenChange(next)
  }

  function handleQueryChange(next: string) {
    setQuery(next)
    setActiveIndex(0)
  }

  return (
    <BaseDialog.Root open={open} onOpenChange={handleOpenChange}>
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className={dialogStyles.backdrop} />
        <BaseDialog.Popup className={styles.popup} aria-label="Paleta de órdenes">
          <input
            autoFocus
            className={styles.input}
            placeholder="Escriba una orden…"
            value={query}
            role="combobox"
            aria-expanded="true"
            aria-controls="command-palette-list"
            aria-activedescendant={filtered[activeIndex] ? `cmd-${filtered[activeIndex].id}` : undefined}
            onChange={(e) => handleQueryChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') {
                e.preventDefault()
                setActiveIndex((i) => Math.min(i + 1, filtered.length - 1))
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setActiveIndex((i) => Math.max(i - 1, 0))
              } else if (e.key === 'Enter' && filtered[activeIndex]) {
                run(filtered[activeIndex])
              }
            }}
          />
          <ul className={styles.list} id="command-palette-list" role="listbox">
            {filtered.map((command, i) => (
              <li
                key={command.id}
                id={`cmd-${command.id}`}
                role="option"
                aria-selected={i === activeIndex}
                className={styles.option}
                onMouseEnter={() => setActiveIndex(i)}
                onClick={() => run(command)}
              >
                {command.label}
              </li>
            ))}
            {filtered.length === 0 && (
              <li style={{ padding: 'var(--space-3)', color: 'var(--text-secondary)', fontSize: 'var(--text-sm)' }}>Ninguna orden coincide</li>
            )}
          </ul>
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  )
}
