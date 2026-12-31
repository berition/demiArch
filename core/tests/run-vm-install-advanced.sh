#!/usr/bin/env bash
# Run the Advanced installer tests in QEMU. See core/tests/vm-advanced/README.md.
set -euo pipefail

if ! command -v python3 >/dev/null 2>&1; then
  echo "FAIL python3 is missing" >&2
  exit 1
fi
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B "$here/vm-advanced/driver.py" "$@"
