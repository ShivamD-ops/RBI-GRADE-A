# Reels Revision

A client-side revision library. There is no backend; edits are kept in this browser's IndexedDB (with localStorage fallback) and can be exported as JSON.

## Run locally

```sh
npm install
npm run dev
```

Create a production build with `npm run build` and preview it with `npm run preview`.

## Add bundled collections

Place JSON files in `src/data/`. Each file uses the same structure:

```json
{
  "categories": [{ "id": "cat_example", "name": "Example" }],
  "cards": [{ "id": "card_example", "category": "cat_example", "content": "A fact to remember." }]
}
```

Every category ID must be unique within its file, and each card must reference a category from that file. Vite bundles all `src/data/*.json` files. The app combines them in sorted file-name order. When IDs collide across files, later IDs are prefixed with the source file name, and their card category references are remapped. Invalid files stop startup with a message naming the file and issue.

The first launch offers generic sample collections or an empty library. Reset restores the combined bundled collections. Export JSON to keep a portable copy of your edited library and revision history.
