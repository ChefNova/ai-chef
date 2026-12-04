#!/bin/sh
# Starts ChefNova in the container (see Dockerfile).
set -e

# Hosts pass secrets as environment variables, which covers CHEFNOVA_DATABASE_URL and the
# API keys. Streamlit reads Google sign-in ([auth]) only from secrets.toml, so write that file
# from the STREAMLIT_SECRETS_TOML secret when it is set.
if [ -n "${STREAMLIT_SECRETS_TOML:-}" ]; then
  mkdir -p .streamlit
  printf '%s\n' "$STREAMLIT_SECRETS_TOML" > .streamlit/secrets.toml
fi

# Render tells the app which port to use in PORT.
port="${PORT:-8501}"
xsrf=true
if [ -n "${SPACE_ID:-}" ]; then
  # Hugging Face Spaces: the port must match app_port in the Space's README. The Space page
  # shows the app in an iframe, where the browser blocks Streamlit's XSRF cookie and uploads
  # fail with 403, so the check is off there, as in Hugging Face's own Streamlit runtime.
  port=8501
  xsrf=false
fi

exec streamlit run ChefNova_app_UI.py \
  --server.port="$port" \
  --server.address=0.0.0.0 \
  --server.headless=true \
  --server.enableXsrfProtection="$xsrf" \
  --browser.gatherUsageStats=false
