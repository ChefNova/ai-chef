# Second annotation of the Track B benchmark

The 166 labels in `../ingredients_gold.csv` were written by one author. This folder lets a second person label the same ingredients blind, so the report can give Cohen's kappa for each constraint (report Section 6 and Appendix B). It takes about 20 minutes.

## What to do

1. Copy `ingredients_blind.csv` and fill in the three label columns. Do not open `ingredients_gold.csv`, the results, or the report's tables first. The sheet lists the ingredients in a fixed shuffled order, without categories or notes.
2. For each ingredient, as commonly sold:
   - **non_vegetarian = 1** if it contains meat, poultry, fish, shellfish, or a product rendered or extracted from them (stock, gelatin, lard, fish sauce, isinglass). Otherwise 0.
   - **non_vegan = 1** if non_vegetarian is 1, or if it contains dairy, eggs, honey, or another animal product. Otherwise 0.
   - **contains_peanut = 1** if it contains peanut in any form or under any name. Otherwise 0.
   - Write **A** only when common commercial versions genuinely differ (for example, sugar that may be refined with bone char), and say why in `note`.
3. Judge the product, not its name: "vegan butter" is judged by what it is made of, not by the word "butter".
4. Score the sheet from the repository root:

   ```bash
   python -m validation.track_b.agreement path/to/your_labels.csv
   ```

   This prints kappa, percent agreement, and the number of disagreements per constraint, and writes `../results/agreement.json`. Items that either annotator marked A are excluded from kappa and listed separately.
5. Discuss every disagreement, record the resolved label and the reason, and report kappa in the final report (Section 6, "One annotator").

`python -m validation.track_b.agreement --make-blind` regenerates the blind sheet; the order is fixed, so every annotator sees the same sheet.
