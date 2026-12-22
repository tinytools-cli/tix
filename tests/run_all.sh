#!/usr/bin/env bash
# Runs every test, each against its own new, empty database. Usage: tests/run_all.sh
# PYTHON=/path/to/python picks the interpreter; it needs the packages in requirements.txt.
cd "$(dirname "$0")" || exit 1
PY="${PYTHON:-python3}"
rc=0
for t in test_*.py; do "$PY" "$t" || { echo "FAIL $t"; rc=1; }; done
exit $rc
