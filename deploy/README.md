# Deploying ChefNova

The app runs as one container: `Dockerfile` at the repository root installs Python 3.12, the Tesseract OCR engine, and `app/requirements.txt`, and `deploy/start.sh` starts Streamlit. `.dockerignore` lets only the app's own files into the image, so `app/.env`, local databases, and the evaluation data never reach it.

Every host below needs the same settings, entered as environment variables or secrets:

| Setting | Needed for |
|---|---|
| `CHEFNOVA_DATABASE_URL` | Accounts and pantries that survive restarts: the Supabase **session pooler** URI (`app/INSTALL.md`, step 5c). Without it the app uses SQLite inside the container, which is lost on every restart. |
| `GROQ_API_KEY`, `GEMINI_API_KEY` | Optional. Visitors can use the app without their own key, on your quota. |
| `STREAMLIT_SECRETS_TOML` | Optional. The full `[auth]` block from `.streamlit/secrets.toml.example`, for Google sign-in, with `redirect_uri` set to the deployed URL plus `/oauth2callback`. Add that URI to the Google OAuth client too. |
| `CHEFNOVA_SMTP_*`, `CHEFNOVA_ADMIN_USERS` | Optional. Email codes and label reviewers (`app/INSTALL.md`, step 5d). |

## Render (free)

1. Sign in at [render.com](https://render.com) with GitHub, and allow it to read `ChefNova/ai-chef`.
2. **New → Blueprint**, choose this repository and the branch to deploy. Render reads `render.yaml`.
3. Paste the `CHEFNOVA_DATABASE_URL` value when asked, and apply. The first build takes a few minutes.
4. Add any optional settings under the service's **Environment** tab. Each push to the branch redeploys.

The free plan sleeps after 15 minutes without traffic and takes about a minute to wake, so open the app shortly before a demo.

## Hugging Face Spaces (needs PRO)

```bash
hf auth login                                         # once, with a token that can write
deploy/huggingface/push_space.sh <owner>/<space>      # uploads only the app's files
```

Add the settings under the Space's *Settings → Variables and secrets*. Use the direct `https://<owner>-<space>.hf.space` address for Google sign-in, since the browser blocks its cookies inside the huggingface.co page.

## Any Docker host

```bash
docker build -t chefnova .
docker run -p 8501:8501 -e CHEFNOVA_DATABASE_URL="..." chefnova    # http://localhost:8501
```
