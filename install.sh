#!/usr/bin/env bash
set -euo pipefail

SOURCE="${GITMORTEM_PIP_SOURCE:-git+https://github.com/lekhanpro/gitmortem.git}"

find_python() {
  local candidate
  for candidate in python3 python; do
    if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
      echo "$candidate"
      return 0
    fi
  done
  return 1
}

main() {
  if command -v pipx >/dev/null 2>&1; then
    pipx install --force "$SOURCE"
    echo "gitmortem installed with pipx."
  elif command -v uv >/dev/null 2>&1; then
    uv tool install --force "$SOURCE"
    echo "gitmortem installed with uv."
  else
    if ! PYTHON_BIN="$(find_python)"; then
      echo "gitmortem install failed: Python 3.10+ is required." >&2
      exit 1
    fi
    if ! "$PYTHON_BIN" -m pip install --user --upgrade "$SOURCE"; then
      echo "gitmortem install failed. If your system Python is externally managed," >&2
      echo "install pipx or uv with your package manager and run this script again." >&2
      exit 1
    fi
    echo "gitmortem installed with pip to the user site."
  fi

  cat <<'EOF'

Next steps:
  gitmortem HEAD~1
  gitmortem HEAD~1 --no-llm

If your shell cannot find `gitmortem`, add ~/.local/bin to PATH.
EOF
}

main "$@"

