"""Inter-annotator agreement for the Track B benchmark (report Appendix B).

A second person labels the 166 ingredients without seeing the existing labels; this script
writes the blind sheet and scores agreement with Cohen's kappa per constraint. Items that
either annotator marked A (disputed) are excluded from kappa and listed separately.

  python -m validation.track_b.agreement --make-blind           # writes annotation/ingredients_blind.csv
  python -m validation.track_b.agreement path/to/labels.csv     # kappa vs ingredients_gold.csv

The second annotator's file has the blind sheet's columns, with each label filled in as 1, 0, or A.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

from validation.track_b.benchmark import CONSTRAINTS, GOLD_PATH, RESULTS_DIR, load_gold

ANNOTATION_DIR = GOLD_PATH.parent / "annotation"
BLIND_PATH = ANNOTATION_DIR / "ingredients_blind.csv"
BLIND_COLUMNS = ["item", "ingredient", *CONSTRAINTS, "note"]
SEED = 492  # fixed, so every annotator gets the same order


def make_blind_sheet(path: Path = BLIND_PATH) -> int:
    """The gold ingredients in a fixed shuffled order, with no labels, categories, or notes."""
    names = [row["ingredient"] for row in load_gold()]
    random.Random(SEED).shuffle(names)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=BLIND_COLUMNS)
        writer.writeheader()
        for i, name in enumerate(names, 1):
            writer.writerow({"item": i, "ingredient": name, **dict.fromkeys(CONSTRAINTS, ""), "note": ""})
    return len(names)


def cohens_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Cohen's (1960) kappa for two raters' labels. None when chance agreement is already total."""
    n = len(pairs)
    if not n:
        return None
    labels = {label for pair in pairs for label in pair}
    observed = sum(a == b for a, b in pairs) / n
    expected = sum((sum(a == k for a, _ in pairs) / n) * (sum(b == k for _, b in pairs) / n) for k in labels)
    return None if expected == 1 else (observed - expected) / (1 - expected)


def load_labels(path: Path) -> dict[str, dict[str, str]]:
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    labels = {}
    for row in rows:
        name = row["ingredient"].strip()
        values = {c: (row.get(c) or "").strip().upper() for c in CONSTRAINTS}
        bad = {c: v for c, v in values.items() if v not in {"0", "1", "A"}}
        if bad:
            raise SystemExit(f"{path.name}: '{name}' needs 1, 0, or A for {', '.join(bad)}.")
        labels[name] = values
    return labels


def agreement(gold: dict[str, dict[str, str]], second: dict[str, dict[str, str]]) -> dict:
    missing = sorted(gold.keys() - second.keys())
    if missing:
        raise SystemExit(f"The second file is missing {len(missing)} ingredients, for example {missing[:3]}.")
    result = {}
    for c in CONSTRAINTS:
        scored = [(gold[n][c], second[n][c]) for n in gold if "A" not in (gold[n][c], second[n][c])]
        kappa = cohens_kappa(scored)
        result[c] = {
            "n_scored": len(scored),
            "percent_agreement": round(sum(a == b for a, b in scored) / len(scored), 4) if scored else None,
            "cohens_kappa": None if kappa is None else round(kappa, 4),
            "disagreements": sorted(n for n in gold if "A" not in (gold[n][c], second[n][c])
                                    and gold[n][c] != second[n][c]),
            "disputed_by_gold_only": sorted(n for n in gold if gold[n][c] == "A" != second[n][c]),
            "disputed_by_second_only": sorted(n for n in gold if second[n][c] == "A" != gold[n][c]),
            "disputed_by_both": sorted(n for n in gold if gold[n][c] == "A" == second[n][c]),
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("labels", nargs="?", type=Path, help="the second annotator's completed sheet")
    parser.add_argument("--make-blind", action="store_true", help="write the blind sheet and stop")
    args = parser.parse_args()
    if args.make_blind:
        print(f"Wrote {make_blind_sheet()} ingredients to {BLIND_PATH.relative_to(GOLD_PATH.parents[3])}")
        return
    if not args.labels:
        parser.error("give the completed sheet, or --make-blind")
    gold = {row["ingredient"]: {c: row[c] for c in CONSTRAINTS} for row in load_gold()}
    result = agreement(gold, load_labels(args.labels))
    out = RESULTS_DIR / "agreement.json"
    out.write_text(json.dumps({"second_annotator_file": args.labels.name, "constraints": result}, indent=2) + "\n")
    for c, r in result.items():
        print(f"  {c:16} kappa={r['cohens_kappa']}  agreement={r['percent_agreement']}  n={r['n_scored']}  "
              f"disagreements={len(r['disagreements'])}")
    print(f"Wrote {out.relative_to(GOLD_PATH.parents[3])}. Discuss each disagreement and record the resolved label.")


if __name__ == "__main__":
    main()
