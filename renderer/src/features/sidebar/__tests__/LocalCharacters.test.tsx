// Local characters in the window: made, renamed, loaded and deleted from
// the sidebar, listed in Settings, and never mixed up with Logs.

import { afterEach, beforeEach, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useStore } from '../../../state'
import { archiveInitialState } from '../../../state/slices/archive'
import { workbenchInitialState } from '../../../state/slices/workbench'
import { installFakeApi, json, type FakeApi } from '../../../test/fakeApi'
import { FlistCharacterZone } from '../../flist/FlistCharacterZone'
import { TrashedLocalCharacters } from '../../flist/TrashedEntries'
import { UnifiedCharacterPicker } from '../UnifiedCharacterPicker'

const LOCAL = 'local-0123456789ab'
let fake: FakeApi

const entry = (name: string, extra: object) => ({
  name,
  id: null,
  on_account: false,
  is_default: false,
  has_archive: false,
  has_logs: false,
  is_local: false,
  last_pulled_at: null,
  backup_count: 0,
  ...extra
})
const sketch = entry('Sketch', { id: LOCAL, is_local: true })
const sketchLogs = entry('Sketch', { has_logs: true })
const dieter = entry('Dieter', { id: 42, on_account: true, has_archive: true })
const payload = (name: string) => ({
  _schema_version: 7,
  _overlay: [],
  character: { id: LOCAL, name, description: `about ${name}`, custom_title: '' },
  images: [],
  galleries: []
})
const KEPT = { filename: '2026-12-26T100000Z.zip', created_at: 1 }

function roster(...rows: object[]): void {
  fake.on('GET /flist/characters', json({ characters: rows }))
  useStore.setState({ flistRoster: rows, flistRosterStatus: 'ready' } as never)
}

beforeEach(() => {
  fake = installFakeApi()
  for (const id of [LOCAL, '42']) {
    const at = `/flist/character/${id}`
    fake
      .on(`GET ${at}/live`, json({ code: 'no_live', message: 'no Live', details: {} }, 404))
      .on(`GET ${at}/zip-backups`, json({ character_id: id, backups: [] }))
      .on(`GET ${at}/images`, json({ character_id: id, images: [] }))
      .on(`GET ${at}/workbench/payload`, json({ payload: payload(id), etag: 'e1', created: false }))
      .on(`GET ${at}/workbench`, json({ workbench: { name: 'w', created_at: 1, updated_at: 1 } }))
  }
  useStore.setState({
    ...workbenchInitialState(),
    ...archiveInitialState(),
    activeCharacter: null,
    flistSession: { active: false },
    charactersStatus: 'idle'
  } as never)
})
afterEach(() => {
  cleanup()
  fake.restore()
})

it('a Local character opens without Logs, a Log folder of its name without a profile', async () => {
  roster(sketchLogs, sketch)
  useStore.getState().selectCharacter('Sketch', LOCAL)
  expect(useStore.getState().flistActiveCharacterId).toBe(LOCAL)
  expect(useStore.getState().activeCharacter).toBeNull()
  await waitFor(() => expect(useStore.getState().flistWorking[LOCAL]?.etag).toBe('e1'))

  // The Logs roster landing later does not pick somebody's Logs for it.
  fake.on('GET /logs/characters', json({ characters: [{ name: 'Sketch' }] }))
  await useStore.getState().loadCharacters()
  expect(useStore.getState().activeCharacter).toBeNull()

  useStore.getState().selectCharacter('Sketch')
  expect(useStore.getState().flistActiveCharacterId).toBeNull()
  expect(useStore.getState().activeCharacter).toBe('Sketch')
})

it('making one opens it; a taken name says so and keeps the dialog', async () => {
  roster(dieter)
  render(<UnifiedCharacterPicker />)
  fireEvent.click(screen.getByRole('button', { name: /Pick a character/ }))
  fireEvent.click(screen.getByTestId('char-picker-new-local'))
  const dialog = screen.getByTestId('new-local-character')
  fake.on(
    'POST /local-characters',
    json({ code: 'name_taken', message: 'You already have Dieter.', details: {} }, 409)
  )
  fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Dieter' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }))
  expect((await screen.findByRole('alert')).textContent).toBe('You already have Dieter.')

  fake.on('POST /local-characters', json({ id: LOCAL, name: 'Sketch' }, 201))
  fake.on('GET /flist/characters', json({ characters: [dieter, sketch] }))
  fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Sketch' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }))
  await waitFor(() => expect(screen.queryByTestId('new-local-character')).toBeNull())
  expect(useStore.getState().flistActiveCharacterId).toBe(LOCAL)
  expect(screen.getByRole('button', { name: /Sketch.*Local/ })).toBeTruthy()
})

it('Load asks for the source, then shows what was loaded; undo brings the old one back', async () => {
  roster(dieter, sketch, sketchLogs)
  useStore.getState().selectCharacter('Sketch', LOCAL)
  await waitFor(() => expect(useStore.getState().flistWorking[LOCAL]?.etag).toBe('e1'))
  render(<FlistCharacterZone />)
  // Signed out, and still there; nothing that needs F-list is offered.
  expect(screen.getByText('Local')).toBeTruthy()
  expect(screen.queryByTestId('flist-zone-openflist')).toBeNull()
  expect(screen.queryByTestId('flist-zone-from-flist')).toBeNull()

  fake.on(
    `POST /flist/character/${LOCAL}/workbench/load-character`,
    json({
      payload: { ...payload('Sketch'), character: { ...payload('Sketch').character, description: 'from Dieter' } },
      etag: 'e2',
      backed_up_first: KEPT,
      images_copied: 0,
      images_recognised: 0,
      images_missing: []
    })
  )
  fireEvent.click(screen.getByTestId('flist-zone-load-character'))
  const dialog = screen.getByTestId('load-character')
  const options = within(dialog).getAllByRole('option').map((o) => o.textContent)
  expect(options).toEqual(['Pick a character…', 'Dieter'])
  fireEvent.change(screen.getByTestId('load-character-source'), { target: { value: '42' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Load' }))

  const text = () =>
    (useStore.getState().flistWorking[LOCAL].payload.character as { description: string }).description
  await waitFor(() => expect(text()).toBe('from Dieter'))
  await waitFor(() => expect(screen.queryByTestId('load-character')).toBeNull())
  useStore.getState().flistUndo(LOCAL)
  expect(text()).toBe(`about ${LOCAL}`)
})

it('deleting the open one closes it, and Settings puts it back', async () => {
  roster(sketch)
  useStore.getState().selectCharacter('Sketch', LOCAL)
  await waitFor(() => expect(useStore.getState().flistWorking[LOCAL]?.etag).toBe('e1'))
  const trashed = { id: LOCAL, name: 'Sketch', deleted_at: 1, deleted_by: 'ui' }
  fake.on(`DELETE /local-characters/${LOCAL}`, json(trashed))
  fake.on('GET /flist/characters', json({ characters: [] }))
  const result = await useStore.getState().flistDeleteLocalCharacter(LOCAL)
  expect(result.ok).toBe(true)
  expect(useStore.getState().flistActiveCharacterId).toBeNull()
  expect(useStore.getState().flistWorking[LOCAL]).toBeUndefined()

  fake.on('GET /local-characters/trash', json({ characters: [trashed] }))
  fake.on(
    'POST /local-characters/trash/put-back',
    json({ restored: [{ id: LOCAL, name: 'Sketch (put back)' }], not_found: [] })
  )
  render(<TrashedLocalCharacters />)
  fireEvent.click(await screen.findByRole('button', { name: 'Put back' }))
  expect(await screen.findByText(/back as Sketch \(put back\)/)).toBeTruthy()
})
