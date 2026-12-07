# Static GK PDF extraction coverage

- **PDFs processed:** 14
- **Pages processed:** 130 (all PDFs have selectable text; no scanned-only pages found)
- **Revision cards:** 204
- **Subject JSON files:** 5 (each copied to `src/data/` and `output/json/`)
- **Combined master:** `output/json/master_static_gk.json` (26 categories)
- **Unreadable pages:** none detected in text extraction. Selected organization charts and diagrams were rendered and visually reviewed; the IMF SDR flow was added from the diagram.

## Source coverage

| PDF | Pages | Main topics | Cards |
|---|---:|---|---:|
| `737e2175_2a30_4701_8d2a_3833e38fe82c_UN_International_Decades_and_Important_Days__1__lyst1778738391057.pdf` | 9 | UN international decades, years and important days by month | 9 |
| `Awards_lyst1780574540660.pdf` | 9 | international awards, Indian honours and national sports awards | 24 |
| `Banks_in_INdia_lyst1777977965370.pdf` | 5 | bank nationalization, reforms, public/private and specialty banks | 9 |
| `Borders__Peaks_and_Passes_lyst1780574493127.pdf` | 3 | international borders, Himalayan passes and peaks | 4 |
| `Countries_and_Currencies_lyst1780574514944.pdf` | 4 | country capitals, currencies and parliaments | 6 |
| `Indian_Polity_Static_Facts_lyst1779098062370.pdf` | 4 | fundamental rights, writs, legislatures and constitutional offices | 28 |
| `Indian_rivers_and_dams_lyst1779023672686.pdf` | 9 | major Indian rivers, tributaries and dam projects | 13 |
| `International_Organization_lyst1780574384147.pdf` | 33 | UN system, international organizations, governance and functions | 36 |
| `Joint_military_exercises__lyst1779023319100.pdf` | 4 | India’s bilateral and multilateral military exercise schedule | 4 |
| `Major_Plants_and_Ports__Updated_on_May_11__2026__lyst1778476631540.pdf` | 7 | hydro/solar/thermal/nuclear plants, airports and seaports | 7 |
| `NP__WLS__BR__Updated_on_May_11__2026__lyst1778476706056.pdf` | 17 | national parks, wildlife sanctuaries and biosphere reserves by state | 17 |
| `Regional_Organization_lyst1780574432843.pdf` | 16 | regional organizations, memberships, headquarters and roles | 21 |
| `Sports_HQ_lyst1780574400212.pdf` | 1 | international sports organizations and headquarters | 1 |
| `Treaties_and_Conventions_lyst1780574453793.pdf` | 9 | environment, climate, biodiversity, arms control and disaster conventions | 25 |

## Extraction notes

- Content was converted into study cards by subject. Page-oriented list cards preserve dense source tables and rows, including the protected-area, infrastructure, observance and military-exercise schedules.
- Organization charts and diagrams were checked against rendered pages where the PDF text layer did not capture their structure. Other page text was extracted from the embedded text layer.
- The dataset keeps the PDFs’ statements and dates as supplied; it is not independently fact-checked and time-sensitive membership or office-holder claims may age.
- A few source/layout inconsistencies were retained or noted instead of silently changing facts: the Regional Organizations PDF’s OPEC count differs from its member list/withdrawal note; its IORA table OCR repeats India in a chair cell (the extracted member card lists India once); the countries PDF contains capital/currency entries that may be subject to change.
- Null/control characters from the PDF text layer were removed. Page breaks, source filenames and page citations are retained on cards.

## JSON structure

Each source file uses the app’s standard `{ "categories": [], "cards": [] }` format. `master_static_gk.json` combines all source cards and namespaces category IDs so they remain unique. The master is kept outside `src/data/` to avoid importing duplicate cards at application startup.
