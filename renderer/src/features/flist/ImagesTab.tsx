import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import { api, errorDetail, type FlistImageReferences } from '../../lib/api'
import { WORKBENCH_UNDO_MARK } from '../../lib/undoRedo'
import { selectWorkingSlot, useStore } from '../../state'
import type { GalleryRow } from '../../state/flist'
import {
  addTab,
  deleteTab,
  moveToTab,
  placeAt,
  readGallery,
  renameTab,
  shiftTab,
  type Gallery
} from '../../state/gallery'
import {
  DRAG_MIME_GALLERY_REORDER,
  DRAG_MIME_POOL_TO_PROFILE,
  DRAG_MIME_PROFILE_TO_POOL
} from './constants'
import {
  EMPTY_SELECTION,
  pruneSelection,
  selectAll,
  selectRange,
  toggleSelected,
  type Selection
} from './imageSelection'
import { FLIST_MAX_UPLOAD_BYTES, formatBytes, usageNotes } from './imageUsage'
import {
  DeleteTabModal,
  GalleryTabEditor,
  GalleryTabStrip,
  rowsInTab,
  shownTab,
  tabCounts
} from './GalleryTabBar'
import { ImagesConfirmModal } from './ImagesConfirmModal'
import { ImagesTrash, trashEntryCount } from './ImagesTrash'

const TOAST_MS = 5000

type PoolEntry = {
  image_id: string
  extension: string
  size: number
  added_at?: number
}

export function ImagesTab({
  characterId,
  readOnly = false
}: {
  characterId: string
  readOnly?: boolean
}) {
  const slot = useStore((s) => selectWorkingSlot(s, characterId))
  const characterImages = useStore((s) => s.flistCharacterImages[characterId])
  const roster = useStore((s) => s.flistRoster)
  const loadCharacterImages = useStore((s) => s.flistLoadCharacterImages)
  const uploadImage = useStore((s) => s.flistUploadImage)
  const trashImages = useStore((s) => s.flistTrashImages)
  const moveToPool = useStore((s) => s.flistMoveImageToPool)
  const addToProfile = useStore((s) => s.flistAddImagesToProfile)
  const setGallery = useStore((s) => s.flistSetGalleryImages)
  const endTyping = useStore((s) => s.flistEndTyping)
  const openExportRestore = useStore((s) => s.flistOpenExportRestore)

  useEffect(() => {
    if (!characterId) return
    if (!characterImages || characterImages.status === 'idle') {
      void loadCharacterImages(characterId)
    }
  }, [characterId, characterImages, loadCharacterImages])

  // Heal the gallery when the tab opens. An entry whose file is gone
  // renders as a black placeholder and — worse — drops out of the
  // restore ZIP, which the extension reads as "delete this from the
  // profile". The repair needs nothing from the user: the local id
  // carries the hash of the bytes, so the same picture sitting under
  // the id F-list gave it can be found by hashing what is on disk.
  const [repairNote, setRepairNote] = useState<string | null>(null)
  const repairedFor = useRef<string | null>(null)
  useEffect(() => {
    if (!characterId || repairedFor.current === characterId) return
    repairedFor.current = characterId
    let cancelled = false
    void api
      .flistRepairGallery(characterId)
      .then((res) => {
        if (cancelled || !res.repaired) return
        const parts: string[] = []
        if (res.relinked.length > 0) {
          parts.push(
            `${res.relinked.length} image${res.relinked.length === 1 ? '' : 's'} reconnected`
          )
        }
        if (res.duplicates_removed.length > 0) {
          parts.push(`${res.duplicates_removed.length} duplicate slot(s) removed`)
        }
        if (res.stale_removed.length > 0) {
          // Files left behind when F-list re-minted an id for the same
          // picture — the copy the site knows is kept.
          parts.push(
            `${res.stale_removed.length} superseded cop${res.stale_removed.length === 1 ? 'y' : 'ies'} cleaned up`
          )
        }
        setRepairNote(`Image mapping repaired — ${parts.join(', ')}.`)
        void loadCharacterImages(characterId)
        void useStore.getState().flistOpenWorking(characterId)
      })
      .catch(() => {
        // Nothing to tell the user: the gallery is no worse than before.
      })
    return () => {
      cancelled = true
    }
  }, [characterId, loadCharacterImages])

  useEffect(() => {
    if (!repairNote) return
    const id = window.setTimeout(() => setRepairNote(null), 8000)
    return () => window.clearTimeout(id)
  }, [repairNote])

  const characterName = useMemo(() => {
    const entry = roster.find((r) => String(r.id ?? '') === characterId)
    return entry?.name ?? null
  }, [roster, characterId])

  const whole = useMemo(() => readGallery(slot?.payload), [slot])
  const gallery = whole.rows

  // With Gallery tabs the pane shows one of them at a time.
  const [pickedTab, setPickedTab] = useState<string | null>(null)
  const [deletingTab, setDeletingTab] = useState<string | null>(null)
  const [gallerySel, setGallerySel] = useState<Selection>(EMPTY_SELECTION)
  const tabId = shownTab(whole, pickedTab)
  const tab = whole.tabs?.find((t) => t.gallery_id === tabId) ?? null
  const counts = useMemo(() => tabCounts(gallery), [gallery])
  const shown = useMemo<GalleryRow[]>(
    () => rowsInTab(gallery, tabId),
    [gallery, tabId]
  )
  const shownIds = useMemo(() => shown.map((e) => e.image_id), [shown])
  useEffect(() => {
    setGallerySel((s) => pruneSelection(s, shownIds))
  }, [shownIds])
  // There is another tab the shown images could go to.
  const canMove = (whole.tabs ?? []).some((t) => t.gallery_id !== tabId)
  const saveTabs = (next: Gallery): void => {
    if (next === whole) return
    setGallery(characterId, next.rows, { tabs: next.tabs })
  }
  const moveToGalleryTab = (imageIds: string[], target: string | null): void => {
    const next = moveToTab(whole, imageIds, target)
    if (next === whole) return
    setGallery(characterId, next.rows)
    setGallerySel(EMPTY_SELECTION)
  }

  const galleryImageIds = useMemo(
    () => new Set(gallery.map((e) => e.image_id)),
    [gallery]
  )

  // Pool view: every file in `<char>/images/` that working.json's
  // gallery does NOT currently reference. Newest-first by mtime so
  // a fresh upload lands at the top of the pane.
  const poolEntries = useMemo<PoolEntry[]>(() => {
    const byId = characterImages?.byId ?? {}
    const out: PoolEntry[] = []
    for (const [imageId, meta] of Object.entries(byId)) {
      if (galleryImageIds.has(imageId)) continue
      out.push({
        image_id: imageId,
        extension: meta.extension,
        size: meta.size,
        added_at: meta.added_at
      })
    }
    out.sort((a, b) => (b.added_at ?? 0) - (a.added_at ?? 0))
    return out
  }, [characterImages, galleryImageIds])

  // ---- pool vs. trash, filters, multi-select ---------------------------
  const [view, setView] = useState<'pool' | 'trash'>('pool')
  const [filters, setFilters] = useState({ unused: false, over2mb: false, png: false })
  const [sel, setSel] = useState<Selection>(EMPTY_SELECTION)
  // Where each image is still used, for the Trash warning and the
  // "not in the Workbench" filter; and how full the Trash is. Both
  // follow the pool listing, which reloads after every change to it.
  const [refs, setRefs] = useState<Record<string, FlistImageReferences>>({})
  const [trashCount, setTrashCount] = useState<number | null>(null)
  useEffect(() => {
    if (!characterId) return
    let cancelled = false
    api
      .flistImageReferences(characterId)
      .then((r) => {
        if (!cancelled) setRefs(r)
      })
      .catch(() => {})
    api
      .flistTrashList(characterId)
      .then((r) => {
        if (!cancelled) setTrashCount(trashEntryCount(r))
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [characterId, characterImages])
  useEffect(() => {
    setView('pool')
    setSel(EMPTY_SELECTION)
    setPickedTab(null)
    setDeletingTab(null)
  }, [characterId])

  const visiblePool = useMemo(
    () =>
      poolEntries.filter((e) => {
        if (filters.unused && refs[e.image_id]?.workbench) return false
        if (filters.over2mb && e.size < FLIST_MAX_UPLOAD_BYTES) return false
        if (filters.png && e.extension !== 'png') return false
        return true
      }),
    [poolEntries, filters, refs]
  )
  const visibleIds = useMemo(() => visiblePool.map((e) => e.image_id), [visiblePool])
  useEffect(() => {
    setSel((s) => pruneSelection(s, visibleIds))
  }, [visibleIds])

  const pick = (imageId: string, e: MouseEvent) => {
    setSel((s) => (e.shiftKey ? selectRange(s, imageId, visibleIds) : toggleSelected(s, imageId)))
  }

  // ---- file drop / picker + upload error toast ------------------------
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [poolDragActive, setPoolDragActive] = useState(false)
  const [profileDragActive, setProfileDragActive] = useState(false)

  useEffect(() => {
    if (!uploadError) return
    const id = window.setTimeout(() => setUploadError(null), TOAST_MS)
    return () => window.clearTimeout(id)
  }, [uploadError])

  const uploadFiles = async (files: FileList | File[]) => {
    setUploadError(null)
    for (const file of Array.from(files)) {
      if (file.type && !/^image\/(png|jpeg|gif)$/.test(file.type)) {
        setUploadError(
          `"${file.name}" isn't supported. Only PNG, JPG, or GIF can be uploaded to F-list.`
        )
        break
      }
      try {
        await uploadImage(characterId, file)
      } catch (err) {
        const raw = errorDetail(err)
        setUploadError(`"${file.name}" wasn't accepted: ${raw}`)
        break
      }
    }
  }

  // ---- gallery <-> pool moves (Ctrl+Z undoes them) ---------------------
  const handleMoveToPool = (imageId: string) => moveToPool(characterId, imageId)
  const handleMoveToProfile = (imageId: string) => addToProfile(characterId, [imageId], tabId || undefined)

  const moveGalleryEntry = (imageId: string, dir: -1 | 1) => {
    const target = shownIds[shownIds.indexOf(imageId) + dir]
    if (target) setGallery(characterId, placeAt(whole, imageId, target).rows)
  }

  // A caption's keystrokes coalesce into one undo entry per pause or
  // blur, like the description's.
  const setCaption = (imageId: string, description: string) => {
    setGallery(
      characterId,
      gallery.map((e) => (e.image_id === imageId ? { ...e, description } : e)),
      { typing: `images.${imageId}.description` }
    )
  }

  // ---- to the Trash (modal confirm), one image or the selection -------
  const [confirmTrash, setConfirmTrash] = useState<string[] | null>(null)

  const handleTrash = async () => {
    if (!confirmTrash) return
    const ids = confirmTrash
    setConfirmTrash(null)
    try {
      await trashImages(characterId, ids)
      setSel(EMPTY_SELECTION)
    } catch (err) {
      const raw = errorDetail(err)
      setUploadError(`Couldn’t move to the Trash: ${raw}`)
    }
  }

  // Appends in the order the images were picked, as one undo step.
  const addSelectedToGallery = () => {
    const ids = sel.ids
    if (!ids.length) return
    addToProfile(characterId, ids, tabId || undefined)
    setSel(EMPTY_SELECTION)
  }

  if (!slot) {
    return (
      <div className="flist-images-tab flist-images-tab--empty">
        Open a working copy to manage images.
      </div>
    )
  }

  const avatarUrl = characterName ? api.flistAvatarUrl(characterName) : null

  return (
    <div className="flist-images-tab">
      <div className="flist-images-tab__panes">
        {/* ---- Pool pane (left) ---- */}
        <section
          className={`flist-images-pane flist-images-pane--pool ${
            poolDragActive ? 'flist-images-pane--drag' : ''
          }`}
          onDragOver={(e) => {
            if (readOnly) return
            const dt = e.dataTransfer
            const droppingProfileRow =
              dt && Array.from(dt.types).includes(DRAG_MIME_PROFILE_TO_POOL)
            const droppingFiles = dt && dt.types.includes('Files')
            if (!droppingProfileRow && !droppingFiles) return
            e.preventDefault()
            setPoolDragActive(true)
          }}
          onDragLeave={() => setPoolDragActive(false)}
          onDrop={(e) => {
            if (readOnly) return
            e.preventDefault()
            setPoolDragActive(false)
            const profileId = e.dataTransfer?.getData(DRAG_MIME_PROFILE_TO_POOL)
            if (profileId) {
              handleMoveToPool(profileId)
              return
            }
            if (e.dataTransfer?.files?.length) {
              void uploadFiles(e.dataTransfer.files)
            }
          }}
          onKeyDown={(e) => {
            if (e.key !== 'Delete' || readOnly || view !== 'pool') return
            if ((e.target as HTMLElement).tagName === 'TEXTAREA') return
            if (!sel.ids.length) return
            e.preventDefault()
            setConfirmTrash(sel.ids)
          }}
        >
          <header className="flist-images-pane__header">
            <h3>{view === 'trash' ? 'Trash' : 'Pool'}</h3>
            <span className="flist-images-pane__count">
              {view === 'pool' &&
                `${poolEntries.length} image${poolEntries.length === 1 ? '' : 's'}`}
            </span>
            {!readOnly && view === 'pool' && (
              <button
                type="button"
                className="flist-images-pane__add"
                onClick={() => fileInputRef.current?.click()}
              >
                + Add image
              </button>
            )}
            {view === 'pool' && (
              <button
                type="button"
                className="flist-images-pane__add"
                onClick={() => setView('trash')}
                data-testid="flist-images-trash-toggle"
                title="Images moved out of the Pool. Put them back, or delete them for good."
              >
                Trash{trashCount ? ` (${trashCount})` : ''}
              </button>
            )}
            <input
              ref={fileInputRef}
              type="file"
              accept="image/png,image/jpeg,image/gif"
              multiple
              hidden
              onChange={(e) => {
                if (e.target.files) {
                  void uploadFiles(e.target.files)
                  e.target.value = ''
                }
              }}
            />
          </header>
          {view === 'trash' ? (
            <ImagesTrash
              characterId={characterId}
              readOnly={readOnly}
              refreshKey={characterImages}
              onBack={() => setView('pool')}
              onCountChange={setTrashCount}
            />
          ) : (
            <>
              {characterImages?.status === 'loading' && (
                <div className="flist-images-pane__loading">Loading images…</div>
              )}
              {poolEntries.length > 0 && (
                <div className="flist-images-toolbar">
                  {!readOnly && (
                    <button
                      type="button"
                      className="flist-images-toolbar__btn"
                      onClick={() =>
                        setSel(sel.ids.length ? EMPTY_SELECTION : selectAll(visibleIds))
                      }
                      data-testid="flist-images-select-all"
                    >
                      {sel.ids.length ? 'Clear selection' : 'Select all'}
                    </button>
                  )}
                  <span className="flist-images-toolbar__spacer" />
                  {(
                    [
                      ['unused', 'Not in the Workbench'],
                      ['over2mb', 'Over 2 MB'],
                      ['png', 'PNG']
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      className={`flist-images-filter${filters[key] ? ' flist-images-filter--on' : ''}`}
                      aria-pressed={filters[key]}
                      onClick={() => setFilters((f) => ({ ...f, [key]: !f[key] }))}
                      data-testid={`flist-images-filter-${key}`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              )}
              {!readOnly && sel.ids.length > 0 && (
                <div className="flist-images-actionbar" data-testid="flist-images-actionbar">
                  <span>{sel.ids.length} selected</span>
                  <button
                    type="button"
                    className="flist-images-toolbar__btn flist-images-toolbar__btn--add"
                    onClick={addSelectedToGallery}
                    data-testid="flist-images-add-selected"
                  >
                    Add to gallery
                  </button>
                  <button
                    type="button"
                    className="flist-images-toolbar__btn flist-images-toolbar__btn--danger"
                    onClick={() => setConfirmTrash(sel.ids)}
                    title="Move to Trash (Del)"
                    data-testid="flist-images-trash-selected"
                  >
                    Move to Trash
                  </button>
                </div>
              )}
              <ul className="flist-images-pool-list">
                {visiblePool.map((entry) => (
                  <PoolRow
                    key={entry.image_id}
                    characterId={characterId}
                    entry={entry}
                    readOnly={readOnly}
                    selected={sel.ids.includes(entry.image_id)}
                    onPick={(e) => pick(entry.image_id, e)}
                    onAdd={() => handleMoveToProfile(entry.image_id)}
                    onDelete={() => setConfirmTrash([entry.image_id])}
                  />
                ))}
                {!visiblePool.length && poolEntries.length > 0 && (
                  <li className="flist-images-pool-empty">Nothing matches the filters.</li>
                )}
                {!poolEntries.length && characterImages?.status === 'ready' && (
                  <li className="flist-images-pool-empty">
                    {readOnly
                      ? 'Pool is empty.'
                      : 'Nothing here. Drop PNG / JPG / GIF files to add one, or drag an image off the profile.'}
                  </li>
                )}
              </ul>
            </>
          )}
        </section>

        {/* ---- Profile pane (right) ---- */}
        <section
          className={`flist-images-pane flist-images-pane--gallery ${
            profileDragActive ? 'flist-images-pane--drag' : ''
          }`}
          onDragOver={(e) => {
            if (readOnly) return
            const dt = e.dataTransfer
            if (!dt || !Array.from(dt.types).includes(DRAG_MIME_POOL_TO_PROFILE)) return
            e.preventDefault()
            setProfileDragActive(true)
          }}
          onDragLeave={() => setProfileDragActive(false)}
          onDrop={(e) => {
            if (readOnly) return
            e.preventDefault()
            setProfileDragActive(false)
            const poolId = e.dataTransfer?.getData(DRAG_MIME_POOL_TO_PROFILE)
            if (poolId) {
              handleMoveToProfile(poolId)
            }
          }}
        >
          <header className="flist-images-pane__header">
            <h3>On profile</h3>
            <span className="flist-images-pane__count">
              {gallery.length} image{gallery.length === 1 ? '' : 's'}
            </span>
          </header>
          {readOnly ? (
            tabId !== null &&
            whole.tabs && (
              <GalleryTabStrip
                tabs={whole.tabs}
                active={tabId}
                counts={counts}
                onSelect={setPickedTab}
              />
            )
          ) : (
            <GalleryTabEditor
              tabs={whole.tabs}
              active={tabId}
              counts={counts}
              onSelect={setPickedTab}
              onDropImage={(imageId, target) => moveToGalleryTab([imageId], target)}
              onAdd={(name) => {
                // What is shown stays, so its images can be dragged over.
                setPickedTab(tabId)
                saveTabs(addTab(whole, name))
              }}
              onRename={(id, name) => saveTabs(renameTab(whole, id, name))}
              onShift={(id, by) => saveTabs(shiftTab(whole, id, by))}
              onDelete={setDeletingTab}
            />
          )}
          {!readOnly && whole.tabs && canMove && gallerySel.ids.length > 0 && (
            <div className="flist-images-actionbar" data-testid="gallery-tabs-actionbar">
              <span>{gallerySel.ids.length} selected</span>
              {gallerySel.ids.length < shownIds.length && (
                <button
                  type="button"
                  className="gallery-tabs__btn"
                  onClick={() => setGallerySel((s) => ({ ...s, ids: shownIds }))}
                >
                  Select all {shownIds.length}
                </button>
              )}
              <select
                value=""
                aria-label="Move the selected images to a Gallery tab"
                onChange={(e) => moveToGalleryTab(gallerySel.ids, e.target.value)}
              >
                <option value="" disabled>
                  Move to tab…
                </option>
                {whole.tabs
                  .filter((t) => t.gallery_id !== tabId)
                  .map((t) => (
                    <option key={t.gallery_id} value={t.gallery_id}>
                      {t.name}
                    </option>
                  ))}
              </select>
            </div>
          )}
          {avatarUrl && (
            <div
              className="flist-images-avatar-slot"
              title="Pulled fresh from F-list when the character is refreshed"
            >
              <img
                src={avatarUrl}
                alt={`Avatar for ${characterName}`}
                className="flist-images-avatar"
              />
              <div className="flist-images-avatar-meta">
                <div className="flist-images-avatar-label">Avatar</div>
                <div className="flist-images-avatar-hint">
                  Pulled from F-list. Change it on the F-list website; the
                  app puts the copy it has on disk into the zip for an
                  Upload.
                </div>
              </div>
            </div>
          )}
          <ol className="flist-images-gallery-list">
            {shown.map((entry, index) => (
              <li
                key={entry.image_id}
                className="flist-images-gallery-item"
                tabIndex={readOnly ? -1 : 0}
                draggable={!readOnly}
                onDragStart={(e) => {
                  if (readOnly) return
                  e.dataTransfer.setData(
                    DRAG_MIME_PROFILE_TO_POOL,
                    entry.image_id
                  )
                  e.dataTransfer.setData(
                    DRAG_MIME_GALLERY_REORDER,
                    entry.image_id
                  )
                  e.dataTransfer.effectAllowed = 'move'
                }}
                onDragOver={(e) => {
                  if (readOnly) return
                  if (!e.dataTransfer.types.includes(DRAG_MIME_GALLERY_REORDER)) return
                  e.preventDefault()
                  e.dataTransfer.dropEffect = 'move'
                }}
                onDrop={(e) => {
                  if (readOnly) return
                  const movedId = e.dataTransfer.getData(DRAG_MIME_GALLERY_REORDER)
                  if (!movedId || movedId === entry.image_id) return
                  e.preventDefault()
                  e.stopPropagation()
                  setGallery(characterId, placeAt(whole, movedId, entry.image_id).rows)
                }}
                onKeyDown={(e) => {
                  if (readOnly) return
                  if (e.altKey && e.key === 'ArrowUp') {
                    e.preventDefault()
                    moveGalleryEntry(entry.image_id, -1)
                  } else if (e.altKey && e.key === 'ArrowDown') {
                    e.preventDefault()
                    moveGalleryEntry(entry.image_id, 1)
                  }
                }}
              >
                {!readOnly && canMove && (
                  <input
                    type="checkbox"
                    className="flist-images-select"
                    checked={gallerySel.ids.includes(entry.image_id)}
                    onClick={(e) =>
                      setGallerySel((s) =>
                        e.shiftKey
                          ? selectRange(s, entry.image_id, shownIds)
                          : toggleSelected(s, entry.image_id)
                      )
                    }
                    onChange={() => {}}
                    aria-label={`Select ${entry.image_id}`}
                  />
                )}
                <div className="flist-images-gallery-item__pos">{index + 1}</div>
                <CharacterImageThumb
                  characterId={characterId}
                  imageId={entry.image_id}
                />
                <div className="flist-images-gallery-item__body">
                  <textarea
                    className="flist-images-gallery-item__caption"
                    value={entry.description}
                    placeholder="(no description)"
                    disabled={readOnly}
                    {...WORKBENCH_UNDO_MARK}
                    onChange={(e) => setCaption(entry.image_id, e.target.value)}
                    onBlur={() => endTyping(characterId)}
                    rows={2}
                  />
                </div>
                {!readOnly && (
                  <div className="flist-images-gallery-item__actions">
                    <button
                      type="button"
                      className="flist-images-gallery-item__btn"
                      onClick={() => moveGalleryEntry(entry.image_id, -1)}
                      disabled={index === 0}
                      title="Move up (Alt+↑)"
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      className="flist-images-gallery-item__btn"
                      onClick={() => moveGalleryEntry(entry.image_id, 1)}
                      disabled={index === shown.length - 1}
                      title="Move down (Alt+↓)"
                    >
                      ↓
                    </button>
                    <button
                      type="button"
                      className="flist-images-gallery-item__btn"
                      onClick={() => handleMoveToPool(entry.image_id)}
                      title="Move to Pool (image stays on disk)"
                    >
                      ×
                    </button>
                    <button
                      type="button"
                      className="flist-images-gallery-item__btn flist-images-gallery-item__btn--danger"
                      onClick={() => setConfirmTrash([entry.image_id])}
                      title="Move to Trash (off the profile and out of the Pool)"
                      data-testid="flist-images-gallery-trash"
                    >
                      Trash
                    </button>
                  </div>
                )}
              </li>
            ))}
            {!shown.length && (
              <li className="flist-images-gallery-empty">
                {tab ? 'No images in this tab.' : 'Empty gallery.'}{' '}
                {readOnly
                  ? ''
                  : 'Drag from the Pool, or use → on a Pool row to add.'}
              </li>
            )}
          </ol>
        </section>
      </div>

      {repairNote && (
        <div
          className="flist-images-repair-note"
          role="status"
          data-testid="images-repair-note"
        >
          <span aria-hidden>✓</span> {repairNote}
        </div>
      )}
      {!readOnly && (
        <footer className="flist-images-tab__footer">
          <span className="flist-images-tab__footer-hint">
            Done curating? Download the Workbench as a ZIP and upload it
            with the flistcharexporter userscript.
          </span>
          <button
            type="button"
            className="flist-images-tab__export"
            onClick={() => openExportRestore(characterId)}
            data-testid="flist-images-tab-export"
          >
            ⬇ Download for Upload…
          </button>
        </footer>
      )}

      {/* ---- Toasts ---- */}
      {uploadError && (
        <div
          className="flist-images-toast flist-images-toast--error"
          role="alert"
          data-testid="flist-images-upload-error"
        >
          <span>{uploadError}</span>
          <button
            type="button"
            className="flist-images-toast__close"
            onClick={() => setUploadError(null)}
            aria-label="Dismiss"
          >
            ✕
          </button>
        </div>
      )}

      {tab && deletingTab === tabId && (
        <DeleteTabModal
          tab={tab}
          others={(whole.tabs ?? []).filter((t) => t !== tab)}
          imageCount={shown.length}
          onCancel={() => setDeletingTab(null)}
          onConfirm={(moveTo) => {
            setDeletingTab(null)
            saveTabs(deleteTab(whole, tab.gallery_id, moveTo))
            setPickedTab(moveTo)
          }}
        />
      )}

      {/* ---- Trash confirmation: what goes, and where it's still used ---- */}
      {confirmTrash && (
        <ImagesConfirmModal
          title={`Move ${confirmTrash.length} image${confirmTrash.length === 1 ? '' : 's'} to the Trash?`}
          body={
            confirmTrash.some((id) => galleryImageIds.has(id))
              ? 'It comes off the profile and leaves the Pool. Putting it back from the Trash returns it to the Pool, until you empty the Trash.'
              : 'They leave the Pool and can be put back from the Trash until you empty it.'
          }
          notes={usageNotes(confirmTrash, refs)}
          thumbs={confirmTrash.flatMap((id) => {
            const meta = characterImages?.byId[id]
            return meta
              ? [{ key: id, url: api.flistImageUrl(characterId, `${id}.${meta.extension}`) }]
              : []
          })}
          confirmLabel="Move to Trash"
          onCancel={() => setConfirmTrash(null)}
          onConfirm={() => void handleTrash()}
        />
      )}
    </div>
  )
}

function PoolRow({
  characterId,
  entry,
  readOnly,
  selected,
  onPick,
  onAdd,
  onDelete
}: {
  characterId: string
  entry: PoolEntry
  readOnly: boolean
  selected: boolean
  /** Checkbox, Ctrl-click or Shift-click on the thumbnail. */
  onPick: (e: MouseEvent) => void
  onAdd: () => void
  onDelete: () => void
}) {
  return (
    <li
      className={`flist-images-pool-item${selected ? ' flist-images-pool-item--selected' : ''}`}
      draggable={!readOnly}
      onDragStart={(e) => {
        if (readOnly) return
        e.dataTransfer.setData(DRAG_MIME_POOL_TO_PROFILE, entry.image_id)
        e.dataTransfer.effectAllowed = 'move'
      }}
      data-testid="flist-images-pool-item"
    >
      {!readOnly && (
        <input
          type="checkbox"
          className="flist-images-select"
          checked={selected}
          onClick={onPick}
          onChange={() => {}}
          aria-label={`Select ${entry.image_id}`}
        />
      )}
      <PoolThumb
        characterId={characterId}
        entry={entry}
        onClick={(e) => {
          // A plain click still puts the image on the profile, as it
          // always has; with a modifier it selects instead.
          if (!readOnly && (e.ctrlKey || e.metaKey || e.shiftKey)) onPick(e)
          else onAdd()
        }}
      />
      <div className="flist-images-pool-item__meta">
        <span
          className="flist-images-pool-item__source"
          title={
            entry.image_id.startsWith('local-')
              ? 'Local upload — not yet on F-list'
              : 'F-list image id ' + entry.image_id
          }
        >
          {entry.image_id.startsWith('local-')
            ? `Local · ${entry.image_id.slice(6)}`
            : `id ${entry.image_id}`}
        </span>
        <span
          className={`flist-images-pool-item__size${
            entry.size >= FLIST_MAX_UPLOAD_BYTES ? ' flist-images-pool-item__size--over' : ''
          }`}
          title={
            entry.size >= FLIST_MAX_UPLOAD_BYTES ? 'Over F-list’s 2 MB upload limit' : undefined
          }
        >
          {formatBytes(entry.size)}
        </span>
        {!readOnly && (
          <>
            <button
              type="button"
              className="flist-images-pool-item__btn flist-images-pool-item__btn--add"
              onClick={onAdd}
              title="Add to profile"
            >
              → Add to profile
            </button>
            <button
              type="button"
              className="flist-images-pool-item__btn"
              onClick={onDelete}
              title="Move to Trash"
            >
              ×
            </button>
          </>
        )}
      </div>
    </li>
  )
}

function PoolThumb({
  characterId,
  entry,
  onClick
}: {
  characterId: string
  entry: PoolEntry
  onClick?: (e: MouseEvent) => void
}) {
  const url = api.flistImageUrl(
    characterId,
    `${entry.image_id}.${entry.extension}`
  )
  return (
    <button
      type="button"
      className="flist-images-thumb flist-images-thumb-hover"
      onClick={onClick}
      title={`${entry.image_id} (${entry.extension})`}
    >
      <img src={url} alt="" loading="lazy" />
      <span className="flist-images-thumb-hover__zoom" aria-hidden>
        <img src={url} alt="" />
      </span>
    </button>
  )
}

function CharacterImageThumb({
  characterId,
  imageId
}: {
  characterId: string
  imageId: string
}) {
  // Extension-blind URL — the sidecar probes png/jpg/gif on disk so the
  // gallery renders even without knowing the extension up front.
  const url = api.flistImageByIdUrl(characterId, imageId)
  return (
    <div className="flist-images-gallery-item__thumb flist-images-thumb-hover">
      <img src={url} alt="" loading="lazy" />
      <div className="flist-images-thumb-hover__zoom" aria-hidden>
        <img src={url} alt="" />
      </div>
    </div>
  )
}
