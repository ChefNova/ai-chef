"""Score the Track A pilot: task success, time and ease per task, SUS, UMUX-Lite and trust per participant.

    python -m validation.track_a.analyze [--data DIR] [--out DIR]

Reads the four CSV sheets in docs/study_materials/track_a/data and writes summary.md and summary.json to
docs/study_materials/track_a/results. With 2-3 participants every number is shown per participant;
medians are given only as a summary, and no significance tests are run.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "docs" / "study_materials" / "track_a" / "data"
OUT = ROOT / "docs" / "study_materials" / "track_a" / "results"
SIM_DATA = ROOT / "docs" / "study_materials" / "track_a" / "simulated" / "data"
SIM_OUT = ROOT / "docs" / "study_materials" / "track_a" / "simulated" / "results"
SUS_ITEMS = [f"sus{i}" for i in range(1, 11)]
TRUST_ITEMS = ["trust1", "trust2", "trust3", "satisfaction", "reuse"]


def sus_score(answers: list[int]) -> float:
    """Brooke (1996): odd items (answer - 1), even items (5 - answer), sum x 2.5."""
    if len(answers) != 10 or any(not 1 <= a <= 5 for a in answers):
        raise ValueError("SUS needs ten answers from 1 to 5.")
    return 2.5 * sum((a - 1) if i % 2 == 0 else (5 - a) for i, a in enumerate(answers))


def umux_lite(capabilities: int, ease: int) -> tuple[float, float]:
    """(UMUX-Lite 0-100, its SUS-equivalent estimate 0.65 x score + 22.9; Lewis et al., 2013)."""
    if not (1 <= capabilities <= 7 and 1 <= ease <= 7):
        raise ValueError("UMUX-Lite answers must be 1 to 7.")
    score = ((capabilities - 1) + (ease - 1)) / 12 * 100
    return score, 0.65 * score + 22.9


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle) if any((value or "").strip() for value in row.values())]


def _number(value, cast=float):
    text = str(value or "").strip()
    return cast(text) if text else None


def analyze(data: Path = DATA) -> dict:
    sessions = _rows(data / "sessions.csv")
    answers = _rows(data / "questionnaires.csv")
    themes = _rows(data / "themes.csv")
    participants = sorted({row["participant"] for row in sessions} | {row["participant"] for row in answers})

    tasks: dict[str, dict] = {}
    for row in sessions:
        task = tasks.setdefault(row["task"], {"success": {}, "seconds": {}, "ease": {}, "errors": {}})
        for field, cast in (("success", float), ("seconds", float), ("ease", int), ("errors", int)):
            value = _number(row.get(field), cast)
            if value is not None:
                task[field][row["participant"]] = value
    for task in tasks.values():
        task["success_rate"] = (sum(task["success"].values()) / len(task["success"])) if task["success"] else None
        task["median_seconds"] = median(task["seconds"].values()) if task["seconds"] else None
        task["median_ease"] = median(task["ease"].values()) if task["ease"] else None

    people = {}
    for row in answers:
        person = {}
        sus = [_number(row.get(item), int) for item in SUS_ITEMS]
        if all(value is not None for value in sus):
            person["sus"] = sus_score(sus)
        u1, u2 = _number(row.get("umux1"), int), _number(row.get("umux2"), int)
        if u1 is not None and u2 is not None:
            person["umux_lite"], person["umux_lite_sus_equivalent"] = umux_lite(u1, u2)
        for item in TRUST_ITEMS:
            value = _number(row.get(item), int)
            if value is not None:
                person[item] = value
        people[row["participant"]] = person

    return {
        "participants": participants,
        "tasks": tasks,
        "people": people,
        "themes": [{**theme, "n": len([p for p in theme.get("participants", "").replace(";", ",").split(",") if p.strip()])}
                   for theme in themes],
    }


def _fmt(value, digits=0, suffix=""):
    if value is None:
        return "–"
    return f"{value:.{digits}f}{suffix}"


SIMULATED_NOTE = ("**Simulated personas, not participant data.** These responses were imagined for persona "
                  "walkthroughs. Use them to rehearse the analysis or as design input, never as Track A results.")


def to_markdown(result: dict, simulated: bool = False) -> str:
    people = result["participants"]
    n = len(people)
    if simulated:
        lines = [f"# Track A simulated walkthrough (N = {n} personas)", "", SIMULATED_NOTE, ""]
    else:
        lines = [f"# Track A pilot results (N = {n})", "",
                 "Formative pilot: every number is per participant; medians only summarize them.", ""]
    if result["tasks"]:
        lines += ["## Tasks", "",
                  "| Task | " + " | ".join(f"{p} success / s / ease" for p in people) + " | Success | Median s | Median ease |",
                  "|---|" + "---|" * (len(people) + 3)]
        for name, task in result["tasks"].items():
            cells = []
            for p in people:
                success, seconds, ease = task["success"].get(p), task["seconds"].get(p), task["ease"].get(p)
                cells.append(f"{_fmt(success, 1)} / {_fmt(seconds)} / {_fmt(ease)}")
            rate = task["success_rate"]
            lines.append(f"| {name} | " + " | ".join(cells)
                         + f" | {_fmt(None if rate is None else rate * 100, 0, '%')} | {_fmt(task['median_seconds'])}"
                         + f" | {_fmt(task['median_ease'], 1)} |")
        lines.append("")
    if result["people"]:
        lines += ["## Questionnaires", "",
                  "| Participant | SUS | UMUX-Lite | UMUX-Lite as SUS | Trust diet | Understood why | Would check | Satisfied | Reuse |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for p, s in sorted(result["people"].items()):
            lines.append(f"| {p} | {_fmt(s.get('sus'), 1)} | {_fmt(s.get('umux_lite'), 1)} | "
                         f"{_fmt(s.get('umux_lite_sus_equivalent'), 1)} | "
                         + " | ".join(_fmt(s.get(item)) for item in TRUST_ITEMS) + " |")
        lines += ["", "SUS about 68 is average (Sauro, 2011). Trust items are 1-5; agreeing with "
                  "\"would check\" is the safe answer for a preference filter.", ""]
    if result["themes"]:
        lines += ["## Themes", ""]
        for theme in result["themes"]:
            lines.append(f"- **{theme.get('theme', '').strip()}** ({theme['n']} of {n}). "
                         f"Codes: {theme.get('codes', '').strip()}. \"{theme.get('quote', '').strip()}\"")
        lines.append("")
    if n == 0:
        lines.append("No data yet. Fill the sheets in docs/study_materials/track_a/data.")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--simulated", action="store_true",
                        help="label the output as simulated personas (reads and writes track_a/simulated)")
    args = parser.parse_args()
    if args.simulated:
        if args.data == DATA:
            args.data = SIM_DATA
        if args.out == OUT:
            args.out = SIM_OUT
    result = analyze(args.data)
    if args.simulated:
        result = {"simulated": True, **result}
    text = to_markdown(result, simulated=args.simulated)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (args.out / "summary.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
