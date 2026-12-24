# Offline reader verification

The new Windows launcher selects local layout_v1. Close the existing AksharBuddy server first. A mismatched server on port 5000 is never killed. Start AksharBuddy.cmd, then check /health for ocr.pipeline = layout_v1 and ocrRevision = region-retry-2. A custom server started outside the launcher must set OCR_PROVIDER=local and AKSHARBUDDY_OCR_PIPELINE=layout_v1 explicitly. To roll back OCR, stop the server, set AKSHARBUDDY_OCR_PIPELINE=legacy and restart. Rebuild the Flutter app for the review-to-simplification data flow.

## Reproduce from Windows

Use the backend virtual environment, English, Hindi and Marathi Tesseract packs, the existing V2 checkpoint and its original semantic encoder. Extract the archive into a private directory containing inference_config.json, config.json, tokenizer files and model.safetensors. No weights belong in Git. If the original semantic encoder is already cached in the account running Flask, omit the semantic path override.

From AksharBuddy/backend in PowerShell, replace the example local paths.

```powershell
$env:AKSHARBUDDY_MODEL_PATH = "C:\Models\aksharbuddy-indicbart-v2"
$env:AKSHARBUDDY_SEMANTIC_MODEL = "C:\Models\paraphrase-multilingual-mpnet-base-v2"
.\.venv\Scripts\python.exe scripts\verify_live_reader.py --model --manifest C:\PrivateScans\cases.json
```

Use the same environment variables when launching the server. Use --model alone for the three typed model checks. With --manifest, files are relative to the manifest directory. A JSON example follows.

```json
[
  {"file":"article.png","language":"mr"},
  {"file":"page.png","language":"en","text":"Expected text."},
  {"file":"menu.png","language":"en","pairs":[["SNACKS","Tacos","","$2.50"]]},
  {"file":"grid.png","language":"en","cells":[[1,0,0,0,"Name"],[1,0,0,1,"Count"]]}
]
```

List all expected cells including empty cells. Indexing uses page 1, then zero-based table, row and column. The live runner sends file bytes to Flask's extraction job endpoint, polls it, and scores against supplied references. The original benchmark_offline_ocr.py measures synthetic layout reconstruction separately.

## Evidence and limits

* Local backend suite passed 178 tests. The live PNG test uses a real Tesseract subprocess through Flask. The layout-only suite retains synthetic word boxes.
* Live tests with clean rendered English, Hindi and Marathi lines had zero character errors on those three lines. A rendered nine-cell grid including one blank returned all nine values in position. This small sample is not a field accuracy estimate.
* Two reduced screenshot previews were processed locally. The newspaper body produced four columns. The illustrated menu recovered six main-course prices. Some labels, headings and drink prices were still misread. Check low-resolution prices against the original. The reader cannot guarantee recovery of lost pixels.
* With the supplied V2 checkpoint and multilingual MPNet encoder, the first generation failed validation on all three permission examples. The Hindi and Marathi similarities were 0.9646 and 0.9432. The English output changed an obligation marker. A separate raw candidate inverted an operational status. The guard rejects that inversion. No similarity threshold was lowered.
* The same three examples rendered across two lines each went through real image upload, polling and structured simplification. All three returned accepted edits using the controlled lexical fallback. Scores on typed examples were 0.9709, 0.9975 and 0.9900 respectively. No private weights or samples are embedded in this repository. These are regression examples, not a held-out evaluation.
* The fallback applies a limited vocabulary to source text, never to rejected generated content. It can leave complex prose unchanged. Human review remains important. No physical Android sign-off has been performed.
