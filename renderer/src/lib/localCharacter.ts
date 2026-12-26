/** Whether an id is a Local character's: one that exists only in the
 *  app, with no Live, Pull or Logs. F-list's ids are numbers. */
export function isLocalCharacter(characterId: string | number | null | undefined): boolean {
  return typeof characterId === 'string' && characterId.startsWith('local-')
}
