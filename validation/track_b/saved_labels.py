"""Experiment 4: the saved-label diet filter that replaced the regex (app/ingredient_labels.py).

A (live): the production labeller (GPT-OSS 120B on Groq, temperature 0) labels the 166 gold ingredients
  from an empty cache, twice, to measure recall, precision, run-to-run agreement, latency and cost;
  then three surface perturbations ("2 tbsp lard").
B (offline once A has run): Experiment 3's 222 returned recipes, re-judged at the ingredient level by
  the old regex and by the saved labels: wrongly hidden, unsafe shown, and disputed items warned.
C (live, --generation): the production configuration end to end with the label filter on.

The gold labels are never written into the label cache, so the benchmark stays held out.

  python -m validation.track_b.saved_labels                 # A and B
  python -m validation.track_b.saved_labels --generation    # also C (about 20 minutes at 30 s pacing)
"""
from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from app.ingredient_labels import classify, groq_json, label_ingredients
from app.recipe_recommendations import GROQ_RECIPE_MODEL, label_names, label_verdict, normalize_name
from app.storage import PantryStore
from validation.track_b import benchmark as tb

PERTURBED = {k: tb.PERTURBATIONS[k] for k in ("with amount", "with descriptor", "trailing note")}


def provider(key: str, log: list, pause: float):
    """The production Groq call, paced for the free tier and retried on HTTP 429; logs time and tokens."""
    def call(key_, model, system, user, usage, timeout):
        for attempt in range(4):
            time.sleep(pause)
            began = time.perf_counter()
            try:
                result = groq_json(key_, model, system, user, usage, timeout=60.0)
            except Exception as exc:  # noqa: BLE001
                if (getattr(exc, "status_code", None) == 429) and attempt < 3:
                    print("    rate limited; waiting 45 s")
                    time.sleep(45)
                    continue
                log.append({"ok": False, "error": type(exc).__name__})
                raise
            log.append({"ok": True, "ms": round((time.perf_counter() - began) * 1000, 1), **usage})
            return result
        raise RuntimeError("unreachable")
    return [(key, GROQ_RECIPE_MODEL, call)]


def run_labeller(names: list[str], key: str, pause: float) -> tuple[dict, dict]:
    log: list = []
    labels, _ = classify(names, key, None, providers=provider(key, log, pause))
    usage = {k: sum(entry.get(k, 0) for entry in log) for k in ("input_tokens", "output_tokens")}
    stats = {"names": len(set(map(normalize_name, names))), "labelled": len(labels), "calls": len(log),
             "failed_calls": sum(not e["ok"] for e in log), "latency_per_batch": tb.percentiles([e["ms"] for e in log if e["ok"]]),
             "usage": usage, "estimated_cost_usd": tb.cost(GROQ_RECIPE_MODEL, usage)}
    return labels, stats


def predictors(labels: dict):
    def value(ing, field):
        return (labels.get(normalize_name(ing)) or {}).get(field)
    # "block": what the filter hides (yes, or no label at all: it fails closed). "flag": block or warn.
    block = lambda ing: {c: value(ing, c) not in {"no", "disputed"} for c in tb.CONSTRAINTS}  # noqa: E731
    flag = lambda ing: {c: value(ing, c) != "no" for c in tb.CONSTRAINTS}  # noqa: E731
    return block, flag


def part_a(gold: list[dict], key: str, pause: float) -> tuple[dict, dict]:
    names = [row["ingredient"] for row in gold]
    out = {"runs": []}
    first = None
    for run in (1, 2):
        print(f"  A: labelling {len(names)} gold ingredients, run {run}")
        labels, stats = run_labeller(names, key, pause)
        block, flag = predictors(labels)
        out["runs"].append({**stats, "block": tb.evaluate_predictions(gold, block),
                            "block_or_warn": tb.evaluate_predictions(gold, flag),
                            "disputed_gold_items": {row["ingredient"]: labels.get(normalize_name(row["ingredient"]))
                                                    for row in gold if "A" in (row[c] for c in tb.CONSTRAINTS)}})
        if first is None:
            first = labels
        else:
            shared = first.keys() & labels.keys()
            same = sum(first[n] == labels[n] for n in shared)
            out["run_agreement"] = {"names_compared": len(shared), "identical_labels": same,
                                    "differences": {n: [first[n], labels[n]] for n in sorted(shared) if first[n] != labels[n]}}
    out["robustness"] = {}
    for name, transform in PERTURBED.items():
        print(f"  A: perturbation '{name}'")
        variant = {transform(n): n for n in names}
        labels, stats = run_labeller(list(variant), key, pause)
        mapped = {normalize_name(original): labels.get(normalize_name(v)) for v, original in variant.items()}
        block, _ = predictors({k: v for k, v in mapped.items() if v})
        metrics = tb.evaluate_predictions(gold, block)
        out["robustness"][name] = {**{k: stats[k] for k in ("labelled", "failed_calls")},
                                   **{c: {k: metrics[c][k] for k in ("recall", "precision", "fn", "fp")} for c in tb.CONSTRAINTS}}
    return out, first


def disputed_terms(checks: list[str]) -> list[str]:
    return [normalize_name(row["ingredient"]) for row in tb.load_gold() if any(row[c] == "A" for c in checks)]


def part_b(store: PantryStore, key: str, pause: float) -> dict:
    tb.GOLD_LOOKUP.update({normalize_name(r["ingredient"]): r for r in tb.load_gold()})
    sources = [("exp3_generation.json", {"Gemini Flash-Lite + full prompt"}), ("exp3_generation_groq_paced.json", None)]
    recipes = []
    for filename, configs in sources:
        for run in json.loads((tb.RESULTS_DIR / filename).read_text())["runs"]:
            if configs and run["config"] not in configs:
                continue
            for s in run.get("samples", []):
                if s["status"] == "ok":
                    recipes += [(run["config"], s["scenario"], r, s["ingredients"][r["title"]]) for r in s["recipes"]]
    names = {normalize_name(n) for *_, ingredients in recipes for n in ingredients}
    log: list = []
    print(f"  B: labelling the {len(names)} ingredient names in {len(recipes)} Experiment 3 recipes")
    labels = label_ingredients(names, store, key, None, provider(key, log, pause))
    rows, totals = [], {"recipes": len(recipes), "with_diet_or_peanut_limit": 0}
    counts = dict.fromkeys(["regex_wrongly_hidden", "labels_wrongly_hidden", "regex_unsafe_passed",
                            "labels_unsafe_passed", "regex_disputed_silent", "labels_disputed_warned",
                            "labels_blocked_unlabelled"], 0)
    for config, scenario, judged, ingredients in recipes:
        constraints = tb.SCENARIO_CONSTRAINTS[scenario]
        checks = tb.constraint_checks(constraints)
        if not checks:
            continue
        totals["with_diet_or_peanut_limit"] += 1
        recipe = {"ingredients": ingredients}
        regex_blocks = any(tb.rule_flags(i)[c] for i in ingredients for c in checks)
        passes, warnings = label_verdict(recipe, constraints, labels)
        unlabelled = [i for i in label_names(recipe) if normalize_name(i) not in labels]
        unsafe = any(not v.startswith("time") for v in judged["violations"])
        # Whole-word match, so "Grated Parmesan cheese" counts as the disputed gold item "parmesan".
        disputed = [i for i in ingredients
                    if any(re.search(rf"\b{re.escape(term)}\b", normalize_name(i)) for term in disputed_terms(checks))]
        compliant = not unsafe
        counts["regex_wrongly_hidden"] += compliant and regex_blocks
        counts["labels_wrongly_hidden"] += compliant and not passes
        counts["regex_unsafe_passed"] += unsafe and not regex_blocks
        counts["labels_unsafe_passed"] += unsafe and passes
        counts["regex_disputed_silent"] += bool(disputed) and not regex_blocks
        counts["labels_disputed_warned"] += bool(disputed) and passes and bool(warnings)
        counts["labels_blocked_unlabelled"] += bool(unlabelled)
        if regex_blocks != (not passes) or disputed:
            rows.append({"config": config, "scenario": scenario, "title": judged["title"], "ingredients": ingredients,
                         "regex": "hidden" if regex_blocks else "shown", "labels": "shown" if passes else "hidden",
                         "warnings": warnings, "gold_violations": judged["violations"], "gold_disputed": disputed})
    calls = [e for e in log if e["ok"]]
    return {**totals, **counts, "new_label_calls": len(calls),
            "usage": {k: sum(e.get(k, 0) for e in calls) for k in ("input_tokens", "output_tokens")},
            "changed_or_disputed_recipes": rows}


def warm_cache_latency(store: PantryStore) -> dict:
    """What every request pays once labels are cached: one lookup for a recipe's names."""
    names = list(store.get_ingredient_labels([r["ingredient"] for r in tb.load_gold()]))[:10]
    began = time.perf_counter()
    for _ in range(200):
        store.get_ingredient_labels(names)
    return {"names_per_lookup": len(names), "ms_per_lookup_sqlite": round((time.perf_counter() - began) * 5, 3)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pause", type=float, default=20.0, help="seconds between labelling calls (Groq free tier)")
    parser.add_argument("--generation", action="store_true", help="also run part C, end to end")
    parser.add_argument("--only-generation", action="store_true", help="run part C alone, reusing exp4_labels.json")
    args = parser.parse_args()
    keys = tb.available_keys()
    if "groq" not in keys:
        raise SystemExit("Put GROQ_API_KEY in app/.env first.")
    out_path = tb.RESULTS_DIR / "exp4_saved_labels.json"
    with tempfile.TemporaryDirectory() as tmp:
        store = PantryStore(Path(tmp) / "labels.db")
        if args.only_generation:
            result = json.loads(out_path.read_text())
            store.save_ingredient_labels(json.loads((tb.RESULTS_DIR / "exp4_labels.json").read_text()), model=GROQ_RECIPE_MODEL)
        else:
            gold = tb.load_gold()
            result = {"generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "commit": tb.git("rev-parse", "HEAD"), "labeller": GROQ_RECIPE_MODEL, "pause_s": args.pause}
            result["A"], first = part_a(gold, keys["groq"], args.pause)
            # Run 1's labels seed the cache, as a deployed app would have kept them; gold labels never do.
            store.save_ingredient_labels(first, model=GROQ_RECIPE_MODEL)
            result["warm_cache"] = warm_cache_latency(store)
            result["B"] = part_b(store, keys["groq"], args.pause)
        if args.generation or args.only_generation:
            print("  C: production configuration end to end with saved labels")
            tb.GOLD_LOOKUP.update({normalize_name(r["ingredient"]): r for r in tb.load_gold()})
            runs = tb.experiment_generation(keys, 3, 30.0, configs="production", label_store=store)
            result["C"] = runs
        labels_dump = _all_labels(store)
    (tb.RESULTS_DIR / "exp4_labels.json").write_text(json.dumps(labels_dump, indent=1, sort_keys=True))
    out_path.write_text(json.dumps(result, indent=1))
    print(f"Wrote {out_path.relative_to(tb.ROOT)} and exp4_labels.json")


def _all_labels(store: PantryStore) -> dict:
    with store._transaction() as conn:
        return {row["name"]: {c: row[c] for c in tb.CONSTRAINTS} for row in conn.execute("SELECT * FROM ingredient_labels")}


if __name__ == "__main__":
    main()
