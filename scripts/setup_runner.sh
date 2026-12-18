#!/usr/bin/env bash
# Minimize a GitHub-hosted runner without removing Android build requirements.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/swap_utils.sh
source "${SCRIPT_DIR}/swap_utils.sh"
# shellcheck source=scripts/runner_cleanup_utils.sh
source "${SCRIPT_DIR}/runner_cleanup_utils.sh"

export TZ='Asia/Dhaka'
export LANG='C.UTF-8'
export LC_ALL='C.UTF-8'

readonly SWAP_SIZE_GIB=30
readonly SWAP_MIN_FREE_GIB=$((SWAP_SIZE_GIB + 1))
readonly BYTES_PER_GIB=$((1024 * 1024 * 1024))
readonly SWAP_MIN_FREE_BYTES=$((SWAP_MIN_FREE_GIB * BYTES_PER_GIB))

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S UTC%:z (Asia/Dhaka)')" "$*"
}

section() {
  printf '\n\n========== %s ==========\n' "$*"
}

fail() {
  log "ERROR: $*" >&2
  exit 1
}

on_error() {
  local status=$?
  local command="${BASH_COMMAND:-unknown command}"
  trap - ERR
  log "ERROR: setup command failed (exit=${status}): ${command}" >&2 || true
  df -hT >&2 || true
  if [[ -r /proc/swaps ]]; then
    printf '\nActive swap state from /proc/swaps:\n' >&2
    cat /proc/swaps >&2 || true
  fi
  exit "$status"
}
trap on_error ERR

run_sudo() {
  if [[ "$EUID" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

remove_payload() {
  local path="$1"
  local reported_size='size unavailable'

  [[ -e "$path" || -L "$path" ]] || return 0
  if mountpoint -q "$path" 2>/dev/null; then
    log "NOTICE: skipping mounted cleanup target: ${path}."
    return 0
  fi
  if reported_size="$(run_sudo du -sh -- "$path" 2>/dev/null | awk 'NR == 1 { print $1 }')"; then
    reported_size="${reported_size:-size unavailable}"
  else
    reported_size='size unavailable'
  fi
  log "Removing unused runner payload: ${path} (${reported_size}; net space measured with df)."
  if ! run_sudo rm -rf -- "$path"; then
    log "NOTICE: unable to fully remove ${path}."
  elif [[ -e "$path" || -L "$path" ]]; then
    log "NOTICE: ${path} still exists after cleanup."
  else
    log "Removed unused runner payload: ${path}."
  fi
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Required command is unavailable: $1"
}

free_bytes() {
  local path="$1"
  df -B1 --output=avail -- "$path" 2>/dev/null \
    | awk 'NR == 2 && $1 ~ /^[0-9]+$/ { print $1; found = 1 } END { if (!found) exit 1 }'
}

free_gb() {
  local available_bytes
  available_bytes="$(free_bytes "$1")" || return 1
  printf '%s\n' "$((available_bytes / 1073741824))"
}

storage_audit() {
  df -hT 2>/dev/null || df -h
}

section 'Runner preflight and storage baseline'
[[ "${GITHUB_ACTIONS:-}" == 'true' && "${RUNNER_ENVIRONMENT:-}" == 'github-hosted' ]] \
  || fail 'Refusing destructive cleanup outside a GitHub-hosted Actions runner.'
log "Runner image: ${RUNNER_OS:-unknown} / ${ImageOS:-unknown} (${ImageVersion:-unknown})"
log "Timezone: ${TZ}"
for command in apt-get awk df dpkg-query du find git curl wget xargs node python3 java javac swapon swapoff mkswap stat mountpoint; do
  require_command "$command"
done
if [[ "$EUID" -ne 0 ]]; then
  require_command sudo
  sudo -n true 2>/dev/null || fail 'Passwordless sudo is required on the hosted runner.'
fi
[[ -x /usr/bin/python3 ]] || fail 'Ubuntu system Python 3 is required at /usr/bin/python3.'
/usr/bin/python3 -c 'import sys; print("System Python:", sys.version.split()[0])'
require_command gh
log "Git: $(git --version)"
log "JDK: $(javac -version 2>&1)"
log "GitHub CLI: $(gh --version | head -n 1)"
ROOT_FREE_BEFORE_CLEANUP_GB="$(free_gb /)"
log "Root filesystem free before cleanup: ${ROOT_FREE_BEFORE_CLEANUP_GB} GiB."
storage_audit

section 'Disable and remove the pre-existing runner swapfile'
OLD_SWAP_FILE='/swapfile'
ROOT_FREE_BEFORE_OLD_SWAP_GB="$(free_gb /)"
OLD_SWAP_STATUS=0
swap_path_is_active "$OLD_SWAP_FILE" || OLD_SWAP_STATUS=$?
if ((OLD_SWAP_STATUS > 1)); then
  fail "Could not inspect active swap state in /proc/swaps (status ${OLD_SWAP_STATUS})."
fi

if [[ -L "$OLD_SWAP_FILE" ]]; then
  fail "Refusing to alter unexpected symlink at ${OLD_SWAP_FILE}."
fi
if [[ -e "$OLD_SWAP_FILE" && ! -f "$OLD_SWAP_FILE" ]]; then
  fail "Refusing to remove non-regular runner swap path: ${OLD_SWAP_FILE}."
fi
if [[ -e "$OLD_SWAP_FILE" ]]; then
  OLD_SWAP_METADATA="$(run_sudo stat -c 'owner=%U:%G mode=%a size=%s bytes' "$OLD_SWAP_FILE")"
  log "Found ${OLD_SWAP_FILE} (${OLD_SWAP_METADATA})."
fi

if ((OLD_SWAP_STATUS == 0)); then
  # Disable active swap before unlinking, then verify /proc/swaps no longer lists it.
  log "${OLD_SWAP_FILE} is active; disabling it before removal."
  if ! run_sudo swapoff "$OLD_SWAP_FILE"; then
    log 'swapoff failed; leaving the runner swapfile intact and aborting setup.'
    free -h >&2 || true
    cat /proc/swaps >&2 || true
    fail "Could not safely disable ${OLD_SWAP_FILE}; no replacement swapfile was created."
  fi
  OLD_SWAP_STATUS=0
  swap_path_is_active "$OLD_SWAP_FILE" || OLD_SWAP_STATUS=$?
  ((OLD_SWAP_STATUS == 1)) \
    || fail "The kernel still reports ${OLD_SWAP_FILE} as active after swapoff."
elif ((OLD_SWAP_STATUS == 1)); then
  log "${OLD_SWAP_FILE} is not active; checking whether a stale file remains."
else
  fail "Unexpected active-swap inspection result for ${OLD_SWAP_FILE}."
fi

if [[ -e "$OLD_SWAP_FILE" ]]; then
  if ! run_sudo rm -f -- "$OLD_SWAP_FILE"; then
    log "Could not remove ${OLD_SWAP_FILE} after confirming it is inactive."
    run_sudo stat -c 'owner=%U:%G mode=%a size=%s bytes' "$OLD_SWAP_FILE" >&2 || true
    run_sudo lsattr -d "$OLD_SWAP_FILE" >&2 || true
    fail "Refusing to continue while the old swapfile remains at ${OLD_SWAP_FILE}."
  fi
fi
[[ ! -e "$OLD_SWAP_FILE" && ! -L "$OLD_SWAP_FILE" ]] \
  || fail "The old swapfile still exists after removal: ${OLD_SWAP_FILE}."
OLD_SWAP_STATUS=0
swap_path_is_active "$OLD_SWAP_FILE" || OLD_SWAP_STATUS=$?
((OLD_SWAP_STATUS == 1)) \
  || fail "The old swap path is still active or /proc/swaps could not be read."
ROOT_FREE_AFTER_OLD_SWAP_GB="$(free_gb /)"
OLD_SWAP_SPACE_DELTA_GB=$((ROOT_FREE_AFTER_OLD_SWAP_GB - ROOT_FREE_BEFORE_OLD_SWAP_GB))
log "Verified ${OLD_SWAP_FILE} is inactive and absent."
log "Root free space change after old-swap removal (measured with df): ${OLD_SWAP_SPACE_DELTA_GB} GiB."
cat /proc/swaps
storage_audit

section 'Stop unused container and database services'
# The recovery build needs no container or database services; stop them before reclaiming their data.
if command -v docker >/dev/null 2>&1; then
  docker ps --all --quiet 2>/dev/null \
    | xargs --no-run-if-empty docker rm --force >/dev/null 2>&1 || true
  docker system prune --all --force --volumes >/dev/null 2>&1 || true
fi
if command -v podman >/dev/null 2>&1; then
  podman ps --all --quiet 2>/dev/null \
    | xargs --no-run-if-empty podman rm --force >/dev/null 2>&1 || true
  podman system prune --all --force --volumes >/dev/null 2>&1 || true
fi
OPTIONAL_SERVICES=(
  docker.socket docker.service containerd.service podman.socket podman.service
  libvirtd.socket libvirtd.service postgresql.service mariadb.service mysql.service
  mysqld.service redis-server.service rabbitmq-server.service mongod.service
  apache2.service nginx.service snapd.socket snapd.service php8.1-fpm.service mono-xsp4.service
)
OPTIONAL_DATA_SERVICES=(
  docker.socket docker.service containerd.service podman.socket podman.service
  libvirtd.socket libvirtd.service postgresql.service mariadb.service mysql.service mysqld.service
  redis-server.service rabbitmq-server.service mongod.service snapd.socket snapd.service
)
OPTIONAL_DATA_SAFE=true
if command -v systemctl >/dev/null 2>&1 \
    && run_sudo systemctl show --property=Version --value >/dev/null 2>&1; then
  for service in "${OPTIONAL_SERVICES[@]}"; do
    run_sudo systemctl stop "$service" >/dev/null 2>&1 || true
  done
  for service in "${OPTIONAL_DATA_SERVICES[@]}"; do
    if run_sudo systemctl is-active --quiet "$service" >/dev/null 2>&1; then
      log "NOTICE: ${service} is still active; container/database state will be preserved."
      OPTIONAL_DATA_SAFE=false
    fi
  done
else
  log 'NOTICE: systemd cannot be queried; container/database state will be preserved.'
  OPTIONAL_DATA_SAFE=false
fi
if [[ "$OPTIONAL_DATA_SAFE" == true ]]; then
  for path in \
    /var/lib/docker /var/lib/containerd /var/lib/containers /var/lib/libvirt \
    /var/lib/postgresql /var/lib/mysql /var/lib/redis /var/lib/rabbitmq \
    /var/lib/mongodb /var/lib/snapd /var/cache/snapd; do
    remove_payload "$path"
  done
fi

section 'Remove SDKs and toolchains outside the build allowlist'
# Keep Actions runtimes and install only the Android host tools required below.
shopt -s nullglob
UNUSED_PATHS=(
  /usr/local/lib/android
  /usr/lib/android-sdk
  /usr/share/android-sdk
  /usr/lib/chromium
  /usr/lib/chromium-browser
  /opt/android
  /opt/android-sdk
  /usr/local/android-sdk
  /opt/ghc
  /usr/local/.ghcup
  /usr/share/swift
  /usr/local/swift
  /usr/local/share/boost
  /usr/local/share/chromium
  /usr/local/share/powershell
  /usr/share/powershell
  /usr/local/aws-cli
  /usr/local/aws-sam-cli
  /usr/local/google-cloud-sdk
  /opt/az
  /usr/share/az_*
  /opt/microsoft
  /opt/R
  /usr/lib/R
  /usr/local/graalvm
  /usr/local/julia*
  /usr/lib/mono
  /usr/share/mono
  /opt/google/chrome
  /opt/microsoft/msedge
  /usr/local/share/vcpkg
  /opt/vcpkg
  /usr/local/go
  /usr/local/share/go
  /usr/local/lib/go
  /usr/local/lib/ghc
  /usr/local/lib/rustlib
  /usr/local/cargo
  /usr/local/rustup
  /usr/local/share/cargo
  /usr/share/rust
  /usr/share/gocode
  /opt/gradle
  /usr/local/gradle
  /usr/share/gradle
  /opt/maven
  /usr/local/apache-maven
  /usr/share/maven
  /opt/ant
  /opt/terraform
  /usr/lib/go-[0-9]*
  /usr/share/dotnet
  /usr/lib/dotnet
  /opt/dotnet
  /usr/local/share/dotnet
  /usr/share/texlive
  /usr/lib/libreoffice
  /usr/share/codeql
)
for path in "${UNUSED_PATHS[@]}"; do
  remove_payload "$path"
done
shopt -u nullglob

HOSTED_TOOLCACHE_DIR='/opt/hostedtoolcache'
if [[ -d "$HOSTED_TOOLCACHE_DIR" ]]; then
  section 'Trim optional hosted toolcache entries'
  shopt -s nullglob
  for path in "${HOSTED_TOOLCACHE_DIR}"/*; do
    [[ -e "$path" || -L "$path" ]] || continue
    tool_name="${path##*/}"
    if is_core_toolcache_entry "$tool_name"; then
      log "Preserving Actions/build runtime toolcache: ${path}"
    else
      remove_payload "$path"
    fi
  done
  shopt -u nullglob
fi

# Purge only classified packages; never use apt autoremove on runner-managed dependencies.
PURGE_PRESENT=()
collect_optional_packages PURGE_PRESENT \
  || fail 'Could not safely enumerate optional runner packages for cleanup.'
if ((${#PURGE_PRESENT[@]})); then
  log "Purging optional runner packages: ${PURGE_PRESENT[*]}"
  run_sudo env DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq "${PURGE_PRESENT[@]}" \
    || log 'NOTICE: apt could not purge every optional runner package.'
fi
run_sudo apt-get clean >/dev/null 2>&1 || true

# Clear package caches, docs, translations, and user caches without broad globs.
for directory in \
  /var/lib/apt/lists /var/cache/apt/archives /usr/share/doc \
  /usr/share/man /usr/share/info /usr/share/locale /var/crash; do
  if [[ -d "$directory" ]]; then
    run_sudo find "$directory" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + 2>/dev/null || true
  fi
done
USER_UNUSED_PATHS=(
  "${HOME}/.cache" "${HOME}/.npm" "${HOME}/.gradle" "${HOME}/.m2"
  "${HOME}/.cargo" "${HOME}/.rustup" "${HOME}/.gem" "${HOME}/.bundle"
  "${HOME}/.rbenv" "${HOME}/.ghcup" "${HOME}/.conda" "${HOME}/.julia"
  "${HOME}/.local/share/powershell" "${HOME}/go" "${HOME}/.go"
)
for path in "${USER_UNUSED_PATHS[@]}"; do
  remove_payload "$path"
done

section 'Storage after runner cleanup'
storage_audit
ROOT_FREE_AFTER_CLEANUP_GB="$(free_gb /)"
CLEANUP_SPACE_DELTA_GB=$((ROOT_FREE_AFTER_CLEANUP_GB - ROOT_FREE_BEFORE_CLEANUP_GB))
log "Root filesystem free after cleanup: ${ROOT_FREE_AFTER_CLEANUP_GB} GiB."
log "Measured root free-space change across cleanup: ${CLEANUP_SPACE_DELTA_GB} GiB."

section 'Install the minimal Android / OrangeFox host dependencies'
run_sudo apt-get update -qq
run_sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  "${ANDROID_REQUIRED_PACKAGES[@]}"

for package in "${ANDROID_OPTIONAL_PACKAGES[@]}"; do
  if ! run_sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      "$package" >/dev/null 2>&1; then
    log "NOTICE: optional host package ${package} is unavailable on this Ubuntu image."
  fi
done
run_sudo apt-get clean >/dev/null 2>&1 || true
if [[ -d /var/lib/apt/lists ]]; then
  run_sudo find /var/lib/apt/lists -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + 2>/dev/null || true
fi

section 'Storage after installing host dependencies'
storage_audit

section 'Install and verify the Gerrit repo launcher'
REPO_LAUNCHER_DIR="${HOME}/.local/share/repo-launcher"
rm -rf -- "$REPO_LAUNCHER_DIR"
mkdir -p "$(dirname "$REPO_LAUNCHER_DIR")"
REPO_INSTALLED=false
for attempt in 1 2 3; do
  log "Cloning repo launcher branch stable (attempt ${attempt}/3)."
  if git clone --depth=1 --single-branch --branch stable \
      https://github.com/GerritCodeReview/git-repo.git "$REPO_LAUNCHER_DIR"; then
    run_sudo install -m 0755 "$REPO_LAUNCHER_DIR/repo" /usr/local/bin/repo
    REPO_INSTALLED=true
    break
  fi
  rm -rf -- "$REPO_LAUNCHER_DIR"
  if ((attempt < 3)); then
    sleep "$((attempt * 10))"
  fi
done
[[ "$REPO_INSTALLED" == true ]] || fail 'Could not install the repo launcher after three attempts.'
require_command repo
repo --version
log "repo launcher commit: $(git -C "$REPO_LAUNCHER_DIR" rev-parse --short=12 HEAD)"

section 'Configure Asia/Dhaka timezone and UTF-8 locale'
[[ -f /usr/share/zoneinfo/Asia/Dhaka ]] || fail 'Asia/Dhaka timezone data is unavailable.'
run_sudo ln -snf /usr/share/zoneinfo/Asia/Dhaka /etc/localtime
printf '%s\n' 'Asia/Dhaka' | run_sudo tee /etc/timezone >/dev/null
export TZ='Asia/Dhaka'
/usr/bin/python3 - <<'PY'
from datetime import datetime
from zoneinfo import ZoneInfo
print("Python timezone:", datetime.now(ZoneInfo("Asia/Dhaka")).isoformat(timespec="seconds"), "(Asia/Dhaka)")
PY

section "Select the build filesystem and allocate the required ${SWAP_SIZE_GIB} GiB swapfile"
ROOT_SOURCE="$(df --output=source / | tail -n 1 | xargs)"
ROOT_FREE_GB="$(free_gb /)"
ROOT_FREE_GB="${ROOT_FREE_GB:-0}"
MNT_SOURCE=''
MNT_FREE_GB=0
MNT_SEPARATE=false
if [[ -d /mnt ]] && mountpoint -q /mnt 2>/dev/null; then
  MNT_SOURCE="$(df --output=source /mnt | tail -n 1 | xargs)"
  MNT_FREE_GB="$(free_gb /mnt)"
  MNT_FREE_GB="${MNT_FREE_GB:-0}"
  if [[ "$MNT_SOURCE" != "$ROOT_SOURCE" ]]; then
    MNT_SEPARATE=true
  fi
fi

RUNNER_TEMP_DIR="${RUNNER_TEMP:-${HOME}/runner-temp}"
while [[ "$RUNNER_TEMP_DIR" != '/' && "$RUNNER_TEMP_DIR" == */ ]]; do
  RUNNER_TEMP_DIR="${RUNNER_TEMP_DIR%/}"
done
BUILD_ROOT="${RUNNER_TEMP_DIR}/orangefox"
if [[ "$MNT_SEPARATE" == true ]] && ((MNT_FREE_GB > ROOT_FREE_GB)); then
  BUILD_ROOT='/mnt/orangefox'
fi
OUT_DIR="${BUILD_ROOT}/out"
# Android's build sandbox allows writes under OUT_DIR; keep ccache there.
CCACHE_DIR="${OUT_DIR}/ccache/miatoll-fox_16.0"

# Keep build output and swap on separate filesystems when /mnt has enough space.
case "$RUNNER_TEMP_DIR" in
  /*) ;;
  *) fail "RUNNER_TEMP must be an absolute path, got: ${RUNNER_TEMP_DIR}" ;;
esac
[[ "$RUNNER_TEMP_DIR" != '/' && "$RUNNER_TEMP_DIR" != "$HOME" ]] \
  || fail "Refusing an unsafe runner temporary directory: ${RUNNER_TEMP_DIR}"
if [[ -n "${GITHUB_WORKSPACE:-}" && "$RUNNER_TEMP_DIR" == "$GITHUB_WORKSPACE" ]]; then
  fail 'RUNNER_TEMP must not be the checked-out workspace.'
fi
SWAP_PARENT="$RUNNER_TEMP_DIR"
if [[ "$MNT_SEPARATE" == true ]]; then
  if [[ "$BUILD_ROOT" == /mnt/* ]]; then
    # Prefer the root filesystem for swap when /mnt holds source and output.
    if ((ROOT_FREE_GB < SWAP_MIN_FREE_GIB)); then
      SWAP_PARENT='/mnt'
    fi
  elif ((MNT_FREE_GB >= SWAP_MIN_FREE_GIB)); then
    # Keep the required swap allocation off the root filesystem holding the build.
    SWAP_PARENT='/mnt'
  fi
fi
run_sudo mkdir -p "$BUILD_ROOT" "$OUT_DIR" "$CCACHE_DIR" "$SWAP_PARENT"
run_sudo chown "$(id -u):$(id -g)" "$BUILD_ROOT" "$OUT_DIR" "$CCACHE_DIR"
SWAP_PARENT_FREE_BYTES="$(free_bytes "$SWAP_PARENT")" \
  || fail "Could not measure available bytes on the swap filesystem: ${SWAP_PARENT}."
SWAP_PARENT_FREE_GB=$((SWAP_PARENT_FREE_BYTES / BYTES_PER_GIB))
((SWAP_PARENT_FREE_BYTES >= SWAP_MIN_FREE_BYTES)) \
  || fail "Cannot allocate the mandatory ${SWAP_SIZE_GIB} GiB swapfile: ${SWAP_PARENT} has ${SWAP_PARENT_FREE_BYTES} bytes free; at least ${SWAP_MIN_FREE_BYTES} bytes are required."
BUILD_FS_SOURCE="$(df --output=source "$BUILD_ROOT" | tail -n 1 | xargs)"
SWAP_FS_SOURCE="$(df --output=source "$SWAP_PARENT" | tail -n 1 | xargs)"
if [[ "$BUILD_FS_SOURCE" == "$SWAP_FS_SOURCE" ]]; then
  log "NOTICE: the required swap and build tree share filesystem ${BUILD_FS_SOURCE}."
else
  log "Swap is isolated from the build filesystem (${SWAP_FS_SOURCE} vs ${BUILD_FS_SOURCE})."
fi

SWAP_RUN_ID="${GITHUB_RUN_ID:-local}"
SWAP_RUN_ATTEMPT="${GITHUB_RUN_ATTEMPT:-1}"
[[ "$SWAP_RUN_ID" =~ ^[A-Za-z0-9_-]+$ ]] || SWAP_RUN_ID='local'
[[ "$SWAP_RUN_ATTEMPT" =~ ^[0-9]+$ ]] || SWAP_RUN_ATTEMPT='1'
SWAP_FILE="${SWAP_PARENT}/orangefox-swap-${SWAP_RUN_ID}-${SWAP_RUN_ATTEMPT}-${BASHPID}.swap"
[[ ! -e "$SWAP_FILE" && ! -L "$SWAP_FILE" ]] \
  || fail "Refusing to overwrite an existing swap path: ${SWAP_FILE}"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  printf 'swap_file=%s\n' "$SWAP_FILE" >> "$GITHUB_OUTPUT"
fi

log "Build root: ${BUILD_ROOT} (${ROOT_FREE_GB} GiB free on /, ${MNT_FREE_GB} GiB on /mnt)."
log "Writable Android output directory: ${OUT_DIR}"
log "Ccache directory inside OUT_DIR: ${CCACHE_DIR}"
log "Additional swap path: ${SWAP_FILE} (${SWAP_PARENT_FREE_GB} GiB free before allocation)."

# Set restrictive permissions before allocating or activating swap space.
run_sudo install -m 0600 /dev/null "$SWAP_FILE"
if ! run_sudo fallocate -l "${SWAP_SIZE_GIB}G" "$SWAP_FILE" 2>/dev/null; then
  log 'fallocate failed or is unsupported; allocating the swapfile with dd.'
  run_sudo truncate -s 0 "$SWAP_FILE"
  run_sudo dd if=/dev/zero of="$SWAP_FILE" bs=1M count="$((SWAP_SIZE_GIB * 1024))" status=progress conv=fsync
fi
run_sudo chmod 600 "$SWAP_FILE"
run_sudo mkswap -f "$SWAP_FILE" >/dev/null
run_sudo swapon "$SWAP_FILE"
run_sudo sysctl -w vm.swappiness=10 >/dev/null
run_sudo sysctl -w vm.vfs_cache_pressure=50 >/dev/null

EXPECTED_SWAP_BYTES=$((SWAP_SIZE_GIB * 1024 * 1024 * 1024))
SWAP_BYTES="$(stat -c '%s' "$SWAP_FILE")"
((SWAP_BYTES >= EXPECTED_SWAP_BYTES)) \
  || fail "Swapfile is undersized: ${SWAP_BYTES} bytes; expected ${EXPECTED_SWAP_BYTES}."
SWAP_STATUS=0
swap_path_is_active "$SWAP_FILE" || SWAP_STATUS=$?
((SWAP_STATUS == 0)) \
  || fail "The required swapfile is not active (or /proc/swaps is unreadable): ${SWAP_FILE}."
[[ "$(cat /proc/sys/vm/swappiness)" == '10' ]] || fail 'vm.swappiness did not become 10.'
[[ "$(cat /proc/sys/vm/vfs_cache_pressure)" == '50' ]] || fail 'vm.vfs_cache_pressure did not become 50.'
SWAP_ACTIVE_KB="$(awk -v path="$SWAP_FILE" 'NR > 1 && $1 == path { print $3; exit }' /proc/swaps)"
EXPECTED_SWAP_KB=$((SWAP_SIZE_GIB * 1024 * 1024 * 95 / 100))
if [[ -z "$SWAP_ACTIVE_KB" ]] || ((SWAP_ACTIVE_KB < EXPECTED_SWAP_KB)); then
  fail "Active swap is below 95% of ${SWAP_SIZE_GIB} GiB (reported ${SWAP_ACTIVE_KB:-0} KiB)."
fi

if [[ -n "${GITHUB_ENV:-}" ]]; then
  {
    echo 'TZ=Asia/Dhaka'
    echo 'LANG=C.UTF-8'
    echo 'LC_ALL=C.UTF-8'
    echo "BUILD_ROOT=${BUILD_ROOT}"
    echo "CCACHE_DIR=${CCACHE_DIR}"
    echo "SWAP_FILE=${SWAP_FILE}"
  } >> "$GITHUB_ENV"
fi
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "build_root=${BUILD_ROOT}"
    echo "ccache_dir=${CCACHE_DIR}"
    echo "swap_gib=${SWAP_SIZE_GIB}"
  } >> "$GITHUB_OUTPUT"
fi

section 'Final storage, swap, and memory audit'
storage_audit
printf '\nActive swap from /proc/swaps:\n'
cat /proc/swaps
printf '\nMemory:\n'
free -h
log "vm.swappiness=$(cat /proc/sys/vm/swappiness); vm.vfs_cache_pressure=$(cat /proc/sys/vm/vfs_cache_pressure)"
ROOT_FREE_AFTER_SWAP_GB="$(free_gb /)"
BUILD_FREE_AFTER_GB="$(free_gb "$BUILD_ROOT")"
BUILD_FREE_AFTER_GB="${BUILD_FREE_AFTER_GB:-0}"
log "Root filesystem free after mandatory swap allocation: ${ROOT_FREE_AFTER_SWAP_GB} GiB."
log "Build filesystem free after mandatory swap allocation: ${BUILD_FREE_AFTER_GB} GiB."
if ((BUILD_FREE_AFTER_GB < 71)); then
  log "WARNING: ${BUILD_FREE_AFTER_GB} GiB remains on the build filesystem; a full fox_16.0 sync and output can require approximately 65–71 GiB."
else
  log "Build filesystem headroom: ${BUILD_FREE_AFTER_GB} GiB."
fi

section 'Verify build and release tools survived setup'
for command in git curl wget node python3 repo ccache gh java javac gcc g++ make lz4 xmllint; do
  require_command "$command"
done
[[ -x /usr/bin/python3 ]] || fail 'System Python 3 is no longer available.'
log 'Minimal runner setup completed successfully.'
