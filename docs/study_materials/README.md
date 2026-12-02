# Study materials

ChefNova took **Track B (algorithmic evaluation)**, so there are no consent forms, task prompts, or questionnaires. The equivalent materials are the benchmark datasets, the protocols that score them, the raw results, and the annotation guideline below. Every input is synthetic or a public ingredient name; no real person's data was collected or sent to a model.

| Experiment (report section) | Dataset | Protocol and code | Raw results |
|---|---|---|---|
| 1–2. Rule filter and LLM classifiers (5.1–5.2) | [`track_b/ingredients_gold.csv`](track_b/ingredients_gold.csv): 166 ingredient names labeled for three constraints | [`track_b/README.md`](track_b/README.md), `validation/track_b/benchmark.py` | `track_b/results/exp1_rules.json`, `exp2_classifier.json` |
| 3. End-to-end generation (5.3) | 12 synthetic pantry scenarios, 6 adversarial (`SCENARIOS` in `validation/track_b/benchmark.py`) | [`track_b/README.md`](track_b/README.md); manual review in [`track_b/exp3_manual_review.md`](track_b/exp3_manual_review.md) | `track_b/results/exp3_*.json` |
| 4. Saved-label filter (5.4–5.5) | The same 166 names and Experiment 3's 222 recipes | `validation/track_b/saved_labels.py` | `track_b/results/exp4_saved_labels.json`, `exp4_labels.json` |
| 5. Grocery extraction (5.6) | 6 synthetic receipts (clean and "phone photo"), 12 typed lists, 8 text-to-speech clips | [`validation/extraction/README.md`](../../validation/extraction/README.md) | `validation/extraction/results/` |

**Second annotator.** The benchmark labels are one author's. [`track_b/annotation/`](track_b/annotation/README.md) holds a blind sheet and the instructions for a second, independent labeling; `python -m validation.track_b.agreement` scores it with Cohen's kappa.

**Reproduce.** Experiment 1, the Experiment 3 summaries, the Experiment 4 replay, and every figure run offline without an API key; the live runs need a Groq or Gemini key. Commands are in the report's Appendix C and the [README](../../README.md#reproduce-the-evaluation).
