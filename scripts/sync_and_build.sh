#!/usr/bin/env bash
# Sync OrangeFox and build the miatoll recovery target.
set -Eeuo pipefail

export TZ='Asia/Dhaka'
export LANG="${LANG:-C.UTF-8}"
export LC_ALL="${LC_ALL:-C.UTF-8}"

log() {
  local line
  line="[$(date '+%Y-%m-%d %H:%M:%S UTC%:z (Asia/Dhaka)')] $*"
  printf '%s\n' "$line" | tee -a "${BUILD_LOG}"
}

fail() {
  log "ERROR: $*" >&2
  exit 1
}

on_error() {
  local status=$?
  local line="${BASH_LINENO[0]:-unknown}"
  local command="${BASH_COMMAND:-unknown command}"
  trap - ERR
  printf '\n[%s] ERROR: command failed (exit=%s, line=%s): %s\n' \
    "$(date '+%Y-%m-%d %H:%M:%S UTC%:z (Asia/Dhaka)')" "$status" "$line" "$command" \
    | tee -a "${BUILD_LOG}" >&2 || true
  if [[ -s "${BUILD_LOG}" ]]; then
    printf '\n========== Last 100 build-log lines ==========\n' >&2
    tail -n 100 "${BUILD_LOG}" >&2 || true
  fi
  exit "$status"
}

# Tee command output while preserving the command's exit status.
run_logged() {
  local status
  set +e
  "$@" 2>&1 | tee -a "${BUILD_LOG}"
  status="${PIPESTATUS[0]}"
  set -e
  return "$status"
}

write_output() {
  local key="$1"
  local value="$2"
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    [[ "$value" != *$'\n'* && "$value" != *$'\r'* ]] \
      || fail "Refusing a multiline GitHub output value for ${key}."
    printf '%s=%s\n' "$key" "$value" >> "$GITHUB_OUTPUT"
  fi
}

validate_branch() {
  local label="$1"
  local branch="$2"
  ((${#branch} <= 128)) || fail "${label} is longer than 128 characters."
  [[ "$branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] \
    || fail "${label} contains unsupported characters: ${branch}"
  [[ "$branch" != *'..'* ]] || fail "${label} must not contain '..': ${branch}"
  git check-ref-format --branch "$branch" >/dev/null 2>&1 \
    || fail "${label} is not a valid Git branch name: ${branch}"
}

safe_component() {
  /usr/bin/python3 - "$1" <<'PY'
import re
import sys
value = re.sub(r"[^A-Za-z0-9._-]+", "-", sys.argv[1])
value = re.sub(r"\.{2,}", "-", value).strip("-._")
print(value[:64])
PY
}

format_duration() {
  local seconds="$1"
  local hours minutes remainder
  hours=$((seconds / 3600))
  minutes=$(((seconds % 3600) / 60))
  remainder=$((seconds % 60))
  if ((hours > 0)); then
    printf '%dh %02dm %02ds' "$hours" "$minutes" "$remainder"
  elif ((minutes > 0)); then
    printf '%dm %02ds' "$minutes" "$remainder"
  else
    printf '%ds' "$remainder"
  fi
}

# GitHub Actions supplies these values as environment variables. Defaults also
# keep the script usable for a manually prepared local OrangeFox workspace.
WORKSPACE="${GITHUB_WORKSPACE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
BUILD_ROOT="${BUILD_ROOT:-${RUNNER_TEMP:-${WORKSPACE}/.runner-temp}/orangefox}"
SRC_DIR="${BUILD_ROOT}/src"
OUT_DIR="${BUILD_ROOT}/out"
TMP_DIR="${BUILD_ROOT}/tmp"
ARTIFACT_DIR="${WORKSPACE}/artifacts"
BUILD_LOG="${WORKSPACE}/build.log"
DEVICE_CODENAME="${DEVICE_CODENAME:-miatoll}"
DEVICE_TREE_REPO="${DEVICE_TREE_REPO:-https://github.com/One4Lots/device_xiaomi_miatoll.git}"
DEVICE_TREE_BRANCH="${DEVICE_TREE_BRANCH:-fox_16.0}"
MANIFEST_URL="${MANIFEST_URL:-https://gitlab.com/OrangeFox/Manifest.git}"
SYNC_BRANCH="${SYNC_BRANCH:-fox_16.0}"
ANDROID_VARIANT="${ANDROID_VARIANT:-eng}"
FOX_BUILD_TYPE_INPUT="${FOX_BUILD_TYPE_INPUT:-${FOX_BUILD_TYPE:-unofficial}}"
case "${FOX_BUILD_TYPE_INPUT,,}" in
  stable) EXPECTED_FOX_BUILD_TYPE='Stable' ;;
  beta) EXPECTED_FOX_BUILD_TYPE='Beta' ;;
  unofficial) EXPECTED_FOX_BUILD_TYPE='Unofficial' ;;
  *)
    printf '::error::Invalid OrangeFox build type: %s (choose stable, beta, or unofficial).\n' \
      "$FOX_BUILD_TYPE_INPUT" >&2
    exit 1
    ;;
esac
FOX_BUILD_TYPE="$EXPECTED_FOX_BUILD_TYPE"
FOX_VARIANT='FBEv2'
BUILD_TARGET="${BUILD_TARGET:-recoveryimage}"
CLEAN_BUILD="${CLEAN_BUILD:-false}"
CCACHE_DIR="${CCACHE_DIR:-${OUT_DIR}/ccache/miatoll-fox_16.0}"
CCACHE_MAXSIZE="${CCACHE_MAXSIZE:-10G}"
START_EPOCH="${BUILD_START_EPOCH:-$(date +%s)}"
ANDROID_RELEASE_CONFIG='bp2a'
TRIM_PROFILE='aggressive'
LUNCH_TARGET="twrp_miatoll-${ANDROID_RELEASE_CONFIG}-${ANDROID_VARIANT}"

mkdir -p "$ARTIFACT_DIR" "$(dirname "$BUILD_LOG")"
: > "$BUILD_LOG"
trap on_error ERR

if [[ "$DEVICE_CODENAME" != 'miatoll' ]]; then
  fail "This device tree and workflow are specific to miatoll, not ${DEVICE_CODENAME}."
fi
[[ "$ANDROID_VARIANT" =~ ^(eng|userdebug|user)$ ]] \
  || fail "Invalid Android lunch variant '${ANDROID_VARIANT}' (choose eng, userdebug, or user)."
if [[ "$ANDROID_VARIANT" == 'user' ]]; then
  SELINUX_RUNTIME_MODE='enforcing'
else
  SELINUX_RUNTIME_MODE='permissive'
fi
[[ "$BUILD_TARGET" == 'recoveryimage' ]] \
  || fail "This workflow intentionally builds recoveryimage for miatoll's dedicated recovery partition."
[[ "$CLEAN_BUILD" == 'true' || "$CLEAN_BUILD" == 'false' ]] \
  || fail "clean_build must be true or false, not '${CLEAN_BUILD}'."
validate_branch 'OrangeFox manifest branch' "$SYNC_BRANCH"
validate_branch 'miatoll device-tree branch' "$DEVICE_TREE_BRANCH"
[[ "$DEVICE_TREE_REPO" =~ ^https://[^[:space:]]+$ ]] \
  || fail 'DEVICE_TREE_REPO must be an https:// Git URL.'
[[ "$MANIFEST_URL" =~ ^https://[^[:space:]]+$ ]] \
  || fail 'MANIFEST_URL must be an https:// Git URL.'
[[ "$START_EPOCH" =~ ^[0-9]+$ ]] || START_EPOCH="$(date +%s)"

for command in git repo ccache sha256sum python3 tee; do
  command -v "$command" >/dev/null 2>&1 || fail "Required build command is missing: ${command}"
done

case "$BUILD_ROOT" in
  ''|/|"$HOME"|"$WORKSPACE") fail "Unsafe BUILD_ROOT: ${BUILD_ROOT}" ;;
esac
case "$CCACHE_DIR" in
  ''|/|"$HOME"|"$WORKSPACE"|"$BUILD_ROOT"|"$SRC_DIR"|"$OUT_DIR")
    fail "Unsafe CCACHE_DIR: ${CCACHE_DIR}" ;;
esac
case "$CCACHE_DIR" in
  "$OUT_DIR"/*) ;;
  *) fail "CCACHE_DIR must be below OUT_DIR so Android's read-only build sandbox can write cache entries: ${CCACHE_DIR}" ;;
esac

mkdir -p "$BUILD_ROOT" "$SRC_DIR" "$TMP_DIR" "$OUT_DIR" "$CCACHE_DIR"
if [[ "$CLEAN_BUILD" == 'true' ]]; then
  log 'clean_build=true: removing only out/ (including restored ccache); the shallow source tree is retained.'
  rm -rf -- "$OUT_DIR"
  mkdir -p "$OUT_DIR" "$CCACHE_DIR"
else
  mkdir -p "$OUT_DIR"
fi

export BUILD_ROOT SRC_DIR OUT_DIR TMP_DIR ARTIFACT_DIR BUILD_LOG
export DEVICE_CODENAME DEVICE_TREE_REPO DEVICE_TREE_BRANCH MANIFEST_URL SYNC_BRANCH
export ANDROID_VARIANT BUILD_TARGET CCACHE_DIR CCACHE_MAXSIZE TZ LANG LC_ALL
export FOX_BUILD_TYPE FOX_VARIANT
export TMPDIR="$TMP_DIR" TMP="$TMP_DIR" TEMP="$TMP_DIR"
export USE_CCACHE=1
CCACHE_EXEC="$(command -v ccache)"
export CCACHE_EXEC
export CCACHE_COMPRESS=true
export FOX_BUILD_DEVICE="$DEVICE_CODENAME"
export FOX_VARIANT='FBEv2'
# This is a dynamic A-only device with a dedicated recovery partition. Do not
# let an inherited CI variable make OrangeFox package an A/B boot-slot installer.
unset FOX_AB_DEVICE OF_AB_DEVICE FOX_VIRTUAL_AB_DEVICE OF_VIRTUAL_AB_DEVICE || true

log 'OrangeFox miatoll build configuration'
log "Manifest: ${MANIFEST_URL} (branch ${SYNC_BRANCH}; shallow project history)"
log "Manifest trim profile: ${TRIM_PROFILE} (required-project and removal checks enabled)"
log "Device tree: ${DEVICE_TREE_REPO} (branch ${DEVICE_TREE_BRANCH})"
log "Android lunch variant: ${ANDROID_VARIANT} (${LUNCH_TARGET})"
log "Recovery SELinux mode: ${SELINUX_RUNTIME_MODE} (build-time expectation; runtime requires device validation)"
log "OrangeFox build classification: ${FOX_BUILD_TYPE} (FOX_BUILD_TYPE)"
log "OrangeFox recovery variant: ${FOX_VARIANT}"
log "Targets: adbd recoveryimage (recoveryimage is the dedicated 128 MiB miatoll partition)"
log "Build root: ${BUILD_ROOT}; OUT_DIR=${OUT_DIR}; TZ=${TZ}"
log "ccache: ${CCACHE_DIR} (maximum ${CCACHE_MAXSIZE})"
log "Runner image: ${RUNNER_OS_INPUT:-unknown} → ${ImageOS:-unknown} ${ImageVersion:-unknown} (${RUNNER_ARCH:-unknown})"
log "Run: ${RUN_URL:-local build}"

section() {
  log "========== $* =========="
}

section 'Configure ccache'
ccache --set-config=compiler_check=content
ccache --set-config=compression=true
ccache --set-config=max_size="$CCACHE_MAXSIZE"
ccache -z
ccache -p | tee -a "$BUILD_LOG"

section 'Initialize the official OrangeFox manifest'
mkdir -p "$SRC_DIR"
cd "$SRC_DIR"
REPO_INIT_OK=false
for attempt in 1 2 3; do
  log "repo init attempt ${attempt}/3"
  if run_logged repo init --depth=1 --no-clone-bundle --repo-rev=stable \
      -u "$MANIFEST_URL" -b "$SYNC_BRANCH"; then
    REPO_INIT_OK=true
    break
  fi
  if ((attempt < 3)); then
    if ((attempt == 2)); then
      log 'Removing a partial .repo initialization before the final retry.'
      rm -rf "$SRC_DIR/.repo"
    fi
    sleep "$((attempt * 15))"
  fi
done
[[ "$REPO_INIT_OK" == true ]] || fail 'repo init failed after three attempts.'

section 'Apply the miatoll-safe aggressive local manifest'
TRIM_MANIFEST_PATH="$SRC_DIR/.repo/local_manifests/00-ci-trim.xml"
run_logged python3 -B "$WORKSPACE/scripts/prepare_minimal_manifest.py" \
  write "$TRIM_MANIFEST_PATH"
run_logged cat "$TRIM_MANIFEST_PATH"
TRIM_MANIFEST_SHA256="$(sha256sum "$TRIM_MANIFEST_PATH" | awk '{print $1}')"
cp -- "$TRIM_MANIFEST_PATH" "$ARTIFACT_DIR/ci-trim-manifest.xml"

section 'Shallow-sync the trimmed manifest with bounded retries'
CPU_COUNT="$(nproc --all)"
REPO_JOBS="${REPO_SYNC_JOBS:-$CPU_COUNT}"
if [[ ! "$REPO_JOBS" =~ ^[0-9]+$ ]] || ((REPO_JOBS == 0)); then
  fail "REPO_SYNC_JOBS must be a positive integer, not '${REPO_JOBS}'."
fi
((REPO_JOBS > 16)) && REPO_JOBS=16
log "repo sync concurrency: ${REPO_JOBS}"
SYNC_OK=false
for attempt in 1 2 3; do
  sync_args=(-j"$REPO_JOBS" -c --no-clone-bundle --no-tags --fail-fast)
  if ((attempt >= 2)); then
    sync_args+=(--force-sync)
  fi
  log "repo sync attempt ${attempt}/3"
  if run_logged repo sync "${sync_args[@]}"; then
    SYNC_OK=true
    break
  fi
  if ((attempt < 3)); then
    log "repo sync attempt ${attempt} failed; retrying after $((attempt * 20)) seconds."
    sleep "$((attempt * 20))"
  fi
done
[[ "$SYNC_OK" == true ]] || fail 'repo sync failed after three attempts; no partial source tree will be built.'

section 'Verify required miatoll projects and applied manifest trimming'
run_logged python3 -B "$WORKSPACE/scripts/prepare_minimal_manifest.py" \
  verify "$SRC_DIR"

section 'Attach the OrangeFox recovery source to the selected manifest branch'
RECOVERY_SOURCE_PATH="$SRC_DIR/bootable/recovery"
[[ "$(git -C "$RECOVERY_SOURCE_PATH" rev-parse --is-inside-work-tree 2>/dev/null)" == true ]] \
  || fail 'The synced bootable/recovery project is not a Git worktree.'
if [[ -n "$(git -C "$RECOVERY_SOURCE_PATH" status --porcelain --untracked-files=no)" ]]; then
  fail 'The synced bootable/recovery project has tracked changes; refusing to relabel its branch.'
fi
RECOVERY_SOURCE_COMMIT="$(git -C "$RECOVERY_SOURCE_PATH" rev-parse HEAD)"
[[ "$RECOVERY_SOURCE_COMMIT" =~ ^[0-9a-f]{40}$ ]] \
  || fail 'Could not resolve the synced bootable/recovery commit.'
run_logged git -C "$RECOVERY_SOURCE_PATH" switch --force-create "$SYNC_BRANCH" "$RECOVERY_SOURCE_COMMIT"
ACTUAL_RECOVERY_SOURCE_BRANCH="$(git -C "$RECOVERY_SOURCE_PATH" branch --show-current)"
ACTUAL_RECOVERY_SOURCE_COMMIT="$(git -C "$RECOVERY_SOURCE_PATH" rev-parse HEAD)"
[[ "$ACTUAL_RECOVERY_SOURCE_BRANCH" == "$SYNC_BRANCH" ]] \
  || fail "Could not attach bootable/recovery to ${SYNC_BRANCH}."
[[ "$ACTUAL_RECOVERY_SOURCE_COMMIT" == "$RECOVERY_SOURCE_COMMIT" ]] \
  || fail 'Attaching the OrangeFox branch changed the synced recovery commit.'
log "OrangeFox recovery source label: ${ACTUAL_RECOVERY_SOURCE_BRANCH} (${ACTUAL_RECOVERY_SOURCE_COMMIT})."

section 'Record exact manifest revisions'
MANIFEST_PROJECT_DIR="$SRC_DIR/.repo/manifests"
MANIFEST_COMMIT="$(git -C "$MANIFEST_PROJECT_DIR" rev-parse HEAD 2>/dev/null)"
[[ "$MANIFEST_COMMIT" =~ ^[0-9a-f]{40}$ ]] \
  || fail "Could not resolve the full synced manifest commit from ${MANIFEST_PROJECT_DIR}."
SOURCE_MANIFEST="$ARTIFACT_DIR/source-manifest.xml"
run_logged repo manifest -r -o "$SOURCE_MANIFEST"
[[ -s "$SOURCE_MANIFEST" ]] || fail 'repo manifest did not write the pinned source manifest.'
SOURCE_MANIFEST_SHA256="$(sha256sum "$SOURCE_MANIFEST" | awk '{print $1}')"
log "Manifest commit: ${MANIFEST_COMMIT}"
log "Pinned source manifest SHA-256: ${SOURCE_MANIFEST_SHA256}"
log "Aggressive local-manifest SHA-256: ${TRIM_MANIFEST_SHA256}"
[[ -s "$ARTIFACT_DIR/ci-trim-manifest.xml" ]] \
  || fail 'The aggressive local manifest was not preserved as build provenance.'

section 'Clone and validate the miatoll fox_16.0 device tree'
DEVICE_TREE_PATH="$SRC_DIR/device/xiaomi/$DEVICE_CODENAME"
rm -rf -- "$DEVICE_TREE_PATH"
mkdir -p "$(dirname "$DEVICE_TREE_PATH")"
TREE_CLONED=false
for attempt in 1 2 3; do
  log "Device-tree clone attempt ${attempt}/3"
  if run_logged git clone --depth=1 --single-branch --no-tags \
      --branch "$DEVICE_TREE_BRANCH" "$DEVICE_TREE_REPO" "$DEVICE_TREE_PATH"; then
    TREE_CLONED=true
    break
  fi
  rm -rf -- "$DEVICE_TREE_PATH"
  if ((attempt < 3)); then
    sleep "$((attempt * 10))"
  fi
done
[[ "$TREE_CLONED" == true ]] || fail 'Could not clone the miatoll device tree after three attempts.'

if command -v git-lfs >/dev/null 2>&1; then
  if ! run_logged git -C "$DEVICE_TREE_PATH" lfs pull --include='prebuilt/fbev2/*'; then
    log 'WARNING: git lfs pull returned non-zero; prebuilt payload validation will decide whether it is fatal.'
  fi
fi

for required_file in BoardConfig.mk AndroidProducts.mk twrp_miatoll.mk fox_miatoll.mk device.mk vendorsetup.sh; do
  [[ -f "$DEVICE_TREE_PATH/$required_file" ]] \
    || fail "Device tree is missing required file: ${required_file}"
done

# These settings are not optional for miatoll: it is dynamic A-only and has a
# dedicated 128 MiB recovery partition, not recovery-as-boot or an A/B layout.
grep -Eq '^[[:space:]]*AB_OTA_UPDATER[[:space:]]*:=[[:space:]]*false' "$DEVICE_TREE_PATH/BoardConfig.mk" \
  || fail 'BoardConfig.mk does not explicitly disable AB_OTA_UPDATER for A-only miatoll.'
grep -Eq '^[[:space:]]*BOARD_USES_RECOVERY_AS_BOOT[[:space:]]*:=[[:space:]]*false' "$DEVICE_TREE_PATH/BoardConfig.mk" \
  || fail 'BoardConfig.mk must keep recovery-as-boot disabled for miatoll.'
grep -Eq '^[[:space:]]*BOARD_BOOTIMAGE_PARTITION_SIZE[[:space:]]*:=[[:space:]]*134217728' "$DEVICE_TREE_PATH/BoardConfig.mk" \
  || fail 'Expected the miatoll boot partition size to be 134217728 bytes (128 MiB).'
grep -Eq '^[[:space:]]*BOARD_RECOVERYIMAGE_PARTITION_SIZE[[:space:]]*:=[[:space:]]*134217728' "$DEVICE_TREE_PATH/BoardConfig.mk" \
  || fail 'Expected the miatoll recovery partition size to be 134217728 bytes (128 MiB).'
grep -Eq '^[[:space:]]*BOARD_SUPER_PARTITION_SIZE[[:space:]]*:=[[:space:]]*8589934592' "$DEVICE_TREE_PATH/BoardConfig.mk" \
  || fail 'Unexpected miatoll super partition size; expected 8 GiB.'
grep -Fq 'PRODUCT_USE_DYNAMIC_PARTITIONS := true' "$DEVICE_TREE_PATH/device.mk" \
  || fail 'The miatoll product configuration does not enable dynamic partitions.'

KERNEL_DIR="$DEVICE_TREE_PATH/prebuilt/fbev2"
for payload in Image.gz dtbo dtb; do
  [[ -s "$KERNEL_DIR/$payload" ]] || fail "FBEv2 prebuilt is missing or empty: prebuilt/fbev2/${payload}"
  payload_bytes="$(stat -c '%s' "$KERNEL_DIR/$payload")"
  if ((payload_bytes < 200)) && grep -q 'git-lfs.github.com/spec/v1' "$KERNEL_DIR/$payload" 2>/dev/null; then
    fail "prebuilt/fbev2/${payload} is still a Git LFS pointer after lfs pull."
  fi
  log "FBEv2 prebuilt ${payload}: ${payload_bytes} bytes"
done
IMAGE_GZ_MAGIC="$(od -An -tx1 -N4 "$KERNEL_DIR/Image.gz" | tr -d ' \n')"
DTB_MAGIC="$(od -An -tx1 -N4 "$KERNEL_DIR/dtb" | tr -d ' \n')"
DTBO_MAGIC="$(od -An -tx1 -N4 "$KERNEL_DIR/dtbo" | tr -d ' \n')"
[[ "$IMAGE_GZ_MAGIC" == '1f8b0800' ]] || fail 'prebuilt/fbev2/Image.gz is not a gzip-compressed kernel image.'
[[ "$DTB_MAGIC" == 'd00dfeed' ]] || fail 'prebuilt/fbev2/dtb does not have the raw FDT/DTB magic.'
[[ "$DTBO_MAGIC" == 'd7b7ab1e' ]] || fail 'prebuilt/fbev2/dtbo does not have the Android DTBO image magic.'
log 'Verified split FBEv2 payload: Image.gz + Android DTBO + raw DTB blob named "dtb" (passed directly via --dtb).'

DEVICE_TREE_COMMIT="$(git -C "$DEVICE_TREE_PATH" rev-parse HEAD)"
ACTUAL_TREE_BRANCH="$(git -C "$DEVICE_TREE_PATH" branch --show-current)"
[[ "$ACTUAL_TREE_BRANCH" == "$DEVICE_TREE_BRANCH" ]] \
  || fail "Cloned device-tree branch mismatch: expected ${DEVICE_TREE_BRANCH}, got ${ACTUAL_TREE_BRANCH}."
log "Device-tree commit: ${DEVICE_TREE_COMMIT} (${ACTUAL_TREE_BRANCH})"

section 'Align device-tree system properties with the selected Android variant'
DEVICE_TREE_PROPERTY_REPORT="$ARTIFACT_DIR/device-tree-property-adjustment.json"
/usr/bin/python3 -B "$WORKSPACE/scripts/align_miatoll_system_properties.py" \
  "$DEVICE_TREE_PATH/system.prop" \
  --android-variant "$ANDROID_VARIANT" \
  --device-tree-commit "$DEVICE_TREE_COMMIT" \
  --report "$DEVICE_TREE_PROPERTY_REPORT" | tee -a "$BUILD_LOG"
[[ -s "$DEVICE_TREE_PROPERTY_REPORT" ]] || fail 'The device-tree property-adjustment report is missing.'
DEVICE_TREE_PROPERTY_REPORT_SHA256="$(sha256sum "$DEVICE_TREE_PROPERTY_REPORT" | awk '{print $1}')"
log "Device-tree property-adjustment report SHA-256: ${DEVICE_TREE_PROPERTY_REPORT_SHA256}"

section 'Configure variant-specific recovery SELinux policy and kernel mode'
SYSTEM_SEPOLICY_PATH="$SRC_DIR/system/sepolicy"
TWRP_POLICY_PATH="$SYSTEM_SEPOLICY_PATH/private/twrp.te"
[[ -s "$TWRP_POLICY_PATH" ]] || fail 'The synced system/sepolicy/private/twrp.te policy is missing.'
[[ "$(git -C "$SYSTEM_SEPOLICY_PATH" rev-parse --is-inside-work-tree 2>/dev/null)" == true ]] \
  || fail 'The synced system/sepolicy project is not a Git worktree.'
SYSTEM_SEPOLICY_COMMIT="$(git -C "$SYSTEM_SEPOLICY_PATH" rev-parse HEAD)"
[[ "$SYSTEM_SEPOLICY_COMMIT" =~ ^[0-9a-f]{40}$ ]] \
  || fail 'Could not resolve the full synced system/sepolicy commit.'
SELINUX_CONFIGURATION_REPORT="$ARTIFACT_DIR/selinux-configuration.json"
run_logged /usr/bin/python3 -B "$WORKSPACE/scripts/configure_miatoll_selinux.py" \
  --board-config "$DEVICE_TREE_PATH/BoardConfig.mk" \
  --twrp-policy "$TWRP_POLICY_PATH" \
  --kernel-image "$KERNEL_DIR/Image.gz" \
  --dtb "$KERNEL_DIR/dtb" \
  --dtbo "$KERNEL_DIR/dtbo" \
  --android-variant "$ANDROID_VARIANT" \
  --device-tree-commit "$DEVICE_TREE_COMMIT" \
  --system-sepolicy-commit "$SYSTEM_SEPOLICY_COMMIT" \
  --report "$SELINUX_CONFIGURATION_REPORT"
[[ -s "$SELINUX_CONFIGURATION_REPORT" ]] || fail 'The SELinux configuration report is missing.'
SELINUX_CONFIGURATION_REPORT_SHA256="$(sha256sum "$SELINUX_CONFIGURATION_REPORT" | awk '{print $1}')"
log "Configured recovery SELinux mode: ${SELINUX_RUNTIME_MODE}; source policy commit ${SYSTEM_SEPOLICY_COMMIT}."
log "SELinux configuration report SHA-256: ${SELINUX_CONFIGURATION_REPORT_SHA256}"

section 'Configure the Android build environment and validated lunch target'
cd "$SRC_DIR"
export OUT_DIR="$OUT_DIR"
export FOX_BUILD_DEVICE="$DEVICE_CODENAME"
export FOX_BUILD_TYPE="$EXPECTED_FOX_BUILD_TYPE"
export FOX_VARIANT='FBEv2'
export TW_DEFAULT_LANGUAGE='en'
export OF_MAINTAINER="${OF_MAINTAINER:-One4Lots}"
export ALLOW_MISSING_DEPENDENCIES='true'
unset FOX_AB_DEVICE OF_AB_DEVICE FOX_VIRTUAL_AB_DEVICE OF_VIRTUAL_AB_DEVICE || true

# Android environment setup sources scripts that may fail on optional probes.
# Suspend the fatal ERR trap and check each status explicitly.
trap - ERR
set +e +u
# shellcheck disable=SC1091 # Downloaded only after repo sync.
source build/envsetup.sh
ENVSETUP_STATUS=$?
if ((ENVSETUP_STATUS != 0)); then
  log "WARNING: build/envsetup.sh returned ${ENVSETUP_STATUS}; checking that lunch was still defined."
fi

# shellcheck disable=SC1091 # Supplied by the separately cloned device tree.
source "$DEVICE_TREE_PATH/vendorsetup.sh" "$DEVICE_CODENAME"
VENDORSETUP_STATUS=$?
if ((VENDORSETUP_STATUS != 0)); then
  log "WARNING: vendorsetup.sh returned ${VENDORSETUP_STATUS}; validating the selected product anyway."
fi
unset FOX_AB_DEVICE OF_AB_DEVICE FOX_VIRTUAL_AB_DEVICE OF_VIRTUAL_AB_DEVICE || true
[[ "${FOX_BUILD_TYPE:-}" == "$EXPECTED_FOX_BUILD_TYPE" ]] \
  || fail "OrangeFox setup changed FOX_BUILD_TYPE; expected ${EXPECTED_FOX_BUILD_TYPE}, got ${FOX_BUILD_TYPE:-unset}."
[[ "${FOX_VARIANT:-}" == 'FBEv2' ]] \
  || fail "OrangeFox setup changed FOX_VARIANT; expected FBEv2, got ${FOX_VARIANT:-unset}."

command -v lunch >/dev/null 2>&1 || fail 'build/envsetup.sh did not define the lunch function.'
if ! grep -Fq "$LUNCH_TARGET" "$DEVICE_TREE_PATH/AndroidProducts.mk"; then
  fail "AndroidProducts.mk does not declare the requested lunch target ${LUNCH_TARGET}."
fi

lunch "$LUNCH_TARGET"
LUNCH_STATUS=$?
PRODUCT_OUTPUT="$(get_build_var TARGET_PRODUCT 2>&1)"
PRODUCT_STATUS=$?
DEVICE_OUTPUT="$(get_build_var TARGET_DEVICE 2>&1)"
DEVICE_STATUS=$?
FOX_TYPE_OUTPUT="$(get_build_var FOX_BUILD_TYPE 2>&1)"
FOX_TYPE_STATUS=$?
FOX_VARIANT_OUTPUT="$(get_build_var FOX_VARIANT 2>&1)"
FOX_VARIANT_STATUS=$?
KERNEL_CMDLINE_OUTPUT="$(get_build_var BOARD_KERNEL_CMDLINE 2>&1)"
KERNEL_CMDLINE_STATUS=$?
set -Eeuo pipefail
trap on_error ERR
[[ "${FOX_BUILD_TYPE:-}" == "$EXPECTED_FOX_BUILD_TYPE" ]] \
  || fail "lunch changed FOX_BUILD_TYPE; expected ${EXPECTED_FOX_BUILD_TYPE}, got ${FOX_BUILD_TYPE:-unset}."
[[ "${FOX_VARIANT:-}" == 'FBEv2' ]] \
  || fail "lunch changed FOX_VARIANT; expected FBEv2, got ${FOX_VARIANT:-unset}."
export FOX_BUILD_TYPE="$EXPECTED_FOX_BUILD_TYPE" FOX_VARIANT='FBEv2'
ACTUAL_PRODUCT="$(printf '%s\n' "$PRODUCT_OUTPUT" | tail -n 1 | tr -d '\r')"
ACTUAL_DEVICE="$(printf '%s\n' "$DEVICE_OUTPUT" | tail -n 1 | tr -d '\r')"
ACTUAL_FOX_TYPE="$(printf '%s\n' "$FOX_TYPE_OUTPUT" | tail -n 1 | tr -d '\r')"
ACTUAL_FOX_VARIANT="$(printf '%s\n' "$FOX_VARIANT_OUTPUT" | tail -n 1 | tr -d '\r')"
ACTUAL_BOARD_KERNEL_CMDLINE="$(printf '%s\n' "$KERNEL_CMDLINE_OUTPUT" | tail -n 1 | tr -d '\r')"
if ((LUNCH_STATUS != 0 || PRODUCT_STATUS != 0 || DEVICE_STATUS != 0)) \
  || [[ "$ACTUAL_PRODUCT" != 'twrp_miatoll' || "$ACTUAL_DEVICE" != "$DEVICE_CODENAME" ]]; then
  log "Lunch diagnostics: product='${ACTUAL_PRODUCT:-unset}', device='${ACTUAL_DEVICE:-unset}', lunch=${LUNCH_STATUS}, product_rc=${PRODUCT_STATUS}, device_rc=${DEVICE_STATUS}"
  fail "Could not validate ${LUNCH_TARGET}; refusing to compile a different or unresolved product."
fi
if ((KERNEL_CMDLINE_STATUS != 0)) || [[ -z "$ACTUAL_BOARD_KERNEL_CMDLINE" ]]; then
  log "BOARD_KERNEL_CMDLINE diagnostics: status=${KERNEL_CMDLINE_STATUS}, value='${ACTUAL_BOARD_KERNEL_CMDLINE:-unset}'"
  fail 'Could not evaluate BOARD_KERNEL_CMDLINE for the selected Android variant.'
fi
log "Evaluated BOARD_KERNEL_CMDLINE for Android ${ANDROID_VARIANT}: ${ACTUAL_BOARD_KERNEL_CMDLINE}"
run_logged /usr/bin/python3 -B "$WORKSPACE/scripts/audit_miatoll_selinux.py" \
  --android-variant "$ANDROID_VARIANT" \
  --check-command-line-only \
  --configured-kernel-cmdline "$ACTUAL_BOARD_KERNEL_CMDLINE"
if ((FOX_TYPE_STATUS != 0 || FOX_VARIANT_STATUS != 0)) \
  || [[ "$ACTUAL_FOX_TYPE" != "$EXPECTED_FOX_BUILD_TYPE" || "$ACTUAL_FOX_VARIANT" != 'FBEv2' ]]; then
  log "NOTICE: Android make-variable diagnostic reported FOX_BUILD_TYPE='${ACTUAL_FOX_TYPE:-unset}', FOX_VARIANT='${ACTUAL_FOX_VARIANT:-unset}', type_rc=${FOX_TYPE_STATUS}, variant_rc=${FOX_VARIANT_STATUS}; explicit values will be supplied to the build command."
else
  log "Android make variables: FOX_BUILD_TYPE=${ACTUAL_FOX_TYPE}, FOX_VARIANT=${ACTUAL_FOX_VARIANT}."
fi

if [[ -n "${FOX_USE_SPECIFIC_MAGISK_ZIP:-}" && ! -f "${FOX_USE_SPECIFIC_MAGISK_ZIP}" ]]; then
  log "NOTICE: maintainer-local Magisk archive is absent (${FOX_USE_SPECIFIC_MAGISK_ZIP}); unsetting the optional path."
  unset FOX_USE_SPECIFIC_MAGISK_ZIP
fi
log "Selected ${LUNCH_TARGET}: TARGET_PRODUCT=${ACTUAL_PRODUCT}, TARGET_DEVICE=${ACTUAL_DEVICE}."

section 'Compile adbd and the dedicated recovery image'
BUILD_JOBS="${BUILD_JOBS:-$(nproc --all)}"
if [[ ! "$BUILD_JOBS" =~ ^[0-9]+$ ]] || ((BUILD_JOBS == 0)); then
  fail "BUILD_JOBS must be a positive integer, not '${BUILD_JOBS}'."
fi
log "Starting mka -j${BUILD_JOBS} FOX_BUILD_TYPE=${EXPECTED_FOX_BUILD_TYPE} FOX_VARIANT=FBEv2 OF_CURRENT_BRANCH=${ACTUAL_RECOVERY_SOURCE_BRANCH} adbd recoveryimage at $(date '+%d %b %Y, %I:%M %p UTC%:z (Asia/Dhaka)')."
run_logged mka -j"$BUILD_JOBS" \
  "FOX_BUILD_TYPE=$EXPECTED_FOX_BUILD_TYPE" \
  'FOX_VARIANT=FBEv2' \
  "OF_CURRENT_BRANCH=$ACTUAL_RECOVERY_SOURCE_BRANCH" \
  adbd recoveryimage
ccache -s | tee -a "$BUILD_LOG"

section 'Validate the built installer ZIP and recovery-image size'

PRODUCT_OUT="$OUT_DIR/target/product/$DEVICE_CODENAME"
[[ -d "$PRODUCT_OUT" ]] || fail "Android build output directory was not created: ${PRODUCT_OUT}"

mapfile -d '' -t ZIP_CANDIDATES < <(
  find "$PRODUCT_OUT" -maxdepth 2 -type f \
    \( -iname 'orangefox-*.zip' -o -iname 'of*.zip' \) \
    -printf '%T@ %p\0' 2>/dev/null | sort -z -nr
)
((${#ZIP_CANDIDATES[@]} > 0)) \
  || fail "No OrangeFox installer ZIP was produced below ${PRODUCT_OUT}."
ZIP_SOURCE="${ZIP_CANDIDATES[0]#* }"

IMAGE_SOURCE=''
if [[ -s "$PRODUCT_OUT/recovery.img" ]]; then
  IMAGE_SOURCE="$PRODUCT_OUT/recovery.img"
else
  mapfile -d '' -t IMAGE_CANDIDATES < <(
    find "$PRODUCT_OUT" -maxdepth 2 -type f \
      \( -iname 'recovery.img' -o -iname 'orangefox-*.img' \) \
      -printf '%T@ %p\0' 2>/dev/null | sort -z -nr
  )
  if ((${#IMAGE_CANDIDATES[@]} > 0)); then
    IMAGE_SOURCE="${IMAGE_CANDIDATES[0]#* }"
  fi
fi
[[ -n "$IMAGE_SOURCE" && -s "$IMAGE_SOURCE" ]] \
  || fail "No recovery.img was produced below ${PRODUCT_OUT}; boot.img is not a substitute on miatoll."
run_logged unzip -tq "$ZIP_SOURCE"
IMAGE_SOURCE_SIZE_BYTES="$(stat -c '%s' "$IMAGE_SOURCE")"
MAX_RECOVERY_IMAGE_BYTES=134217728
if ((IMAGE_SOURCE_SIZE_BYTES <= 0 || IMAGE_SOURCE_SIZE_BYTES > MAX_RECOVERY_IMAGE_BYTES)); then
  fail "Recovery image size ${IMAGE_SOURCE_SIZE_BYTES} bytes exceeds miatoll's 128 MiB recovery partition limit (${MAX_RECOVERY_IMAGE_BYTES} bytes)."
fi
log "Validated recovery image size: ${IMAGE_SOURCE_SIZE_BYTES} bytes (128 MiB partition limit)."

section 'Audit the compiled recovery policy and final recovery-image SELinux mode'
RECOVERY_POLICY_BINARY="$PRODUCT_OUT/recovery/root/sepolicy"
SEPOLICY_ANALYZE="$OUT_DIR/host/linux-x86/bin/sepolicy-analyze"
UNPACK_BOOTIMG="$SRC_DIR/system/tools/mkbootimg/unpack_bootimg.py"
[[ -s "$RECOVERY_POLICY_BINARY" ]] \
  || fail "Compiled recovery SELinux policy is missing: ${RECOVERY_POLICY_BINARY}"
[[ -x "$SEPOLICY_ANALYZE" ]] \
  || fail "sepolicy-analyze was not built at the expected host path: ${SEPOLICY_ANALYZE}"
[[ -s "$UNPACK_BOOTIMG" ]] \
  || fail "Pinned unpack_bootimg.py is missing: ${UNPACK_BOOTIMG}"
SELINUX_AUDIT_REPORT="$ARTIFACT_DIR/selinux-audit.json"
run_logged /usr/bin/python3 -B "$WORKSPACE/scripts/audit_miatoll_selinux.py" \
  --android-variant "$ANDROID_VARIANT" \
  --configuration-report "$SELINUX_CONFIGURATION_REPORT" \
  --policy-binary "$RECOVERY_POLICY_BINARY" \
  --sepolicy-analyze "$SEPOLICY_ANALYZE" \
  --recovery-image "$IMAGE_SOURCE" \
  --unpack-bootimg "$UNPACK_BOOTIMG" \
  --kernel-image "$KERNEL_DIR/Image.gz" \
  --dtb "$KERNEL_DIR/dtb" \
  --dtbo "$KERNEL_DIR/dtbo" \
  --configured-kernel-cmdline "$ACTUAL_BOARD_KERNEL_CMDLINE" \
  --report "$SELINUX_AUDIT_REPORT"
[[ -s "$SELINUX_AUDIT_REPORT" ]] || fail 'The final SELinux audit report is missing.'
SELINUX_AUDIT_REPORT_SHA256="$(sha256sum "$SELINUX_AUDIT_REPORT" | awk '{print $1}')"
log "SELinux build-artifact audit passed for ${SELINUX_RUNTIME_MODE}; runtime enforcement remains unvalidated on a device."
log "SELinux audit report SHA-256: ${SELINUX_AUDIT_REPORT_SHA256}"

section 'Audit the built recovery identity and stage public assets'

FOX_PROPERTIES_JSON="$TMP_DIR/orangefox-properties.json"
run_logged /usr/bin/python3 -B "$WORKSPACE/scripts/extract_orangefox_properties.py" \
  "$PRODUCT_OUT" "$ZIP_SOURCE" "$SRC_DIR" \
  --expected-build-type "$EXPECTED_FOX_BUILD_TYPE" \
  --expected-variant 'FBEv2' \
  --expected-device "$DEVICE_CODENAME" \
  --expected-source-branch "$SYNC_BRANCH" \
  --json-output "$FOX_PROPERTIES_JSON"
mapfile -t ORANGEFOX_PROPERTY_VALUES < <(
  /usr/bin/python3 - "$FOX_PROPERTIES_JSON" <<'PY'
import json
import sys
from pathlib import Path
values = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
for key in ('version', 'build_type', 'variant', 'codebase', 'device', 'recovery_worktree_branch'):
    print(values[key])
PY
)
((${#ORANGEFOX_PROPERTY_VALUES[@]} == 6)) \
  || fail 'The built OrangeFox identity did not produce all required values.'
FOX_VERSION="${ORANGEFOX_PROPERTY_VALUES[0]}"
FOX_BUILD_TYPE="${ORANGEFOX_PROPERTY_VALUES[1]}"
FOX_VARIANT="${ORANGEFOX_PROPERTY_VALUES[2]}"
FOX_CODEBASE="${ORANGEFOX_PROPERTY_VALUES[3]}"
[[ "${ORANGEFOX_PROPERTY_VALUES[4]}" == "$DEVICE_CODENAME" ]] \
  || fail 'Built OrangeFox device identity does not match miatoll.'
FOX_RECOVERY_WORKTREE_BRANCH="${ORANGEFOX_PROPERTY_VALUES[5]}"
[[ "$FOX_RECOVERY_WORKTREE_BRANCH" == "$SYNC_BRANCH" ]] \
  || fail 'Built OrangeFox startup banner branch does not match the selected manifest branch.'
[[ "$FOX_BUILD_TYPE" == "$EXPECTED_FOX_BUILD_TYPE" && "$FOX_VARIANT" == 'FBEv2' ]] \
  || fail 'Built OrangeFox type or FBEv2 variant differs from the selected dispatch inputs.'

BUILD_DATE="$(date -d "@${START_EPOCH}" '+%Y%m%d')"
BUILD_DATE_ISO="$(date -d "@${START_EPOCH}" '+%Y-%m-%d')"
BUILD_STARTED_AT="${BUILD_STARTED_AT:-$(date -d "@${START_EPOCH}" '+%d %b %Y, %I:%M %p UTC%:z (Asia/Dhaka)')}"
FOX_BUILD_TYPE_SLUG="${FOX_BUILD_TYPE,,}"
RELEASE_TAG="OFox-${FOX_VERSION}-${DEVICE_CODENAME}-${BUILD_DATE}-${FOX_BUILD_TYPE_SLUG}"
ARTIFACT_NAME="orangefox-${RELEASE_TAG}"
ZIP_NAME="${RELEASE_TAG}.zip"
IMAGE_NAME="${RELEASE_TAG}-recovery.img"

cp -- "$ZIP_SOURCE" "$ARTIFACT_DIR/$ZIP_NAME"
cp -- "$IMAGE_SOURCE" "$ARTIFACT_DIR/$IMAGE_NAME"
[[ -s "$ARTIFACT_DIR/$ZIP_NAME" && -s "$ARTIFACT_DIR/$IMAGE_NAME" ]] \
  || fail 'A staged release asset is empty.'
(
  cd "$ARTIFACT_DIR"
  md5sum -- "$ZIP_NAME" "$IMAGE_NAME" > MD5SUMS.txt
  sha256sum -- "$ZIP_NAME" "$IMAGE_NAME" > SHA256SUMS.txt
)
ZIP_MD5="$(md5sum "$ARTIFACT_DIR/$ZIP_NAME" | awk '{print $1}')"
IMAGE_MD5="$(md5sum "$ARTIFACT_DIR/$IMAGE_NAME" | awk '{print $1}')"
ZIP_SHA256="$(sha256sum "$ARTIFACT_DIR/$ZIP_NAME" | awk '{print $1}')"
IMAGE_SHA256="$(sha256sum "$ARTIFACT_DIR/$IMAGE_NAME" | awk '{print $1}')"
ZIP_SIZE_BYTES="$(stat -c '%s' "$ARTIFACT_DIR/$ZIP_NAME")"
IMAGE_SIZE_BYTES="$(stat -c '%s' "$ARTIFACT_DIR/$IMAGE_NAME")"
ZIP_SIZE_HUMAN="$(numfmt --to=iec-i --suffix=B "$ZIP_SIZE_BYTES")"
IMAGE_SIZE_HUMAN="$(numfmt --to=iec-i --suffix=B "$IMAGE_SIZE_BYTES")"

BUILD_FINISHED_EPOCH="$(date +%s)"
BUILD_TIME="$(date -d "@${BUILD_FINISHED_EPOCH}" '+%I:%M %p UTC%:z (Asia/Dhaka)')"
BUILD_DURATION_SECONDS=$((BUILD_FINISHED_EPOCH - START_EPOCH))
((BUILD_DURATION_SECONDS >= 0)) || BUILD_DURATION_SECONDS=0
BUILD_DURATION_HUMAN="$(format_duration "$BUILD_DURATION_SECONDS")"
BUILD_FINISHED_AT="$(date -d "@${BUILD_FINISHED_EPOCH}" '+%d %b %Y, %I:%M %p UTC%:z (Asia/Dhaka)')"
RUN_URL="${RUN_URL:-}"
if [[ -z "$RUN_URL" && -n "${GITHUB_REPOSITORY:-}" && -n "${GITHUB_RUN_ID:-}" ]]; then
  RUN_URL="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
fi
if [[ -n "$RUN_URL" ]]; then
  WORKFLOW_RUN_MARKDOWN="[Open run](${RUN_URL})"
else
  WORKFLOW_RUN_MARKDOWN='Local build'
fi
SOURCE_MANIFEST_SHA256="$(sha256sum "$SOURCE_MANIFEST" | awk '{print $1}')"

export META_DEVICE_CODENAME="$DEVICE_CODENAME"
export META_DEVICE_TREE_REPO="$DEVICE_TREE_REPO"
export META_DEVICE_TREE_BRANCH="$ACTUAL_TREE_BRANCH"
export META_DEVICE_TREE_COMMIT="$DEVICE_TREE_COMMIT"
export META_DEVICE_TREE_PROPERTY_REPORT_SHA256="$DEVICE_TREE_PROPERTY_REPORT_SHA256"
export META_SELINUX_RUNTIME_MODE="$SELINUX_RUNTIME_MODE"
export META_SELINUX_CONFIGURATION_REPORT_SHA256="$SELINUX_CONFIGURATION_REPORT_SHA256"
export META_SELINUX_AUDIT_REPORT_SHA256="$SELINUX_AUDIT_REPORT_SHA256"
export META_MANIFEST_URL="$MANIFEST_URL"
export META_MANIFEST_BRANCH="$SYNC_BRANCH"
export META_MANIFEST_COMMIT="$MANIFEST_COMMIT"
export META_SOURCE_MANIFEST_SHA256="$SOURCE_MANIFEST_SHA256"
export META_TRIM_PROFILE="$TRIM_PROFILE"
export META_TRIM_MANIFEST_SHA256="$TRIM_MANIFEST_SHA256"
export META_ANDROID_RELEASE_CONFIG="$ANDROID_RELEASE_CONFIG"
export META_ANDROID_VARIANT="$ANDROID_VARIANT"
export META_FOX_BUILD_TYPE="$FOX_BUILD_TYPE"
export META_FOX_VARIANT="$FOX_VARIANT"
export META_FOX_CODEBASE="$FOX_CODEBASE"
export META_RECOVERY_WORKTREE_BRANCH="$FOX_RECOVERY_WORKTREE_BRANCH"
export META_BUILD_TARGET="$BUILD_TARGET"
export META_LUNCH_TARGET="$LUNCH_TARGET"
export META_ORANGEFOX_VERSION="$FOX_VERSION"
export META_RELEASE_TAG="$RELEASE_TAG"
export META_BUILD_DATE="$BUILD_DATE"
export META_BUILD_DATE_ISO="$BUILD_DATE_ISO"
export META_BUILD_TIME="$BUILD_TIME"
export META_BUILD_STARTED_AT="$BUILD_STARTED_AT"
export META_BUILD_FINISHED_AT="$BUILD_FINISHED_AT"
export META_BUILD_DURATION_SECONDS="$BUILD_DURATION_SECONDS"
export META_BUILD_DURATION_HUMAN="$BUILD_DURATION_HUMAN"
export META_RUN_URL="$RUN_URL"
export META_ZIP_NAME="$ZIP_NAME"
export META_ZIP_MD5="$ZIP_MD5"
export META_ZIP_SHA256="$ZIP_SHA256"
export META_ZIP_SIZE_BYTES="$ZIP_SIZE_BYTES"
export META_IMAGE_NAME="$IMAGE_NAME"
export META_IMAGE_MD5="$IMAGE_MD5"
export META_IMAGE_SHA256="$IMAGE_SHA256"
export META_IMAGE_SIZE_BYTES="$IMAGE_SIZE_BYTES"
export META_TIMEZONE='Asia/Dhaka'
export META_RUNNER_LABEL="${RUNNER_OS_INPUT:-unknown}"
export META_IMAGE_OS="${ImageOS:-unknown}"
export META_IMAGE_VERSION="${ImageVersion:-unknown}"
export META_RUNNER_ARCH="${RUNNER_ARCH:-unknown}"
export META_RUNNER_IMAGE="${META_RUNNER_LABEL} → ${META_IMAGE_OS} ${META_IMAGE_VERSION} (${META_RUNNER_ARCH})"

/usr/bin/python3 - "$ARTIFACT_DIR/build-metadata.json" <<'PY'
import json
import os
import sys
from pathlib import Path

metadata = {
    "device": {
        "codename": os.environ["META_DEVICE_CODENAME"],
        "platform": "Qualcomm SM7125 (atoll)",
        "partition_layout": {
            "dynamic_partitions": True,
            "slot_layout": "A-only",
            "boot_partition_bytes": 134217728,
            "recovery_partition_bytes": 134217728,
            "recovery_as_boot": False,
        },
    },
    "orangefox": {
        "version": os.environ["META_ORANGEFOX_VERSION"],
        "type": os.environ["META_FOX_BUILD_TYPE"],
        "variant": os.environ["META_FOX_VARIANT"],
        "codebase": os.environ["META_FOX_CODEBASE"],
        "recovery_worktree_branch": os.environ["META_RECOVERY_WORKTREE_BRANCH"],
        "reported_type_property": "ro.orangefox.type",
        "reported_variant_property": "ro.orangefox.variant",
        "reported_version_property": "ro.orangefox.release.version",
        "manifest_url": os.environ["META_MANIFEST_URL"],
        "manifest_branch": os.environ["META_MANIFEST_BRANCH"],
        "manifest_commit": os.environ["META_MANIFEST_COMMIT"],
        "pinned_source_manifest": "source-manifest.xml",
        "pinned_source_manifest_sha256": os.environ["META_SOURCE_MANIFEST_SHA256"],
        "manifest_trim": {
            "profile": os.environ["META_TRIM_PROFILE"],
            "local_manifest": "ci-trim-manifest.xml",
            "local_manifest_sha256": os.environ["META_TRIM_MANIFEST_SHA256"],
        },
    },
    "device_tree": {
        "repository": os.environ["META_DEVICE_TREE_REPO"],
        "branch": os.environ["META_DEVICE_TREE_BRANCH"],
        "commit": os.environ["META_DEVICE_TREE_COMMIT"],
        "property_adjustment_report": "device-tree-property-adjustment.json",
        "property_adjustment_report_sha256": os.environ[
            "META_DEVICE_TREE_PROPERTY_REPORT_SHA256"
        ],
    },
    "selinux": {
        "runtime_mode": os.environ["META_SELINUX_RUNTIME_MODE"],
        "configuration_report": "selinux-configuration.json",
        "configuration_report_sha256": os.environ[
            "META_SELINUX_CONFIGURATION_REPORT_SHA256"
        ],
        "audit_report": "selinux-audit.json",
        "audit_report_sha256": os.environ["META_SELINUX_AUDIT_REPORT_SHA256"],
        "device_validation": "not_performed",
    },
    "build": {
        "base": os.environ["META_MANIFEST_BRANCH"],
        "android_release_config": os.environ["META_ANDROID_RELEASE_CONFIG"],
        "android_build_variant": os.environ["META_ANDROID_VARIANT"],
        "fox_build_type": os.environ["META_FOX_BUILD_TYPE"],
        "fox_variant": os.environ["META_FOX_VARIANT"],
        "lunch_target": os.environ["META_LUNCH_TARGET"],
        "targets": ["adbd", os.environ["META_BUILD_TARGET"]],
        "release_tag": os.environ["META_RELEASE_TAG"],
        "build_date": os.environ["META_BUILD_DATE"],
        "build_date_iso": os.environ["META_BUILD_DATE_ISO"],
        "build_time": os.environ["META_BUILD_TIME"],
        "started_at": os.environ["META_BUILD_STARTED_AT"],
        "finished_at": os.environ["META_BUILD_FINISHED_AT"],
        "duration_seconds": int(os.environ["META_BUILD_DURATION_SECONDS"]),
        "duration": os.environ["META_BUILD_DURATION_HUMAN"],
        "timezone": os.environ["META_TIMEZONE"],
        "workflow_run": os.environ["META_RUN_URL"],
    },
    "runner": {
        "requested_image": os.environ["META_RUNNER_LABEL"],
        "resolved_image": os.environ["META_IMAGE_OS"],
        "image_version": os.environ["META_IMAGE_VERSION"],
        "architecture": os.environ["META_RUNNER_ARCH"],
    },
    "artifacts": [
        {
            "name": os.environ["META_ZIP_NAME"],
            "kind": "OrangeFox flashable recovery installer",
            "size_bytes": int(os.environ["META_ZIP_SIZE_BYTES"]),
            "md5": os.environ["META_ZIP_MD5"],
            "sha256": os.environ["META_ZIP_SHA256"],
        },
        {
            "name": os.environ["META_IMAGE_NAME"],
            "kind": "recovery.img for the dedicated recovery partition",
            "size_bytes": int(os.environ["META_IMAGE_SIZE_BYTES"]),
            "md5": os.environ["META_IMAGE_MD5"],
            "sha256": os.environ["META_IMAGE_SHA256"],
        },
    ],
}
output = Path(sys.argv[1])
output.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY

cat > "$ARTIFACT_DIR/release-notes.md" <<EOF
# 🦊 OrangeFox Recovery · Xiaomi miatoll

> ✨ **OrangeFox ${FOX_VERSION}** · **${FOX_BUILD_TYPE}** · **${FOX_VARIANT}** · **${BUILD_DATE_ISO}**
>
> 🛡️ Dedicated recovery image for **miatoll**. Verified against the **128 MiB recovery-partition limit**.

## 🧭 Build overview

| Detail | Build information |
|---|---|
| 📱 Device | **${DEVICE_CODENAME}** · Qualcomm SM7125 / atoll |
| 🦊 OrangeFox type | **${FOX_BUILD_TYPE}** · reported by \`ro.orangefox.type\` |
| 🧬 OrangeFox variant | **${FOX_VARIANT}** |
| 🦊 OrangeFox version | **${FOX_VERSION}** |
| 🧩 Codebase | **${FOX_CODEBASE}** |
| 🎛️ Android lunch target | **${LUNCH_TARGET}** |
| 🔒 Recovery SELinux mode | **${SELINUX_RUNTIME_MODE}** · compiled policy and image command line audited |
| 🧰 Make targets | **\`adbd recoveryimage\`** — recovery only |
| 🌳 Device tree | **${ACTUAL_TREE_BRANCH}** · \`${DEVICE_TREE_COMMIT}\` |
| 🧩 OrangeFox manifest | **${SYNC_BRANCH}** · \`${MANIFEST_COMMIT}\` |
| 🖥️ Runner image | **${META_RUNNER_IMAGE}** |
| 🕒 Built | **${BUILD_DATE_ISO}** · **${BUILD_TIME}** |
| ⏱️ Duration | **${BUILD_DURATION_HUMAN}** |
| 🔎 Workflow | ${WORKFLOW_RUN_MARKDOWN} |

## 📥 Release downloads

| Asset | Purpose | Size | MD5 |
|---|---|---:|---|
| **${ZIP_NAME}** | Flashable OrangeFox installer | ${ZIP_SIZE_HUMAN} | \`${ZIP_MD5}\` |
| **${IMAGE_NAME}** | Dedicated-partition \`recovery.img\` | ${IMAGE_SIZE_HUMAN} | \`${IMAGE_MD5}\` |

\`MD5SUMS.txt\` contains checksums for both binaries. Verify before flashing:

\`\`\`sh
md5sum -c MD5SUMS.txt
\`\`\`

## 🛡️ Device layout & flashing

miatoll uses **dynamic partitions** on an **A-only** layout with a dedicated **128 MiB recovery partition**. This workflow builds \`recoveryimage\`—never \`bootimage\`—and rejects an image larger than **134,217,728 bytes**. The image is for the recovery partition, **not** the boot partition.

\`\`\`sh
fastboot flash recovery ${IMAGE_NAME}
\`\`\`

The device tree's FBEv2 kernel payload is **Image.gz + Android DTBO + raw FDT \`dtb\`**, passed directly to mkbootimg as \`--dtb\`.

The build expects recovery SELinux mode **${SELINUX_RUNTIME_MODE}** and audits the compiled policy plus the final recovery-image command line. This is a build-time check only; **runtime SELinux enforcement was not validated on a device**.

> ⚠️ Confirm your exact device model, review device-specific installation instructions, keep a full backup, and verify the published MD5 before flashing. Installation is at your own risk.
EOF

log 'Staged recovery outputs:'
du -h -- "$ARTIFACT_DIR/$ZIP_NAME" "$ARTIFACT_DIR/$IMAGE_NAME" \
  "$ARTIFACT_DIR/MD5SUMS.txt" "$ARTIFACT_DIR/SHA256SUMS.txt" \
  "$ARTIFACT_DIR/build-metadata.json" "$DEVICE_TREE_PROPERTY_REPORT" \
  "$SELINUX_CONFIGURATION_REPORT" "$SELINUX_AUDIT_REPORT" "$SOURCE_MANIFEST" \
  | tee -a "$BUILD_LOG"
log "OrangeFox ${FOX_VERSION} · ${FOX_BUILD_TYPE} · ${FOX_VARIANT}; tag ${RELEASE_TAG}; duration ${BUILD_DURATION_HUMAN}."

write_output 'release_tag' "$RELEASE_TAG"
write_output 'artifact_name' "$ARTIFACT_NAME"
write_output 'orangefox_version' "$FOX_VERSION"
write_output 'fox_build_type' "$FOX_BUILD_TYPE"
write_output 'fox_variant' "$FOX_VARIANT"
write_output 'fox_codebase' "$FOX_CODEBASE"
write_output 'build_date' "$BUILD_DATE"
write_output 'build_date_iso' "$BUILD_DATE_ISO"
write_output 'build_time' "$BUILD_TIME"
write_output 'build_started_at' "$BUILD_STARTED_AT"
write_output 'build_finished_at' "$BUILD_FINISHED_AT"
write_output 'build_duration_seconds' "$BUILD_DURATION_SECONDS"
write_output 'build_duration' "$BUILD_DURATION_HUMAN"
write_output 'zip_name' "$ZIP_NAME"
write_output 'zip_md5' "$ZIP_MD5"
write_output 'zip_sha256' "$ZIP_SHA256"
write_output 'zip_size_bytes' "$ZIP_SIZE_BYTES"
write_output 'image_name' "$IMAGE_NAME"
write_output 'image_md5' "$IMAGE_MD5"
write_output 'image_sha256' "$IMAGE_SHA256"
write_output 'image_size_bytes' "$IMAGE_SIZE_BYTES"
write_output 'device_tree_branch' "$ACTUAL_TREE_BRANCH"
write_output 'device_tree_commit' "$DEVICE_TREE_COMMIT"
write_output 'manifest_commit' "$MANIFEST_COMMIT"
write_output 'android_variant' "$ANDROID_VARIANT"
write_output 'selinux_mode' "$SELINUX_RUNTIME_MODE"
write_output 'selinux_audit_report_sha256' "$SELINUX_AUDIT_REPORT_SHA256"
write_output 'lunch_target' "$LUNCH_TARGET"
write_output 'runner_image' "$META_RUNNER_IMAGE"
write_output 'release_notes_path' "$ARTIFACT_DIR/release-notes.md"

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo '## Build outputs'
    echo
    echo "- **OrangeFox:** ${FOX_VERSION} · ${FOX_BUILD_TYPE} · ${FOX_VARIANT}"
    echo "- **Codebase:** ${FOX_CODEBASE}"
    echo "- **Device:** ${DEVICE_CODENAME} · ${ACTUAL_TREE_BRANCH} @ ${DEVICE_TREE_COMMIT}"
    echo "- **Android lunch:** ${LUNCH_TARGET}"
    echo "- **Recovery SELinux mode:** ${SELINUX_RUNTIME_MODE} · build-artifact audit passed; on-device runtime not validated"
    echo "- **Built:** ${BUILD_DATE_ISO} · ${BUILD_TIME} · duration ${BUILD_DURATION_HUMAN}"
    echo "- **Runner image:** ${META_RUNNER_IMAGE}"
    echo "- **Release tag:** ${RELEASE_TAG}"
    echo "- **ZIP:** ${ZIP_NAME} · ${ZIP_SIZE_HUMAN} · MD5 ${ZIP_MD5}"
    echo "- **Recovery image:** ${IMAGE_NAME} · ${IMAGE_SIZE_HUMAN} · MD5 ${IMAGE_MD5}"
    echo '- **Release assets:** ZIP, recovery image, and MD5SUMS.txt only.'
  } >> "$GITHUB_STEP_SUMMARY"
fi

log 'Build, artifact packaging, and checksum generation completed successfully.'
