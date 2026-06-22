#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
set -a
source .env
set +a
exec .venv/bin/uvicorn agent.main:app --host "${AGENT_BIND}" --port "${AGENT_PORT}"
