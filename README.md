# 🦊 OrangeFox Recovery Builder

**Xiaomi miatoll · OrangeFox `fox_16.0` · Android 16 (`bp2a`)**

[![Build workflow][workflow-badge]][workflow-link]
[![Android 16](https://img.shields.io/badge/Android-16%20%2F%20bp2a-3DDC84?logo=android&logoColor=white)](https://source.android.com/)
[![Device](https://img.shields.io/badge/device-miatoll-FF6900?logo=xiaomi&logoColor=white)](https://github.com/One4Lots/device_xiaomi_miatoll)
![Recovery target](https://img.shields.io/badge/target-recoveryimage-8250DF)

A manually dispatched GitHub Actions workflow that checks versioned Ubuntu runners, syncs OrangeFox, builds the miatoll
recovery image, and verifies the compiled identity and release bundle. The verified bundle is retained as an internal
workflow artifact; publishing a public GitHub Release is separately opt-in. Telegram delivery is controlled by its own
input and may be skipped when credentials are unavailable.

> 🛡️ **Partition safety comes first.** miatoll has a dedicated **128 MiB recovery partition**. The builder runs
> `adbd recoveryimage`—never `bootimage`—and rejects an image larger than **134,217,728 bytes**.

## 🚀 Run a build

1. Enable GitHub Actions. To publish a release, allow the workflow token to write repository contents.
2. Open **Actions → OrangeFox Recovery · Xiaomi miatoll → Run workflow**.
3. Choose the Android lunch variant, OrangeFox runtime type, manifest branch, and execution mode.
4. Enable `publish_release` only when the verified build should become a public GitHub Release.
5. Review `send_telegram` and its destination before dispatching. Missing Telegram secrets skip delivery; they do not
   block a build or release.
6. Inspect the retained workflow artifact for build-only runs. Before flashing a published release, verify its
   `MD5SUMS.txt` and the exact device/model instructions.

The workflow runs only on `workflow_dispatch`; it does not build on pushes, pull requests, or a schedule. The miatoll
device tree is fixed to
[`One4Lots/device_xiaomi_miatoll`](https://github.com/One4Lots/device_xiaomi_miatoll/tree/fox_16.0) branch `fox_16.0`.
`sync_branch` selects the OrangeFox manifest branch only.

## 🎛️ Dispatch inputs

| Input                  | Choices / default                                             | Meaning                                                                                                           |
| ---------------------- | ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `runner_os`            | `ubuntu-24.04` **(default)**, `ubuntu-22.04`, `ubuntu-latest` | Selected runner for a full build or setup smoke test. Versioned runner images must pass the compatibility matrix. |
| `android_variant`      | `eng` **(default)**, `userdebug`, `user`                      | Android lunch variant. This is separate from OrangeFox's runtime classification.                                  |
| `fox_build_type`       | `unofficial` **(default)**, `beta`, `stable`                  | Expected OrangeFox type, checked against the built recovery and installer ZIP.                                    |
| `sync_branch`          | `fox_16.0`                                                    | OrangeFox manifest branch.                                                                                        |
| `clean_build`          | `false`                                                       | If true, removes only `out/` (including restored ccache); synced source remains.                                  |
| `execution_mode`       | `full_build` **(default)**                                    | Choose `full_build`, `package_preflight`, or `runner_setup`.                                                      |
| `publish_release`      | `false`                                                       | Publish the verified full-build bundle as a public GitHub Release.                                                |
| `send_telegram`        | `true`                                                        | Attempt one ZIP document post after a successful full build. Missing secrets skip it.                             |
| `telegram_destination` | `personal` **(default)**, `channel`                           | Selects which chat-ID secret to use.                                                                              |

### 🧪 Ubuntu compatibility checks

Every dispatch runs shell checks, the offline regression suite, and a simulated APT package-resolution check on **Ubuntu
22.04 and 24.04**. A separate `ubuntu-latest` probe records the moving alias and is non-blocking. The APT checks install
nothing. The full build is held until both versioned images pass.

- `full_build` performs runner setup, source sync, compilation, and bundle verification. The internal artifact is retained
  even when release publication is disabled; `publish_release` and `send_telegram` independently control public posting.
- `package_preflight` performs non-destructive tests and package-resolution checks without cleaning the runner or
  changing swap.
- `runner_setup` performs destructive hosted-runner cleanup, dependency installation, and 30 GiB swap setup, then
  attempts safe cleanup. It does not sync or compile sources, publish a release, or send a ZIP.

The compatibility gate verifies package resolution and offline tests; it is **not** a complete Android build on every
Ubuntu image. A hosted build, GitHub Release, and live Telegram delivery still need to be observed in actual Actions
runs.

## 🛠️ Build and device guardrails

The build target is fixed to:

```bash
mka -j"$(nproc --all)" \
  FOX_BUILD_TYPE=Stable \
  FOX_VARIANT=FBEv2 \
  OF_CURRENT_BRANCH=fox_16.0 \
  adbd recoveryimage
```

Android lunch variants are `twrp_miatoll-bp2a-eng`, `twrp_miatoll-bp2a-userdebug`, and `twrp_miatoll-bp2a-user`.
OrangeFox type (`Stable`, `Beta`, or `Unofficial`) is selected separately from that Android variant. The selected type
and fixed `FOX_VARIANT=FBEv2` are passed as explicit Make command-line assignments with the two build targets; the
compiled recovery and installer ZIP are then audited against the selected values.

After sync, the workflow attaches the `bootable/recovery` worktree to a local branch named for the selected manifest
branch without moving its pinned commit, then passes that label explicitly as `OF_CURRENT_BRANCH` to Make. The identity
audit reads `recovery/root/system/bin/recovery`, the `recovery` module compiled from `bootable/recovery/twrp.cpp`; it
does not inspect `recovery/root/system/bin/twrp`, which is the separate `orscmd` command wrapper. The audit confirms the
selected branch is compiled instead of `(no branch)`. The separate `ro.build.fox_codebase` date/commit validation
remains unchanged. Before compilation, the workflow validates the miatoll
board settings, the FBEv2 kernel payloads (`Image.gz`, `dtbo`, and raw `dtb`), the selected product/device, and the source
trim policy. It also aligns the device tree's `ro.adb.secure` setting with the selected Android variant (`0` for `eng`,
`1` for `user`/`userdebug`), preventing Android 16 from rejecting conflicting property assignments late in the build.
The original and adjusted property-file hashes and the applied value are recorded in
`device-tree-property-adjustment.json`. After compilation, it checks the installer ZIP and recovery image, then audits
OrangeFox's compiled runtime properties, full release version, FBEv2 variant, selected type, device codename, codebase
property, and recovery branch. It also configures and audits SELinux behavior by Android variant:

| Android variant     | Recovery policy declarations                              | Recovery boot argument           | Expected mode |
| ------------------- | --------------------------------------------------------- | -------------------------------- | ------------- |
| `user`              | No permissive-domain declarations                         | No permissive override           | Enforcing     |
| `eng` / `userdebug` | Seven TWRP recovery domains guarded by `userdebug_or_eng` | `androidboot.selinux=permissive` | Permissive    |

Before compilation, the SELinux preflight verifies the pinned TWRP policy block, checks the prebuilt kernel's embedded
SELinux/command-line configuration, and scans the prebuilt DTB/DTBO for static mode overrides. After compilation, the
workflow inspects the compiled recovery policy and unpacks the final recovery image to check its command line. For
`eng`/`userdebug`, the compiled policy must contain exactly the seven reviewed domains—no missing or additional
permissive domains. Both reports and their hashes are retained in the internal build bundle and checked before
publication.

These are build-artifact checks, **not on-device runtime validation**. The actual Android init/kernel interpretation and
enforcement remain unconfirmed until a device boots the image. For a `user` image, check `getenforce` reports
`Enforcing`, `/sys/fs/selinux/enforce` contains `1`, and `/proc/cmdline` has no permissive SELinux override. For
`eng`/`userdebug`, verify the intended permissive boot argument and `Permissive` mode. Do not describe enforcement as
confirmed until these checks have been performed on-device.

The release version/type are derived from those checked build outputs—not guessed from a prefix or manifest branch.

| Property                      | Required value                                     |
| ----------------------------- | -------------------------------------------------- |
| Platform                      | Qualcomm SM7125 / `atoll`                          |
| Android release configuration | `bp2a` (Android 16)                                |
| Partition layout              | Dynamic; A-only; recovery-as-boot disabled         |
| Recovery partition            | Dedicated 128 MiB (`134217728` bytes)              |
| Kernel payload                | Gzip `Image.gz`, Android DTBO image, raw FDT `dtb` |
| Build target                  | `adbd recoveryimage`; no `bootimage`               |

> ⚠️ Confirm your exact device model, follow device-specific installation instructions, keep a known-good recovery path
> and full backup, and verify the published checksum before flashing. The recovery image is for the recovery
> partition—not `boot`.

## 📥 Source sync and provenance

The build initializes the [OrangeFox manifest](https://gitlab.com/OrangeFox/Manifest.git) with shallow history, writes a
local trim manifest before sync, and uses branch-only project sync without tags or clone bundles. Sync concurrency is
capped and transient failures receive bounded retries. An incomplete or unexpected source tree is never compiled.

The fixed **aggressive** profile omits projects unrelated to the miatoll recovery target:

- **Other device trees:** `device/xiaomi/mondrian`, `device/xiaomi/sm84xx-common`
- **Optional web/remote-storage stack:** `external/ttyd`, `external/libwebsockets`, `external/libuv`, `external/json-c`,
  `external/rclone`
- **Optional toolchains:** `prebuilts/fox-go`, `prebuilts/fox-ndk`, `external/fox-cargo`

Removals are optional so a valid manifest branch does not fail merely because an unrelated project is absent. Required
sources—including `external/foxcli`, `external/rust/android-crates-io`, and `prebuilts/fox-rust`—are retained and
checked after sync. `source-manifest.xml` records pinned project revisions; `ci-trim-manifest.xml` records the exact
applied trim policy; and `build-metadata.json` records device, OrangeFox, runner, build, and artifact provenance.

## 📦 Artifacts and GitHub Release

The build job has read-only repository permissions. A separate publisher job receives `contents: write` only after
bundle upload. It verifies the full release tag, ZIP integrity, checksums, metadata, XML manifests, the recovery-only
target, and the partition-size limit. Existing tags are never overwritten. The publisher creates a draft, checks the
exact public asset list, and publishes only after verification.

Release tags use the full reported OrangeFox version, `miatoll`, the Asia/Dhaka build-start date, and the selected type,
for example `OFox-R12.0_1-miatoll-20261217-unofficial`. There is no run/attempt suffix. If that tag already exists,
publication fails closed rather than replacing it. `Stable` releases are marked latest; `Beta` and `Unofficial` releases
are published as prereleases.

The **public GitHub Release contains exactly three assets**:

1. The flashable OrangeFox installer ZIP.
2. The dedicated-partition recovery image.
3. `MD5SUMS.txt`, covering both binaries.

The Actions artifact bundle also retains `SHA256SUMS.txt`, `build-metadata.json`, both manifest XML files,
`device-tree-property-adjustment.json`, `selinux-configuration.json`, `selinux-audit.json`, and `release-notes.md` for
internal verification and provenance. Those files are **not** attached to the public release.
Artifacts have **7-day retention** and **compression level 0**; setup/build diagnostics are uploaded separately on
failure.

## 📣 Optional Telegram ZIP post

The Telegram job runs only after a successful full build and can send **one document post with the ZIP attached**. It
does not send start, failure, or separate status messages. The caption contains only: device, variant, OrangeFox
version, codebase version, build time, ZIP size, date, and ZIP MD5. Delivery is best-effort and is independent of
release publication.

Add these repository secrets under **Settings → Secrets and variables → Actions**:

- `TELEGRAM_BOT_TOKEN` — bot token.
- `TELEGRAM_PERSONAL_CHAT_ID` — numeric personal or group chat ID.
- `TELEGRAM_CHANNEL_ID` — channel ID or `@channel` username.
- `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` — required only when the ZIP is larger than 50 MiB and the local Bot API
  server is needed.

For ZIPs up to 50 MiB, the workflow uses Telegram's cloud Bot API. For larger ZIPs, it builds the official local
Telegram Bot API server from a pinned source commit, releases the cloud session before startup, serves the upload over
loopback using a local file URI, and releases the temporary local session before shutdown. Large uploads require the API
ID/hash secrets and are limited to **2,000,000,000 bytes**. Switching a bot to the local server temporarily affects
cloud-API availability; Telegram documents a 10-minute cloud API restriction after logout. Missing or invalid
credentials, unsupported size, or a failed upload are reported without printing bot tokens or chat IDs; they do not fail
the Android build or release.

## 💽 Runner cleanup, storage, and swap

`scripts/setup_runner.sh` is restricted to GitHub-hosted Actions runners and exits before cleanup on other environments.
It removes unused hosted-runner SDKs, toolchains, caches, optional services, and explicitly classified packages while
preserving GitHub Actions runtimes, Java, Node, system Python, Git, GitHub CLI, and Android build requirements. It stops
optional services and verifies they are inactive before deleting their data. It never runs `apt autoremove`.

The shared required-package list is also used by the non-installing Ubuntu compatibility probe. Setup logs resolved
image information and measured storage before/after cleanup and dependency installation.

The runner-provided `/swapfile` is checked against `/proc/swaps`, disabled with `swapoff` if active, verified inactive,
and only then removed. If it cannot be safely removed, setup stops without blindly changing ownership or file
attributes. A unique additional **30 GiB** swapfile is allocated with `fallocate` and a `dd` fallback. At least **31 GiB
of exact free bytes** is required before allocation, including a 1 GiB margin; the requested size is never silently
reduced. Temporary swap is removed only after `/proc/swaps` confirms it is inactive.

Build timestamps use Asia/Dhaka time (`UTC+06:00`). The miatoll `fox_16.0` ccache is capped at 10 GiB and stored below
writable `out/`, where Android's build sandbox can update it without weakening source-tree protections. The workflow
reports measured disk headroom, but a warning does not guarantee a large sync and compile will fit.

## 🗂️ Repository layout

```text
.
├── .github/workflows/build-orangefox.yml
├── scripts/
│   ├── align_miatoll_system_properties.py
│   ├── audit_miatoll_selinux.py
│   ├── build_telegram_bot_api.sh
│   ├── configure_miatoll_selinux.py
│   ├── extract_orangefox_properties.py
│   ├── notify_telegram.py
│   ├── prepare_minimal_manifest.py
│   ├── runner_cleanup_utils.sh
│   ├── setup_runner.sh
│   ├── swap_utils.sh
│   ├── sync_and_build.sh
│   ├── validate_runner_packages.sh
│   └── verify_release_bundle.py
├── tests/
│   ├── test_build_environment.py
│   ├── test_build_release_notes.py
│   ├── test_extract_orangefox_properties.py
│   ├── test_audit_miatoll_selinux.py
│   ├── test_miatoll_selinux.py
│   ├── test_miatoll_system_properties.py
│   ├── test_minimal_manifest.py
│   ├── test_notify_telegram.py
│   ├── test_runner_cleanup.py
│   ├── test_swap_utils.py
│   ├── test_verify_release_bundle.py
│   └── test_workflow_contract.py
├── .gitignore
└── README.md
```

## ✅ Local checks

Run safe, offline tests before changing runner, build, or release logic:

```bash
for script in scripts/*.sh; do bash -n "$script"; done
python3 -B -m unittest discover -s tests -v
```

These checks do not run destructive runner setup, allocate swap, contact Telegram, sync Android sources, compile
OrangeFox, or publish a release. Large-file Telegram migration and delivery, the hosted build, and release publication
still require validation in GitHub Actions.

## 🩺 Troubleshooting

| Symptom                                          | What to inspect                                                                                                                                                     |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Ubuntu 22.04/24.04 compatibility gate fails      | Review APT simulation output and the shared package list in `scripts/runner_cleanup_utils.sh`. The full build is held until both versioned images pass.             |
| `ubuntu-latest` probe fails                      | Check the resolved image. The moving-alias probe is informational; versioned Ubuntu runners are the required gate.                                                  |
| Swap cleanup cannot remove `/swapfile`           | Inspect the active-swap check, `swapoff` result, and `stat`/`lsattr` diagnostics. Setup refuses to unlink active or unexpected paths.                               |
| 30 GiB swap cannot be allocated                  | Check exact free space on the selected filesystem. At least 31 GiB is required; setup does not shrink the allocation.                                               |
| Sync fails or a required source path is missing  | Review bounded `repo sync` retries and the trim manifest. Missing required paths or surviving trim targets stop the build.                                          |
| Android 16 reports a duplicate `ro.adb.secure`   | Check `device-tree-property-adjustment.json`. The pre-build script aligns the explicit device-tree value with the selected `eng`/`userdebug`/`user` default.        |
| Device-tree or runtime identity validation fails | Confirm the `fox_16.0` miatoll branch and FBEv2 LFS payloads. The selected OrangeFox type/version must match both the compiled recovery and installer ZIP.          |
| ccache reports `Read-only file system`           | Keep `CCACHE_DIR` below writable `OUT_DIR`; this workflow stores it under `out/ccache/`.                                                                            |
| `ENOSPC` during sync/build                       | Compare `df` snapshots. Hosted storage varies; a dedicated SSD-backed self-hosted runner may be needed, but destructive cleanup intentionally refuses to run there. |
| Release publication is denied                    | Check repository/organization Actions permissions and allow the publisher job's `GITHUB_TOKEN` to write contents.                                                   |
| A release tag already exists                     | The workflow refuses to overwrite it. Choose another build date/version or resolve the existing release deliberately; no run-ID suffix is added automatically.      |
| Telegram delivery is skipped                     | Check `send_telegram`, the selected destination secret, and (for ZIPs over 50 MiB) API ID/hash. The build and release can succeed without Telegram.                 |
| A large ZIP fails after `logOut`                 | Review the local Bot API build/start logs and credentials. The bot may be unable to use the cloud API for 10 minutes after logout.                                  |
| Recovery image exceeds 128 MiB                   | The image is rejected. Do not bypass the guard or flash it to `boot`.                                                                                               |

---

**Build responsibly.** Verify the device, release notes, and MD5 checksum before installation.

[workflow-badge]: https://github.com/One4Lots/Recovery-Builder/actions/workflows/build-orangefox.yml/badge.svg
[workflow-link]: https://github.com/One4Lots/Recovery-Builder/actions/workflows/build-orangefox.yml
