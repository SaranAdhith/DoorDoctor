#!/usr/bin/env bash
# Everything the pull-request checks run, in one command. Run before opening a PR:
#
#     bash scripts/pre-pr.sh
#
# Stops at the first failure. Works from Git Bash on Windows and on Linux/macOS.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -x backend/.venv/Scripts/python.exe ]; then PY=backend/.venv/Scripts/python.exe
elif [ -x backend/.venv/bin/python ]; then PY=backend/.venv/bin/python
else PY=python; fi

step() { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

step "Lint (ruff)"
"$PY" -m ruff check backend --config backend/ruff.toml

step "Secrets (gitleaks, staged and committed changes)"
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks detect --config .gitleaks.toml --redact --no-banner
else
  echo "gitleaks not installed: skipped here, CI will still scan (https://github.com/gitleaks/gitleaks)"
fi

step "Backend tests"
PY_ABS="$(cd "$(dirname "$PY")" && pwd)/$(basename "$PY")"
(cd backend && "$PY_ABS" -m pytest)

step "Frontend typecheck"
(cd frontend && npx tsc -p tsconfig.json --noEmit)

step "Frontend tests"
(cd frontend && npx vitest run)

step "Frontend build"
(cd frontend && npm run build)

printf '\n\033[1mAll checks passed.\033[0m Now: no secrets in the diff, and fill in the PR template.\n'
