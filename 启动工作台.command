#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:$HOME/.local/bin:/usr/local/bin:$PATH"
if [[ ! -x .venv/bin/python ]]; then
  uv sync --frozen
fi
exec .venv/bin/python app.py
