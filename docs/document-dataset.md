# Offline OCR document dataset

These are evaluation examples only. The production reader receives image bytes and a language. Reference answers stay in the scoring process. There is no training step.

## Generate

From AksharBuddy/backend, with the backend dependencies and a Pillow build supporting RAQM, choose a new output directory outside the repository. Supply a Latin font and a Devanagari font. Example for PowerShell with Windows fonts installed

```powershell
python scripts/build_document_dataset.py "$HOME/ReaderScans" --latin "C:/Windows/Fonts/arial.ttf" --indic "C:/Windows/Fonts/Nirmala.ttf" --seed 58123
python scripts/score_document_dataset.py "$HOME/ReaderScans/manifest.json" "$HOME/ReaderScans/run1.jsonl"
```

Install local Tesseract language packs eng, hin and mar. The script uses the real local Flask extraction job and polling routes with layout_v1. No simplification weights are needed. Reports are created exclusively. Choose a new filename for each run.

## Coverage

Each of the 39 source documents has a PNG and a simulated camera JPEG. The JPEG applies perspective, uneven light, blur, downsampling and compression. A pair shares one reference. Keep both variants of each source together when splitting evaluation data. The synthetic camera view is not an actual photograph.

| Category | Source pages | Content |
|---|---:|---|
| Academic schedule | 7 | 2, 3, 4, 5, 8, 12 and 20 data rows plus header. Four rows are borderless. Longer schedules have a missing room. |
| Certificates | 6 | Fictional recipients with initials, apostrophes, hyphens and identifiers |
| Newspaper | 12 | English, Hindi and Marathi with 1–4 columns. The same article per language tests layout changes. |
| Product labels | 6 | Flat mock packaging with lot, amount, price, packed date and decorative bars |
| Buffet | 4 | Centred price-free menus with patterned borders |
| Receipts | 4 | Fictional items, prices and totals |

Changing the seed varies some text and capture conditions. It does not create independent article topics, physical packaging, handwriting or new layout families.

## Real phone captures

Print any clean pages and photograph them. Under the directory containing manifest.json create phone/ and put the matching captures there, e.g. phone/timetable-20.jpg or phone/newspaper-mr-3.webp. Use lowercase .jpg, .jpeg, .png or .webp. The scorer ignores unrelated filenames.

```powershell
python scripts/score_document_dataset.py "$HOME/ReaderScans/manifest.json" "$HOME/ReaderScans/phone-run.jsonl" --phone
```

For unrelated photographs, use a separate local manifest with manually checked answers. Omit --phone and use an array of records like this one. Keep real identities and private photographs outside Git.

```json
[{"file":"photos/sign.jpg","variant":"phone","language":"en","category":"sign","text":"Room 17","fields":{"room":"Room 17"}}]
```

## Reading the report

CER is character edit distance divided by reference length after Unicode NFC and whitespace normalization. Lower is better. The timetable reference includes pipe separators. Missing structure can therefore affect CER. Correct, expected and returned count cells including headers and blank cells at their exact table, row and column. Field hits test case-sensitive substring presence only, not association or full field accuracy. Column count is a structural check only and a nonempty plain paragraph counts as one column. Review failed samples, ordering and numeric values manually. A zero process exit code indicates successful execution, not perfect recognition.
