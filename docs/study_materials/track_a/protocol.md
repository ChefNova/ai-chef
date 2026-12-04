# Session protocol (about 35 minutes)

One facilitator runs the session. A second person may take notes; if you are alone, write short notes
during tasks and fill them in right after. Use the same build, device and order of tasks for everyone.

## Before the participant arrives (5 min)

1. **Open the app and sign in.** Use the live demo (https://chefnova.streamlit.app/) or the local build
   (`streamlit run ChefNova_app_UI.py`), and write which one in `data/sessions.csv`.
2. **Create a fresh account for this participant,** for example `pilot-p1`. Give it a facilitator email
   such as `pilot-p1@example.test`, so you never collect theirs.
3. **Enter your Groq API key** on *My Inventory → AI API Keys*. Keys stay in this browser session only.
   Participants never handle keys; the study is about the app, not key setup.
4. **Reset the pantry to the six starter items** (the default for a new account): Rice, Chickpeas,
   Spinach, Tomatoes, Greek Yogurt, Garlic.
5. **Go back to Home,** and have a timer and the task cards ready.

## 1. Welcome and consent (4 min)

Say (roughly):

> "Thanks for helping. We're testing a cooking app, not you. There are no wrong answers, and if something
> is confusing, that's exactly what we need to know. I'll ask you to do a few short tasks and to think
> aloud: say what you're looking at, what you expect, and what surprises you. I can't help with the
> tasks, but you can stop or skip anything at any time."

Go through [consent.md](consent.md). Start recording only if they agreed to it.

## 2. Think-aloud warm-up (1 min)

> "To practise thinking aloud: tell me what you'd check before deciding what to cook tonight."

## 3. Tasks (about 18 min)

For each task in [tasks.md](tasks.md):

1. Hand over the card and let them read it aloud.
2. Start the timer when they finish reading. Stop it when they say they are done, or give up, or at the
   time limit.
3. **Do not help.** If they ask, reply "What would you try?" or "What do you expect to happen?" If they
   are stuck for more than 2 minutes, or the task's limit is reached, say "Let's move on." That task
   scores 0, or 0.5 if you gave a hint.
4. If they stop thinking aloud, prompt them: "What are you thinking now?"
5. Right after the task, ask the Single Ease Question from [questionnaires.md](questionnaires.md).
6. Fill the task's row in `data/sessions.csv`: success (1, 0.5 or 0), seconds, ease, number of errors,
   and a one-line note.

| Score | Meaning |
|---|---|
| 1 | Met the success criteria with no help |
| 0.5 | Met them after a hint, or met most of them |
| 0 | Did not meet them, gave up, or ran out of time |

An **error** is an action that took them away from the goal: wrong page, wrong field, or undoing
something.

## 4. Questionnaires (5 min)

Hand over SUS, UMUX-Lite and the trust items. Let them answer alone, and don't comment on their answers.

## 5. Interview (5 min)

Ask the interview questions in [questionnaires.md](questionnaires.md). Follow up with "Why?" or "Can you
give an example?" Write their words down as closely as you can.

## 6. Debrief (1 min)

> "Thank you. ChefNova's diet filters are preference filters, not allergy checks, so please don't rely on
> them for allergies. Do you have any questions?"

Afterwards:

- Delete the participant's account from the app, or clear its pantry.
- Copy notes into `data/notes.csv` the same day, while you still remember the context.
