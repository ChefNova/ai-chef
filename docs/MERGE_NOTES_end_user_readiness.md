# Merging `feat/end-user-readiness` into `cp4-track-b-evaluation`

This branch adds end-user features (account recovery, pantry upkeep, saved and cooked recipes, shopping
list, more dietary needs, label review, onboarding). It is built on top of `cp4-track-b-evaluation` at
`ccde0e6` and was made to merge without changing that branch's behavior or breaking the live demo.
**Nothing here has been merged into `cp4-track-b-evaluation`.** Merge it after Checkpoint 4 grading,
when the team decides to.

## What does not change

- **All existing tests pass unmodified.** `tests/test_api.py`, `tests/test_ui_persistence.py` and
  `tests/test_recipe_recommendations.py` are byte-for-byte the versions on `cp4-track-b-evaluation`.
- **The public demo looks the same to a new visitor.** New accounts still get the six starter items.
  Onboarding is shown once on Home and can be skipped.
- **The REST API's JSON is unchanged.** It still answers with `PantryItem`; the expiry date travels in a
  subclass the API filters out.
- **The recipe prompt is unchanged for users who pick no extra dietary needs.**
- **No existing feature was removed.**
  - The recipe details page was rebuilt, and everything on it is still there.
  - The old session-only 👍/😐/👎 feedback became ratings that are saved.
- **No new dependencies.** Email uses the standard library, and timers use Streamlit's own components.

## The database: why the demo keeps working

The new tables and columns are an *extension*, not a new core schema version:

- The core version stays **3**: `PRAGMA user_version` on SQLite, `chefnova_schema` on Supabase.
- New tables and columns are tracked separately in a `chefnova_extensions` table, now at version 2:
  - Extension 1: accounts, expiry, saved and cooked recipes, ratings, the shopping list, and more needs.
  - Extension 2: `pantry_items.unit_cost`, `cooked_recipes.cost`, and the per-user `product_checks` table
    (package labels a user read).
- Every change is additive: new tables, plus nullable or defaulted columns.
- New Supabase tables get row-level security, like the existing ones.

So the code on `cp4-track-b-evaluation` keeps running on a database this branch has extended. It sees
version 3, ignores the new columns, and its inserts get the defaults. This was checked by alternating the
two builds' real code on one database:

1. His build created an account.
2. This build added expiry dates, needs and saved recipes.
3. His build signed in to both accounts, edited both pantries, saved labels and deleted an account.
4. This build read everything back.

His Streamlit app was also run on the extended database without errors.
`tests/test_end_user_store.py` repeats the essential parts on every test run.

Consequences:

- **Deploying this branch and rolling back is safe.** The older build still opens the database.
- **Running this branch against the shared Supabase does not take the demo down.** It still adds the new
  tables there, so use a separate database for experiments anyway.

## Checklist before merging

1. **Run the Postgres tests once against a throwaway database.**
   - They have only run on SQLite here. Postgres needs `CHEFNOVA_TEST_DATABASE_URL`, for example a new
     free Supabase project.
   - Each run uses its own schema and drops it afterwards.

   ```bash
   CHEFNOVA_TEST_DATABASE_URL="postgresql://..." pytest tests/test_storage_backends.py tests/test_end_user_backends.py -q
   ```

2. **Back up the production Supabase database.** The change is additive and older code tolerates it, but
   take a backup before any schema change.
3. **Merge,** for example with a pull request from `feat/end-user-readiness` into
   `cp4-track-b-evaluation`. It is a fast-forward today: no conflicts.
4. **Optional Streamlit Cloud secrets** (root-level keys, see `app/INSTALL.md` step 5d):
   - `CHEFNOVA_SMTP_HOST`, `CHEFNOVA_SMTP_PORT`, `CHEFNOVA_SMTP_USER`, `CHEFNOVA_SMTP_PASSWORD`,
     `CHEFNOVA_MAIL_FROM` turn on email verification and password reset. Without them the app says email
     is not set up.
   - `CHEFNOVA_ADMIN_USERS` lists the usernames that may open **Label review**.
   - `CHEFNOVA_DEMO_PANTRY=0` turns off the starter pantry for real users. Leave it unset for the demo.
5. **After deploying,** sign in once and open Home, My Inventory, Get Recipe, Shopping List,
   Saved & History and Account.

## Updating the final report afterwards

`docs/FINAL_REPORT.md` describes the system as graded. If this is merged after grading, add a short
"after Checkpoint 4" note rather than rewriting the evaluated sections. The experiments measured the
earlier build.
