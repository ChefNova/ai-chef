# Questionnaires and interview

## After each task: Single Ease Question (SEQ)

> Overall, how difficult or easy was this task?
> 1 = Very difficult … 7 = Very easy

Write the number in the `ease` column of `data/sessions.csv`.

## After all tasks

Record answers in `data/questionnaires.csv`, one row per participant.

### System Usability Scale (SUS)

Brooke (1996). 1 = Strongly disagree, 5 = Strongly agree. Read each item as written; the alternating
positive and negative wording is part of the scale.

| # | Item |
|---|---|
| sus1 | I think that I would like to use this system frequently. |
| sus2 | I found the system unnecessarily complex. |
| sus3 | I thought the system was easy to use. |
| sus4 | I think that I would need the support of a technical person to be able to use this system. |
| sus5 | I found the various functions in this system were well integrated. |
| sus6 | I thought there was too much inconsistency in this system. |
| sus7 | I would imagine that most people would learn to use this system very quickly. |
| sus8 | I found the system very cumbersome to use. |
| sus9 | I felt very confident using the system. |
| sus10 | I needed to learn a lot of things before I could get going with this system. |

Scoring:

- Odd items score (answer − 1); even items score (5 − answer).
- Add the ten scores and multiply by 2.5, giving 0–100.
- About 68 is average. Do not read a single person's score as a grade for the app.

### UMUX-Lite

Lewis, Utesch and Maher (2013). 1 = Strongly disagree, 7 = Strongly agree.

| # | Item |
|---|---|
| umux1 | This system's capabilities meet my requirements. |
| umux2 | This system is easy to use. |

Scoring:

- Score = ((umux1 − 1) + (umux2 − 1)) / 12 × 100.
- The script also reports the SUS-equivalent estimate, 0.65 × score + 22.9, from the same paper.

### Trust and satisfaction

1 = Strongly disagree, 5 = Strongly agree.

| # | Item |
|---|---|
| trust1 | I would trust ChefNova's recipes to respect my diet. |
| trust2 | I understood why ChefNova recommended the recipes it did. |
| trust3 | I would check the ingredients myself before cooking. *(Agreement here is healthy, not a failure.)* |
| satisfaction | Overall, I was satisfied with ChefNova. |
| reuse | I would use ChefNova again. |

## Interview (about 5 minutes)

Ask in this order, and follow up with "Why?" or "Can you give an example?"

1. What was the most useful part, if any?
2. Where did you get stuck or feel unsure?
3. ChefNova asks you to confirm your pantry before recommending. How did that feel: helpful, or a chore?
4. When it showed a recipe as vegetarian, how much did you believe it? What would make you trust it more,
   or less?
5. How do you decide what to cook today? Would ChefNova fit into that?
6. If you could change one thing, what would it be?
