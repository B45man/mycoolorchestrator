#!/usr/bin/env bash
set -euo pipefail

if ! command -v uv >/dev/null 2>&1; then
    echo "uv is required (Spec Kit needs it too): https://docs.astral.sh/uv/getting-started/installation/" >&2
    exit 1
fi

exec uv run --no-project --quiet python "$(dirname "$(readlink -f "$0")")/install.py" "$@"
