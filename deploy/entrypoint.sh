#!/bin/sh
# Container entrypoint. With R2_BUCKET (or a custom LITESTREAM_CONFIG) set, the SQLite
# database is restored from its replica before the API starts, then Litestream keeps
# replicating it while running the API as its child process. Without either, the API
# starts on its own and its state lasts only as long as the container.
set -e

export APP_DB_PATH="${APP_DB_PATH:-/app/data/state/app.db}"
export R2_PATH_PREFIX="${R2_PATH_PREFIX:-invoice-agent}"
# Cloud Run kills the container 10 seconds after asking it to stop. Without a limit, uvicorn
# waits for open event streams until then and Litestream never gets to its final sync.
APP="uvicorn api_server:app --host 0.0.0.0 --port ${PORT:-8080} --timeout-graceful-shutdown 3"

if [ -n "$R2_BUCKET" ] || [ -n "$LITESTREAM_CONFIG" ]; then
    CONFIG="${LITESTREAM_CONFIG:-/app/deploy/litestream.yml}"
    mkdir -p "$(dirname "$APP_DB_PATH")"
    # No-op when the database already exists or no backup exists yet (first deploy).
    litestream restore -config "$CONFIG" -if-db-not-exists -if-replica-exists "$APP_DB_PATH"
    exec litestream replicate -config "$CONFIG" -exec "$APP"
fi

exec $APP
