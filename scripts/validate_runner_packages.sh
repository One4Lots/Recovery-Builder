#!/usr/bin/env bash
# Check Android package resolution on hosted Ubuntu without installing packages.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/runner_cleanup_utils.sh
source "${SCRIPT_DIR}/runner_cleanup_utils.sh"

fail() {
  printf '::error::%s\n' "$*" >&2
  exit 1
}

run_privileged() {
  if [[ "$EUID" -eq 0 ]]; then
    "$@"
  else
    sudo -n "$@"
  fi
}

if [[ "${GITHUB_ACTIONS:-}" != 'true' ]]; then
  fail 'This package-compatibility probe is intended for GitHub Actions runners.'
fi
if [[ "$EUID" -ne 0 ]]; then
  command -v sudo >/dev/null 2>&1 || fail 'sudo is required to refresh APT package indexes.'
  sudo -n true 2>/dev/null || fail 'Passwordless sudo is required on GitHub-hosted runners.'
fi

printf 'Runner label: %s\n' "${RUNNER_OS_INPUT:-${ImageOS:-unknown}}"
printf 'Actual image: %s %s (%s)\n' \
  "${ImageOS:-unknown}" "${ImageVersion:-unknown}" "${RUNNER_ARCH:-unknown}"
printf 'Required package count: %s\n' "${#ANDROID_REQUIRED_PACKAGES[@]}"

# Reject duplicates and malformed names before resolving the shared package list.
declare -A seen_packages=()
for package in "${ANDROID_REQUIRED_PACKAGES[@]}"; do
  [[ "$package" =~ ^[a-z0-9][a-z0-9+.-]*$ ]] \
    || fail "Invalid required Debian package name: ${package}"
  [[ -z "${seen_packages[$package]:-}" ]] \
    || fail "Duplicate required Debian package: ${package}"
  seen_packages[$package]=1
done

run_privileged apt-get update -qq
printf '\nSimulating the full required host-package transaction (no packages will be installed).\n'
run_privileged apt-get install --simulate --yes --no-install-recommends \
  "${ANDROID_REQUIRED_PACKAGES[@]}"
printf '\n::notice::Required Android/OrangeFox packages resolve on %s.\n' "${ImageOS:-the current runner image}"

if [[ "${EXECUTION_MODE:-full_build}" == 'package_preflight' ]]; then
  printf 'Package-preflight-only mode requested; skipping destructive runner setup.\n'
  exit 0
fi
