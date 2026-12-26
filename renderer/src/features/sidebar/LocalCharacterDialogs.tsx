import { useEffect, useState, type ReactNode } from 'react'
import { useStore } from '../../state'
import { errorText, type ActionResult } from '../../state/actionResult'
import type { FlistRosterEntry } from '../../lib/api'
import { displayCharacter } from '../../lib/partnerName'

/** The user's characters whose Workbench can be copied: Local ones and
 *  those pulled at least once. */
function withWorkbench(roster: FlistRosterEntry[]): FlistRosterEntry[] {
  return roster.filter((r) => r.id !== null && (r.is_local || r.has_archive))
}

/** A dialog around one form: Cancel or Escape closes it; submitting runs
 *  `submit`, and closes it unless there is an error to show. */
function FormDialog({
  title,
  testId,
  submitLabel,
  danger = false,
  disabled = false,
  submit,
  onClose,
  children
}: {
  title: string
  testId: string
  submitLabel: string
  danger?: boolean
  disabled?: boolean
  submit: () => Promise<ActionResult<unknown>>
  onClose: () => void
  children: ReactNode
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="modal-backdrop" data-testid={testId}>
      <div
        className="modal ws-confirm-modal"
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <header className="modal-head">
          <h2 className="modal-title">{title}</h2>
        </header>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (busy || disabled) return
            setBusy(true)
            setError(null)
            void submit().then((result) => {
              setBusy(false)
              if (result.ok) onClose()
              else setError(errorText(result))
            })
          }}
        >
          <div className="modal-body ws-confirm-body">
            {children}
            {error && (
              <p className="modal-warn" role="alert">
                {error}
              </p>
            )}
          </div>
          <div className="modal-actions">
            <button type="button" onClick={onClose}>
              Cancel
            </button>
            <button
              type="submit"
              className={danger ? 'danger' : undefined}
              disabled={busy || disabled}
            >
              {submitLabel}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

function NameInput({ value, onChange }: { value: string; onChange: (name: string) => void }) {
  return (
    <input
      className="rename-backup-input"
      type="text"
      aria-label="Name"
      placeholder="Name"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      autoFocus
      maxLength={60}
    />
  )
}

/** Make a Local character, empty or as a copy of one of the user's. */
export function NewLocalCharacterDialog({ onClose }: { onClose: () => void }) {
  const roster = useStore((s) => s.flistRoster)
  const create = useStore((s) => s.flistCreateLocalCharacter)
  const [name, setName] = useState('')
  const [copyFrom, setCopyFrom] = useState('')
  return (
    <FormDialog
      title="New Local character"
      testId="new-local-character"
      submitLabel="Create"
      disabled={!name.trim()}
      submit={() => create(name, copyFrom || null)}
      onClose={onClose}
    >
      <p>
        A Local character exists only in this app. When it is ready, load it
        into the Workbench of one of your F-list characters.
      </p>
      <NameInput value={name} onChange={setName} />
      <label className="local-character-field">
        <span>Start with</span>
        <select value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)}>
          <option value="">an empty profile</option>
          {withWorkbench(roster).map((r) => (
            <option key={String(r.id)} value={String(r.id)}>
              a copy of {displayCharacter(r.name)}
              {r.is_local ? ' (Local)' : ''}
            </option>
          ))}
        </select>
      </label>
    </FormDialog>
  )
}

export function RenameLocalCharacterDialog({
  id,
  name,
  onClose
}: {
  id: string
  name: string
  onClose: () => void
}) {
  const rename = useStore((s) => s.flistRenameLocalCharacter)
  const [value, setValue] = useState(name)
  return (
    <FormDialog
      title={`Rename ${name}`}
      testId="rename-local-character"
      submitLabel="Rename"
      disabled={!value.trim()}
      submit={() => rename(id, value)}
      onClose={onClose}
    >
      <NameInput value={value} onChange={setValue} />
    </FormDialog>
  )
}

export function DeleteLocalCharacterDialog({
  id,
  name,
  onClose
}: {
  id: string
  name: string
  onClose: () => void
}) {
  const remove = useStore((s) => s.flistDeleteLocalCharacter)
  return (
    <FormDialog
      title={`Delete ${name}?`}
      testId="delete-local-character"
      submitLabel="Move to Trash"
      danger
      submit={() => remove(id)}
      onClose={onClose}
    >
      <p>
        The character moves to the Trash with its Workbench, images and
        Backups. Settings → General lists it, and you can put it back until
        you delete it there for good.
      </p>
    </FormDialog>
  )
}

/** Load: replace this character's Workbench with a copy of another's. */
export function LoadCharacterDialog({
  characterId,
  name,
  onClose
}: {
  characterId: string
  name: string
  onClose: () => void
}) {
  const roster = useStore((s) => s.flistRoster)
  const load = useStore((s) => s.flistLoadCharacterIntoWorkbench)
  const [source, setSource] = useState('')
  const sources = withWorkbench(roster).filter((r) => String(r.id) !== characterId)
  return (
    <FormDialog
      title={`Load a character into ${name}`}
      testId="load-character"
      submitLabel="Load"
      danger
      disabled={!source}
      submit={() => load(characterId, source)}
      onClose={onClose}
    >
      <p>
        Everything in {name}’s Workbench is replaced by a copy of the other
        character’s: description, fields, kinks, images and Gallery tabs.
        {` ${name}`} keeps its name, and its Workbench is saved as a Backup
        first. Nothing changes on F-list.
      </p>
      {sources.length === 0 ? (
        <p className="modal-note">You have no other character with a profile in the app yet.</p>
      ) : (
        <label className="local-character-field">
          <span>Load</span>
          <select
            value={source}
            onChange={(e) => setSource(e.target.value)}
            data-testid="load-character-source"
          >
            <option value="">Pick a character…</option>
            {sources.map((r) => (
              <option key={String(r.id)} value={String(r.id)}>
                {displayCharacter(r.name)}
                {r.is_local ? ' (Local)' : ''}
              </option>
            ))}
          </select>
        </label>
      )}
    </FormDialog>
  )
}
