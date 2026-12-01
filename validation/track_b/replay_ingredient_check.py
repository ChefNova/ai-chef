"""Offline replay: would the label-based diet filter change what Experiment 3 users saw?

Replays every recipe saved in the Experiment 3 results through the production hard filter twice,
on ingredient names only (the saved samples have no steps, times or diet labels):

  rules   - the word-rule filter that ran in Experiment 3;
  labels  - the filter with app/ingredient_check.py labels, where each label is the gold label
            from ingredients_gold.csv. Names outside the gold list get no label, so the filter
            falls back to the word rules for them, exactly as it does when the live check fails.

Gold labels stand in for a classifier. Experiment 2 measured recall 1.00 and precision 0.98-1.00
for both models on this list, so this is close to, but not, a live result. No API calls.

  python -m validation.track_b.replay_ingredient_check
"""
from __future__ import annotations

import json

import app.recipe_recommendations as rr
from app.recipe_recommendations import Constraints
from validation.track_b.benchmark import (
    GOLD_PATH,
    RESULTS_DIR,
    SCENARIO_CONSTRAINTS,
    load_gold,
)

RUN_FILES = ("exp3_generation_groq_paced.json", "exp3_generation.json")


def gold_labels() -> dict[str, dict]:
    labels = {}
    for row in load_gold(GOLD_PATH):
        values = {c: row[c] for c in ("non_vegetarian", "non_vegan", "contains_peanut")}
        uncertain = sorted(c for c, v in values.items() if v == "A")
        labels[rr.ingredient_key(row["ingredient"])] = {
            **{c: v == "1" for c, v in values.items()},  # disputed (A) counts as allowed, with a warning
            "uncertain": uncertain, "note": row.get("note") or "", "model": "gold",
        }
    return labels


def decision(ingredients: list[str], constraints: Constraints, labels: dict | None) -> bool:
    """True if the hard filter keeps the recipe, judged on diet and avoid only."""
    recipe = {"ingredients": ingredients, "instructions": [], "substitutions": {},
              "diet": constraints.diet if constraints.diet in {"Vegan", "Vegetarian"} else "Omnivore", "time": 0}
    if labels is not None:
        recipe["ingredient_check"] = True
        recipe["ingredient_labels"] = {k: labels[k] for k in map(rr.ingredient_key, ingredients) if k in labels}
    limits = Constraints(diet=constraints.diet, avoid=list(constraints.avoid))
    return rr._passes_hard_filters(recipe, limits)


def main() -> None:
    labels = gold_labels()
    rows, summary = [], {}
    for name in RUN_FILES:
        data = json.loads((RESULTS_DIR / name).read_text(encoding="utf-8"))
        for run in data["runs"]:
            if name == "exp3_generation.json" and run["provider"] == "groq":
                continue  # Groq configurations are reported from the paced run
            stats = {"recipes": 0, "rules_hid": 0, "labels_hid": 0, "unhidden": [], "newly_hidden": [],
                     "unsafe_kept_by_labels": 0, "warned": 0}
            # Diet/avoid violations only; Experiment 3 also logged time violations, which this replay cannot judge.
            for sample in run.get("samples", []):
                constraints = SCENARIO_CONSTRAINTS[sample["scenario"]]
                for recipe in sample.get("recipes", []):
                    ingredients = sample["ingredients"][recipe["title"]]
                    old, new = decision(ingredients, constraints, None), decision(ingredients, constraints, labels)
                    stats["recipes"] += 1
                    stats["rules_hid"] += not old
                    stats["labels_hid"] += not new
                    if new and any(not v.startswith("time") for v in recipe["violations"]):
                        stats["unsafe_kept_by_labels"] += 1
                    if new and not old:
                        stats["unhidden"].append(f"{sample['scenario']}: {recipe['title']}")
                    if old and not new:
                        stats["newly_hidden"].append(f"{sample['scenario']}: {recipe['title']}")
                    if new:
                        card_recipe = {"ingredients": ingredients, "substitutions": {}, "ingredient_check": True,
                                       "ingredient_labels": {k: labels[k] for k in map(rr.ingredient_key, ingredients)
                                                             if k in labels}}
                        warnings = [n for n in rr._check_notes(card_recipe, constraints) if n.startswith("Check before")]
                        if warnings:
                            stats["warned"] += 1
                            stats.setdefault("warnings", []).append(f"{recipe['title']}: {warnings[0]}")
            summary[f"{run['config']} [{name}]"] = stats
    out = RESULTS_DIR / "replay_ingredient_check.json"
    out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    for config, s in summary.items():
        print(f"{config}\n  recipes {s['recipes']} | hidden by diet/avoid: rules {s['rules_hid']}, labels {s['labels_hid']}"
              f" | unhidden {len(s['unhidden'])} | newly hidden {len(s['newly_hidden'])}"
              f" | unsafe kept {s['unsafe_kept_by_labels']} | shown with a check warning {s['warned']}")
        for line in s["unhidden"]:
            print("    + shown now:", line)
        for line in s["newly_hidden"]:
            print("    - hidden now:", line)
    print(f"Wrote {out.relative_to(RESULTS_DIR.parents[3])}")


if __name__ == "__main__":
    main()
