// A payload's gallery: its images and the Gallery tabs they are sorted
// into. `galleries` has three states (ADR 0006): missing or null means
// the tabs are unknown, [] means there are none, a list means these tabs
// in this order. The twin of `sidecar/gallery_tabs.py`; the two have to
// store the same payload the same way.
//
// Pure functions only: no store, no React.

import type { GalleryRow, WorkingPayload } from './flist'

export type GalleryTab = { gallery_id: string; name: string }

/** A gallery as one value: the rows in profile order, tab by tab. */
export type Gallery = { rows: GalleryRow[]; tabs: GalleryTab[] | null }

/** F-list's own limits. */
export const MAX_GALLERY_TABS = 10
export const MAX_GALLERY_TAB_NAME = 40
/** What F-list calls the tab that keeps the images when the first one is
 *  added to a gallery without tabs. */
export const FIRST_GALLERY_TAB = 'Gallery'

function position(value: unknown, fallback: number): number {
  const n = typeof value === 'string' && value === '' ? NaN : Number(value ?? NaN)
  return Number.isFinite(n) ? n : fallback
}

/** The tabs in order, ids as strings; null when they are unknown. Reads
 *  a Live's rows, which carry a `sort_order`, as well as a Workbench's. */
export function galleryTabs(payload: unknown): GalleryTab[] | null {
  const raw = (payload as { galleries?: unknown } | null | undefined)?.galleries
  if (!Array.isArray(raw)) return null
  const seen = new Set<string>()
  const out: { tab: GalleryTab; order: number }[] = []
  raw.forEach((entry, index) => {
    const e = entry as { gallery_id?: unknown; name?: unknown; sort_order?: unknown } | null
    if (!e || typeof e !== 'object' || e.gallery_id == null) return
    const id = String(e.gallery_id)
    if (seen.has(id)) return
    seen.add(id)
    out.push({
      tab: { gallery_id: id, name: typeof e.name === 'string' ? e.name : '' },
      order: position(e.sort_order, index)
    })
  })
  return out.sort((a, b) => a.order - b.order).map((o) => o.tab)
}

/** Rows given in their wanted order, as a payload stores them: each in a
 *  tab that exists (the first when it names none), tab by tab, positions
 *  0..n-1 through all of them. With unknown tabs no row names one. */
export function arrangeGallery(rows: GalleryRow[], tabs: GalleryTab[] | null): GalleryRow[] {
  const rank = new Map((tabs ?? []).map((t, i) => [t.gallery_id, i]))
  const placed = rows.map((row): GalleryRow => {
    const { gallery_id: tabId, ...rest } = row
    if (tabs === null) return rest
    if (tabs.length === 0) return { ...rest, gallery_id: null }
    return { ...rest, gallery_id: tabId && rank.has(tabId) ? tabId : tabs[0].gallery_id }
  })
  if (rank.size > 0) {
    placed.sort((a, b) => rank.get(a.gallery_id as string)! - rank.get(b.gallery_id as string)!)
  }
  return placed.map((row, i) => ({ ...row, sort_order: i }))
}

/** The gallery a payload (a Workbench's, a Backup's or Live's) holds.
 *  Never throws on a malformed one. */
export function readGallery(payload: unknown): Gallery {
  const tabs = galleryTabs(payload)
  const raw = (payload as { images?: unknown } | null | undefined)?.images
  if (!Array.isArray(raw)) return { rows: [], tabs }
  const rows: GalleryRow[] = []
  for (const entry of raw) {
    const e = entry as Record<string, unknown> | null
    if (!e || typeof e !== 'object') continue
    const id = e.image_id ?? e.id
    if (id == null) continue
    rows.push({
      image_id: String(id),
      description: typeof e.description === 'string' ? e.description : '',
      sort_order: position(e.sort_order, rows.length),
      ...(tabs ? { gallery_id: e.gallery_id == null ? null : String(e.gallery_id) } : {})
    })
  }
  rows.sort((a, b) => a.sort_order - b.sort_order)
  return { rows: tabs ? arrangeGallery(rows, tabs) : rows, tabs }
}

/** The payload with this gallery in it. */
export function withGallery(payload: WorkingPayload, gallery: Gallery): WorkingPayload {
  const { galleries: _dropped, ...rest } = payload
  void _dropped
  return {
    ...rest,
    images: arrangeGallery(gallery.rows, gallery.tabs),
    ...(gallery.tabs ? { galleries: gallery.tabs } : {})
  }
}

// ---- edits --------------------------------------------------------------

export function isTabName(name: string): boolean {
  const length = name.trim().length
  return length >= 1 && length <= MAX_GALLERY_TAB_NAME
}

function newTab(name: string): GalleryTab {
  return {
    gallery_id: `local-${crypto.randomUUID().replace(/-/g, '').slice(0, 8)}`,
    name: name.trim()
  }
}

/** A new, empty tab after the others. In a gallery without tabs the
 *  images stay together in a tab "Gallery" before it, as on F-list. */
export function addTab(gallery: Gallery, name: string): Gallery {
  const tabs = gallery.tabs?.length ? gallery.tabs : [newTab(FIRST_GALLERY_TAB)]
  if (!isTabName(name) || tabs.length >= MAX_GALLERY_TABS) return gallery
  const next = [...tabs, newTab(name)]
  return { tabs: next, rows: arrangeGallery(gallery.rows, next) }
}

export function renameTab(gallery: Gallery, tabId: string, name: string): Gallery {
  if (!gallery.tabs || !isTabName(name)) return gallery
  return {
    ...gallery,
    tabs: gallery.tabs.map((t) => (t.gallery_id === tabId ? { ...t, name: name.trim() } : t))
  }
}

/** One place to the left (-1) or right (1). */
export function shiftTab(gallery: Gallery, tabId: string, by: -1 | 1): Gallery {
  const tabs = gallery.tabs ?? []
  const from = tabs.findIndex((t) => t.gallery_id === tabId)
  const to = from + by
  if (from < 0 || to < 0 || to >= tabs.length) return gallery
  const next = tabs.slice()
  next.splice(to, 0, ...next.splice(from, 1))
  return { tabs: next, rows: arrangeGallery(gallery.rows, next) }
}

/** Remove a tab, never its images: they go to the end of `moveTo`.
 *  Without the last tab the gallery has none. */
export function deleteTab(gallery: Gallery, tabId: string, moveTo: string | null): Gallery {
  const left = (gallery.tabs ?? []).filter((t) => t.gallery_id !== tabId)
  if (left.length === (gallery.tabs ?? []).length) return gallery
  if (left.length > 0 && !left.some((t) => t.gallery_id === moveTo)) return gallery
  const stays = gallery.rows.filter((r) => r.gallery_id !== tabId)
  const moved = gallery.rows
    .filter((r) => r.gallery_id === tabId)
    .map((r) => ({ ...r, gallery_id: moveTo }))
  const rows = left.length > 0 ? [...stays, ...moved] : gallery.rows
  return { tabs: left, rows: arrangeGallery(rows, left) }
}

/** Move images to the end of a tab, in the order given. */
export function moveToTab(gallery: Gallery, imageIds: string[], tabId: string): Gallery {
  if (!gallery.tabs?.some((t) => t.gallery_id === tabId)) return gallery
  const moved = imageIds
    .map((id) => gallery.rows.find((r) => r.image_id === id))
    .filter((r): r is GalleryRow => !!r)
    .map((r) => ({ ...r, gallery_id: tabId }))
  const rest = gallery.rows.filter((r) => !imageIds.includes(r.image_id))
  return { ...gallery, rows: arrangeGallery([...rest, ...moved], gallery.tabs) }
}

/** Drop one image on another: it takes that place, in that one's tab. */
export function placeAt(gallery: Gallery, movedId: string, targetId: string): Gallery {
  const from = gallery.rows.findIndex((r) => r.image_id === movedId)
  const to = gallery.rows.findIndex((r) => r.image_id === targetId)
  if (from < 0 || to < 0 || from === to) return gallery
  const rows = gallery.rows.slice()
  const [moved] = rows.splice(from, 1)
  const target = gallery.rows[to]
  rows.splice(to, 0, 'gallery_id' in target ? { ...moved, gallery_id: target.gallery_id } : moved)
  return { ...gallery, rows: arrangeGallery(rows, gallery.tabs) }
}

/** `a`'s tab ids -> `b`'s for the tabs that are the same one: by id
 *  first, then by name among those left over. */
export function matchTabs(a: GalleryTab[], b: GalleryTab[]): Map<string, string> {
  const pairs = new Map<string, string>()
  for (const t of a) if (b.some((o) => o.gallery_id === t.gallery_id)) pairs.set(t.gallery_id, t.gallery_id)
  const free = b.filter((t) => !pairs.has(t.gallery_id))
  for (const t of a) {
    if (pairs.has(t.gallery_id)) continue
    const i = free.findIndex((o) => o.name === t.name)
    if (i >= 0) pairs.set(t.gallery_id, free.splice(i, 1)[0].gallery_id)
  }
  return pairs
}

/** The gallery with Live's tabs: every image that is on Live back in its
 *  tab there, the others where their tab went, or in the first. Which
 *  images there are, and their captions, stay. */
export function takeTabs(gallery: Gallery, live: Gallery): Gallery {
  if (!live.tabs) return gallery
  const pairs = matchTabs(gallery.tabs ?? [], live.tabs)
  const onLive = new Map(live.rows.map((r) => [r.image_id, r.gallery_id]))
  const rows = gallery.rows.map((r) => ({
    ...r,
    gallery_id: onLive.has(r.image_id)
      ? onLive.get(r.image_id)
      : (pairs.get(r.gallery_id ?? '') ?? null)
  }))
  return { tabs: live.tabs, rows: arrangeGallery(rows, live.tabs) }
}
