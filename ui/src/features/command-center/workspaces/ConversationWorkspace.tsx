import { useState } from 'react'
import { ConversationMessage } from '../../../components/jarvis/ConversationMessage'
import { SearchInput } from '../../../components/interaction/SearchInput'
import { EmptyState } from '../../../components/data/EmptyState'
import type { ConversationTurn } from '../../../protocol/events'

const time = (ts: number) => new Date(ts * 1000).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' })

/** Exchanges published by the Core (conversation.turn), with the route or model that answered each one. */
export function ConversationWorkspace({ turns }: { turns: readonly ConversationTurn[] }) {
  const [query, setQuery] = useState('')
  const needle = query.toLowerCase()
  const shown = turns.filter((turn) => `${turn.said} ${turn.reply}`.toLowerCase().includes(needle))

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', height: '100%' }}>
      <SearchInput label="Buscar en la conversación" placeholder="Buscar en la conversación…" value={query} onChange={(e) => setQuery(e.target.value)} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        {shown.length === 0 ? (
          <EmptyState
            title={turns.length ? 'Sin coincidencias' : 'Sin conversación en esta sesión'}
            description={turns.length ? 'Pruebe con otra búsqueda.' : 'Aquí aparecerá cada intercambio en cuanto Jarvis lo responda.'}
          />
        ) : (
          shown.flatMap((turn) => [
            <ConversationMessage key={`${turn.trace_id}-u`} message={{ id: `${turn.trace_id}-u`, role: 'you', author: 'Usted', timestamp: time(turn.ts), text: turn.said }} />,
            <ConversationMessage key={`${turn.trace_id}-j`} message={{ id: `${turn.trace_id}-j`, role: 'jarvis', author: `Jarvis · ${turn.provider}`, timestamp: time(turn.ts), text: turn.reply }} />,
          ])
        )}
      </div>
    </div>
  )
}
