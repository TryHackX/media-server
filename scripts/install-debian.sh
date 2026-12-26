#!/usr/bin/env bash
# A working copy on Debian: the Python environment and a private configuration in this folder, on your own account.
# The server itself (/opt, systemd, `current`) is made by scripts/release-debian.sh, see docs/INSTALL-DEBIAN.md.
set -euo pipefail

if [[ "${EUID}" -eq 0 ]]; then
  echo "Uruchom ten skrypt jako zwykły użytkownik; kroki systemowe są opisane w docs/INSTALL-DEBIAN.md." >&2
  exit 1
fi

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
python3 scripts/install.py "$@"

echo "Część aplikacyjna gotowa. Nie zmieniono Apache ani systemd."
echo "Wydanie produkcyjne: sudo scripts/release-debian.sh --build-frontend --migrate"
