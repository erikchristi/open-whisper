#!/usr/bin/env bash
# Prüft das ganze Projekt: Stil, Syntax, Tests. Aufruf in Git Bash, egal aus welchem Ordner:
#   bash scripts/check.sh
#
# Nutzt eine eigene Umgebung .venv-check und nie die .venv der App: Die ist womöglich die
# GPU-Variante, und "pip install -r requirements.txt" zöge dort das CPU-onnxruntime nach und
# machte sie kaputt. Kein Mikrofon, kein Modell-Download; Netz nur für pip, wenn sich die
# requirements geändert haben.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export PYTHONIOENCODING=utf-8

VENV=.venv-check
PY=$VENV/Scripts/python.exe
STAMP=$VENV/requirements.sha256

step() { printf '\n=== %s ===\n' "$1"; }
trap 'printf "\nFEHLGESCHLAGEN im Schritt oben.\n" >&2' ERR

if [ ! -x "$PY" ]; then
    step "Umgebung $VENV anlegen"
    if py -3 --version >/dev/null 2>&1; then py -3 -m venv "$VENV"; else python -m venv "$VENV"; fi
fi
WANTED=$(cat requirements.txt requirements-dev.txt | sha256sum)
if [ "$WANTED" != "$(cat "$STAMP" 2>/dev/null || true)" ]; then
    step "Pakete installieren"
    "$PY" -m pip install --quiet --disable-pip-version-check -r requirements.txt -r requirements-dev.txt
    echo "$WANTED" > "$STAMP"
fi

step "ruff (Stil und typische Fehler)"
"$PY" -m ruff check .

step "compileall (Syntax)"
"$PY" -m compileall -q app.py flow scripts conftest.py test_*.py

step "pytest (Tests)"
"$PY" -m pytest -q -rx "$@"

printf '\nAlles in Ordnung.\n'
