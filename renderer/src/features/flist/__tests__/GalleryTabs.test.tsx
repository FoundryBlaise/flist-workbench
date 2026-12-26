// Editing Gallery tabs in the Images tab: every change goes through the
// Workbench, so it autosaves and Ctrl+Z takes it back.

import { afterEach, beforeEach, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { useStore } from '../../../state'
import { emptyWorkingSlot, type WorkingPayload } from '../../../state/flist'
import { readGallery } from '../../../state/gallery'
import { installFakeApi, json, type FakeApi } from '../../../test/fakeApi'
import { DRAG_MIME_GALLERY_REORDER } from '../constants'
import { ImagesTab } from '../ImagesTab'

const CID = '42'
let fake: FakeApi

function show(payload: WorkingPayload, readOnly = false): void {
  useStore.setState({
    flistWorking: { [CID]: { ...emptyWorkingSlot(), payload, etag: 'e', materialised: true } },
    flistCharacterImages: {
      [CID]: { byId: { pool1: { extension: 'png', size: 10, added_at: 1 } }, status: 'ready' }
    },
    flistRoster: []
  } as never)
  render(<ImagesTab characterId={CID} readOnly={readOnly} />)
}

const image = (id: string, tab?: string | null) => ({
  image_id: id,
  description: '',
  sort_order: Number(id),
  ...(tab === undefined ? {} : { gallery_id: tab })
})
const TWO_TABS = {
  galleries: [
    { gallery_id: 'a', name: 'Portraits' },
    { gallery_id: 'b', name: 'Sketches' }
  ],
  images: [image('0', 'a'), image('1', 'a'), image('2', 'b')]
}

const gallery = () => readGallery(useStore.getState().flistWorking[CID].payload)
const layout = () => gallery().rows.map((r) => `${r.image_id}:${r.gallery_id}`)
const nameTab = (name: string, button: string) => {
  fireEvent.change(screen.getByLabelText('Name of the Gallery tab'), { target: { value: name } })
  fireEvent.click(screen.getByRole('button', { name: button }))
}

beforeEach(() => {
  const at = `/flist/character/${CID}`
  fake = installFakeApi()
    .on(`POST ${at}/images/repair`, json({ repaired: false }))
    .on(`GET ${at}/images`, json({ character_id: CID, images: [] }))
    .on(`GET ${at}/image-references`, json({}))
    .on(`GET ${at}/trash`, json({ character_id: CID, items: [] }))
    .on(`PUT ${at}/workbench`, json({ etag: 'e2' }))
})
afterEach(() => {
  cleanup()
  fake.restore()
})

it('a new tab is empty; its images are dragged or moved there', () => {
  show({ galleries: [], images: [image('0', null), image('1', null)] })
  fireEvent.click(screen.getByTestId('gallery-tabs-add'))
  nameTab('Portraits', 'Add')
  const id = gallery().tabs![0].gallery_id
  expect(layout()).toEqual(['0:null', '1:null'])
  // The images stay in view, to be dragged over.
  expect(screen.getAllByPlaceholderText('(no description)')).toHaveLength(2)
  expect(screen.getByRole('tab', { name: 'Not in a tab 2' }).getAttribute('aria-selected')).toBe('true')
  expect(useStore.getState().flistWorking[CID].overlay).toEqual(['images', 'galleries'])

  const drag = {
    types: [DRAG_MIME_GALLERY_REORDER],
    getData: (type: string) => (type === DRAG_MIME_GALLERY_REORDER ? '1' : '')
  }
  fireEvent.drop(screen.getByRole('tab', { name: 'Portraits 0' }), { dataTransfer: drag })
  expect(layout()).toEqual([`1:${id}`, '0:null'])
  expect(screen.getByTestId('gallery-tabs-loose').textContent).toMatch(/^1 image is in no tab/)

  fireEvent.click(screen.getByLabelText('Select 0'))
  fireEvent.change(screen.getByLabelText('Move the selected images to a Gallery tab'), {
    target: { value: id }
  })
  expect(layout()).toEqual([`1:${id}`, `0:${id}`])
  expect(screen.queryByRole('tab', { name: /Not in a tab/ })).toBeNull()
  expect(screen.queryByTestId('gallery-tabs-loose')).toBeNull()

  for (let i = 0; i < 3; i++) useStore.getState().flistUndo(CID)
  expect(gallery().tabs).toEqual([])
})

it('selects every shown image at once', () => {
  show(TWO_TABS)
  fireEvent.click(screen.getByLabelText('Select 1'))
  fireEvent.click(screen.getByRole('button', { name: 'Select all 2' }))
  fireEvent.change(screen.getByLabelText('Move the selected images to a Gallery tab'), {
    target: { value: 'b' }
  })
  expect(layout()).toEqual(['2:b', '0:b', '1:b'])
})

it('shows one tab at a time and adds from the Pool to that one', () => {
  show(TWO_TABS)
  fireEvent.click(screen.getByRole('tab', { name: /Sketches/ }))
  expect(screen.getAllByPlaceholderText('(no description)')).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: /Add to profile/ }))
  expect(layout()).toEqual(['0:a', '1:a', '2:b', 'pool1:b'])
})

it('moves the selected images to another tab in one step', () => {
  show(TWO_TABS)
  fireEvent.click(screen.getByLabelText('Select 0'))
  fireEvent.click(screen.getByLabelText('Select 1'))
  fireEvent.change(screen.getByLabelText('Move the selected images to a Gallery tab'), {
    target: { value: 'b' }
  })
  expect(layout()).toEqual(['2:b', '0:b', '1:b'])
  useStore.getState().flistUndo(CID)
  expect(layout()).toEqual(['0:a', '1:a', '2:b'])
})

it('asks where the images of a deleted tab go', () => {
  show(TWO_TABS)
  fireEvent.click(screen.getByRole('button', { name: 'Delete tab' }))
  const dialog = within(screen.getByRole('dialog'))
  fireEvent.click(dialog.getByRole('button', { name: 'Delete tab' }))
  expect(gallery().tabs?.map((t) => t.name)).toEqual(['Sketches'])
  expect(layout()).toEqual(['2:b', '0:b', '1:b'])
})

it('says when the tabs are unknown, and a caption edit leaves them so', () => {
  show({ images: [image('0'), image('1')] })
  expect(screen.getByTestId('gallery-tabs-unknown')).toBeTruthy()
  fireEvent.change(screen.getAllByPlaceholderText('(no description)')[0], {
    target: { value: 'hello' }
  })
  expect(gallery().tabs).toBeNull()
})

it('offers no editing when read-only', () => {
  show(TWO_TABS, true)
  expect(screen.getAllByRole('tab')).toHaveLength(2)
  expect(screen.queryByTestId('gallery-tabs-add')).toBeNull()
  expect(screen.queryByLabelText('Select 0')).toBeNull()
})
