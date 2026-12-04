# UI benchmark against existing recipe apps

Checkpoint 3 feedback asked us to make ChefNova less form-like, to work on phones, and to benchmark the UI
against existing recipe apps. This note records which common patterns we compared against, what ChefNova now
does, and what it deliberately does differently. It compares interaction patterns, not features or quality,
and it is based on the apps' public descriptions and our own use, not a formal study.

| Pattern | Where it is common | ChefNova before | ChefNova now |
|---|---|---|---|
| Tap to choose instead of typing | Ingredient-picker apps such as SuperCook let you tap ingredients and categories rather than type | A free-text request box | One-tap **quick picks** on Get Recipe (Quick, High protein, Spicy, Comfort food, Use what expires…); typing stays optional |
| Food photos on every recipe | Most recipe apps (Paprika, Mealime, Samsung Food) lead each recipe with a photo | An emoji tile | A real photo of a **similar dish**, labelled as one and credited, on recipe cards, the recipe page and cooking mode; no photo rather than a misleading one |
| Step-by-step cooking view | Cooking modes in apps such as Mealime and Samsung Food show one step at a time | One step card, a progress bar | A **step tracker**, the step's action as an icon, chips for the ingredients the step uses, an "Up next" preview, timers found in the step text, and large buttons |
| Timers from the recipe text | Paprika and others turn "simmer 10 minutes" into a tappable timer | Already present | Kept |
| Phone-first navigation | Mobile apps use a bottom or top tab bar | A sidebar, which phones fold away | A **quick navigation bar** on narrow screens (Home, Pantry, Recipes, Plan, Shopping, Saved), larger tap targets, and tighter spacing; desktop is unchanged |
| Plan the week and shop from it | Mealime and Samsung Food plan meals and build a shopping list | Single recipes only | **Plan my week** (food about to expire first) and one shopping list for the plan |
| Try it without setting anything up | Many apps open with sample content | Needed a receipt of your own | **Use a sample receipt**, from the project's synthetic test set, to try the receipt and OCR flow |

## Where ChefNova differs on purpose

- **The pantry is confirmed, not assumed.** Ingredient-picker apps take what you tap at face value. ChefNova asks
  you to confirm the pantry, because a receipt is evidence of purchase, not of what is still in the fridge.
- **Diet limits are checked in code.** Recipe apps filter their own curated recipes by tags. ChefNova's recipes
  are generated, so each ingredient is checked against saved labels, and a disputed one warns.
- **Photos are labelled "Similar dish".** A generated recipe has no photo of its own, so ChefNova never presents
  a photo as the dish itself.

## Not done yet

- A native app or installable web app; ChefNova is a Streamlit site that now works in a phone browser.
- Scanning barcodes in the store, and keeping the screen awake while cooking (browsers allow it only in some
  contexts).
- A usability study of these changes; the Track A pilot predates them.
