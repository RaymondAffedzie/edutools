#!/usr/bin/env bash
# Start the unified EduTools staff suite (Stage A + Stage B in one process).
set -euo pipefail
cd "$(dirname "$0")"

export PORT="${PORT:-5000}"

echo "=== EduTools Staff Suite (unified) ==="
echo "Suite:            http://127.0.0.1:${PORT}/suite"
echo "Stage A PEACE:    http://127.0.0.1:${PORT}/score-sheet"
echo "Stage B ISMS:     http://127.0.0.1:${PORT}/results/"
echo "Shared PEACE registry: ~/.gcihs_staff/my_peace_sheets.json (or PEACE_SHEETS_REGISTRY)"
echo

if [[ -x "./venv/bin/python" ]]; then
  PY="./venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="python3"
else
  PY="python"
fi

SUITE_URL="http://127.0.0.1:${PORT}/suite"
if command -v open >/dev/null 2>&1; then
  open "$SUITE_URL" >/dev/null 2>&1 || true
elif command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$SUITE_URL" >/dev/null 2>&1 || true
fi

exec "$PY" app.py
