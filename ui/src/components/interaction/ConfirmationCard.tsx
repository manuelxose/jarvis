import { Dialog } from '@base-ui/react/dialog'
import { CONTROL_LABELS, type ControlAction } from '../../protocol/commands'
import styles from './ConfirmationCard.module.css'

interface ConfirmationCardProps {
  action: ControlAction | null
  pending: boolean
  available: boolean
  error: string | null
  onCancel: () => void
  onConfirm: () => void
}

/** The confirmation is distinct from ToolGateway's permission gate. */
export function ConfirmationCard({ action, pending, available, error, onCancel, onConfirm }: ConfirmationCardProps) {
  const copy = action ? CONTROL_LABELS[action] : null
  return (
    <Dialog.Root open={!!action} onOpenChange={(open) => { if (!open && !pending) onCancel() }}>
      <Dialog.Portal>
        <Dialog.Backdrop className={styles.backdrop} />
        <Dialog.Popup className={styles.card}>
          <div className={styles.eyebrow}>CONTROL DE JARVIS · CONFIRMACIÓN</div>
          <Dialog.Title className={styles.title}>{copy?.title}</Dialog.Title>
          <Dialog.Description className={styles.description}>{copy?.consequence} Se envía una orden real a Jarvis.</Dialog.Description>
          {!available && <p className={styles.error} role="status">Jarvis Core no está conectado. No se puede enviar la orden.</p>}
          {error && <p className={styles.error} role="status">{error}</p>}
          {pending && <p className={styles.pending} role="status" aria-live="polite">Enviando la orden…</p>}
          <div className={styles.actions}>
            <button type="button" className={styles.cancel} onClick={onCancel} disabled={pending}>Cancelar</button>
            <button type="button" className={styles.confirm} onClick={onConfirm} disabled={pending || !action || !available}>
              {pending ? 'Enviando…' : `Sí, ${copy?.label.toLowerCase()}`}
            </button>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
