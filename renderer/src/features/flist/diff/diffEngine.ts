// Pure diff comparator. Walks `working.json` against a right-hand
// payload (Live or a Backup) and emits a flat ordered DiffRow list
// the renderer paints into a table. Resolver + kink catalogue come in
// as plain arrays so the engine has zero React dependency.

import type { ResolvedInfotagModel } from '../infotagsResolver'
import type { WorkingPayload } from '../../../state/flist'
import { matchTabs, readGallery, type Gallery, type GalleryTab } from '../../../state/gallery'

export type DiffKind = 'unchanged' | 'modified' | 'added' | 'removed'

export type DiffCategory =
  | 'character'
  | 'settings'
  | 'infotag'
  | 'custom_kink'
  | 'standard_kink'
  | 'gallery_tab'
  | 'image'

/** Shape carried in workingValue / rightValue for `image` rows. Lets
 *  the DiffRow renderer reach the thumbnail (via image_id from the row
 *  path) plus the caption + position without re-walking the payload.
 *  `position` is the raw gallery slot for display only; `orderRank` is
 *  the rank among ids both sides carry and is what classifying/summarising
 *  a "moved" image compares — absolute slots shift on any deletion. */
export interface ImageDiffSide {
  present: boolean
  description: string
  position: number
  orderRank: number
  /** The name of the image's Gallery tab; null without tabs. */
  tab: string | null
  /** In another Gallery tab than on the other side. Such a row has no
   *  order to compare: the ranks count per tab. */
  tabMoved: boolean
}

export interface DiffRow {
  path: string
  category: DiffCategory
  /** Display label resolved against mapping list. Defaults to the raw
   *  segment when no resolver entry exists. */
  label: string
  /** Working-side value. `undefined` when working has no entry at
   *  this path. */
  workingValue: unknown
  /** Right-side value. `undefined` when right has no entry. */
  rightValue: unknown
  kind: DiffKind
  /** True when this path is in `working._overlay` — drives the
   *  ↺ Reset affordance (only authored paths get a reset action). */
  inOverlay: boolean
  /** Stable ordering hint within a category so sectioning is
   *  deterministic across re-renders. */
  order: number
}

export interface DiffModel {
  rows: DiffRow[]
  counts: Record<DiffKind, number>
  /** Subset of categories where at least one row has kind !==
   *  'unchanged'. Drives the category-filter pill state. */
  changedCategories: Set<DiffCategory>
  /** Total non-unchanged row count — convenient for the tab badge. */
  changedRowCount: number
}

export interface DiffKinkCatalogueEntry {
  id: string
  name: string
}

/** Top-level container picks at the diff input. Tier 4 reads from
 *  the canonical paths; anything not enumerated here is ignored. */
const CHAR_FIELDS = ['name', 'custom_title'] as const
const SETTINGS_FIELDS = [
  'public',
  'customs_first',
  'prevent_bookmarks',
  'show_friends',
  'guestbook'
] as const

function pickContainer(payload: unknown, key: string): Record<string, unknown> {
  if (!payload || typeof payload !== 'object') return {}
  const v = (payload as Record<string, unknown>)[key]
  if (v && typeof v === 'object' && !Array.isArray(v)) {
    return v as Record<string, unknown>
  }
  return {}
}

function pickWrappedCharacter(payload: unknown): Record<string, unknown> {
  // F-list serves descriptions either at the top level or inside a
  // `character` wrapper. seedWorkingFromLive normalises into the
  // wrapper; live payloads can do either. Pick the wrapped form when
  // present, else fall back to top-level.
  if (!payload || typeof payload !== 'object') return {}
  const wrapped = (payload as { character?: unknown }).character
  if (wrapped && typeof wrapped === 'object' && !Array.isArray(wrapped)) {
    return wrapped as Record<string, unknown>
  }
  return payload as Record<string, unknown>
}

function pickKinks(payload: unknown): Record<string, unknown> {
  if (!payload || typeof payload !== 'object') return {}
  const k = (payload as { kinks?: unknown }).kinks
  if (k && typeof k === 'object' && !Array.isArray(k)) {
    return k as Record<string, unknown>
  }
  return {}
}

function pickCustomKinks(payload: unknown): Record<string, Record<string, unknown>> {
  if (!payload || typeof payload !== 'object') return {}
  const ck = (payload as { custom_kinks?: unknown }).custom_kinks
  if (ck && typeof ck === 'object' && !Array.isArray(ck)) {
    return ck as Record<string, Record<string, unknown>>
  }
  return {}
}

function isDeepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true
  if (a === null || b === null || a === undefined || b === undefined) return false
  if (typeof a !== typeof b) return false
  if (typeof a !== 'object') return false
  if (Array.isArray(a) !== Array.isArray(b)) return false
  if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length !== b.length) return false
    for (let i = 0; i < a.length; i++) {
      if (!isDeepEqual(a[i], b[i])) return false
    }
    return true
  }
  const ao = a as Record<string, unknown>
  const bo = b as Record<string, unknown>
  const keys = new Set([...Object.keys(ao), ...Object.keys(bo)])
  for (const k of keys) {
    if (!isDeepEqual(ao[k], bo[k])) return false
  }
  return true
}

// Mirror of state/flist.ts + descriptionDiff.ts: the working payload is
// seeded with CRLF normalised to LF, but a raw Live payload still carries
// CRLF. Classifying on the raw strings makes a newline-only difference a
// phantom "modified" (the renderer shows "matches"), so compare normalised.
function descNormalise(v: unknown): unknown {
  return typeof v === 'string' ? (v as string).replace(/\r\n?/g, '\n') : v
}

function classify(workingVal: unknown, rightVal: unknown): DiffKind {
  const wHas = workingVal !== undefined
  const rHas = rightVal !== undefined
  if (!wHas && rHas) return 'removed'
  if (wHas && !rHas) return 'added'
  if (!wHas && !rHas) return 'unchanged'
  return isDeepEqual(workingVal, rightVal) ? 'unchanged' : 'modified'
}

export function computeDiff(
  workingPayload: WorkingPayload | null,
  rightPayload: Record<string, unknown> | null,
  resolver: ResolvedInfotagModel | null,
  kinkCatalogue: DiffKinkCatalogueEntry[]
): DiffModel {
  const rows: DiffRow[] = []
  const overlay = new Set<string>(
    Array.isArray(workingPayload?._overlay) ? (workingPayload!._overlay as string[]) : []
  )

  const workingChar = pickWrappedCharacter(workingPayload)
  const rightChar = pickWrappedCharacter(rightPayload)
  let order = 0

  // 1) character.description is its own row — text-diff lives in the
  //    renderer, but the engine flags add/rem/modified so the badge +
  //    counts include it.
  {
    const path = 'character.description'
    // Compare normalised so a re-pull with different line endings does
    // not read as "modified" while the renderer shows "matches Live".
    const wDesc = descNormalise(workingChar.description)
    const rDesc = descNormalise(rightChar.description)
    rows.push({
      path,
      category: 'character',
      label: 'Description',
      workingValue: wDesc,
      rightValue: rDesc,
      kind: classify(wDesc, rDesc),
      inOverlay: overlay.has(path),
      order: order++
    })
  }

  // 2) character.{name, custom_title}
  for (const field of CHAR_FIELDS) {
    const path = `character.${field}`
    rows.push({
      path,
      category: 'character',
      label: field === 'custom_title' ? 'Custom title' : 'Name',
      workingValue: workingChar[field],
      rightValue: rightChar[field],
      kind: classify(workingChar[field], rightChar[field]),
      inOverlay: overlay.has(path),
      order: order++
    })
  }

  // 3) settings.<field> — boolean flips
  const workingSettings = pickContainer(workingPayload, 'settings')
  const rightSettings = pickContainer(rightPayload, 'settings')
  for (const field of SETTINGS_FIELDS) {
    const path = `settings.${field}`
    rows.push({
      path,
      category: 'settings',
      label: settingsLabel(field),
      workingValue: workingSettings[field],
      rightValue: rightSettings[field],
      kind: classify(workingSettings[field], rightSettings[field]),
      inOverlay: overlay.has(path),
      order: order++
    })
  }

  // 4) infotags.<id> — union of working + right ids, plus any overlay
  //    path that points at infotags. The latter surfaces an authored
  //    deletion where both sides are now missing the key — without it
  //    the row would silently vanish (QA P2-2).
  const workingInfotags = pickContainer(workingPayload, 'infotags')
  const rightInfotags = pickContainer(rightPayload, 'infotags')
  const infotagIdsSet = new Set([...Object.keys(workingInfotags), ...Object.keys(rightInfotags)])
  for (const p of overlay) {
    if (p.startsWith('infotags.')) infotagIdsSet.add(p.slice('infotags.'.length))
  }
  const infotagIds = Array.from(infotagIdsSet).sort()
  for (const id of infotagIds) {
    const path = `infotags.${id}`
    const descriptor = resolver?.byId.get(id)
    const label = descriptor?.label ?? `info_${id}`
    rows.push({
      path,
      category: 'infotag',
      label,
      workingValue: prettyInfotagValue(workingInfotags[id], descriptor),
      rightValue: prettyInfotagValue(rightInfotags[id], descriptor),
      kind: classify(workingInfotags[id], rightInfotags[id]),
      inOverlay: overlay.has(path),
      order: order++
    })
  }

  // 5) custom_kinks.<id>.{name, description, choice} — walk the union
  const workingCk = pickCustomKinks(workingPayload)
  const rightCk = pickCustomKinks(rightPayload)
  const ckIds = unionKeys(workingCk, rightCk)
  for (const id of ckIds) {
    const w = workingCk[id] ?? {}
    const r = rightCk[id] ?? {}
    // Whole-entry add/remove first — when one side has no row at all.
    if (workingCk[id] === undefined || rightCk[id] === undefined) {
      const path = `custom_kinks.${id}`
      rows.push({
        path,
        category: 'custom_kink',
        label: kinkRowLabel(id, w, r),
        workingValue: workingCk[id],
        rightValue: rightCk[id],
        kind: classify(workingCk[id], rightCk[id]),
        inOverlay: overlay.has(path) || overlay.has(`${path}._deleted`),
        order: order++
      })
      continue
    }
    // Per-field rows. Tombstones (`_deleted: true`) collapse to a
    // single per-entry row marked modified vs the right.
    const tomb = w._deleted === true
    if (tomb) {
      const path = `custom_kinks.${id}._deleted`
      rows.push({
        path,
        category: 'custom_kink',
        label: kinkRowLabel(id, w, r),
        workingValue: 'tombstoned',
        rightValue: 'present',
        kind: 'modified',
        inOverlay: overlay.has(path),
        order: order++
      })
      continue
    }
    for (const field of ['name', 'description', 'choice'] as const) {
      const path = `custom_kinks.${id}.${field}`
      rows.push({
        path,
        category: 'custom_kink',
        label: `${kinkRowLabel(id, w, r)} · ${field}`,
        workingValue: w[field],
        rightValue: r[field],
        kind: classify(w[field], r[field]),
        inOverlay: overlay.has(path),
        order: order++
      })
    }
  }

  // 6) kinks.<id> — union of explicit-choice ids on either side
  const workingK = pickKinks(workingPayload)
  const rightK = pickKinks(rightPayload)
  const explicit = (v: unknown) =>
    typeof v === 'string' && v !== '' && v !== 'undecided'
  const kinkIds = new Set<string>()
  for (const [id, val] of Object.entries(workingK)) if (explicit(val)) kinkIds.add(id)
  for (const [id, val] of Object.entries(rightK)) if (explicit(val)) kinkIds.add(id)
  // Also include any path the user touched, even if the value happens
  // to be `undecided` now — overlay is authoritative.
  for (const p of overlay) {
    if (p.startsWith('kinks.')) kinkIds.add(p.slice('kinks.'.length))
  }
  const kinkLookup = new Map(kinkCatalogue.map((k) => [k.id, k.name]))
  for (const id of Array.from(kinkIds).sort()) {
    const path = `kinks.${id}`
    // F-list semantics: a missing entry and an explicit "undecided"
    // are the same thing — neither side has a choice. Treat both as
    // "no value" when classifying so an overlay-tracked row that's
    // been cleared back to undecided doesn't show as +added vs a
    // Live snapshot that simply omits the kink. Display still falls
    // back to the literal "undecided" so the table reads sensibly.
    const wReal =
      workingK[id] !== undefined && workingK[id] !== 'undecided'
        ? workingK[id]
        : undefined
    const rReal =
      rightK[id] !== undefined && rightK[id] !== 'undecided'
        ? rightK[id]
        : undefined
    rows.push({
      path,
      category: 'standard_kink',
      label: kinkLookup.get(id) ?? id,
      workingValue: wReal ?? 'undecided',
      rightValue: rReal ?? 'undecided',
      kind: classify(wReal, rReal),
      inOverlay: overlay.has(path),
      order: order++
    })
  }

  // 7) Gallery tabs: one row per tab, and one for their order. Only when
  //    both sides know their tabs (ADR 0006): a Backup from before the
  //    app kept them says nothing about tabs, which is no change.
  const working = readGallery(workingPayload)
  const right = readGallery(rightPayload)
  const tabPairs = matchTabs(working.tabs ?? [], right.tabs ?? [])
  if (working.tabs && right.tabs) {
    const inOverlay = overlay.has('galleries')
    const pushTab = (id: string, w: string | undefined, r: string | undefined): void => {
      rows.push({
        path: `galleries.${id}`,
        category: 'gallery_tab',
        label: w ?? r ?? id,
        workingValue: w,
        rightValue: r,
        kind: classify(w, r),
        inOverlay,
        order: order++
      })
    }
    const rightName = new Map(right.tabs.map((t) => [t.gallery_id, t.name]))
    for (const tab of working.tabs) {
      const pair = tabPairs.get(tab.gallery_id)
      pushTab(tab.gallery_id, tab.name, pair === undefined ? undefined : rightName.get(pair))
    }
    const paired = new Set(tabPairs.values())
    for (const tab of right.tabs) {
      if (!paired.has(tab.gallery_id)) pushTab(tab.gallery_id, undefined, tab.name)
    }
    const wOrder = working.tabs.flatMap((t) => tabPairs.get(t.gallery_id) ?? [])
    const rOrder = right.tabs.map((t) => t.gallery_id).filter((id) => paired.has(id))
    if (!isDeepEqual(wOrder, rOrder)) {
      const names = (tabs: GalleryTab[]): string => tabs.map((t) => t.name).join(', ')
      rows.push({
        path: 'galleries#order',
        category: 'gallery_tab',
        label: 'Order of the Gallery tabs',
        workingValue: names(working.tabs),
        rightValue: names(right.tabs),
        kind: 'modified',
        inOverlay,
        order: order++
      })
    }
  }

  // 8) images.<image_id> — union of the gallery on either side. A row
  //    is `modified` when caption, Gallery tab or *relative order*
  //    changed; `added` when working has the image but right doesn't (or
  //    vice versa for `removed`). The whole `images` array is one
  //    overlay path so every image row shares the same inOverlay flag.
  //
  // Deleting an image renumbers every absolute index after the gap —
  // comparing raw slots calls all survivors "moved into a different
  // slot" even though nothing reordered (the user deleted picture 1,
  // pictures 2+3 became 1+2). What actually differs is ordering, so
  // rank each side's ids against the ids both sides carry and compare
  // ranks. With Gallery tabs on both sides the ranks count inside each
  // tab, so neither a moved image nor a reordered tab shuffles the
  // others. Raw positions still travel in the row for display (#N).
  const byTab = !!working.tabs?.length && !!right.tabs?.length
  const workingImages = pickGallery(working)
  const rightImages = pickGallery(right)
  const tabMoved = (id: string): boolean => {
    const w = workingImages.get(id)
    const r = rightImages.get(id)
    if (!byTab || !w || !r) return false
    return (w.tabId === null ? null : tabPairs.get(w.tabId)) !== r.tabId
  }
  const comparable = new Set(
    Array.from(workingImages.keys()).filter((id) => rightImages.has(id) && !tabMoved(id))
  )
  const workingRanks = orderRanks(workingImages, comparable, byTab)
  const rightRanks = orderRanks(rightImages, comparable, byTab)
  const imageIds = new Set<string>([...workingImages.keys(), ...rightImages.keys()])
  const imagesInOverlay = overlay.has('images')
  for (const id of Array.from(imageIds).sort(imageIdComparator(workingImages, rightImages))) {
    const side = (
      image: PickedImage | undefined,
      ranks: Map<string, number>
    ): ImageDiffSide | undefined =>
      image && {
        present: true,
        description: image.description,
        position: image.position,
        orderRank: ranks.get(id) ?? -1,
        tab: image.tab,
        tabMoved: tabMoved(id)
      }
    const workingValue = side(workingImages.get(id), workingRanks)
    const rightValue = side(rightImages.get(id), rightRanks)
    rows.push({
      path: `images.${id}`,
      category: 'image',
      label: id.startsWith('local-') ? `Local · ${id.slice(6)}` : `Image ${id}`,
      workingValue,
      rightValue,
      kind: classifyImages(workingValue, rightValue),
      inOverlay: imagesInOverlay,
      order: order++
    })
  }

  const counts: Record<DiffKind, number> = {
    unchanged: 0,
    modified: 0,
    added: 0,
    removed: 0
  }
  const changedCategories = new Set<DiffCategory>()
  for (const row of rows) {
    counts[row.kind]++
    if (row.kind !== 'unchanged') changedCategories.add(row.category)
  }
  const changedRowCount = counts.modified + counts.added + counts.removed
  return { rows, counts, changedCategories, changedRowCount }
}

interface PickedImage {
  description: string
  position: number
  tabId: string | null
  tab: string | null
}

function pickGallery(gallery: Gallery): Map<string, PickedImage> {
  const names = new Map((gallery.tabs ?? []).map((t) => [t.gallery_id, t.name]))
  return new Map(
    gallery.rows.map((row, position) => {
      const tabId = row.gallery_id ?? null
      return [
        row.image_id,
        { description: row.description, position, tabId, tab: names.get(tabId ?? '') ?? null }
      ]
    })
  )
}

// Ranks over the given ids, in each side's own order and, with Gallery
// tabs, inside each tab. A deletion renumbers every absolute index behind
// the gap; raw slots would report the survivors as moved even though
// their ordering is identical. Ranks only change when an image truly
// reordered — a deleted neighbour shifts nothing.
function orderRanks(
  gallery: Map<string, PickedImage>,
  ids: Set<string>,
  byTab: boolean
): Map<string, number> {
  const out = new Map<string, number>()
  const next = new Map<string | null, number>()
  for (const [id, image] of gallery) {
    if (!ids.has(id)) continue
    const group = byTab ? image.tabId : null
    const rank = next.get(group) ?? 0
    out.set(id, rank)
    next.set(group, rank + 1)
  }
  return out
}

// Image rows compare on caption, Gallery tab and relative order, never
// on absolute slots: deleting or adding a neighbour shifts every index
// after it without reordering anything.
function classifyImages(w: ImageDiffSide | undefined, r: ImageDiffSide | undefined): DiffKind {
  if (!w && r) return 'removed'
  if (w && !r) return 'added'
  if (!w || !r) return 'unchanged'
  const same = w.description === r.description && !w.tabMoved && w.orderRank === r.orderRank
  return same ? 'unchanged' : 'modified'
}

function imageIdComparator(
  working: Map<string, PickedImage>,
  right: Map<string, PickedImage>
) {
  // Order rows by working-side position first (so the diff reads top-
  // down like the gallery), then by right-side position for ids that
  // only exist on the right, then lexicographically as a tiebreak.
  return (a: string, b: string): number => {
    const wa = working.get(a)?.position
    const wb = working.get(b)?.position
    if (wa !== undefined && wb !== undefined) return wa - wb
    if (wa !== undefined) return -1
    if (wb !== undefined) return 1
    const ra = right.get(a)?.position ?? 0
    const rb = right.get(b)?.position ?? 0
    if (ra !== rb) return ra - rb
    return a < b ? -1 : a > b ? 1 : 0
  }
}

function unionKeys(
  a: Record<string, unknown>,
  b: Record<string, unknown>
): string[] {
  const set = new Set<string>([...Object.keys(a), ...Object.keys(b)])
  return Array.from(set).sort()
}

function settingsLabel(field: (typeof SETTINGS_FIELDS)[number]): string {
  switch (field) {
    case 'public':
      return 'Public profile'
    case 'customs_first':
      return 'Show custom kinks first'
    case 'prevent_bookmarks':
      return 'Prevent bookmarks'
    case 'show_friends':
      return 'Show friends'
    case 'guestbook':
      return 'Enable guestbook'
  }
}

function prettyInfotagValue(
  raw: unknown,
  descriptor:
    | { type: string; listItems?: { value: string; label: string }[] }
    | undefined
): unknown {
  // Resolve `list` infotag values from the listitem id to the human
  // label so a diff row reads "Human" not "10". Leaves text/number
  // values alone.
  if (raw === undefined || raw === null) return raw
  if (descriptor?.type === 'list' && Array.isArray(descriptor.listItems)) {
    const match = descriptor.listItems.find((item) => item.value === String(raw))
    if (match) return match.label
  }
  return raw
}

function kinkRowLabel(
  id: string,
  working: Record<string, unknown>,
  right: Record<string, unknown>
): string {
  const name =
    (typeof working.name === 'string' && working.name) ||
    (typeof right.name === 'string' && right.name) ||
    (id.startsWith('local:') ? 'New kink' : `kink#${id}`)
  return name
}
