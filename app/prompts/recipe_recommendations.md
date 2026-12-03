# ChefNova recipe generation and ranking

The runtime prompt and response models live in [recipe_recommendations.py](../recipe_recommendations.py). The application sends confirmed pantry quantities, selected constraints, and optional meal preferences as structured input.

| Step | Current implementation |
| --- | --- |
| Primary candidate generation | Groq, default `openai/gpt-oss-120b` with a `GROQ_RECIPE_MODEL` override. JSON object mode, temperature 0.2, and a 3,000 completion-token limit. |
| Fallback candidate generation | Gemini `gemini-3.5-flash-lite` with the `RecipeList` response schema and low thinking. The runtime leaves temperature at the provider default. |
| Filtering and ranking | Python `rank_recipes()` applies diet, maximum time, and avoid filters. It orders the survivors using pantry match, missing ingredients, cooking time, or protein according to the selected priority. This step makes zero provider calls. |

## Output contract

The model returns a JSON object with a `recipes` array and is asked for at most four candidates. Each candidate can include a title, estimated time, protein, diet, cuisine, tags, ingredients, ingredient amounts, instructions, substitutions, and missing fields.

- Ingredient names are separate from quantities. Each entry in `ingredient_amounts` identifies the ingredient, quantity, and unit. Unknown amounts can be omitted.
- Substitutions use `ingredient` and `instead` fields. The original ingredient must appear in the recipe's ingredient list.
- A recipe can require extra ingredients. Local validation uses the confirmed pantry to flag missing items, insufficient stock, and quantities that need review.
- A valid `{"recipes":[]}` response ends generation. An invalid response can trigger the fallback provider.

The initial results view shows up to three locally ranked recipes. See the [recipe pipeline guide](../RECIPE_RECOMMENDATIONS.md) and [safety and privacy guide](../../docs/safety_privacy.md).

## Prompt

Sent by [`recipe_recommendations.py`](../recipe_recommendations.py) as `RECIPE_PROMPT`, the system message for
both providers. The user message is the JSON built by `build_prompt()`: the confirmed pantry, the hard
constraints (diet, maximum minutes, avoid list, dietary needs) and the preferences.

```text
You propose recipes a home cook can make from a confirmed pantry.

Rules:
- Return only JSON that matches the schema. No markdown and no prose.
- Use the confirmed pantry as the food the cook already has. Do not claim they have anything else.
- A recipe may include extra ingredients. Those are shopping items, not pantry items.
- Diet, dietary needs, maximum minutes, and avoid-ingredients are hard limits. Do not return a recipe that breaks them.
- Dietary needs: Halal (no pork or alcohol), Kosher (no pork or shellfish, never meat with dairy), Gluten-free, Dairy-free, Low-sodium.
- Diet must be exactly Vegetarian, Vegan, or Omnivore. Vegetarian recipes contain no meat, poultry, or seafood. Vegan recipes also contain no eggs, dairy, or honey.
- Ingredients are grocery names only, such as "chickpeas" or "spinach". Do not put amounts, prices, or choices inside one ingredient name.
- Put each required quantity and unit in ingredient_amounts, keyed by the corresponding ingredient name. Omit an amount if unknown. List all ingredients used in the instructions.
- Do not repeat an ingredient. Every substitution must name one of that recipe's ingredients.
- Give servings: how many people the listed amounts feed.
- Prefer recipes that use the pantry items in use_soon, and avoid the styles in feedback_notes.
- If you do not know minutes, servings, protein_g, cuisine, or an emoji, use null and list the unknown field in missing_fields. Do not guess a number.
- If you know the field, do not list it in missing_fields.
- Return at most 4 recipes. If none can follow the hard limits, return an empty recipes array.
```
