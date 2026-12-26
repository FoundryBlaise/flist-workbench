import { test, expect, type Page } from '@playwright/test'
import { menuAction, seedCharacter, withApp } from './launch'

// A Local character's whole life, signed out: made empty, another
// character loaded into it, deleted and put back from Settings.

const ID = '4242'
const NAME = 'Cobalt Wren'
const BEFORE = 'Before the edit.'
const DRAFT = 'Drafted locally.'

const editor = (window: Page) => window.locator('.cm-content')

async function openPicker(window: Page): Promise<void> {
  await window.getByTestId('char-picker').getByRole('button').first().click()
}

test('a Local character is made, loaded into, deleted and put back', async () => {
  const dataDir = await seedCharacter(ID, NAME, BEFORE)
  await withApp(
    async ({ app, window }) => {
      await openPicker(window)
      await window.getByTestId('char-picker-new-local').click()
      const create = window.getByTestId('new-local-character')
      await create.getByLabel('Name').fill('Sketch')
      await create.getByRole('button', { name: 'Create' }).click()
      await expect(create).toBeHidden()
      await expect(window.getByTestId('char-picker')).toContainText('Local')
      await editor(window).click()
      await window.keyboard.type(DRAFT)

      await window.getByTestId('flist-zone-load-character').click()
      const load = window.getByTestId('load-character')
      await window.getByTestId('load-character-source').selectOption({ label: NAME })
      await load.getByRole('button', { name: 'Load', exact: true }).click()
      await expect(load).toBeHidden()
      await expect(editor(window)).toHaveText(BEFORE)
      // The replaced Workbench, with what was just typed, is a Backup.
      await expect(window.getByText('before Load')).toBeVisible()

      await openPicker(window)
      await window
        .locator('.char-picker-row-pick', { hasText: 'Sketch' })
        .click({ button: 'right' })
      await window.getByText('Delete…', { exact: true }).click()
      await window.getByRole('button', { name: 'Move to Trash' }).click()
      await expect(window.getByTestId('delete-local-character')).toBeHidden()

      await menuAction(app, 'settings')
      const trash = window.getByTestId('trashed-local-characters')
      await trash.scrollIntoViewIfNeeded()
      await trash.getByRole('button', { name: 'Put back' }).click()
      await expect(trash).toContainText('Sketch is back in the character list.')
    },
    { dataDir }
  )
})
