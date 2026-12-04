# Track A pilot: a small usability study of ChefNova

An extra to the Track B evaluation: 2–3 people who cook for themselves use ChefNova on realistic tasks
while thinking aloud. With so few participants this is a **formative pilot**. It finds usability
problems and trust issues. It does not estimate how common they are or prove the app is usable, so report
every number per participant, with no averages presented as findings and no significance tests.

| File | What it is |
|---|---|
| [protocol.md](protocol.md) | The facilitator's script, minute by minute |
| [consent.md](consent.md) | Consent form to read and sign before starting |
| [tasks.md](tasks.md) | Task cards for participants, plus success criteria for the facilitator |
| [questionnaires.md](questionnaires.md) | Single Ease Question (after each task), SUS, UMUX-Lite, trust items, interview |
| [coding.md](coding.md) | How to turn notes into themes (trust, usefulness, friction) |
| `data/` | The four sheets you fill in (CSV). Use participant IDs (P1, P2, P3), never names |
| `data/interviews/` | Each participant's full responses: task ease, every questionnaire answer, and their interview answers word for word ([P1](data/interviews/P1.md), [P2](data/interviews/P2.md), [P3](data/interviews/P3.md)) |
| `results/` | Written by the analysis script |

## Running it

1. **Before:**
   - Read [protocol.md](protocol.md) once.
   - Print or open [consent.md](consent.md), [tasks.md](tasks.md) and [questionnaires.md](questionnaires.md).
   - Check the app works with your Groq key.
2. **Each session (about 35 minutes):**
   - Follow the protocol.
   - Fill one row per task in `data/sessions.csv` and the questionnaire answers in `data/questionnaires.csv`.
   - Write notes in `data/notes.csv`, one observation per line.
3. **After all sessions:**
   - Code the notes into themes (see [coding.md](coding.md)) and fill `data/themes.csv`.
   - Then run:

   ```bash
   python -m validation.track_a.analyze
   ```

   It writes `results/summary.md` and `results/summary.json`: success, time and ease per task, plus SUS,
   UMUX-Lite, trust and themes per participant.

## Recruiting and ethics

- **Participants:** 2–3 people who cook at home at least sometimes, such as students living off campus.
  Teammates don't count, because they know how it works.
- **No sensitive data.** Do not collect names, contact details, health information or allergies. Tasks
  use a made-up pantry and diet, so nobody has to share their own.
- **Recording.** Screen and audio are optional and only with consent; delete recordings after coding.
- **Approval.** Studies with people at a university can need ethics review (an IRB). For a class pilot
  this is usually exempt or covered by the course, but **check with the instructor first** and note what
  they said in the report.

## What to report

A short subsection (about 300–400 words) or an appendix:

- **Who:** cooking habits only, no names.
- **Setting:** which build and URL, in person or remote.
- **Tasks:** the task list.
- **Results:** a per-participant table of task success, time and ease, plus SUS and UMUX-Lite.
- **Themes:** 2–4 themes, each with the participants it came from and a short quote.
- **Limitations:** n = 2–3, a convenience sample, a facilitator from the team, and a fixed scenario
  pantry.
