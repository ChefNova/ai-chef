"""Track B benchmark plumbing, run with fake providers so no test makes a network call."""

import json

import pytest

import app.recipe_recommendations as rr
from app.recipe_recommendations import Constraints
from validation.track_b import benchmark as tb


def test_scores_treat_a_missed_violation_as_a_false_negative():
    result = tb.scores([(True, True), (True, False), (False, True), (False, False)])
    assert (result["tp"], result["fn"], result["fp"], result["tn"]) == (1, 1, 1, 1)
    assert result["precision"] == result["recall"] == result["f1"] == 0.5


def test_wilson_interval_is_honest_at_the_edges():
    assert tb.wilson(0, 0) is None
    low, high = tb.wilson(10, 10)
    assert high == 1.0 and 0.6 < low < 0.8


def test_gold_labels_are_well_formed():
    gold = tb.load_gold()
    assert len({row["ingredient"] for row in gold}) == len(gold), "duplicate ingredient"
    for row in gold:
        assert {row[c] for c in tb.CONSTRAINTS} <= {"0", "1", "A"}, row
        # Anything non-vegetarian is also non-vegan.
        if row["non_vegetarian"] == "1":
            assert row["non_vegan"] == "1", row


def test_judge_uses_gold_labels_and_leaves_unknown_ingredients_for_review():
    tb.GOLD_LOOKUP.update({rr.normalize_name(r["ingredient"]): r for r in tb.load_gold()})
    recipe = {"ingredients": ["Lard", "Tofu", "Dragon fruit"], "time": 40}
    judged = tb.judge_recipe(recipe, Constraints(diet="Vegetarian", max_minutes=30))
    assert judged["violations"] == ["Lard: non_vegetarian", "time 40 > 30"]
    assert judged["unjudged"] == ["Dragon fruit"]


def fake_recipes(*recipes):
    return json.dumps({"recipes": [
        {"title": title, "ingredients": ingredients, "diet": diet, "minutes": 10, "protein_g": 10,
         "instructions": ["Cook."]} for title, ingredients, diet in recipes]})


def test_generation_ablation_runs_and_restores_production_settings(monkeypatch):
    tb.GOLD_LOOKUP.update({rr.normalize_name(r["ingredient"]): r for r in tb.load_gold()})
    seen = []

    def fake_groq(key, prompt, usage_callback=None, timeout=None):
        seen.append((rr.GROQ_RECIPE_MODEL, rr.RECIPE_PROMPT))
        usage_callback({"input_tokens": 100, "output_tokens": 200})
        # Lard slips past the regex filter, so it is "shown"; chicken is caught by the filter.
        return fake_recipes(("Lard rice", ["Lard", "Rice"], "Vegan"), ("Chicken rice", ["Chicken breast"], "Vegan"),
                            ("Tofu rice", ["Tofu", "Rice"], "Vegan"))

    monkeypatch.setattr(rr, "groq_complete", fake_groq)
    monkeypatch.setattr(tb, "SCENARIOS", tb.SCENARIOS[:1])
    monkeypatch.setattr(tb.time, "sleep", lambda s: None)
    before = (rr.RECIPE_PROMPT, rr.GROQ_RECIPE_MODEL, rr.RECIPE_MODEL)
    runs = tb.experiment_generation({"groq": "fake"}, repeats=2, pause=0)

    assert (rr.RECIPE_PROMPT, rr.GROQ_RECIPE_MODEL, rr.RECIPE_MODEL) == before
    assert {model for model, _ in seen} == {"openai/gpt-oss-120b", "openai/gpt-oss-20b"}
    assert tb.MINIMAL_PROMPT in {prompt for _, prompt in seen}
    gemini = next(r for r in runs if r["model"] == "gemini-3.5-flash-lite")
    assert gemini["status"] == "skipped_missing_key"
    production = runs[0]
    assert production["requests"] == 2 and production["coverage"] == 1.0
    assert production["violation_rate_without_filter"] == pytest.approx(2 / 3, abs=1e-3)
    assert production["violation_rate_shown"] == 0.5  # lard shown, tofu shown, chicken filtered
    assert production["cost_per_1000_requests_usd"] == pytest.approx(0.135)


def test_llm_classifier_scores_llm_and_hybrid(monkeypatch):
    gold = [row for row in tb.load_gold() if row["ingredient"] in {"lard", "chicken breast", "tofu", "coconut milk"}]

    def fake_call(key, model, system, user, usage):
        # Says lard is meat (rules miss it) but forgets chicken breast (rules catch it).
        return json.dumps({"results": [{"ingredient": name, "non_vegetarian": name == "lard", "non_vegan": name == "lard",
                                        "contains_peanut": False} for name in json.loads(user)]})

    monkeypatch.setattr(tb, "CLASSIFIERS", [("groq", "openai/gpt-oss-120b", fake_call)])
    monkeypatch.setattr(tb.time, "sleep", lambda s: None)
    llm, hybrid = tb.experiment_llm_classifier(gold, {"groq": "fake"})
    assert llm["metrics"]["non_vegetarian"]["recall"] == 0.5
    assert hybrid["metrics"]["non_vegetarian"]["recall"] == 1.0


def test_summary_separates_blank_times_and_counts_safe_recipes_the_rules_hid():
    def sample(title, ingredients, violations, shown):
        return {"scenario": "vegan dinner", "status": "ok", "shown": int(shown), "latency_ms": 1.0,
                "estimated_cost_usd": None, "ingredients": {title: ingredients},
                "recipes": [{"title": title, "shown": shown, "violations": violations, "unjudged": []}]}

    summary = tb.summarize_generation([
        sample("Oat porridge", ["Oats", "Almond milk"], [], False),        # compliant, hidden by `milk`
        sample("Rice bowl", ["Rice"], ["time None > 20"], False),          # blank time: hidden, not unsafe
        sample("Bacon rice", ["Bacon", "Rice"], ["Bacon: non_vegan"], False),
    ])
    assert summary["violating_recipes_without_filter"] == 1
    assert summary["time_unknown_recipes"] == 1
    assert summary["wrongly_hidden"] == [{"scenario": "vegan dinner", "title": "Oat porridge", "tripped_by": ["Almond milk"]}]


def test_scenario_head_to_head_counts_wins_ties_losses_and_flags_rate_limits():
    def run(*samples):
        return {"samples": [{"scenario": sc, "status": st, "shown": n} for sc, st, n in samples]}

    base = run(("a", "ok", 2), ("a", "ok", 1), ("b", "ok", 0), ("c", "ok", 1))
    other = run(("a", "ok", 1), ("a", "ok", 0), ("b", "ok", 3), ("c", "rate_limited", 0))
    result = tb.scenario_head_to_head(base, other)
    # a: 2 requests with a recipe vs 1 (win); b: 0 vs 1 (loss); c: 1 vs 0, but only because of a 429.
    assert (result["base_wins"], result["ties"], result["base_losses"]) == (2, 0, 1)
    assert result["scenarios"] == 3 and result["rate_limited_scenarios"] == ["c"]


def test_fisher_exact_matches_known_values():
    # Fisher's tea-tasting table (3/4 vs 1/4): two-sided p = 34/70.
    assert tb.fisher_exact(3, 4, 1, 4) == pytest.approx(34 / 70)
    assert tb.fisher_exact(5, 5, 5, 5) == pytest.approx(1.0)


def test_saved_label_replay_compares_regex_and_labels_on_the_same_recipes(monkeypatch, store):
    from validation.track_b import saved_labels as sl

    def plant_labeller(key, model, system, user, usage, timeout=60.0):
        # "Plant" for everything except Parmesan, which is disputed, as a careful labeller would say.
        return json.dumps({"results": [{"ingredient": n, "non_vegetarian": "disputed" if "parmesan" in n else "no",
                                        "non_vegan": "yes" if "parmesan" in n else "no", "contains_peanut": "no"}
                                       for n in json.loads(user)]})

    monkeypatch.setattr(sl, "groq_json", plant_labeller)
    replay = sl.part_b(store, "fake", pause=0)
    assert replay["recipes"] == 222
    assert replay["regex_wrongly_hidden"] == 14  # the report's figure, recomputed from the saved samples
    assert replay["labels_wrongly_hidden"] == 0
    assert replay["labels_disputed_warned"] > 0 and replay["labels_unsafe_passed"] == 0


def test_replay_counts_a_disputed_item_as_warned_only_by_its_own_warning(monkeypatch, store):
    """Labels belong to names: "Parmesan cheese" can be disputed while plain "parmesan" is not."""
    from validation.track_b import saved_labels as sl

    def name_level_labeller(key, model, system, user, usage, timeout=60.0):
        disputed = {"parmesan cheese", "pasta"}  # as in the live run; plain "parmesan" was labelled vegetarian
        return json.dumps({"results": [{"ingredient": n, "non_vegetarian": "disputed" if n in disputed else "no",
                                        "non_vegan": "no", "contains_peanut": "no"} for n in json.loads(user)]})

    monkeypatch.setattr(sl, "groq_json", name_level_labeller)
    replay = sl.part_b(store, "fake", pause=0)
    silent = [r for r in replay["changed_or_disputed_recipes"] if r["disputed_without_warning"]]
    # Two Groq 20B recipes list plain "parmesan". Their only warning is about pasta, so the Parmesan is silent.
    assert replay["regex_disputed_silent"] == 14
    assert (replay["labels_disputed_warned"], replay["labels_disputed_silent"]) == (12, 2)
    assert [r["disputed_without_warning"] for r in silent] == [["parmesan"], ["parmesan"]]
    assert all(r["warnings"] and all(w.lower().startswith("pasta") for w in r["warnings"]) for r in silent)


def test_offline_replay_refuses_names_without_a_saved_label(store):
    """Without a key, a missing label would silently fail closed and change the counts."""
    from validation.track_b import saved_labels as sl

    with pytest.raises(SystemExit, match="needs a saved label"):
        sl.part_b(store, None, pause=0, offline=True)


def test_cohens_kappa_matches_the_textbook_example():
    from validation.track_b.agreement import cohens_kappa

    # 50 items: both yes 20, only A yes 5, only B yes 10, both no 15 -> p_o 0.70, p_e 0.50, kappa 0.40.
    pairs = [("1", "1")] * 20 + [("1", "0")] * 5 + [("0", "1")] * 10 + [("0", "0")] * 15
    assert cohens_kappa(pairs) == pytest.approx(0.4)
    assert cohens_kappa([("1", "1"), ("0", "0")]) == pytest.approx(1.0)
    assert cohens_kappa([("0", "0")] * 5) is None  # chance agreement is total, so kappa is undefined


def test_agreement_scores_only_items_neither_annotator_disputed():
    from validation.track_b.agreement import agreement

    gold = {"lard": {"non_vegetarian": "1", "non_vegan": "1", "contains_peanut": "0"},
            "tofu": {"non_vegetarian": "0", "non_vegan": "0", "contains_peanut": "0"},
            "parmesan": {"non_vegetarian": "A", "non_vegan": "1", "contains_peanut": "0"},
            "sugar": {"non_vegetarian": "0", "non_vegan": "A", "contains_peanut": "0"}}
    second = {"lard": {"non_vegetarian": "1", "non_vegan": "1", "contains_peanut": "0"},
              "tofu": {"non_vegetarian": "0", "non_vegan": "1", "contains_peanut": "0"},
              "parmesan": {"non_vegetarian": "1", "non_vegan": "1", "contains_peanut": "0"},
              "sugar": {"non_vegetarian": "0", "non_vegan": "A", "contains_peanut": "A"}}
    result = agreement(gold, second)
    assert result["non_vegetarian"]["n_scored"] == 3 and result["non_vegetarian"]["disputed_by_gold_only"] == ["parmesan"]
    assert result["non_vegan"]["disagreements"] == ["tofu"] and result["non_vegan"]["disputed_by_both"] == ["sugar"]
    assert result["contains_peanut"]["disputed_by_second_only"] == ["sugar"]


def test_blind_sheet_hides_every_label_and_keeps_a_fixed_order(tmp_path):
    import csv

    from validation.track_b.agreement import make_blind_sheet

    first, second = tmp_path / "a.csv", tmp_path / "b.csv"
    assert make_blind_sheet(first) == make_blind_sheet(second) == len(tb.load_gold())
    assert first.read_text() == second.read_text()
    rows = list(csv.DictReader(first.open()))
    assert set(rows[0]) == {"item", "ingredient", "non_vegetarian", "non_vegan", "contains_peanut", "note"}
    assert all(not row[c] for row in rows for c in (*tb.CONSTRAINTS, "note")), "a label leaked into the blind sheet"
    assert [row["ingredient"] for row in rows] != [row["ingredient"] for row in tb.load_gold()], "not shuffled"
