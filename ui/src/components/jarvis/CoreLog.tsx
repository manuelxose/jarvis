import { useEffect, useState } from 'react'
import type { VisualCoreSource } from '../../services/visual-core-service'
import { Timeline, type TimelineEvent } from '../data/Timeline'

const MAX_ENTRIES = 12

/** The real state changes of this session, newest first. Nothing is stored or replayed. */
export function CoreLog({ core }: { core: VisualCoreSource }) {
  const [entries, setEntries] = useState<TimelineEvent[]>([])

  useEffect(() => {
    let count = 0
    let last = ''
    const record = () => {
      const { state, label, detail } = core.getSnapshot()
      const text = detail ? `${label}: ${detail}` : label
      if (text === last) return
      last = text
      const entry: TimelineEvent = {
        id: String(count++),
        time: new Date().toLocaleTimeString([], { hour12: false }),
        text,
        tone: state === 'ERROR' ? 'danger' : state === 'DISCONNECTED' ? 'warning' : 'default',
      }
      setEntries((prev) => [entry, ...prev].slice(0, MAX_ENTRIES))
    }
    setEntries([])
    record()
    return core.subscribe(record)
  }, [core])

  return <Timeline events={entries} />
}
