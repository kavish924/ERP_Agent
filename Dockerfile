# Backend API image for Google Cloud Run (the Next.js frontend deploys separately to Vercel).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface \
    ANONYMIZED_TELEMETRY=False

WORKDIR /app

# CPU-only torch first: the default wheel bundles CUDA and is several GB larger.
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Build the policy index and download the embedding + reranker models into the image.
# Cloud Run has no persistent disk, so doing this at build time avoids a slow first
# request on every new instance.
RUN python build_index.py \
 && python -c "from rag.reranker import _get_reranker; _get_reranker()"

# Secrets (GOOGLE_API_KEY, REVIEWER_KEYS) and ALLOWED_ORIGINS are set on the Cloud Run
# service, never baked into the image. Cloud Run provides $PORT.
EXPOSE 8080
CMD ["sh", "-c", "uvicorn api_server:app --host 0.0.0.0 --port ${PORT:-8080}"]
