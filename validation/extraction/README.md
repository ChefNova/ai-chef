# Experiment 5: grocery extraction (receipts, typed lists, voice)

Report section: `docs/FINAL_REPORT.md`, Section 5.6 (Table 7).

All inputs are synthetic, so no real person's data is involved: invented stores, addresses, card and
loyalty numbers. `dataset.py` holds the labels; `inputs/` holds the rendered receipts (`*_clean.jpg`,
`*_photo.jpg`, a tilted, blurred, noisy, low-resolution JPEG) and the text-to-speech clips
(US, UK, Indian, and Australian English voices from macOS `say`).

`evaluate.py` runs ChefNova's own code: the receipt functions in production order (local OCR,
local sanitizer, Groq with Gemini fallback, evidence check) and the UI's `extract_groceries_from_text`
and `speech_to_text`, loaded from `ChefNova_app_UI.py` without starting the app. For each receipt it
records where each missed item was lost (OCR, sanitizer, model, or evidence check) and whether any
personal string reached the provider.

| File | What it is |
|---|---|
| `results/extraction_eval.json` | Before the receipt fixes: receipts, typed lists and voice |
| `results/extraction_receipts_after_fixes.json` | After the fixes: receipts only (typed and voice paths did not change) |
| `results/extraction_offline.json` | OCR and sanitizer output only, no API calls (after the fixes) |

## Results

| Input | Recall | Precision | Notes |
|---|---:|---:|---|
| Receipt, clean | 40% → 96% | 100% → 98% | Losses before: evidence check 28, sanitizer 27, OCR 6 (of 61) |
| Receipt, photo | 33% → 81% | 94% → 100% | Losses after: sanitizer 6, evidence check 3, OCR 1, model 1 |
| Typed list | 97% | 90% | Quantities 15/19 right; "I ran out of butter" added butter |
| Voice | 100% | 88% | Median word error rate 0 (synthetic speech is clean) |

Fixes in `app/receipt_extractor.py`: the evidence check keeps names expanded from abbreviations but flags
them for review (35 of 86 items) instead of deleting them; the sanitizer keeps a name line with the
weight or "3 @" line below it, accepts a price whose decimal point OCR lost, and drops $0.00 lines and
lines mentioning "rules"; small photos are enlarged before OCR. No personal string reached a provider in
any run. Receipt time was 2–6 s for a single scan and a 23–27 s median back to back, almost all of it
waiting out Groq free-tier HTTP 429 rate limits.

## Run it

```bash
python -m validation.extraction.evaluate --offline                 # OCR and sanitizer only, free
python -m validation.extraction.evaluate                           # all inputs, needs GROQ_API_KEY
python -m validation.extraction.evaluate --receipts-only --output extraction_receipts_after_fixes.json
pytest tests/test_extraction_eval.py tests/test_receipt_recall.py
```
