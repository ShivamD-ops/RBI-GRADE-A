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

Every category ID must be unique within its file, and each card must reference a category from that file. Vite loads all `src/data/*.json` files as static chunks at startup, then combines them in sorted file-name order. When IDs collide across files, later IDs are prefixed with the source file name, and their card category references are remapped. Invalid files stop startup with a message naming the file and issue.

The first launch offers generic sample collections or an empty library. Reset restores the combined bundled collections. Export JSON to keep a portable copy of your edited library and revision history.

## Atomic revision cards

Run `python scripts/atomicize_json.py` after changing bundled notes to generate single-line cards from every JSON file. It keeps each original card verbatim in `sourceCards`, links generated cards with `sourceCardId` and atom position fields, and preserves all text across the split. After the first run, edit `sourceCards` to change an existing note; `cards` is the generated output. Run `python scripts/atomicize_json.py --check` to validate source snapshots, text coverage, IDs, categories, and single-line card text without rewriting files.

Each source file appears as a top-level category named after the file, with its JSON categories nested underneath. The study screen supports Cards, Table, and Math views; in Math view, TeX fractions, roots, powers, subscripts, and common operators receive readable formatting.

Bundled JSON is read at app startup. Adding or removing files in development triggers Vite's data reload; production builds must be rebuilt to include file changes.
