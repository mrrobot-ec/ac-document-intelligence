#!/usr/bin/env sh
# Container entrypoint. Both roles run migrations first (idempotent — alembic no-ops when
# already at head) AND apply the Procrastinate queue schema (also idempotent), then exec the
# long-running process so it becomes PID 1 and receives signals directly (clean shutdown).
set -eu

role="${1:-api}"

# Procrastinate's own tables/types/functions live alongside the app schema. Its CLI
# `schema --apply` is NOT idempotent, so we guard it (app.core.queue_schema only applies when
# absent) — safe to run on every boot/restart. Without it the first defer() fails on a fresh DB.
apply_schema() {
  alembic upgrade head
  python -m app.core.queue_schema
}

case "$role" in
  api)
    apply_schema
    exec uvicorn app.api:app --host 0.0.0.0 --port 8000
    ;;
  worker)
    apply_schema
    exec python -m app.worker
    ;;
  *)
    # Escape hatch: run an arbitrary command (e.g. `docker run … bash`).
    exec "$@"
    ;;
esac
