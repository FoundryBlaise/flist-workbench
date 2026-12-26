import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  isTabName,
  MAX_GALLERY_TABS,
  MAX_GALLERY_TAB_NAME,
  type GalleryTab
} from '../../state/gallery'
import { DRAG_MIME_GALLERY_REORDER } from './constants'

/** The Gallery tabs as a row to pick from: the Images tab, the gallery
 *  preview and a Foreign profile show the same one. Dropping a gallery
 *  image on a tab moves it there, when `onDropImage` is given. */
export function GalleryTabStrip({
  tabs,
  active,
  counts,
  onSelect,
  onDropImage,
  children
}: {
  tabs: GalleryTab[]
  active: string
  counts: Map<string, number>
  onSelect: (tabId: string) => void
  onDropImage?: (imageId: string, tabId: string) => void
  children?: ReactNode
}) {
  const [over, setOver] = useState<string | null>(null)
  return (
    <div className="gallery-tabs">
      <div className="gallery-tabs__list" role="tablist" aria-label="Gallery tabs">
        {tabs.map((tab) => (
          <button
            key={tab.gallery_id}
            type="button"
            role="tab"
            aria-selected={tab.gallery_id === active}
            className={`gallery-tabs__tab${
              tab.gallery_id === active ? ' gallery-tabs__tab--active' : ''
            }${tab.gallery_id === over ? ' gallery-tabs__tab--over' : ''}`}
            onClick={() => onSelect(tab.gallery_id)}
            onDragOver={(e) => {
              if (!onDropImage || !e.dataTransfer.types.includes(DRAG_MIME_GALLERY_REORDER)) return
              e.preventDefault()
              e.dataTransfer.dropEffect = 'move'
              setOver(tab.gallery_id)
            }}
            onDragLeave={() => setOver(null)}
            onDrop={(e) => {
              setOver(null)
              const imageId = e.dataTransfer.getData(DRAG_MIME_GALLERY_REORDER)
              if (!onDropImage || !imageId) return
              e.preventDefault()
              e.stopPropagation()
              onDropImage(imageId, tab.gallery_id)
            }}
          >
            {tab.name} <span className="gallery-tabs__count">{counts.get(tab.gallery_id) ?? 0}</span>
          </button>
        ))}
      </div>
      {children}
    </div>
  )
}

/** How many of the rows each tab holds. */
export function tabCounts(rows: { gallery_id?: string | null }[]): Map<string, number> {
  const out = new Map<string, number>()
  for (const { gallery_id: id } of rows) if (id) out.set(id, (out.get(id) ?? 0) + 1)
  return out
}

/** The picked tab, or the first one when that is gone. Null without tabs. */
export function activeTab(tabs: GalleryTab[] | null, picked: string | null): GalleryTab | null {
  return tabs?.find((t) => t.gallery_id === picked) ?? tabs?.[0] ?? null
}

/** The strip with the buttons that edit the Workbench's Gallery tabs. */
export function GalleryTabEditor({
  tabs,
  active,
  counts,
  onSelect,
  onDropImage,
  onAdd,
  onRename,
  onShift,
  onDelete
}: {
  /** Null: this Workbench does not know its Gallery tabs. */
  tabs: GalleryTab[] | null
  active: GalleryTab | null
  counts: Map<string, number>
  onSelect: (tabId: string) => void
  onDropImage: (imageId: string, tabId: string) => void
  onAdd: (name: string) => void
  onRename: (tabId: string, name: string) => void
  onShift: (tabId: string, by: -1 | 1) => void
  onDelete: (tabId: string) => void
}) {
  const [naming, setNaming] = useState<'add' | 'rename' | null>(null)
  const activeId = active?.gallery_id ?? null
  useEffect(() => setNaming(null), [activeId])

  const form = naming && (
    <TabNameForm
      key={naming}
      initial={naming === 'rename' ? (active?.name ?? '') : ''}
      submitLabel={naming === 'rename' ? 'Rename' : 'Add'}
      onCancel={() => setNaming(null)}
      onSubmit={(name) => {
        setNaming(null)
        if (naming === 'add') onAdd(name)
        else if (active) onRename(active.gallery_id, name)
      }}
    />
  )

  if (!tabs || !active) {
    return (
      <div className="gallery-tabs gallery-tabs--none">
        {tabs === null && (
          <span className="gallery-tabs__hint" data-testid="gallery-tabs-unknown">
            This Workbench does not know its Gallery tabs yet; Refresh brings them. Until then an
            Upload leaves the ones on F-list alone.
          </span>
        )}
        {form ?? (
          <button
            type="button"
            className="gallery-tabs__btn"
            onClick={() => setNaming('add')}
            title="The images stay in a tab “Gallery”; the new tab is empty"
            data-testid="gallery-tabs-add"
          >
            Add tabs
          </button>
        )}
      </div>
    )
  }

  const index = tabs.indexOf(active)
  return (
    <GalleryTabStrip
      tabs={tabs}
      active={active.gallery_id}
      counts={counts}
      onSelect={onSelect}
      onDropImage={onDropImage}
    >
      {form ?? (
        <div className="gallery-tabs__actions">
          <button
            type="button"
            className="gallery-tabs__btn"
            disabled={tabs.length >= MAX_GALLERY_TABS}
            title={
              tabs.length >= MAX_GALLERY_TABS
                ? `F-list allows ${MAX_GALLERY_TABS} Gallery tabs`
                : 'Add a Gallery tab'
            }
            onClick={() => setNaming('add')}
            data-testid="gallery-tabs-add"
          >
            + Tab
          </button>
          <button type="button" className="gallery-tabs__btn" onClick={() => setNaming('rename')}>
            Rename
          </button>
          <button
            type="button"
            className="gallery-tabs__btn"
            disabled={index === 0}
            onClick={() => onShift(active.gallery_id, -1)}
            aria-label="Move the tab left"
            title="Move the tab left"
          >
            ←
          </button>
          <button
            type="button"
            className="gallery-tabs__btn"
            disabled={index === tabs.length - 1}
            onClick={() => onShift(active.gallery_id, 1)}
            aria-label="Move the tab right"
            title="Move the tab right"
          >
            →
          </button>
          <button
            type="button"
            className="gallery-tabs__btn"
            onClick={() => onDelete(active.gallery_id)}
            title="Delete the tab. Its images stay on the profile."
          >
            Delete tab
          </button>
        </div>
      )}
    </GalleryTabStrip>
  )
}

function TabNameForm({
  initial,
  submitLabel,
  onSubmit,
  onCancel
}: {
  initial: string
  submitLabel: string
  onSubmit: (name: string) => void
  onCancel: () => void
}) {
  const [name, setName] = useState(initial)
  const input = useRef<HTMLInputElement | null>(null)
  useEffect(() => input.current?.select(), [])
  return (
    <form
      className="gallery-tabs__form"
      onSubmit={(e) => {
        e.preventDefault()
        if (isTabName(name)) onSubmit(name)
      }}
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return
        e.preventDefault()
        e.stopPropagation()
        onCancel()
      }}
    >
      <input
        ref={input}
        autoFocus
        value={name}
        maxLength={MAX_GALLERY_TAB_NAME}
        placeholder="Name of the tab"
        aria-label="Name of the Gallery tab"
        onChange={(e) => setName(e.target.value)}
      />
      <button type="submit" className="gallery-tabs__btn" disabled={!isTabName(name)}>
        {submitLabel}
      </button>
      <button type="button" className="gallery-tabs__btn" onClick={onCancel}>
        Cancel
      </button>
    </form>
  )
}

/** Deleting a tab asks where its images go. */
export function DeleteTabModal({
  tab,
  others,
  imageCount,
  onCancel,
  onConfirm
}: {
  tab: GalleryTab
  others: GalleryTab[]
  imageCount: number
  onCancel: () => void
  onConfirm: (moveTo: string | null) => void
}) {
  const [moveTo, setMoveTo] = useState(others[0]?.gallery_id ?? null)
  const cancel = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    cancel.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      onCancel()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onCancel])
  const images = `${imageCount} image${imageCount === 1 ? '' : 's'}`
  return (
    <div
      className="flist-images-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="gallery-tab-delete-title"
    >
      <div className="flist-images-modal" data-testid="gallery-tab-delete">
        <h3 id="gallery-tab-delete-title" className="flist-images-modal__title">
          Delete the Gallery tab “{tab.name}”?
        </h3>
        <div className="flist-images-modal__body">
          {others.length === 0 ? (
            <p>
              It is the last one, so the profile goes back to one gallery without tabs. No image is
              deleted.
            </p>
          ) : imageCount === 0 ? (
            <p>It holds no images.</p>
          ) : (
            <label>
              No image is deleted. Move its {images} to{' '}
              <select
                value={moveTo ?? ''}
                onChange={(e) => setMoveTo(e.target.value)}
                aria-label="Tab that takes the images"
              >
                {others.map((t) => (
                  <option key={t.gallery_id} value={t.gallery_id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        <div className="flist-images-modal__actions">
          <button ref={cancel} type="button" className="flist-images-modal__btn" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="flist-images-modal__btn flist-images-modal__btn--danger"
            onClick={() => onConfirm(moveTo)}
          >
            Delete tab
          </button>
        </div>
      </div>
    </div>
  )
}
