# ChefNova app image, for Render (render.yaml), Hugging Face Spaces (deploy/huggingface/), or any Docker host.
FROM python:3.12-slim

# Tesseract reads receipt photos on the server, before any text reaches a model.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*

# Run as an unprivileged user; Hugging Face Spaces require uid 1000.
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /home/user/app

COPY --chown=user app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir --user -r app/requirements.txt

# .dockerignore lets in only the files the app needs at run time.
COPY --chown=user . .
# Without CHEFNOVA_DATABASE_URL the app uses SQLite here, which is lost on every restart.
RUN mkdir -p data

EXPOSE 8501
CMD ["sh", "deploy/start.sh"]
