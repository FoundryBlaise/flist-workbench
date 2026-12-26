# Unknown Gallery tabs are not "no Gallery tabs"

F-list added Gallery tabs in December 2026. Every Workbench and Backup
saved before the app kept them says nothing about tabs, and an Upload
that read this silence as "this profile has none" would turn off the tabs
a user has since made on f-list.net. So the absence of tab data is a state
of its own, stored and passed on as such: a source whose tabs are unknown
never changes the tabs on F-list, and only a source that says it has none
turns them off. An Upload identifies a tab by F-list's id first and by its
name second, because a tab made in the app, or one of another character,
has no F-list id the target would know.

## Format

`galleries` has three states wherever it appears:

| Value | Meaning |
| --- | --- |
| missing or `null` | unknown |
| `[]` | the gallery has no tabs |
| a list | the tabs, in their order |

In the Workbench payload, and so in a Backup's `working.json`, it is a
top-level field, and each image names its tab:

```json
{
  "galleries": [
    { "gallery_id": "13377", "name": "Portraits" },
    { "gallery_id": "local-3f2a9c1e", "name": "Sketches" }
  ],
  "images": [
    { "image_id": "47671481", "description": "", "sort_order": 0, "gallery_id": "13377" }
  ]
}
```

In a Backup's `character.json`, which the extension reads, both sit under
`images`:

```json
{
  "images": {
    "galleries": [{ "gallery_id": "13377", "name": "Portraits" }],
    "list": [
      { "position": 0, "filename": "images/47671481.png", "description": "", "gallery_id": "13377" }
    ],
    "missing": [],
    "avatar": { "filename": "avatar.png" }
  }
}
```

- Ids are strings. F-list's are digits; a tab made in the app has a
  `local-` id until a Pull shows the saved profile.
- `gallery_id` on an image is `null` when there are no tabs, and left out
  when they are unknown. In a gallery with tabs, `null` or an id that is
  not in the list means the image is in no tab yet: a new tab starts
  empty, and only the user puts images into it. F-list knows no such
  state, so the extension refuses to upload the tabs while an image is in
  none, rather than pick one for it.
- Images are ordered tab by tab, those in no tab last, and `sort_order` and `position` run
  through all tabs, as on F-list.
- Two tabs may have the same name. A name has 1 to 40 characters, and a
  gallery at most 10 tabs.
- Extension 0.1.1 ignores the new fields.
