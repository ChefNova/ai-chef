# ChefNova

A pantry-aware cooking assistant that keeps hard dietary limits. You confirm what is in your kitchen, an LLM proposes recipes, and local code checks every recipe against your diet, time limit, and avoided ingredients before you see it.

*AI proposes. Code checks. You confirm.*

IS 492 Generative AI & Human-AI Systems, University of Illinois Urbana-Champaign, Fall 2026. Checkpoint 4 final submission, Track B (algorithmic evaluation).

| | |
|---|---|
| **Live demo** | https://chefnova.onrender.com/ |
| **Final report** | [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md) |
| **Evaluation data and protocol** | [docs/study_materials/track_b/](docs/study_materials/track_b/README.md) · [validation/extraction/](validation/extraction/README.md) |
| **Figures** | [docs/figures/](docs/figures/) |
| **Architecture** | [architecture.md](architecture.md) · [docs/figures/architecture.svg](docs/figures/architecture.svg) |
| **Safety and privacy** | [docs/safety_privacy.md](docs/safety_privacy.md) |

## Team

| Member | Contact |
| --- | --- |
| Chaitanya Nirantar | cn32@illinois.edu |
| Ananya Jandhyala | ananya22@illinois.edu |
| Aditya Dilip | adityad6@illinois.edu |
| Prathamesh Mulay | pmulay2@illinois.edu |

## What ChefNova does

1. **Add groceries** from a receipt photo, a typed list, or voice. Receipt OCR runs locally and personal lines (address, phone, card, loyalty number) are removed before any text reaches a model. Every path ends in an editable review table, and uncertain items are marked "Needs review".
2. **Confirm the pantry.** No recipe is generated until you confirm your pantry in the current session. Any pantry change clears the confirmation.
3. **Generate.** The confirmed pantry and your limits go to Groq GPT-OSS 120B as JSON, with Gemini 3.5 Flash-Lite as fallback.
4. **Check.** A schema check rejects malformed answers. A local filter then removes any recipe that breaks your diet, time limit, or avoid list. The diet and peanut checks use an AI label saved for each ingredient name; the decision itself is code. Disputed ingredients such as Parmesan are shown with a warning.
5. **Rank.** Python orders the surviving recipes by pantry overlap or your priority and shows the top three, labeled *Cook now*, *Almost ready*, or *Needs shopping*.

Accounts use a username and password (salted scrypt hash) or Google sign-in, and each account keeps its own pantry and preferences. The deployed app stores them in Supabase Postgres; locally they live in SQLite.

**Everyday use:**
- **First run.** A short onboarding sets your diet, other needs and allergens, and your staples.
- **Pantry upkeep:**
  - *I cooked this* takes the recipe's amounts out of the pantry, converting units.
  - Expiry dates are estimated and editable, and food about to expire is used first.
  - Receipts already added are recognized.
  - "I ran out of butter" goes to the shopping list, not the pantry.
- **Recipes:**
  - Save recipes and see what you cooked.
  - Rate recipes; loved ones rank first and disliked ones last.
  - Scale servings, with the pantry check updated.
  - Send missing ingredients to the shopping list.
  - Cook step by step with timers.
- **More dietary needs:** halal, kosher, gluten-free, dairy-free and low-sodium. Each is checked against saved per-ingredient labels.
  - New names are labeled twice, and any disagreement is marked "disputed".
  - A disputed ingredient warns until you mark that you checked your brand.
  - **Check the package you buy:** photograph or type its ingredient list. Code scans it for words that settle each question on their own, such as "animal rennet", "gelatine", or "may contain peanuts". The AI reads the rest and must quote the label; a "yes" whose quote is not on the label becomes "disputed". You see the words behind each answer, and the result applies to your account only.
  - Users can report a recipe that broke their diet; reviewers fix the label on a Label review page.
- **What meals cost:** prices are read from each receipt line and can be typed or corrected in the pantry. Each recipe shows what its pantry ingredients cost at the prices you paid, and lists what it could not price. Cooked meals keep their cost, and the history shows the week's total.
- **On a phone:** a navigation bar appears at the top on narrow screens, with larger buttons and tighter spacing; the desktop layout is unchanged.
- **Less typing:** one-tap quick picks on Get Recipe, and a sample receipt to try the receipt and OCR flow without your own.
- **Cooking mode:** a step tracker, the step's action as an icon, the ingredients that step uses, an "Up next" preview, and timers found in the step text.
- **Dish photos:** recipe cards, the recipe page and cooking mode show a real photo of a similar dish from TheMealDB or Wikimedia Commons, labelled "Similar dish" with its credit. A photo appears only when the dish's name sits inside the recipe's title, and a vegetarian or vegan recipe never shows a photo of a dish with meat in it. Only the recipe title is sent; set `CHEFNOVA_DISH_PHOTOS=0` to turn lookups off.
- **Plan my week:** pick 2–5 dinners. Each night takes the recipe that uses the most food about to expire, counting only what the nights before it leave in the pantry. You get one shopping list for the plan, and the plan names any expiring food it could not use.
- **Your account:**
  - Email verification and password reset by emailed code.
  - Sign-in lockout after repeated failures.
  - Password change, data export as JSON, and account deletion.

How these screens compare with other recipe apps is in [docs/ui_benchmark.md](docs/ui_benchmark.md). Setup for email, reviewers and the demo pantry is in [app/INSTALL.md](app/INSTALL.md#5d--email-reviewers-and-the-demo-pantry-optional).

> **Not an allergy checker.** The dietary filters are preference filters. Nothing in this project establishes allergy safety, and the app says so above every set of recommendations.

## Evaluation results

Five experiments, all described in [Sections 4–5 of the report](docs/FINAL_REPORT.md#4-evaluation-design). Experiments 1–3 measure the original system; Experiments 4–5 re-measure after the fixes those results led to.

| Question | Finding |
|---|---|
| **RQ1.** Does the original regex filter catch forbidden ingredients? (166 held-out labeled ingredients) | Recall 0.47 vegetarian, 0.55 vegan, 0.64 peanut. Misses unlisted meat (prosciutto, veal) and hidden animal products (lard, dashi); hides vegan look-alikes such as coconut milk. |
| **RQ2.** Does an LLM classifier do better? | GPT-OSS 120B and Gemini Flash-Lite both reach recall 1.00, precision 0.98–1.00, for under $0.02 for all 166 items. |
| **RQ3.** End to end, does any recipe break a limit? (12 scenarios × 3 repeats × 4 configurations, 6 adversarial) | 0 of 222 returned recipes broke a diet or avoid limit. The production configuration showed a recipe for 83% of requests; Gemini for 50% (p = 0.005). |
| **RQ4.** Do saved AI labels fix the filter? | Recall 0.95 / 0.98 / 1.00 with precision 1.00. But a label belongs to a name: "Parmesan cheese" warns while plain "parmesan" passes, and one wrong saved label ("cheese" as non-vegetarian) hid 20 safe recipes. |
| **RQ5.** How well do receipts, typed lists, and voice become pantry items? | Receipt recall rose from 40% to 96% (clean) and 33% to 81% (phone photo) after fixing two local checks. Typed lists 97%, voice 100%. No personal data reached a provider. |

## Repository layout

```
ChefNova_app_UI.py          Streamlit app (entry point)
app/                        Application code
  recipe_recommendations.py   prompt, parsing, hard filters, ranking
  ingredient_labels.py        saved per-ingredient AI labels for the diet filter
  receipt_extractor.py        OCR, personal-data removal, grocery extraction
  storage.py                  PantryStore: SQLite or Postgres, versioned migrations
  api.py                      optional FastAPI service
  INSTALL.md                  full setup guide (Tesseract, Google sign-in, Supabase)
docs/
  FINAL_REPORT.md             final report
  study_materials/            index of every dataset, protocol, and result file
    track_b/                    benchmark dataset, protocol, raw results, manual review
    track_b/annotation/         blind sheet and guide for a second annotator
  figures/                    report figures: charts, architecture and schema diagrams
tests/                      pytest suite (389 tests)
validation/
  track_b/                    Experiments 1–4 (benchmark, saved labels, charts, agreement)
  extraction/                 Experiment 5 (synthetic receipts, typed lists, voice)
  recommendations/            Checkpoint 3 recommendation evaluation
literature/                 Checkpoint 1 bibliography
proposal/, reflections/     Checkpoint 1 proposal and individual reflections
```

## Run it locally

Requires Python 3.11+ and, for receipt uploads, the [Tesseract OCR](https://tesseract-ocr.github.io/tessdoc/Installation.html) engine.

```bash
git clone https://github.com/ChefNova/ai-chef.git
cd ai-chef
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r app/requirements.txt
streamlit run ChefNova_app_UI.py                        # http://localhost:8501
```

Enter your own Groq and/or Gemini API key in the key card on **Home**; either provider works on its own. Keys can instead go in `app/.env` as `GROQ_API_KEY` and `GEMINI_API_KEY` (see [app/.env.example](app/.env.example)), or in the host's environment when deployed; then nobody has to type a key, the app shows it as a shared key, and it never reaches the browser. A key typed in the app is used instead and stays in that browser session. No key is stored in this repository. Without `CHEFNOVA_DATABASE_URL`, data is saved to a local SQLite file. Google sign-in, Supabase, and troubleshooting are covered in [app/INSTALL.md](app/INSTALL.md).

Run the tests (10 are skipped unless a Postgres test URL is set):

```bash
python -m pytest tests -q        # plain `pytest` also works (pytest.ini)
```

## Reproduce the evaluation

```bash
pip install -r app/requirements.txt -r validation/requirements.txt

# Offline, no key needed: recompute the reported numbers and figures from the saved results.
python -m validation.track_b.benchmark                 # Experiment 1
python -m validation.track_b.benchmark --resummarize   # Experiment 3 summaries, Fisher tests, scenario win rates
python -m validation.track_b.saved_labels --replay     # Experiment 4 replay, from the saved labels
python -m validation.track_b.charts                    # figures in docs/figures/

# The rest call live models: put GROQ_API_KEY / GEMINI_API_KEY in app/.env first.
python -m validation.track_b.benchmark --live --repeats 3 --pause 3            # Experiment 2 + Experiment 3 load run
python -m validation.track_b.benchmark --live --providers groq --skip-classifier \
  --pause 30 --exp3-output exp3_generation_groq_paced.json                    # Experiment 3 paced Groq run
python -m validation.track_b.saved_labels --generation                         # Experiment 4
python -m validation.extraction.evaluate                                       # Experiment 5
```

Results are written to `docs/study_materials/track_b/results/` and `validation/extraction/results/`; [docs/study_materials/](docs/study_materials/README.md) indexes them. Live results depend on the account's rate limits and on hosted models that change without notice, so they will not match the saved files exactly.

## Limitations

The benchmark was labeled by one annotator (a blind second-annotation kit is in [docs/study_materials/track_b/annotation/](docs/study_materials/track_b/annotation/README.md)); receipts are synthetic and voice input is text-to-speech; the vocabulary is English and leans toward Western and South Asian staples. Accounts have no email verification, password reset, or login rate limit, and the optional FastAPI service has no authentication and must not be exposed publicly. See [Section 6 of the report](docs/FINAL_REPORT.md#6-limitations-and-ethics) and [docs/safety_privacy.md](docs/safety_privacy.md).

## Project history

| Checkpoint | Deliverable |
| --- | --- |
| 1 | Problem definition, literature review ([literature/BIBLIOGRAPHY.md](literature/BIBLIOGRAPHY.md)), [proposal](proposal/PROPOSAL.md), [reflections](reflections/) |
| 2 | Prompt and pipeline validation ([validation/](validation/), [PROMPTING_PROTOCOL.md](validation/PROMPTING_PROTOCOL.md)) |
| 3 | Integrated prototype and recommendation evaluation ([validation/recommendations/REPORT.md](validation/recommendations/REPORT.md), [docs/use-cases.md](docs/use-cases.md)) |
| 4 | Accounts and hosted storage, Track B evaluation, redesigned diet filter and receipt pipeline, [final report](docs/FINAL_REPORT.md) |

## License

ChefNova's code and documentation are released under the [MIT License](LICENSE). The papers in `literature/` belong to their authors and keep their own licenses.
