#!/usr/bin/env bash
# Open the local AI assistant from the Settings Hub.
set -euo pipefail
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
exec "$here/../../../tools/assistant" "$@"
