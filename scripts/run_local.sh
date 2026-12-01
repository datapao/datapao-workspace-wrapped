#!/usr/bin/env bash
# Run the app locally against a real workspace. Auth is the standard Databricks chain (DATABRICKS_CONFIG_PROFILE,
# DATABRICKS_HOST/TOKEN, ...); queries run as you, not as the app's service principal.
set -euo pipefail
cd "$(dirname "$0")/../app"
: "${DATABRICKS_WAREHOUSE_ID:?set DATABRICKS_WAREHOUSE_ID to the Wrapped SQL warehouse id}"
export WRAPPED_YEAR="${WRAPPED_YEAR:-}"
export WRAPPED_TIMEZONE="${WRAPPED_TIMEZONE:-UTC}"
export WRAPPED_ORG_NAME="${WRAPPED_ORG_NAME:-Our}"
export WRAPPED_ALLOW_NAMES="${WRAPPED_ALLOW_NAMES:-true}"
exec uv run --project .. uvicorn main:app --host 127.0.0.1 --port "${PORT:-8000}" ${RELOAD:+--reload}
