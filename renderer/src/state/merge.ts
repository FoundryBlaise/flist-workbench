// The field-by-field merge of two versions of a Workbench: the
// window's (mine, with unsaved edits) and another writer's (theirs, a
// model's tool call, say), both grown from the payload last saved
// (base). The overlay cannot tell which side changed a field: it lists
// what was authored relative to Live, by anyone, and saves never clear
// it. The base can.
//
// Fields, each merged whole:
//   character.<key>     the description is one field: two versions of
//                       the text are never spliced. Custom title, name.
//   infotags.<id>       one profile field.
//   kinks.<id>          one kink's choice.
//   custom_kinks.<id>   one custom kink: name, description, choice,
//                       sub-kinks and its delete mark together.
//   custom_kinks#order  the order of the custom kinks all three versions
//                       hold; a kink added or removed is its own field.
//   images.<id>         one gallery image: being on the gallery, and its
//                       caption.
//   image_tab.<id>      the Gallery tab one image is in.
//   galleries           the Gallery tabs: which, their names and order.
//   images#order        the order of the gallery images all three hold.
//   <key>               any other top-level key (settings, inlines…).
//
// A field one side left as it was in the base takes the other side's
// value; a field both changed to the same value is that value; a field
// both changed differently is a conflict, settled by `choices` or left
// as mine.
//
// Pure: no store import.

import { galleryRows, isDeepEqual, type WorkingPayload } from './flist'
import { arrangeGallery, galleryTabs } from './gallery'

export type MergeSide = 'mine' | 'theirs'

export interface MergeResult {
  payload: WorkingPayload
  /** Fields both sides changed differently that `choices` does not
   *  settle, in payload order. The payload holds mine there. */
  conflicts: string[]
}

export const GALLERY_ORDER = 'images#order'
export const CUSTOM_KINK_ORDER = 'custom_kinks#order'
/** The key part of a field that says which Gallery tab an image is in. */
export const IMAGE_TAB = 'image_tab'

/** A field key's parts: the payload key it sits under, and the member's
 *  id for a field inside a keyed container or the gallery
 *  (`infotags.9` is `infotags` and `9`; `settings` has no id). */
export function splitField(key: string): { top: string; id: string | null } {
  const dot = key.indexOf('.')
  return dot < 0 ? { top: key, id: null } : { top: key.slice(0, dot), id: key.slice(dot + 1) }
}

/** Containers whose entries are fields of their own. */
const KEYED = new Set(['character', 'infotags', 'kinks', 'custom_kinks'])
/** Marks a keyed container (or the gallery) as present on a side. */
const PRESENT = Object.freeze({ present: true })

type Fields = Map<string, unknown>

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === 'object' && !Array.isArray(v)
}

function customKinkOrderOf(payload: WorkingPayload | null): string[] {
  const raw = payload?._custom_kinks_order
  return Array.isArray(raw) ? raw.map(String) : []
}

function fieldsOf(payload: WorkingPayload | null): Fields {
  const out: Fields = new Map()
  if (!payload) return out
  for (const [key, value] of Object.entries(payload)) {
    if (key === '_overlay' || key === '_custom_kinks_order') continue
    // F-list answers `kinks: []` for none; it is the empty container.
    const entries = isPlainObject(value)
      ? value
      : Array.isArray(value) && value.length === 0
        ? {}
        : null
    if (KEYED.has(key) && entries) {
      out.set(key, PRESENT)
      for (const [id, v] of Object.entries(entries)) out.set(`${key}.${id}`, v)
    } else if (key === 'images' && Array.isArray(value)) {
      out.set(key, PRESENT)
      // A row's position is the order field's business, not the row's.
      for (const row of galleryRows(payload)) {
        const rest: Record<string, unknown> = { ...row }
        delete rest.sort_order
        delete rest.gallery_id
        out.set(`images.${row.image_id}`, rest)
        if (row.gallery_id !== undefined) out.set(`${IMAGE_TAB}.${row.image_id}`, row.gallery_id)
      }
    } else {
      out.set(key, value)
    }
  }
  return out
}

/** Each side's sequence cut down to the ids all three hold: the part of
 *  an order the sides can disagree about. An id one side added or
 *  removed is that id's own field. */
function commonOrders(seqs: [string[], string[], string[]]): [string[], string[], string[]] {
  const [b, m, t] = seqs.map((s) => new Set(s))
  const common = (id: string) => b.has(id) && m.has(id) && t.has(id)
  return seqs.map((s) => s.filter(common)) as [string[], string[], string[]]
}

/** The final sequence: the merged order of the ids all three hold, then
 *  every other member placed before the id it preceded on the side it
 *  came from, or last (an image added at the end stays at the end). */
function arrange(order: string[], members: Set<string>, sides: string[][]): string[] {
  const out = order.filter((id) => members.has(id))
  for (const seq of sides) {
    seq.forEach((id, i) => {
      if (!members.has(id) || out.includes(id)) return
      const next = seq.slice(i + 1).find((later) => out.includes(later))
      if (next === undefined) out.push(id)
      else out.splice(out.indexOf(next), 0, id)
    })
  }
  return out
}

/** The field an overlay path belongs to; null for a path that covers
 *  several fields (the gallery's `images`). */
function fieldOfPath(path: string): string | null {
  if (path === 'images') return null
  if (path === 'custom_kinks._order') return CUSTOM_KINK_ORDER
  const segs = path.split('.')
  if (KEYED.has(segs[0]) && segs.length > 1) return `${segs[0]}.${segs[1]}`
  return segs[0]
}

export function mergeWorkbench(
  base: WorkingPayload | null,
  mine: WorkingPayload,
  theirs: WorkingPayload,
  choices: Record<string, MergeSide> = {}
): MergeResult {
  const sides = [base, mine, theirs] as const
  const [b, m, t] = sides.map(fieldsOf)

  const galleries = sides.map(galleryRows)
  const galleryIds = galleries.map((g) => g.map((r) => r.image_id)) as [
    string[],
    string[],
    string[]
  ]
  const kinkOrders = sides.map(customKinkOrderOf) as [string[], string[], string[]]
  const ordered = [
    [GALLERY_ORDER, commonOrders(galleryIds)],
    [CUSTOM_KINK_ORDER, commonOrders(kinkOrders)]
  ] as const
  for (const [key, orders] of ordered) {
    ;[b, m, t].forEach((fields, i) => fields.set(key, orders[i]))
  }

  const keys = [...new Set([...t.keys(), ...m.keys(), ...b.keys()])]
  const merged: Fields = new Map()
  const source = new Map<string, MergeSide | null>()
  const conflicts: string[] = []
  for (const key of keys) {
    const bv = b.get(key)
    const mv = m.get(key)
    const tv = t.get(key)
    if (isDeepEqual(mv, tv)) {
      merged.set(key, mv)
      source.set(key, null)
    } else if (isDeepEqual(mv, bv)) {
      merged.set(key, tv)
      source.set(key, 'theirs')
    } else if (isDeepEqual(tv, bv)) {
      merged.set(key, mv)
      source.set(key, 'mine')
    } else {
      const side = choices[key]
      if (!side) conflicts.push(key)
      merged.set(key, side === 'theirs' ? tv : mv)
      source.set(key, side ?? 'mine')
    }
  }

  const payload: WorkingPayload = {}
  for (const [key, value] of merged) {
    if (value === undefined || key === GALLERY_ORDER || key === CUSTOM_KINK_ORDER) continue
    const { top, id } = splitField(key)
    if (top === IMAGE_TAB) continue
    if (top === 'images') {
      if (id === null) payload.images = []
      continue
    }
    if (id === null) {
      if (value === PRESENT) {
        if (!isPlainObject(payload[key])) payload[key] = {}
      } else {
        payload[key] = value
      }
      continue
    }
    if (!isPlainObject(payload[top])) payload[top] = {}
    ;(payload[top] as Record<string, unknown>)[id] = value
  }

  // The gallery: its members are the images whose field kept them.
  if (Array.isArray(payload.images)) {
    const members = new Set<string>()
    for (const [k, v] of merged) {
      const { top, id } = splitField(k)
      if (top === 'images' && id !== null && v !== undefined) members.add(id)
    }
    const ids = arrange(merged.get(GALLERY_ORDER) as string[], members, [
      galleryIds[2],
      galleryIds[1]
    ])
    // Positions as the side whose sequence this is had them; renumbered
    // only for a sequence neither side had.
    const like = [galleries[2], galleries[1]].find((g) =>
      isDeepEqual(
        g.map((r) => r.image_id),
        ids
      )
    )
    const rows = ids.map((id, i) => ({
      ...(merged.get(`images.${id}`) as { image_id: string; description: string }),
      sort_order: like?.find((r) => r.image_id === id)?.sort_order ?? i
    }))
    // The tabs decide the final order, and an image whose tab one side
    // deleted is in none. A side that turned tabs off says nothing about
    // where an image belongs among the tabs that stay.
    const tabs = galleryTabs(payload)
    payload.images = tabs
      ? arrangeGallery(
          rows.map((row) => {
            const key = `${IMAGE_TAB}.${row.image_id}`
            const from = source.get(key) === 'theirs' ? theirs : mine
            const takenOut = merged.get(key) === null && !!galleryTabs(from)?.length
            const tab = takenOut ? null : (merged.get(key) ?? t.get(key) ?? m.get(key) ?? null)
            return { ...row, gallery_id: tab as string | null }
          }),
          tabs
        )
      : rows
  }

  // The custom kinks' order, kept only when a side keeps one.
  if ([mine, theirs].some((p) => Array.isArray(p._custom_kinks_order))) {
    const kinks = isPlainObject(payload.custom_kinks) ? payload.custom_kinks : {}
    const listed = new Set([...kinkOrders[1], ...kinkOrders[2]])
    const members = new Set(Object.keys(kinks).filter((id) => listed.has(id)))
    payload._custom_kinks_order = arrange(merged.get(CUSTOM_KINK_ORDER) as string[], members, [
      kinkOrders[2],
      kinkOrders[1]
    ])
  }

  // The overlay: each path as the side its field was taken from has it;
  // for a field both left alike, whichever side changed the path.
  const overlays = sides.map((p) => new Set(Array.isArray(p?._overlay) ? p._overlay : []))
  const [ob, om, ot] = overlays
  const paths = [...new Set([...ot, ...om, ...ob])]
  payload._overlay = paths.filter((path) => {
    const field = fieldOfPath(path)
    const side = field ? source.get(field) : null
    const inMine = om.has(path)
    const inTheirs = ot.has(path)
    if (side === 'mine') return inMine
    if (side === 'theirs') return inTheirs
    if (inMine === inTheirs) return inMine
    return inMine === ob.has(path) ? inTheirs : inMine
  })

  return { payload, conflicts }
}

/** One side's value of a merge field, for showing it: a gallery's or
 *  the custom kinks' whole order for the order fields, names for the
 *  Gallery tabs, undefined for a
 *  field the side does not have. */
export function fieldValue(payload: WorkingPayload, key: string): unknown {
  if (key === GALLERY_ORDER) return galleryRows(payload).map((r) => r.image_id)
  if (key === CUSTOM_KINK_ORDER) return customKinkOrderOf(payload)
  if (key === 'galleries') return galleryTabs(payload)?.map((tab) => tab.name)
  const value = fieldsOf(payload).get(key)
  if (splitField(key).top === IMAGE_TAB) {
    return galleryTabs(payload)?.find((tab) => tab.gallery_id === value)?.name
  }
  return value === PRESENT ? undefined : value
}
