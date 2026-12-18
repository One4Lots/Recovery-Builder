#!/usr/bin/env bash
# Run the repository's offline correctness, style, and Python security checks.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPOSITORY_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
cd "$REPOSITORY_ROOT"

for script in scripts/*.sh; do
  bash -n "$script"
done
shellcheck --external-sources --severity=style scripts/*.sh

python3 -B -m unittest discover -s tests -v
ruff check scripts tests
ruff format --check scripts tests
mypy scripts
bandit -r scripts -ll -ii
