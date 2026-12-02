# From notes to themes

With 2–3 participants, keep this simple and transparent.

1. **One observation per line.** In `data/notes.csv`, write each observation or quote on its own row,
   with the participant and the task, or `interview`. Write what happened or what they said, not your
   interpretation. For example: "Typed list instead of receipt; said 'I never keep receipts'".
2. **Code each line** with one or more codes from the starting codebook below, in the `codes` column,
   separated by `;`. Add a new code when nothing fits, and write down what it means.
3. **Group codes into 2–4 themes.** A theme is a pattern with a "so what", not a topic. For example, "Users
   trusted the recipes more than the pantry check" rather than "Trust".
4. **Fill `data/themes.csv`,** one row per theme: the theme, the participants it came from, the codes
   behind it, and the clearest supporting quote.
5. **Report each theme** with "n of N participants" and the quote. A theme from one person is fine to
   report at this size, but say so.

If two teammates can each code the notes independently, compare and discuss disagreements. With this
little data, a calculated agreement score adds nothing, but agreeing on what the codes mean does.

## Starting codebook

| Code | Use when the participant… |
|---|---|
| `trust+` | relies on the app's diet labels, pantry check or recipe |
| `trust-` | doubts or double-checks a label, recipe or match |
| `useful` | sees value for their own cooking |
| `not-useful` | says it would not fit how they cook or shop |
| `friction-find` | cannot find a control or page |
| `friction-understand` | misreads a label, status or message |
| `friction-effort` | finds a step tedious (typing, confirming, reviewing) |
| `mental-model` | explains how they think the app works, right or wrong |
| `workaround` | reaches a goal in an unexpected way |
| `delight` | is pleasantly surprised |
| `suggestion` | proposes a change |
