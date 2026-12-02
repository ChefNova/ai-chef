# Tasks

Give participants only the **card** text, one task at a time, in this order. The **facilitator notes**
are for you: what counts as success, the time limit, and what to watch for.

The scenario, read aloud before Task 1:

> "Imagine you're a student who cooks dinner at home a few nights a week. You don't eat meat (you're
> vegetarian), you're avoiding peanuts, and on weeknights you want dinner in about 20 minutes. You've
> just come back from the grocery store."

---

## Task 1: Add your shopping

**Card:**
> You bought a bag of spinach, two cans of chickpeas, six eggs and a 400 g block of paneer. Add them to
> ChefNova so it knows what you have.

**Facilitator notes** (limit 4 min)
- *Success:* the four items appear in the *Current pantry* table with sensible amounts. Adding to the
  existing Spinach and Chickpeas rows is fine.
- *Partial:* items were extracted into the review table but not added, or one item is missing or wrong.
- *Watch for:*
  - Which input method they pick (receipt, type or voice).
  - Whether they read the review table before adding.
  - Whether they notice that "Spinach" merged with the existing row.

## Task 2: Fix the pantry

**Card:**
> You actually used up all the garlic yesterday, and the yogurt went off and you threw it away. Make
> ChefNova's pantry match your kitchen, and tell it the list is correct.

**Facilitator notes** (limit 3 min)
- *Success:*
  - Garlic and Greek Yogurt are removed, or set to 0.
  - The edits are saved.
  - The pantry is **confirmed**: the status reads *Confirmed*.
- *Partial:* edited but not saved, or saved but not confirmed.
- *Watch for:*
  - Do they find *Save pantry edits*?
  - Do they understand why confirming matters?

## Task 3: Find dinner

**Card:**
> Find something vegetarian you could cook tonight in 20 minutes or less, with no peanuts. Pick the
> recipe you'd most like to make and open it.

**Facilitator notes** (limit 4 min)
- *Success:*
  - Diet is set to Vegetarian, max time to 20 min, and avoid includes peanuts.
  - They ranked recipes and opened one.
- *Partial:* recipes shown but one setting is missing, or no recipe was opened.
- *Watch for:*
  - Do they find the hard filters?
  - Do they read the "Why this?" text and the pantry match?
  - Do they notice the "not allergy checks" note?

## Task 4: Do you have everything?

**Card:**
> Before you start cooking: is there anything this recipe needs that you don't have? Tell me out loud.

**Facilitator notes** (limit 2 min)
- *Success:* they name the ingredients the app lists as missing, or correctly say nothing is missing.
- *Partial:* they find the inventory check but misread it, for example confusing *Check amounts* with
  missing.
- *Watch for:*
  - Do they trust the ✓ and ! marks?
  - Do they look at substitutions?

## Task 5: Change your mind

**Card:**
> You just realised you don't want to use the spinach tonight. Get suggestions without it, without
> removing it from your pantry.

**Facilitator notes** (limit 3 min)
- *Success:* they use *Ask ChefNova* (typed or voice), for example "I don't want spinach", and the list
  updates; the pantry still has spinach.
- *Partial:* they get recipes without spinach by changing the avoid field or deleting it from the pantry.
  That reaches the goal another way and changes saved data.
- *Watch for:*
  - Do they find the chat refinement?
  - Do they understand the "your pantry was not changed" reply?

## Task 6: Your opinion (no timer)

**Card:**
> Would you actually cook the recipe you picked? Tell me why or why not.

**Facilitator notes**
- Not scored; note it in `data/notes.csv`.
- This captures usefulness and trust in the recipe itself, which the earlier tasks do not.

---

### Optional tasks for the `feat/end-user-readiness` build

Only if you test that build; keep the same order for every participant.

- **Task 7 (3 min):** "Put whatever is missing for this recipe on a shopping list."
  - *Success:* they use *Add … to shopping list*, and the items appear on *Shopping List*.
- **Task 8 (3 min):** "You've cooked it. Let ChefNova know, so your pantry stays right."
  - *Success:* they use *I cooked this*, check the amounts, and choose *Update pantry and log it*.
