import { useMemo } from 'react'
import { selectDiffSources, useStore } from '../../state'
import { DEFAULT_DIFF_RIGHT_SOURCE } from './constants'

function relTime(unixSec: number | null | undefined): string {
  if (!unixSec) return 'never'
  const secs = Math.max(0, Date.now() / 1000 - unixSec)
  if (secs < 60) return 'just now'
  const m = Math.floor(secs / 60)
  if (m < 60) return `${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ago`
  const d = Math.floor(h / 24)
  if (d < 30) return `${d}d ago`
  return isoDate(unixSec)
}

/** ISO-flavoured timestamp, locale-neutral (UX P3-8). */
function isoDate(unixSec: number): string {
  return new Date(unixSec * 1000)
    .toISOString()
    .slice(0, 16)
    .replace('T', ' ')
}

export function BackupPicker({ characterId }: { characterId: string }) {
  const source = useStore(
    (s) => s.flistDiffRightSource[characterId] ?? DEFAULT_DIFF_RIGHT_SOURCE
  )
  const setSource = useStore((s) => s.flistDiffSetRightSource)
  const loadBackup = useStore((s) => s.flistDiffLoadBackup)
  const archive = useStore((s) => s.flistArchive[characterId])
  const lastPullAt = archive?.lastPullAt
  // Live first, then the Backups newest first.
  const entries = useMemo(
    () => selectDiffSources({ flistArchive: { [characterId]: archive } }, characterId),
    [archive, characterId]
  )
  const hasLive = entries[0]?.kind === 'live'
  const value =
    source.kind === 'backup' ? `b:${source.filename}` : hasLive ? '__live__' : ''
  if (entries.length === 0) return null
  return (
    <label className="diff-backup-picker">
      <span className="diff-backup-picker-label">Compare with</span>
      <select
        className="diff-backup-picker-select"
        value={value}
        data-testid="diff-backup-picker"
        title={
          lastPullAt
            ? `Live pulled at ${isoDate(lastPullAt)} UTC`
            : 'Live not pulled yet'
        }
        onChange={(e) => {
          const v = e.target.value
          if (v === '__live__') {
            setSource(characterId, { kind: 'live' })
            return
          }
          if (v.startsWith('b:')) {
            const filename = v.slice(2)
            void loadBackup(characterId, filename)
            setSource(characterId, { kind: 'backup', filename })
          }
        }}
      >
        {!hasLive && <option value="">Pick a Backup…</option>}
        {entries.map((entry) => {
          if (entry.kind === 'live') {
            return (
              <option key="__live__" value="__live__">
                Live (pulled {relTime(entry.lastPullAt)})
              </option>
            )
          }
          return (
            <option key={entry.filename} value={`b:${entry.filename}`}>
              Backup · {entry.name ?? isoDate(entry.createdAt)} · {entry.origin}
            </option>
          )
        })}
      </select>
    </label>
  )
}
