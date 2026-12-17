# 🦊 OrangeFox Recovery Builder for Xiaomi miatoll

A manually dispatched GitHub Actions project that syncs OrangeFox `fox_16.0`, builds the Android 16 (`bp2a`) recovery
image for Xiaomi miatoll, and verifies the build before packaging. The workflow checks source, device identity, required
packages, release metadata, and artifact safety. External repository availability, upstream changes, hosted-runner
capacity, and a successful device boot cannot be guaranteed.

## 🛡️ Safety and release defaults

- The Android product targets are `adbd recoveryimage`. miatoll has a dedicated **128 MiB recovery partition**; the
  build never requests `bootimage` and rejects a recovery image larger than **134,217,728 bytes**.
- `publish_release` and `send_telegram` default to **false**. Public publication and Telegram delivery require explicit
  opt-in at dispatch.
- The default Android lunch variant is `eng`; the default OrangeFox release classification is `Stable`. They are
  independent settings.
- The selected Android source tree supplies SELinux policy. This project leaves it unchanged and does not select or
  require enforcing or permissive behavior.

Before flashing, verify the exact device model, read device-specific installation instructions, keep a known-good
recovery path and full backup, and verify the published checksum. The image is for the dedicated recovery partition,
not `boot`.

## 🚀 Run a workflow

1. Open **Actions → OrangeFox Recovery · Xiaomi miatoll → Run workflow**.
2. Choose the Android variant, OrangeFox type, manifest branch, and execution mode. Every hosted job uses
   `ubuntu-latest`.
3. Leave `publish_release` and `send_telegram` disabled for a verification-only run.
4. Review the job summary and retained artifact. Publishing and Telegram are separate, opt-in jobs.

The workflow runs on `workflow_dispatch` only; it does not start an Android build on pushes, pull requests, or a
schedule. The miatoll device tree is fixed to [`One4Lots/device_xiaomi_miatoll`](https://github.com/One4Lots/device_xiaomi_miatoll/tree/fox_16.0)
branch `fox_16.0`. `sync_branch` selects the OrangeFox manifest branch only.

### 🧭 Dispatch inputs

| Input                  | Default      | Purpose                                                      |
| ---------------------- | ------------ | ------------------------------------------------------------ |
| `android_variant`      | `eng`        | Android lunch variant: `eng` or `userdebug`.                 |
| `fox_build_type`       | `stable`     | OrangeFox runtime type: `stable`, `beta`, or `unofficial`.   |
| `sync_branch`          | `fox_16.0`   | OrangeFox manifest branch.                                   |
| `clean_build`          | `false`      | Remove only `out/`; the synced source tree is retained.      |
| `execution_mode`       | `full_build` | Choose `full_build`, `package_preflight`, or `runner_setup`. |
| `publish_release`      | `false`      | Publish a verified public GitHub Release.                    |
| `send_telegram`        | `false`      | Send one successful-build ZIP post. Explicit opt-in only.    |
| `telegram_destination` | `personal`   | Select the personal or channel destination secret.           |

### ⚙️ Execution modes and gates

Every hosted job runs on `ubuntu-latest`. A single repository-quality job installs pinned ShellCheck, Ruff, Mypy, and
Bandit tools in an isolated Python environment, then checks shell syntax, the offline regression suite, Python
formatting/types, and security findings. It also validates Markdown/workflow formatting with pinned Prettier,
Markdownlint, and Actionlint, then simulates installation of the required Android packages. The build waits for this job;
no duplicate test or package-probe jobs run. These checks do not perform a full Android compile.

- **`full_build`** performs runner setup, source checks, compilation, and artifact verification. It retains an internal
  workflow artifact even when public release and Telegram delivery are disabled.
- **`package_preflight`** runs that same quality and package-resolution job without installing Android runner
  dependencies, changing swap, syncing Android sources, or compiling.
- **`runner_setup`** performs destructive cleanup of a GitHub-hosted runner, installs dependencies, and configures
  temporary swap, then attempts safe cleanup. It does not sync or compile Android sources.

A full build has a six-hour job timeout. Build phases record start/completion, elapsed duration, and the active failure
phase in `build.log` and the Actions summary. The pinned recovery-source contract is checked before the full manifest
sync and compile; compiled runtime identity is checked after compilation. These gates reduce avoidable late failures but
cannot eliminate issues caused by upstream changes, network outages, resource limits, or Android build behavior.

## 🏗️ Build and source checks

The Android lunch target is `twrp_miatoll-bp2a-eng` or `twrp_miatoll-bp2a-userdebug`. The build invokes the recovery ADB
and image targets only:

```bash
mka -j"$(nproc --all)" \\
  FOX_BUILD_TYPE=Stable \\
  FOX_VARIANT=FBEv2 \\
  OF_CURRENT_BRANCH=fox_16.0 \\
  adbd recoveryimage
```

After manifest initialization and creation of the optional-project trim manifest, the workflow syncs the pinned
`bootable/recovery` project first. It checks the recovery module's `twrp.cpp`, runtime installation path, `orangefox.mk`,
and identity-property/branch wiring, then records the project commit. The remaining manifest is synced afterward; the
workflow refuses to compile if the recovery project changed from the preflighted commit.

The full source sync has bounded retries and is followed by required/excluded project checks, device-tree configuration,
FBEv2 kernel payload checks, and product/lunch validation. The split FBEv2 payload is `Image.gz` + Android DTBO + raw
FDT `dtb`, passed directly to mkbootimg as `--dtb`. The build validates the executable at
`recovery/root/system/bin/recovery`; `recovery/root/system/bin/twrp` is an `orscmd` command wrapper, not the recovery
runtime. OrangeFox identity, installer metadata, image size, and checksums are verified before packaging.

### 🔐 SELinux policy and device properties

The Android source tree selected by the manifest supplies SELinux policy for the build. Recovery-Builder leaves that
policy unchanged: it adds no project policy declarations, injects no SELinux kernel arguments, and does not inspect,
configure, audit, or publish policy/mode reports. It does not require a particular enforcing or permissive state. The
resulting behavior comes from the selected source tree and its normal Android build configuration.

The device tree's `ro.adb.secure` property is aligned with the selected Android variant (`0` for `eng`, `1` for
`userdebug`) to avoid conflicting property assignments. The original and adjusted values and file hashes are recorded in
`device-tree-property-adjustment.json`; this is separate from SELinux policy handling.

## 🔄 Source sync and provenance

The workflow initializes the [OrangeFox manifest](https://gitlab.com/OrangeFox/Manifest.git) with shallow history and
uses a local manifest to omit optional projects unrelated to miatoll recovery. The trim manifest is written before sync;
required source paths are checked afterward. An incomplete or unexpected source tree is not compiled.

The aggressive trim profile removes only optional entries:

- Reference device trees: `device/xiaomi/mondrian`, `device/xiaomi/sm84xx-common`
- Optional web and remote-storage projects: `external/ttyd`, `external/libwebsockets`, `external/libuv`,
  `external/json-c`, `external/rclone`
- Optional toolchains: `prebuilts/fox-go`, `prebuilts/fox-ndk`, `external/fox-cargo`

Required projects, including `external/foxcli`, `external/rust/android-crates-io`, and `prebuilts/fox-rust`, are retained
and verified after sync. Resolved project revisions, build identity, device-tree property provenance, runner information,
and artifact digests are recorded.

## 📦 Artifacts and publication

The internal Actions artifact retains the installer ZIP, recovery image, `MD5SUMS.txt`, `SHA256SUMS.txt`,
`build-metadata.json`, `source-manifest.xml`, `ci-trim-manifest.xml`, the device-tree property report, and
`release-notes.md`. There are no project-generated SELinux policy or mode reports. Artifacts are retained for seven days
without additional compression.

The publisher runs only after a successful full build and only when `publish_release` is enabled. It validates the full
version/type, build metadata, bounded UTF-8 XML manifests (DTD/entity declarations are rejected), checksums,
recovery-only target, and partition-size limit. Existing tags are never overwritten. A public release contains exactly
three assets:

1. The flashable OrangeFox installer ZIP.
2. The dedicated-partition recovery image.
3. `MD5SUMS.txt`, covering both binaries.

Release tags use the full OrangeFox version, `miatoll`, the Dhaka build-start date, and selected type, for example
`OFox-R12.0_1-miatoll-20261216-unofficial`. `Stable` is marked latest; `Beta` and `Unofficial` are prereleases. If a tag
already exists, publication fails rather than replacing it.

## 📲 Optional Telegram delivery

Telegram is disabled by default and runs only after a successful full build when `send_telegram` is enabled. It sends
one ZIP document post and no start, failure, or separate status messages. Personal posts keep the success heading;
channel posts omit it. Both retain the established label emojis, long-form date, a blank line before the hash label, and
the actual ZIP MD5 in code formatting. Missing credentials or upload failures do not fail the Android build or release.

Configure these repository Actions secrets only if delivery is wanted:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_PERSONAL_CHAT_ID`
- `TELEGRAM_CHANNEL_ID`
- `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` for ZIPs larger than 50 MiB

Uploads up to 50 MiB use Telegram's cloud Bot API. Larger ZIPs use the local Bot API server built from the pinned
upstream revision, require the API ID/hash, and are limited to 2,000,000,000 bytes. Switching to the local server
temporarily affects cloud API access; the workflow records migration and cleanup outcomes without printing credentials.

## 🧹 Runner cleanup, storage, and cache

Destructive setup is restricted to GitHub-hosted Actions runners. It removes explicitly classified unused packages and
payloads, preserves Android build requirements and Actions runtimes, and never runs `apt autoremove`. The runner-provided
`/swapfile` is deactivated and verified inactive before removal. Setup requires at least **31 GiB** of free space before
allocating a fixed **30 GiB** temporary swapfile; it does not silently reduce the allocation. Swap is removed only after
`/proc/swaps` confirms it is inactive.

`clean_build=true` removes only `out/`, including restored ccache; synced source remains. The miatoll `fox_16.0` ccache
is capped at 10 GiB under writable `out/ccache/`. Hosted-runner storage varies; reported free space and cache status do
not guarantee that a large sync and compile will fit.

## 🗂️ Repository layout

```text
.
├── .github/workflows/build-orangefox.yml
├── scripts/
│   ├── align_miatoll_system_properties.py
│   ├── build_artifacts.py
│   ├── build_telegram_bot_api.sh
│   ├── extract_orangefox_properties.py
│   ├── notify_telegram.py
│   ├── prepare_minimal_manifest.py
│   ├── runner_cleanup_utils.sh
│   ├── setup_runner.sh
│   ├── swap_utils.sh
│   ├── sync_and_build.sh
│   ├── validate_docs.sh
│   ├── validate_project.sh
│   ├── validate_runner_packages.sh
│   ├── verify_release_bundle.py
│   └── xml_safety.py
├── tests/
│   ├── test_build_environment.py
│   ├── test_build_release_notes.py
│   ├── test_extract_orangefox_properties.py
│   ├── test_miatoll_system_properties.py
│   ├── test_minimal_manifest.py
│   ├── test_notify_telegram.py
│   ├── test_runner_cleanup.py
│   ├── test_swap_utils.py
│   ├── test_verify_release_bundle.py
│   ├── test_workflow_contract.py
│   └── test_xml_safety.py
├── pyproject.toml
├── requirements-dev.txt
├── .gitignore
├── .markdownlint-cli2.jsonc
└── README.md
```

## ✅ Local validation

The production build and destructive runner setup are not required to run the project checks. Use Python 3.10 or newer
in an isolated environment for the pinned development tools:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --requirement requirements-dev.txt
bash scripts/validate_project.sh
bash scripts/validate_docs.sh
```

`validate_project.sh` checks shell syntax and ShellCheck, runs the standard-library `unittest` suite, checks Ruff
formatting and Mypy types, and runs Bandit on Python scripts. `validate_docs.sh` checks Markdown and workflow formatting
with pinned Prettier/Markdownlint tools and Actionlint; npm may download the tools on first use. Neither script allocates
swap, cleans a runner, syncs Android sources, compiles, publishes a release, or contacts Telegram. The package gate is
also only a preflight; it does not replace a full hosted Android build.

## 🛠️ Troubleshooting

| Symptom                                          | What to inspect                                                                                                   |
| ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| Quality job fails                                | Review tests, ShellCheck, Ruff, Mypy, or Bandit output; run `bash scripts/validate_project.sh` locally.           |
| Ubuntu latest package gate fails                 | Review simulated APT resolution and `scripts/runner_cleanup_utils.sh`; the full build is held.                    |
| Early recovery-source preflight fails            | Check the manifest branch's `bootable/recovery/Android.mk`, `twrp.cpp`, and `orangefox.mk` wiring.                |
| Full sync reports missing required paths         | Review `ci-trim-manifest.xml` and the required source list in `scripts/prepare_minimal_manifest.py`.              |
| Device-tree identity or payload validation fails | Confirm the `fox_16.0` miatoll branch and FBEv2 `Image.gz`, DTBO, and raw DTB payloads.                           |
| `ro.adb.secure` is rejected                      | Inspect `device-tree-property-adjustment.json` for the selected `eng`/`userdebug` variant and source-file hashes. |
| `ENOSPC` during source sync or compilation       | Review build-log filesystem snapshots. Hosted storage varies; a suitable SSD-backed runner may be needed.         |
| Recovery image exceeds 128 MiB                   | The artifact is rejected. Do not bypass the guard or flash it to `boot`.                                          |
| Release publication is denied                    | Check Actions permissions and allow the publisher job's `GITHUB_TOKEN` to write repository contents.              |
| A release tag already exists                     | The workflow fails closed; it does not overwrite the existing tag or append a run ID.                             |
| Telegram delivery is skipped or fails            | Check the opt-in input and required destination/API secrets; build and release verification remain independent.   |

---

**🦊 Build responsibly.** Verify device compatibility, installation instructions, and checksums before flashing.
