# Backend API image for Google Cloud Run (the Next.js frontend deploys separately to Vercel).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface \
    ANONYMIZED_TELEMETRY=False

WORKDIR /app

# CPU-only torch first: the default wheel bundles CUDA and is several GB larger.
RUN pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install -r requirements.txt

# The models the API loads (rag/retriever.py and rag/reranker.py read these variables).
# Override at build time, e.g. --build-arg RERANKER_MODEL_ID=..., so the image holds the
# models it will actually use instead of downloading them on every cold start.
ARG EMBEDDING_MODEL_ID=BAAI/bge-base-en-v1.5
ARG RERANKER_MODEL_ID=BAAI/bge-reranker-base
ENV EMBEDDING_MODEL_ID=${EMBEDDING_MODEL_ID} \
    RERANKER_MODEL_ID=${RERANKER_MODEL_ID}

# Download them before copying the code, so this ~1.4 GB layer is cached and a code
# change doesn't download them again.
RUN python -c "import os; from sentence_transformers import CrossEncoder, SentenceTransformer; \
SentenceTransformer(os.environ['EMBEDDING_MODEL_ID']); CrossEncoder(os.environ['RERANKER_MODEL_ID'])"

# Litestream replicates the SQLite state to Cloudflare R2 (deploy/entrypoint.sh). Pinned,
# and the download is checked against the SHA-256 published with the release.
ARG LITESTREAM_VERSION=0.5.21
ARG LITESTREAM_SHA256=c6bf22d41d4d33a1b7bdcab72babba74f412d20b3404ac4079dd32902c914cb6
RUN python -c "import hashlib, io, os, tarfile, urllib.request; \
v = os.environ['LITESTREAM_VERSION']; \
data = urllib.request.urlopen(f'https://github.com/benbjohnson/litestream/releases/download/v{v}/litestream-{v}-linux-x86_64.tar.gz').read(); \
assert hashlib.sha256(data).hexdigest() == os.environ['LITESTREAM_SHA256'], 'litestream checksum mismatch'; \
tar = tarfile.open(fileobj=io.BytesIO(data)); \
member = next(m for m in tar.getmembers() if os.path.basename(m.name) == 'litestream'); \
open('/usr/local/bin/litestream', 'wb').write(tar.extractfile(member).read()); \
os.chmod('/usr/local/bin/litestream', 0o755)" \
    && litestream version

COPY . .

# Build the policy index into the image. Cloud Run has no persistent disk, so doing
# this at build time avoids a slow first request on every new instance. The API also
# loads the models at startup (api_server.lifespan), before taking requests.
RUN python build_index.py

# Secrets (GOOGLE_API_KEY, REVIEWER_KEYS, APPROVAL_SIGNING_KEY, R2 keys) and
# ALLOWED_ORIGINS are set on the Cloud Run service, never baked into the image.
# Cloud Run provides $PORT.
EXPOSE 8080
CMD ["sh", "/app/deploy/entrypoint.sh"]
