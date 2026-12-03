#!/usr/bin/env bash
# Start both suite modules locally:
#   Module A (EduTools)  → http://127.0.0.1:5000  (+ /suite)
#   Module B (GCIHS)     → http://127.0.0.1:5001
#
# Usage:
#   ./START_SUITE.sh
#   MODULE_B_DIR=/path/to/GCIHS_Results_Automation_Staff ./START_SUITE.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
MODULE_B_DIR="${MODULE_B_DIR:-}"
if [[ -z "$MODULE_B_DIR" ]]; then
  # Sibling clone next to edutools (common local layout)
  CANDIDATE="$(cd "$ROOT/.." && pwd)/GCIHS_Results_Automation_Staff"
  if [[ -d "$CANDIDATE" ]]; then
    MODULE_B_DIR="$CANDIDATE"
  fi
fi

export PORT="${PORT:-5000}"
export MODULE_B_URL="${MODULE_B_URL:-http://127.0.0.1:5001}"

echo "=== Staff Suite launcher ==="
echo "Module A (EduTools):  http://127.0.0.1:${PORT}/suite"
echo "Module B URL:         ${MODULE_B_URL}"
echo "Shared PEACE registry: ~/.gcihs_staff/my_peace_sheets.json (or PEACE_SHEETS_REGISTRY)"
echo

cd "$ROOT"
if [[ -x "./venv/bin/python" ]]; then
  PY="./venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="python3"
else
  PY="python"
fi

# Start Module B in background when the sibling repo is available
if [[ -n "$MODULE_B_DIR" && -f "$MODULE_B_DIR/app.py" ]]; then
  echo "Starting Module B from: $MODULE_B_DIR (PORT=5001)"
  (
    cd "$MODULE_B_DIR"
    export PORT=5001
    export MODULE_A_URL="http://127.0.0.1:${PORT}"
    if [[ -x "./START_APPLICATION.sh" ]]; then
      ./START_APPLICATION.sh
    elif [[ -x "./find_python.sh" ]]; then
      BPY="$(./find_python.sh)"
      exec "$BPY" app.py
    else
      exec python3 app.py
    fi
  ) &
  MODULE_B_PID=$!
  echo "Module B PID: $MODULE_B_PID"
  sleep 1
else
  echo "Module B folder not found. Set MODULE_B_DIR to the GCIHS_Results_Automation_Staff path,"
  echo "or start it separately: PORT=5001 ./START_APPLICATION.sh"
fi

# Open suite home when a GUI opener exists
SUITE_URL="http://127.0.0.1:${PORT}/suite"
if command -v open >/dev/null 2>&1; then
  open "$SUITE_URL" >/dev/null 2>&1 || true
elif command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$SUITE_URL" >/dev/null 2>&1 || true
fi

echo "Starting Module A (EduTools)…"
exec "$PY" app.py
