#!/usr/bin/env bash
# Sync the bundle, then run the setup job that creates/updates the warehouse and app and redeploys the source.
# Usage: scripts/deploy.sh [target] [extra bundle args...]
#   e.g. scripts/deploy.sh prod -p my-profile --var org_name="Acme" --var timezone="Europe/Berlin"
set -euo pipefail
cd "$(dirname "$0")/.."
target="${1:-dev}"
shift || true
databricks bundle deploy -t "$target" "$@"
databricks bundle run wrapped_setup -t "$target" "$@"
