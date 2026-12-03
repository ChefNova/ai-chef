# ChefNova — Local Setup Guide

## Prerequisites

| Requirement | Version |
|-------------|---------|
| Python | 3.11+ |
| Tesseract OCR | 5.x |
| pip | latest |

---

## 1 — Clone the repository

```bash
git clone https://github.com/ChefNova/ai-chef.git
cd ai-chef
```

## 2 — Create and activate a virtual environment

```bash
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows
.venv\Scripts\activate
```

## 3 — Install Python dependencies

```bash
pip install -r app/requirements.txt
```

## 4 — Install Tesseract OCR

| OS | Command |
|----|---------|
| macOS | `brew install tesseract` |
| Ubuntu / Debian | `sudo apt install tesseract-ocr` |
| Windows | Download installer from [UB Mannheim](https://github.com/UB-Mannheim/tesseract/wiki) and add to PATH |

Verify: `tesseract --version`

## 5 — Configure environment variables (optional)

API keys are optional here: each user can paste their own Groq or Gemini key in the key card on **Home**, and it is kept only for that session. To set keys or other settings for the whole server, copy the template **inside `app/`**, because that is the only `.env` the app loads (`app/receipt_extractor.py` and `app/recipe_recommendations.py` read `app/.env`):

```bash
# macOS / Linux
cp app/.env.example app/.env
# Windows (PowerShell)
Copy-Item app/.env.example app/.env
```

Open `app/.env` and fill in the values you need (see `app/.env.example` for each field). `app/.env` is git-ignored.

## 5b — Accounts and Google sign-in

There are two ways to sign in, and each account gets its own pantry and preferences:

- **Username and password** (works with no setup): *Create account* stores the username, email (lowercased, one account per email), and a salted scrypt hash of the password (never the password). The email is not verified yet. Usernames may not start with `google-`.
- **Google** (optional, needs the steps below): the first Google sign-in creates the account and its starter pantry.

Without `.streamlit/secrets.toml` the Google button is hidden (with no message to visitors) and only username/password sign-in is offered.
Only Google's stable account id (`sub`) is stored, as the profile `google-<sub>`; the email is shown but never saved.

1. In [Google Cloud Console](https://console.cloud.google.com/apis/credentials), create an **OAuth client ID** of type *Web application*.
2. Add the authorized redirect URIs `http://localhost:8501/oauth2callback` (local) and `https://chefnova.onrender.com/oauth2callback` (deployed).
3. On the OAuth consent screen, leave the app in *Testing* and add each tester's Gmail address, or publish it.
4. Copy the template and fill in the client id, client secret, and a random cookie secret:

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

`.streamlit/secrets.toml` is git-ignored. On Streamlit Community Cloud, paste the same `[auth]` block into *App settings → Secrets* with the deployed `redirect_uri`.

## 5c — Hosted database (Supabase), for deployment

Locally, accounts and pantries live in `data/chefnova.db` and persist. Streamlit Community Cloud's disk is wiped whenever the app restarts or redeploys, so the deployed app needs a database outside the app. ChefNova uses Postgres when `CHEFNOVA_DATABASE_URL` is set, and SQLite otherwise. The code and tables are the same; the tables are created on first start.

1. Create a free project at [supabase.com](https://supabase.com). Save the database password.
2. In the project, click **Connect** and copy the **Session pooler** URI. Streamlit Cloud only reaches IPv4 addresses, and Supabase's direct connection is IPv6, so use the pooler. Replace `[YOUR-PASSWORD]` with the database password.
3. On Render, add it as the `CHEFNOVA_DATABASE_URL` environment variable (`render.yaml` asks for it; see `deploy/README.md`). On Streamlit Cloud, open *App settings → Secrets* and add it as a root-level key, **above** the `[auth]` block:

   ```toml
   CHEFNOVA_DATABASE_URL = "postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres"
   ```

4. Save. The app restarts, creates its tables, and from then on accounts survive restarts.

To use Supabase locally too, put the same line in `app/.env` (git-ignored). Leave it out to keep using the local SQLite file. This URL is the app's own credential: users still enter their own Gemini and Groq keys in the app.

Row-level security is turned on for every ChefNova table, with no policies, so Supabase's public REST API cannot read them; the app connects as the table owner, which RLS does not limit. Tests never use `CHEFNOVA_DATABASE_URL`. To run the storage tests against Postgres, set `CHEFNOVA_TEST_DATABASE_URL`; each run uses a throwaway schema and drops it.

## 5d — Email, reviewers, and the demo pantry (optional)

- **Email.** Verification codes and password-reset codes need an SMTP server. Set `CHEFNOVA_SMTP_HOST`, `CHEFNOVA_SMTP_PORT` (587 for STARTTLS, 465 for SSL), `CHEFNOVA_SMTP_USER`, `CHEFNOVA_SMTP_PASSWORD`, and optionally `CHEFNOVA_MAIL_FROM`. Without them, the app says email is not set up and never pretends a code was sent. For local development, `CHEFNOVA_MAIL_BACKEND=console` prints each email, code included, to the server log.
- **Reviewers.** `CHEFNOVA_ADMIN_USERS=alice,bob` lets those usernames open **Label review**, where they see user reports of recipes that broke a diet and can save a human label for any ingredient. A human label is never overwritten by the AI.
- **Demo pantry.** By default each new account gets the six starter items, as the public demo always has. For real users set `CHEFNOVA_DEMO_PANTRY=0`: new accounts then start empty and choose staples during onboarding.

On Streamlit Community Cloud, put these as root-level keys in *App settings → Secrets*; root-level secrets are also available to the app as environment variables.

Five wrong passwords for a username lock it for 15 minutes, whether or not the account exists.

## 6 — Run the app

```bash
streamlit run ChefNova_app_UI.py
```

The app opens at `http://localhost:8501`.

## 7 — Run the test suite

From the repository root, with the virtual environment active:

```bash
python -m pytest tests -q
```

Plain `pytest` works too: `pytest.ini` puts the repository root on the import path. No test calls a model, sends email, or touches your real database or the network. Ten Postgres tests are skipped unless `CHEFNOVA_TEST_DATABASE_URL` points to a throwaway database.

---

## Troubleshooting

| Issue | Fix |
|-------|-----|
| `tesseract: command not found` | Add Tesseract to your system PATH |
| `ModuleNotFoundError: No module named 'app'` in tests | Run the tests from the repository root with `python -m pytest tests -q` |
| Other `ModuleNotFoundError` | Re-run `pip install -r app/requirements.txt` |
| API keys are ignored | Put them in `app/.env`, not a `.env` in the repository root, or paste them in the key card on Home |
| Blank recipe results | Check that `GROQ_API_KEY` or `GEMINI_API_KEY` is valid |
