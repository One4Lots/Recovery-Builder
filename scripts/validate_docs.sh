#!/usr/bin/env bash
# Check human-facing Markdown and workflow YAML formatting with pinned tools.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPOSITORY_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
cd "$REPOSITORY_ROOT"

npx --yes prettier@3.10.3 --check README.md .github/workflows/build-orangefox.yml
npx --yes markdownlint-cli2@0.25.0 README.md
npx --yes @kjanat/actionlint@1.17.1 .github/workflows/build-orangefox.yml
