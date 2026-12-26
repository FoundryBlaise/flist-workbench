import { useEffect, useState } from 'react'
import { selectWorkingSlot, useStore } from '../../state'
import { ContextMenu } from '../../components/ContextMenu'
import { ConfirmModal } from '../../components/ConfirmModal'
import { isLocalCharacter } from '../../lib/localCharacter'
import { LoadCharacterDialog } from '../sidebar/LocalCharacterDialogs'

function relativeTime(epoch: number | null | undefined): string {
  if (!epoch) return 'never'
  const seconds = Math.max(0, Date.now() / 1000 - epoch)
  if (seconds < 60) return 'just now'
  const m = Math.floor(seconds / 60)
  if (m < 60) return `${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ago`
  const d = Math.floor(h / 24)
  if (d < 30) return `${d}d ago`
  return new Date(epoch * 1000).toLocaleDateString()
}

type CtxAnchor = { x: number; y: number }

export function FlistCharacterZone() {
  const session = useStore((s) => s.flistSession)
  const activeId = useStore((s) => s.flistActiveCharacterId)
  const archive = useStore((s) => s.flistArchive)
  const roster = useStore((s) => s.flistRoster)
  const pull = useStore((s) => s.flistPullCharacter)
  const cancelPull = useStore((s) => s.flistCancelPull)

  // When the Workbench last changed; null while it has none, absent
  // until asked.
  const workbenchInfo = useStore((s) =>
    activeId ? s.flistWorkbenchInfo[activeId] : undefined
  )
  const viewingFlist = useStore((s) =>
    activeId ? s.flistViewingLive[activeId] === true : false
  )
  const workingSlot = useStore((s) =>
    activeId ? selectWorkingSlot(s, activeId) : undefined
  )
  const loadWorkbenchInfo = useStore((s) => s.flistLoadWorkbenchInfo)
  const showLive = useStore((s) => s.flistShowLive)
  const openWorkbench = useStore((s) => s.flistOpenWorking)
  const backupCharacter = useStore((s) => s.flistBackupCharacter)
  const resetWorkingToLive = useStore((s) => s.flistResetWorkingToLive)

  useEffect(() => {
    if (!activeId) return
    if (workbenchInfo === undefined) void loadWorkbenchInfo(activeId)
  }, [activeId, workbenchInfo, loadWorkbenchInfo])

  const [ctx, setCtx] = useState<CtxAnchor | null>(null)
  const [fromFlistCtx, setFromFlistCtx] = useState<{
    x: number
    y: number
  } | null>(null)
  // Armed by a right-click "Discard local changes" selection, then shown
  // as a ConfirmModal before the reset runs — the bench only reaches here
  // when it actually differs from Live, so confirming is never a no-op.
  const [confirmReset, setConfirmReset] = useState(false)
  const [loadOpen, setLoadOpen] = useState(false)
  // A reset armed for one character must not run on the next.
  useEffect(() => {
    setConfirmReset(false)
    setLoadOpen(false)
  }, [activeId])

  // A Local character needs no F-list session.
  const isLocal = isLocalCharacter(activeId)
  if (!activeId || (!session.active && !isLocal)) return null

  const entry = roster.find((r) => String(r.id ?? '') === activeId)
  const name = entry?.name ?? 'Selected character'
  const slot = archive[activeId]
  const live = slot?.live
  const lastPulledAt = slot?.lastPullAt
  const pullStatus = slot?.pullStatus ?? 'idle'
  const pullStage = slot?.pullStage
  const pullProgress = slot?.pullProgress
  const pullError = slot?.pullError
  const integrity = slot?.integrity

  const inFlight = pullStatus === 'queued' || pullStatus === 'running'
  const incomplete =
    integrity
    && (integrity.status === 'partial' || integrity.status === 'interrupted')
    && integrity.missing > 0
  const hasLive = Boolean(live)
  const viewingWorkbench = !viewingFlist
  // F-list's character-data.php response carries `updated_at` (unix
  // epoch of the last profile edit). We round-trip it inside live.json,
  // so the renderer can surface "F-list edited Xd ago" without a
  // dedicated state field. `updatedAt` is a defensive fallback in case
  // a future F-list API version switches casing.
  const flistUpdatedAt =
    live && typeof live === 'object'
      ? (((live as Record<string, unknown>).updated_at as number | undefined)
        ?? ((live as Record<string, unknown>).updatedAt as number | undefined)
        ?? null)
      : null

  // Rename / Create a copy / Delete / Export are gone with the concept
  // they belonged to: there is one bench, it is not named, and deleting
  // it would throw away unpublished edits to no end — the next click
  // recreates it from Live. A Backup is the copy to keep or carry.
  const ctxItems = () => {
    // The bench is the only editable copy, so local changes are exactly
    // the paths the user has touched — same guard the Profile-fields tab
    // uses for its "Reset to Live" affordance.
    const hasLocalChanges = !isLocal && Boolean(workingSlot && workingSlot.overlay.length > 0)
    return [
      {
        // What this saves is the bench, not the website — so no pull.
        // A pull would overwrite Live while the user was trying to
        // protect their unpublished edits, and would need a session
        // for a backup that is purely local.
        label: 'Back up the Workbench',
        onSelect: () => {
          void backupCharacter(name, { pull: false, id: activeId })
        }
      },
      ...(hasLocalChanges
        ? [
            {
              divider: true,
              label: '',
              onSelect: () => {}
            },
            {
              label: 'Discard local changes',
              hint: 'Returns the Workbench to Live on F-List.',
              onSelect: () => {
                setConfirmReset(true)
              }
            }
          ]
        : [])
    ]
  }

  return (
    <div className="flist-zone" data-testid="flist-zone">
      <div className="flist-zone-header">
        <span className="flist-zone-name">{name}</span>
        {isLocal && (
          <span className="local-badge" title="Exists only in this app, not on F-list">
            Local
          </span>
        )}
        {entry?.on_account && (
          <button
            type="button"
            className="flist-zone-pull"
            onClick={() => void pull(name, activeId)}
            disabled={inFlight}
            title="Refresh from F-list"
          >
            {inFlight
              ? pullProgress
                ? `${pullStage ?? '…'} ${pullProgress.done}/${pullProgress.total}`
                : (pullStage ?? '…')
              : '↻ Refresh'}
          </button>
        )}
        {inFlight && slot?.pullJobId && (
          <button
            type="button"
            className="flist-zone-pull-cancel"
            onClick={() => void cancelPull(activeId)}
            data-testid="flist-zone-pull-cancel"
            title="Stop this pull. What it already downloaded stays."
          >
            Cancel
          </button>
        )}
      </div>
      {pullError && (
        <div className="flist-zone-error" role="alert" data-testid="flist-zone-error">
          {pullError}
        </div>
      )}
      {!inFlight && incomplete && entry?.on_account && (
        <div
          className="flist-zone-incomplete"
          role="status"
          data-testid="flist-zone-incomplete"
        >
          <span className="flist-zone-incomplete-msg">
            ⚠ Last pull incomplete — {integrity!.missing} image
            {integrity!.missing === 1 ? '' : 's'} missing
            {integrity!.status === 'interrupted' ? ' (pull was interrupted)' : ''}
          </span>
          <button
            type="button"
            className="flist-zone-incomplete-resume"
            onClick={() => void pull(name, activeId)}
            data-testid="flist-zone-incomplete-resume"
            title="Re-runs the pull — already-downloaded images are skipped"
          >
            ↻ Resume pull
          </button>
        </div>
      )}

      <div className="flist-zone-setactions">
        {/* The one thing that cannot happen in here: publishing.
            Workbench never writes to f-list.net, so every finished
            profile ends with a trip to the site — and finding that
            page meant copying a character id out of a URL. */}
        {!isLocal && <button
          type="button"
          className="flist-zone-openflist"
          onClick={() => {
            const url = `https://www.f-list.net/character_edit.php?id=${encodeURIComponent(activeId)}`
            if (window.workbench?.openExternal) {
              window.workbench.openExternal(url)
            } else {
              window.open(url, '_blank', 'noreferrer')
            }
          }}
          title="Open this character's edit page on f-list.net in your browser"
          data-testid="flist-zone-openflist"
        >
          Open on F-list ↗
        </button>}
        {(hasLive || isLocal) && (
          <button
            type="button"
            className="flist-zone-openflist"
            onClick={() => setLoadOpen(true)}
            title="Replace this Workbench with a copy of another of your characters"
            data-testid="flist-zone-load-character"
          >
            Load a character…
          </button>
        )}
      </div>
      {/* Two rows, always the same two: what F-list has, and the copy
          you edit. The tree used to list several named drafts with one
          of them active, which is the arrangement testers could not
          explain — not the wording. */}
      <ul className="flist-zone-sets" data-testid="flist-zone-sets">
        {!isLocal && <li
          className={`flist-zone-setrow flist-zone-from-flist${
            viewingFlist ? ' is-active' : ''
          }${hasLive ? '' : ' is-empty'}`}
          onClick={() => {
            if (!hasLive || viewingFlist) return
            void showLive(activeId)
          }}
          onContextMenu={(e) => {
            // Read-only row, so only the action that makes sense
            // for it: pull it fresh and archive that. Everything that
            // edits belongs to the bench below.
            if (!hasLive) return
            e.preventDefault()
            setFromFlistCtx({ x: e.clientX, y: e.clientY })
          }}
          data-testid="flist-zone-from-flist"
        >
          <span className="flist-zone-setrow-marker" aria-hidden="true">
            {viewingFlist ? '✱' : '●'}
          </span>
          <div className="flist-zone-setrow-label">
            <span className="flist-zone-setrow-name">Live on F-List</span>
            <span className="flist-zone-setrow-meta">
              {hasLive
                ? `read-only · pulled ${relativeTime(lastPulledAt)}`
                : 'never pulled'}
              {hasLive && flistUpdatedAt ? (
                <>
                  {' · '}
                  <span title="F-list profile last edited (from the API)">
                    edited {relativeTime(flistUpdatedAt)}
                  </span>
                </>
              ) : null}
            </span>
          </div>
        </li>}

        {hasLive && <li className="flist-zone-sep" aria-hidden="true" />}

        {(hasLive || isLocal) && (
          <li
            className={`flist-zone-setrow flist-zone-workbench${
              viewingWorkbench ? ' is-active' : ''
            }`}
            onClick={() => {
              if (viewingWorkbench) return
              void openWorkbench(activeId)
            }}
            onContextMenu={(e) => {
              e.preventDefault()
              setCtx({ x: e.clientX, y: e.clientY })
            }}
            data-testid="flist-zone-workbench"
          >
            <span className="flist-zone-setrow-marker" aria-hidden="true">
              {viewingWorkbench ? '✱' : '·'}
            </span>
            <div className="flist-zone-setrow-label">
              <span className="flist-zone-setrow-name">Workbench</span>
              <span className="flist-zone-setrow-meta">
                {viewingWorkbench && workingSlot?.unsavedDirty
                  ? 'unsaved'
                  : !workbenchInfo
                    ? 'starts as a copy of F-List'
                    : `your edits · last changed ${relativeTime(workbenchInfo.updatedAt)}`}
              </span>
            </div>
          </li>
        )}
      </ul>

      {ctx && (
        <ContextMenu
          x={ctx.x}
          y={ctx.y}
          items={ctxItems()}
          onClose={() => setCtx(null)}
        />
      )}
      {fromFlistCtx && (
        <ContextMenu
          x={fromFlistCtx.x}
          y={fromFlistCtx.y}
          items={[
            {
              label: 'Pull and back up',
              onSelect: () => {
                void backupCharacter(name)
              }
            }
          ]}
          onClose={() => setFromFlistCtx(null)}
        />
      )}
      {loadOpen && (
        <LoadCharacterDialog
          characterId={activeId}
          name={name}
          onClose={() => setLoadOpen(false)}
        />
      )}
      {confirmReset && (
        <ConfirmModal
          title="Discard local changes?"
          danger
          body="Your Workbench differs from Live on F-List. This throws away your unpublished edits and replaces the Workbench with what is on the website. You'll have 5 seconds to undo."
          confirmLabel="Discard changes"
          onCancel={() => setConfirmReset(false)}
          onConfirm={() => {
            setConfirmReset(false)
            void resetWorkingToLive(activeId)
          }}
        />
      )}
    </div>
  )
}
