---
title: ChefNova
emoji: 🍳
colorFrom: yellow
colorTo: red
sdk: docker
app_port: 8501
pinned: false
license: mit
short_description: Pantry-aware cooking assistant that keeps dietary limits
---

# ChefNova

A pantry-aware cooking assistant that keeps hard dietary limits. You confirm what is in your kitchen, an LLM proposes recipes, and local code checks each one against your diet, time limit, and avoided ingredients before you see it.

*AI proposes. Code checks. You confirm.*

- **Code, final report, and evaluation:** https://github.com/ChefNova/ai-chef
- **Your own key:** enter a Groq or Gemini API key on the **My Inventory** page, unless this Space provides one.
- **Not an allergy checker.** The dietary filters are preference filters.

IS 492 Generative AI & Human-AI Systems, University of Illinois Urbana-Champaign, Fall 2026.

## Space settings (for maintainers)

Add these under *Settings → Variables and secrets*, as secrets:

| Secret | Needed for |
|---|---|
| `CHEFNOVA_DATABASE_URL` | Accounts and pantries that survive restarts (Supabase session-pooler URI; see `app/INSTALL.md`, step 5c). Without it, data is lost whenever the Space restarts. |
| `GROQ_API_KEY`, `GEMINI_API_KEY` | Optional. Lets visitors use the app without their own key, on your quota. |
| `STREAMLIT_SECRETS_TOML` | Optional. The `[auth]` block for Google sign-in, with `redirect_uri` set to this Space's `https://<owner>-<space>.hf.space/oauth2callback`. |

This Space is deployed from the GitHub repository with `deploy/huggingface/push_space.sh`, using the repository's `Dockerfile`. Docker Spaces on personal accounts need a Hugging Face PRO subscription.
