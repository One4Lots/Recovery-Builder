#!/usr/bin/env bash
# Build the official local Telegram Bot API server for >50 MiB ZIP delivery.
set -Eeuo pipefail

readonly TELEGRAM_BOT_API_COMMIT='5df614c91dab8662cfbb24a501ec89949fdcfebb'
RUNNER_TEMP_DIR="${RUNNER_TEMP:-}"
[[ -n "$RUNNER_TEMP_DIR" && -d "$RUNNER_TEMP_DIR" ]] \
  || { echo '::error::RUNNER_TEMP must point to an existing hosted-runner directory.' >&2; exit 1; }
[[ "${GITHUB_ACTIONS:-}" == 'true' ]] \
  || { echo '::error::This helper only runs on a GitHub-hosted Actions runner.' >&2; exit 1; }

SOURCE_DIR="${RUNNER_TEMP_DIR}/telegram-bot-api-source"
BUILD_DIR="${RUNNER_TEMP_DIR}/telegram-bot-api-build"
INSTALL_DIR="${RUNNER_TEMP_DIR}/telegram-bot-api-install"
for path in "$SOURCE_DIR" "$BUILD_DIR" "$INSTALL_DIR"; do
  case "$path" in
    "$RUNNER_TEMP_DIR"/*) ;;
    *) echo '::error::Refusing to build outside RUNNER_TEMP.' >&2; exit 1 ;;
  esac
done

run_privileged() {
  if [[ "$EUID" -eq 0 ]]; then
    "$@"
  else
    sudo -n "$@"
  fi
}

command -v git >/dev/null 2>&1 \
  || { echo '::error::Git is required to fetch the official Telegram Bot API source.' >&2; exit 1; }

run_privileged apt-get update -qq
run_privileged env DEBIAN_FRONTEND=noninteractive apt-get install --yes --no-install-recommends \
  build-essential cmake gperf libssl-dev zlib1g-dev
command -v cmake >/dev/null 2>&1 \
  || { echo '::error::CMake was not installed for the Telegram Bot API build.' >&2; exit 1; }

rm -rf -- "$SOURCE_DIR" "$BUILD_DIR" "$INSTALL_DIR"
mkdir -p "$SOURCE_DIR" "$BUILD_DIR" "$INSTALL_DIR"
git -C "$SOURCE_DIR" init --quiet
git -C "$SOURCE_DIR" remote add origin https://github.com/tdlib/telegram-bot-api.git
git -C "$SOURCE_DIR" fetch --quiet --depth=1 origin "$TELEGRAM_BOT_API_COMMIT"
git -C "$SOURCE_DIR" checkout --quiet --detach FETCH_HEAD
actual_commit="$(git -C "$SOURCE_DIR" rev-parse HEAD)"
[[ "$actual_commit" == "$TELEGRAM_BOT_API_COMMIT" ]] \
  || { echo '::error::Telegram Bot API source did not match the pinned commit.' >&2; exit 1; }
git -C "$SOURCE_DIR" submodule update --init --depth=1 --quiet

cmake -S "$SOURCE_DIR" -B "$BUILD_DIR" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$INSTALL_DIR"
cmake --build "$BUILD_DIR" --target telegram-bot-api \
  --parallel "${TELEGRAM_API_BUILD_JOBS:-2}"
cmake --install "$BUILD_DIR" --prefix "$INSTALL_DIR"
[[ -x "$INSTALL_DIR/bin/telegram-bot-api" ]] \
  || { echo '::error::The official Telegram Bot API server did not install.' >&2; exit 1; }

printf 'Official Telegram Bot API server built from pinned commit %s.\n' "$actual_commit"
