// Gallery tabs in the window (ADR 0006): the same payloads as
// sidecar/tests/test_gallery_tabs.py, stored the same way.

import { describe, expect, it } from 'vitest'
import { seedWorkingFromLive, type WorkingPayload } from '../flist'
import {
  addTab,
  deleteTab,
  moveToTab,
  placeAt,
  readGallery,
  renameTab,
  shiftTab,
  takeTabs,
  withGallery,
  type Gallery
} from '../gallery'
import { fieldValue, mergeWorkbench } from '../merge'
import { computeDiff } from '../../features/flist/diff/diffEngine'

const LIVE = {
  character: { id: 42, name: 'Test Char', description: 'Hi' },
  images: [
    { image_id: 1, sort_order: 0, gallery_id: 12 },
    { image_id: 2, sort_order: 1, gallery_id: 11 },
    { image_id: 3, sort_order: 2, gallery_id: 11 }
  ],
  galleries: [
    { gallery_id: 12, name: 'Sketches', sort_order: 1 },
    { gallery_id: 11, name: 'Portraits', sort_order: 0 }
  ]
}
const { galleries: _tabs, ...LIVE_UNKNOWN } = LIVE
void _tabs
const LIVE_NONE = { ...LIVE_UNKNOWN, galleries: [] }

const layout = (g: Gallery): string[] =>
  g.rows.map((r) => `${r.image_id}:${r.gallery_id === undefined ? '-' : r.gallery_id}`)

/** The payload with one gallery edit, as the window stores it. */
const edited = (p: WorkingPayload, edit: (g: Gallery) => Gallery): WorkingPayload =>
  withGallery(p, edit(readGallery(p)))

describe('reading and seeding', () => {
  it('sorts the images tab by tab, with ids as strings', () => {
    const seeded = seedWorkingFromLive(LIVE)
    expect(seeded.galleries).toEqual([
      { gallery_id: '11', name: 'Portraits' },
      { gallery_id: '12', name: 'Sketches' }
    ])
    expect(layout(readGallery(seeded))).toEqual(['2:11', '3:11', '1:12'])
  })

  it('keeps "unknown" and "none" apart', () => {
    const unknown = seedWorkingFromLive(LIVE_UNKNOWN)
    expect('galleries' in unknown).toBe(false)
    expect(layout(readGallery(unknown))).toEqual(['1:-', '2:-', '3:-'])
    const none = seedWorkingFromLive(LIVE_NONE)
    expect(none.galleries).toEqual([])
    expect(layout(readGallery(none))).toEqual(['1:null', '2:null', '3:null'])
  })
})

describe('edits', () => {
  const g = readGallery(LIVE)

  it('makes every new tab empty, and moves images only when told to', () => {
    const one = addTab(readGallery(LIVE_NONE), ' All ')
    expect(one.tabs?.map((t) => t.name)).toEqual(['All'])
    expect(layout(one)).toEqual(['1:null', '2:null', '3:null'])
    expect(layout(addTab(one, 'Two'))).toEqual(layout(one))
    const id = one.tabs![0].gallery_id
    const sorted = moveToTab(one, ['3'], id)
    expect(layout(sorted)).toEqual([`3:${id}`, '1:null', '2:null'])
    // The rows as stored read back the same.
    expect(layout(readGallery(withGallery({}, sorted)))).toEqual(layout(sorted))
    expect(layout(moveToTab(sorted, ['3'], null))).toEqual(['1:null', '2:null', '3:null'])
  })

  it('refuses names and counts F-list refuses', () => {
    expect(addTab(g, '  ')).toBe(g)
    expect(addTab(g, 'x'.repeat(41))).toBe(g)
    let full = g
    for (let i = 0; i < 12; i++) full = addTab(full, `t${i}`)
    expect(full.tabs).toHaveLength(10)
  })

  it('moves the images of a deleted tab, and refuses without a target', () => {
    expect(deleteTab(g, '11', null)).toBe(g)
    const one = deleteTab(g, '11', '12')
    expect(layout(one)).toEqual(['1:12', '2:12', '3:12'])
    const none = deleteTab(one, '12', null)
    expect(none.tabs).toEqual([])
    expect(layout(none)).toEqual(['1:null', '2:null', '3:null'])
  })

  it('moves tabs and images', () => {
    expect(layout(shiftTab(g, '12', -1))).toEqual(['1:12', '2:11', '3:11'])
    expect(layout(moveToTab(g, ['3'], '12'))).toEqual(['2:11', '1:12', '3:12'])
    // Dropped on an image of another tab, it joins that tab there.
    expect(layout(placeAt(g, '3', '1'))).toEqual(['2:11', '1:12', '3:12'])
    expect(layout(placeAt(g, '2', '3'))).toEqual(['3:11', '2:11', '1:12'])
  })

  it('takes the tabs of Live, keeping images Live does not have', () => {
    const mine = addTab(readGallery(LIVE_NONE), 'Mine')
    const extra = { ...mine, rows: [...mine.rows, { ...mine.rows[0], image_id: 'local-a' }] }
    expect(layout(takeTabs(extra, g))).toEqual(['2:11', '3:11', '1:12', 'local-a:null'])
  })
})

describe('merge', () => {
  const base = seedWorkingFromLive(LIVE)

  it('takes a renamed tab from one side and a moved image from the other', () => {
    const mine = edited(base, (g) => renameTab(g, '11', 'Faces'))
    const theirs = edited(base, (g) => moveToTab(g, ['2'], '12'))
    const { payload, conflicts } = mergeWorkbench(base, mine, theirs)
    expect(conflicts).toEqual([])
    const merged = readGallery(payload)
    expect(merged.tabs?.map((t) => t.name)).toEqual(['Faces', 'Sketches'])
    expect(merged.rows.find((r) => r.image_id === '2')?.gallery_id).toBe('12')
  })

  it('keeps an unsaved caption when a Pull brings the tabs', () => {
    const old = seedWorkingFromLive(LIVE_UNKNOWN)
    const mine = {
      ...old,
      images: readGallery(old).rows.map((r) => (r.image_id === '2' ? { ...r, description: 'new' } : r))
    }
    const { payload, conflicts } = mergeWorkbench(old, mine, base)
    expect(conflicts).toEqual([])
    const merged = readGallery(payload)
    expect(layout(merged)).toEqual(['2:11', '3:11', '1:12'])
    expect(merged.rows[0].description).toBe('new')
  })

  it('asks about an image both moved, naming the tabs', () => {
    const three = edited(base, (g) => addTab(g, 'Third'))
    const third = readGallery(three).tabs![2].gallery_id
    const mine = edited(three, (g) => moveToTab(g, ['2'], '12'))
    const theirs = edited(three, (g) => moveToTab(g, ['2'], third))
    const { conflicts } = mergeWorkbench(three, mine, theirs)
    expect(conflicts).toContain('image_tab.2')
    expect(fieldValue(mine, 'image_tab.2')).toBe('Sketches')
    expect(fieldValue(theirs, 'image_tab.2')).toBe('Third')
  })

  it('leaves an image whose tab the other side deleted in none', () => {
    const mine = edited(base, (g) => moveToTab(g, ['2'], '12'))
    const theirs = edited(base, (g) => deleteTab(g, '12', '11'))
    const merged = readGallery(mergeWorkbench(base, mine, theirs).payload)
    expect(layout(merged)).toEqual(['3:11', '1:11', '2:null'])
  })

  it('takes an image out of its tab when one side did', () => {
    const mine = edited(base, (g) => moveToTab(g, ['2'], null))
    const theirs = edited(base, (g) => renameTab(g, '12', 'Drafts'))
    expect(layout(readGallery(mergeWorkbench(base, mine, theirs).payload))).toEqual([
      '3:11',
      '1:12',
      '2:null'
    ])
  })
})

describe('diff against Live', () => {
  const base = seedWorkingFromLive(LIVE)
  const changed = (edit: (g: Gallery) => Gallery, live: Record<string, unknown> = LIVE): string[] =>
    computeDiff(edited(base, edit), live, null, [])
      .rows.filter((r) => r.kind !== 'unchanged')
      .map((r) => `${r.kind} ${r.path}`)

  it('shows each kind of change on its own', () => {
    expect(changed((g) => g)).toEqual([])
    expect(changed((g) => renameTab(g, '11', 'Faces'))).toEqual(['modified galleries.11'])
    expect(changed((g) => shiftTab(g, '11', 1))).toEqual(['modified galleries#order'])
    expect(changed((g) => moveToTab(g, ['2'], '12'))).toEqual(['modified images.2'])
    expect(changed((g) => moveToTab(g, ['2'], null))).toEqual(['modified images.2'])
    expect(changed((g) => g, { ...LIVE, images: LIVE.images.slice(1) })).toEqual(['added images.1'])
    expect(changed((g) => placeAt(g, '2', '3'))).toEqual([
      'modified images.3',
      'modified images.2'
    ])
    expect(changed((g) => deleteTab(g, '12', '11'))).toEqual([
      'removed galleries.12',
      'modified images.1'
    ])
  })

  it('says nothing about tabs when one side does not know them', () => {
    expect(changed((g) => g, LIVE_UNKNOWN).some((r) => r.includes('galleries'))).toBe(false)
  })
})
