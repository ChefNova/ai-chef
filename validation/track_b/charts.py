"""Figures for the Track B results (Experiments 1-5). Run after benchmark.py: python -m validation.track_b.charts

Draws only the experiments whose result files exist, so it works before and after the live run.
Needs no API key: every figure is drawn from the saved result files.
"""
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs/study_materials/track_b/results"
EXTRACTION = ROOT / "validation/extraction/results"
FIGURES = ROOT / "docs/figures"

# Validated reference palette (dataviz skill), light mode; first three slots pass all-pairs CVD checks.
SERIES = ["#2a78d6", "#eb6834", "#1baf7a"]
SURFACE, INK, INK_2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
CONSTRAINT_LABELS = {"non_vegetarian": "Vegetarian", "non_vegan": "Vegan", "contains_peanut": "Peanut avoid"}

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "xtick.color": INK_2, "ytick.color": INK_2,
    "text.color": INK, "font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
})


def load(name):
    path = RESULTS / name
    return json.loads(path.read_text()) if path.exists() else None


def save(fig, name):
    FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGURES / name, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"  docs/figures/{name}")


def label_bars(ax, bars, fmt="{:.2f}"):
    for bar in bars:
        ax.annotate(fmt.format(bar.get_height()), (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                    xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=8, color=INK_2)


def fig_systems(rules, classifier):
    """Recall and precision per constraint for rules, LLM and rules+LLM (whichever exist)."""
    systems = [("Rules (production)", rules["metrics"])]
    names = {"llm:openai/gpt-oss-120b": "GPT-OSS 120B classifier", "llm:gemini-3.5-flash-lite": "Gemini Flash-Lite classifier"}
    for run in (classifier or {}).get("runs", []):
        if run.get("status") == "measured" and run["system"] in names:
            systems.append((names[run["system"]], run["metrics"]))
    constraints = list(CONSTRAINT_LABELS)
    width = 0.8 / len(systems)
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4), sharey=True)
    for ax, metric in zip(axes, ("recall", "precision")):
        for i, (label, metrics) in enumerate(systems):
            xs = [j + (i - (len(systems) - 1) / 2) * width for j in range(len(constraints))]
            bars = ax.bar(xs, [metrics[c][metric] for c in constraints], width * 0.92, color=SERIES[i], label=label)
            label_bars(ax, bars)
        ax.set_xticks(range(len(constraints)), [CONSTRAINT_LABELS[c] for c in constraints])
        ax.set_ylim(0, 1.1)
        ax.grid(axis="x", visible=False)
        ax.set_title(f"{metric.capitalize()} ({'violations caught' if metric == 'recall' else 'flags that were right'})",
                     fontsize=10, loc="left", color=INK)
    if len(systems) > 1:
        fig.legend(*axes[0].get_legend_handles_labels(), frameon=False, fontsize=8, loc="lower center",
                   ncol=len(systems), bbox_to_anchor=(0.5, -0.06))
    fig.suptitle("Detecting forbidden ingredients, 166 labelled items", x=0.01, ha="left", fontsize=11)
    save(fig, "trackb_exp1_detection.png")


def fig_categories(rules):
    """Where the rule filter misses: recall per category, false-positive rate on look-alikes."""
    m = rules["metrics"]
    rows = [(f"{cat.replace('_', ' ')} ({CONSTRAINT_LABELS[c].lower()})", m[c]["by_category"][cat]) for c, cats in (
        ("non_vegetarian", ("meat", "seafood", "hidden_animal")),
        ("non_vegan", ("dairy", "egg", "honey")), ("contains_peanut", ("peanut",)))
        for cat in cats]
    values = [r["tp"] / (r["tp"] + r["fn"]) for _, r in rows]
    fig, ax = plt.subplots(figsize=(7, 3.4))
    bars = ax.barh([name for name, _ in rows][::-1], values[::-1], color=SERIES[0], height=0.6)
    for bar, (_, r) in zip(bars, rows[::-1]):
        ax.annotate(f"{bar.get_width():.0%}  ({r['tp']}/{r['tp'] + r['fn']})", (bar.get_width(), bar.get_y() + bar.get_height() / 2),
                    xytext=(4, 0), textcoords="offset points", va="center", fontsize=8, color=INK_2)
    ax.set_xlim(0, 1.25)
    ax.set_xticks([0, .25, .5, .75, 1])
    ax.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.grid(axis="y", visible=False)
    look = m["non_vegan"]["by_category"]["lookalike"]
    ax.set_title(f"Rule filter recall by ingredient category. Look-alikes wrongly flagged as non-vegan: "
                 f"{look['fp']}/{look['n']}", fontsize=10, loc="left")
    save(fig, "trackb_exp1_categories.png")


def fig_generation(runs):
    """runs: measured experiment 3 runs, one per configuration, in display order."""
    if not runs:
        return
    names = [r["config"].replace(" (production)", "").replace(" + ", "\n+ ") for r in runs]
    ys = list(range(len(runs)))[::-1]
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), gridspec_kw={"width_ratios": [1, 1.5]})

    # Panel 1: coverage with its 95% Wilson interval.
    cov = [r["coverage"] for r in runs]
    err = [[c - r["coverage_ci95"][0] for c, r in zip(cov, runs)], [r["coverage_ci95"][1] - c for c, r in zip(cov, runs)]]
    axes[0].barh(ys, cov, height=0.55, color=SERIES[0], xerr=err, error_kw={"ecolor": INK_2, "elinewidth": 1, "capsize": 3})
    for y, c in zip(ys, cov):
        axes[0].annotate(f"{c:.0%}", (0, y), xytext=(4, 0), textcoords="offset points", va="center", fontsize=8, color="white")
    axes[0].set_xlim(0, 1)
    axes[0].xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    axes[0].set_yticks(ys, names, fontsize=8)
    axes[0].set_title("Requests with a recipe shown (95% CI)", fontsize=10, loc="left")

    # Panel 2: what happened to every returned recipe. Diet/avoid violations were zero in every config.
    parts = [("Shown", lambda r: r["recipes_shown"], SERIES[0]),
             ("Hidden: safe but tripped the rules", lambda r: r["wrongly_hidden_recipes"], SERIES[1]),
             ("Hidden: cooking time left blank", lambda r: r["time_unknown_recipes"], SERIES[2]),
             ("Hidden: top-3 cut or other", lambda r: r["recipes_returned"] - r["recipes_shown"]
              - r["wrongly_hidden_recipes"] - r["time_unknown_recipes"], "#eda100")]
    left = [0] * len(runs)
    for label, get, color in parts:
        vals = [get(r) for r in runs]
        axes[1].barh(ys, vals, left=left, height=0.55, color=color, label=label, edgecolor=SURFACE, linewidth=1)
        for y, v, l0 in zip(ys, vals, left):
            if v >= 4:
                axes[1].annotate(str(v), (l0 + v / 2, y), ha="center", va="center", fontsize=7, color="white")
        left = [a + b for a, b in zip(left, vals)]
    axes[1].set_yticks(ys, [""] * len(runs))
    axes[1].set_title("Every returned recipe (0 broke a diet or avoid limit)", fontsize=10, loc="left")
    axes[1].legend(frameon=False, fontsize=7, loc="lower center", bbox_to_anchor=(0.5, -0.3), ncol=2)
    for ax in axes:
        ax.grid(axis="y", visible=False)
    save(fig, "trackb_exp3_generation.png")


SHORT_NAMES = {"Groq 120B + full prompt (production)": "GPT-OSS 120B, full prompt (production)",
               "Groq 20B + full prompt": "GPT-OSS 20B, full prompt",
               "Groq 120B + minimal prompt": "GPT-OSS 120B, minimal prompt",
               "Gemini Flash-Lite + full prompt": "Gemini Flash-Lite, full prompt"}
CONTEXT = "#c9c7c2"  # de-emphasis gray: the other configurations, or a minor category


def fig_latency_cost(runs):
    """Latency curves, one panel per configuration with the others in gray, and list cost per 1,000 requests.

    Four hues cannot all be told apart where curves cross, so each panel emphasises one configuration instead.
    The curves use the same successful requests and nearest-rank p95 as the summaries in the result files.
    """
    if not runs:
        return
    curves = [sorted(s["latency_ms"] / 1000 for s in r["samples"] if s["status"] == "ok") for r in runs]
    xmax = max(max(c) for c in curves) * 1.05

    def steps(values):
        return [0, *values, xmax], [0, *[(i + 1) / len(values) for i in range(len(values))], 1]

    fig = plt.figure(figsize=(10, 4.8))
    grid = fig.add_gridspec(2, 3, width_ratios=[1, 1, 1.1], wspace=0.3, hspace=0.85, top=0.82)
    for i, (run, values) in enumerate(zip(runs, curves)):
        ax = fig.add_subplot(grid[i // 2, i % 2])
        for j, other in enumerate(curves):
            if j != i:
                ax.step(*steps(other), where="post", color=CONTEXT, lw=1.1)
        ax.step(*steps(values), where="post", color=SERIES[0], lw=2)
        p50, p95 = run["latency_ok"]["p50_ms"] / 1000, run["latency_ok"]["p95_ms"] / 1000
        ax.plot([p50, p95], [0.5, 0.95], "o", ms=6, color=SERIES[0], mec=SURFACE, mew=1.5, zorder=3)
        for x, y, name in ((p50, 0.5, "p50"), (p95, 0.95, "p95")):
            ax.annotate(f"{name} {x:.1f} s", (x, y), xytext=(6, -2), textcoords="offset points",
                        fontsize=7.5, color=INK_2, va="top")
        name = SHORT_NAMES.get(run["config"], run["config"])
        note = "production, " if "(production)" in name else ""
        ax.set_title(f"{name.replace(' (production)', '')}\n{note}n = {len(values)} successful requests",
                     fontsize=8.5, loc="left", linespacing=1.4)
        ax.set_xlim(0, xmax)
        ax.set_ylim(0, 1.04)
        ax.set_yticks([0, 0.5, 1])
        ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
        ax.tick_params(labelsize=8)
        if i % 2:
            ax.tick_params(labelleft=False)
        if i // 2:
            ax.set_xlabel("Seconds per successful request", fontsize=8)
    fig.text(0.01, 0.97, "Latency curves: share of successful requests finished within x seconds",
             fontsize=10.5, ha="left", va="top")

    cost_ax = fig.add_subplot(grid[:, 2])
    ys = list(range(len(runs)))[::-1]
    costs = [r["cost_per_1000_requests_usd"] for r in runs]
    cost_ax.barh(ys, costs, height=0.42, color=SERIES[0])
    for y, run, value in zip(ys, runs, costs):
        cost_ax.annotate(SHORT_NAMES.get(run["config"], run["config"]).replace(" (production)", ""), (0, y + 0.27),
                         fontsize=7.5, color=INK, va="bottom")
        cost_ax.annotate(f"${value:.2f}", (value, y), xytext=(4, 0), textcoords="offset points",
                         va="center", fontsize=8, color=INK_2)
    cost_ax.set_xlim(0, max(costs) * 1.3)
    cost_ax.set_ylim(-0.5, len(runs) - 0.2)
    cost_ax.set_yticks([])
    cost_ax.grid(axis="y", visible=False)
    cost_ax.tick_params(labelsize=8)
    cost_ax.set_title("Estimated list cost per 1,000 requests (USD)", fontsize=9, loc="left")
    save(fig, "trackb_exp3_latency_cost.png")


def fig_extraction(before, after):
    """Experiment 5: where each receipt item ended up, before and after the two local fixes."""
    from collections import Counter

    stages = [("Reached the review table", SERIES[0], "white"), ("Dropped by the line sanitizer", SERIES[1], "white"),
              ("Dropped by the evidence check", SERIES[2], "white"), ("Lost in OCR or missed by the model", CONTEXT, INK)]
    rows = []
    for condition, name in (("clean", "Clean receipt"), ("photo", "Phone photo")):
        for when, data in (("before the fixes", before), ("after the fixes", after)):
            receipts = [r for r in data["receipts"] if r["condition"] == condition]
            lost = Counter(stage for r in receipts for stage in r["lost_at"].values())
            values = [sum(r["score"]["found"] for r in receipts), lost.pop("sanitizer", 0),
                      lost.pop("evidence_check", 0), lost.pop("ocr", 0) + lost.pop("model", 0)]
            total = sum(r["score"]["truth"] for r in receipts)
            assert not lost and sum(values) == total, (condition, when, lost, values, total)
            rows.append((f"{name},\n{when}", values, total))
    fig, ax = plt.subplots(figsize=(10, 3.2))
    ys = list(range(len(rows)))[::-1]
    left = [0] * len(rows)
    for k, (label, color, text_color) in enumerate(stages):
        vals = [values[k] for _, values, _ in rows]
        ax.barh(ys, vals, left=left, height=0.55, color=color, label=label, edgecolor=SURFACE, linewidth=1.5)
        for y, v, l0 in zip(ys, vals, left):
            if v >= 3:
                ax.annotate(str(v), (l0 + v / 2, y), ha="center", va="center", fontsize=8, color=text_color)
        left = [a + b for a, b in zip(left, vals)]
    ax.set_yticks(ys, [label for label, _, _ in rows], fontsize=8)
    ax.set_xlim(0, max(total for *_, total in rows))
    ax.set_xlabel("Receipt items, 48 per row (6 synthetic receipts)", fontsize=8)
    ax.grid(axis="y", visible=False)
    ax.legend(frameon=False, fontsize=7.5, loc="lower center", bbox_to_anchor=(0.5, -0.42), ncol=4)
    ax.set_title("Where receipt items were lost, before and after fixing two local checks", fontsize=10, loc="left")
    save(fig, "trackb_exp5_receipts.png")


def fig_saved_labels(rules, exp4):
    """Old regex vs the saved-label filter: recall on the benchmark, and the Experiment 3 replay."""
    labels = exp4["A"]["runs"][0]["block"]
    constraints = list(CONSTRAINT_LABELS)
    fig, (left, right) = plt.subplots(1, 2, figsize=(10, 3.6), gridspec_kw={"width_ratios": [3, 2], "wspace": 0.6})
    for i, (label, metrics) in enumerate([("Regex word list (before)", rules["metrics"]), ("Saved AI labels (now)", labels)]):
        xs = [j + (i - 0.5) * 0.4 for j in range(len(constraints))]
        label_bars(left, left.bar(xs, [metrics[c]["recall"] for c in constraints], 0.37, color=SERIES[i], label=label))
    left.set_xticks(range(len(constraints)), [CONSTRAINT_LABELS[c] for c in constraints])
    left.set_ylim(0, 1.15)
    left.grid(axis="x", visible=False)
    left.set_title("Recall on 166 labelled ingredients", fontsize=10, loc="left", color=INK)
    fig.legend(*left.get_legend_handles_labels(), frameon=False, fontsize=8, loc="lower center", ncol=2,
               bbox_to_anchor=(0.5, -0.07))
    b = exp4["B"]
    rows = [("Safe recipes hidden", b["regex_wrongly_hidden"], b["labels_wrongly_hidden"]),
            ("Unsafe recipes passed", b["regex_unsafe_passed"], b["labels_unsafe_passed"]),
            # Every disputed item in the replay is Parmesan; "silent" means no warning naming it.
            ("Parmesan passed\nwith no warning", b["regex_disputed_silent"], b["labels_disputed_silent"])]
    ys = range(len(rows))
    for i, column in enumerate((1, 2)):
        bars = right.barh([y + (i - 0.5) * 0.38 for y in ys], [r[column] for r in rows], 0.36, color=SERIES[i])
        for bar in bars:
            right.annotate(f"{bar.get_width():.0f}", (bar.get_width(), bar.get_y() + bar.get_height() / 2),
                           xytext=(3, 0), textcoords="offset points", va="center", fontsize=8, color=INK_2)
    right.set_yticks(list(ys), [r[0] for r in rows], fontsize=8)
    right.invert_yaxis()
    right.grid(axis="y", visible=False)
    right.set_title(f"Replay: {b['recipes']} Experiment 3 recipes", fontsize=10, loc="left", color=INK)
    fig.suptitle("The diet filter before and after: regex word list vs saved AI labels", x=0.01, ha="left", fontsize=11)
    save(fig, "trackb_exp4_saved_labels.png")


def main():
    rules = load("exp1_rules.json")
    if rules is None:
        raise SystemExit("Run python -m validation.track_b.benchmark first.")
    print("Figures:")
    fig_systems(rules, load("exp2_classifier.json"))
    fig_categories(rules)
    # Groq configs from the paced rerun (when present); Gemini from the load run, which was not rate limited.
    load_run, paced = load("exp3_generation.json"), load("exp3_generation_groq_paced.json")
    measured = lambda data: [r for r in (data or {}).get("runs", []) if r.get("status") == "measured"]  # noqa: E731
    groq = measured(paced) or [r for r in measured(load_run) if r.get("provider") == "groq"]
    generation = groq + [r for r in measured(load_run) if r.get("provider") == "gemini"]
    fig_generation(generation)
    fig_latency_cost(generation)
    exp4 = load("exp4_saved_labels.json")
    if exp4 and "A" in exp4:
        fig_saved_labels(rules, exp4)
    extraction = [EXTRACTION / name for name in ("extraction_eval.json", "extraction_receipts_after_fixes.json")]
    if all(path.exists() for path in extraction):
        fig_extraction(*(json.loads(path.read_text()) for path in extraction))


if __name__ == "__main__":
    main()
