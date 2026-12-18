#!/usr/bin/env bash
# Shared /proc/swaps parsing for Ubuntu releases with differing swapon options.
set -Eeuo pipefail

swap_path_is_active() {
  local requested_path="${1:-}"
  local swaps_file="${2:-/proc/swaps}"

  [[ -n "$requested_path" && -r "$swaps_file" ]] || return 2
  awk -v path="$requested_path" \
    'NR > 1 && $1 == path { found = 1 } END { exit(found ? 0 : 1) }' \
    "$swaps_file"
}
