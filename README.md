# OrangeFox Recovery Builder for Xiaomi miatoll

A manually dispatched GitHub Actions project that syncs OrangeFox `fox_16.0`, builds the Android 16 (`bp2a`) recovery
image for Xiaomi miatoll, and verifies the build before packaging. The workflow is designed to fail early on source,
identity, policy, package, or artifact mismatches. External repository availability, upstream changes, hosted-runner
capacity, and a successful device boot cannot be guaranteed.

## Safety and release defaults

- The target is miatoll's dedicated **128 MiB recovery partition**. The build requests `adbd recoveryimage`, never
  `bootimage`, and rejects an image larger than **134,217,728 bytes**.
- `publish_release` and `send_telegram` both default to **false**. Public release publication and Telegram delivery
  require explicit opt-in at dispatch.
- The default run builds Android `eng` and reports OrangeFox `Unofficial`; those are separate classifications.
- SELinux checks validate build artifacts, not device runtime behavior. No release claims on-device SELinux enforcement.

Before flashing, verify the exact device model, read device-specific installation instructions, keep a known-good
recovery path and full backup, and check the published checksum. The recovery image is for the recovery partition, not
`boot`.

## Run a workflow

1. Open **Actions → OrangeFox Recovery · Xiaomi miatoll → Run workflow**.
2. Choose the runner, Android variant, OrangeFox type, manifest branch, and execution mode.
3. Leave `publish_release` and `send_telegram` disabled for a verification-only run.
4. Review the job summary and retained artifact. Public publishing and Telegram are separate, opt-in jobs.

The workflow runs on `workflow_dispatch` only. It does not start an Android build on pushes, pull requests, or a
schedule. The miatoll device tree is fixed to [`One4Lots/device_xiaomi_miatoll`](https://github.com/One4Lots/device_xiaomi_miatoll/tree/fox_16.0)
branch `fox_16.0`; `sync_branch` selects the OrangeFox manifest branch only.

### Dispatch inputs

| Input                  | Default        | Purpose                                                               |
| ---------------------- | -------------- | --------------------------------------------------------------------- |
| `runner_os`            | `ubuntu-24.04` | Use Ubuntu 22.04 or 24.04; `ubuntu-latest` is an informational probe. |
| `android_variant`      | `eng`          | Android lunch variant: `eng`, `userdebug`, or `user`.                 |
| `fox_build_type`       | `unofficial`   | OrangeFox runtime type: `stable`, `beta`, or `unofficial`.            |
| `sync_branch`          | `fox_16.0`     | OrangeFox manifest branch.                                            |
| `clean_build`          | `false`        | Remove only `out/`; the synced source tree is retained.               |
| `execution_mode`       | `full_build`   | Choose `full_build`, `package_preflight`, or `runner_setup`.          |
| `publish_release`      | `false`        | Publish a verified public GitHub Release.                             |
| `send_telegram`        | `false`        | Send one successful-build ZIP post. Explicit opt-in only.             |
| `telegram_destination` | `personal`     | Select the personal or channel destination secret.                    |

### Execution modes and gates

Every dispatch runs a repository-quality job and a compatibility matrix. The quality job installs pinned ShellCheck,
Ruff, Mypy, and Bandit tools in an isolated Python environment, checks shell syntax and the offline regression suite,
and applies Python style, type, and security checks. Documentation uses pinned Prettier and Markdownlint; Actionlint
validates the workflow and its embedded shell. Ubuntu 22.04 and 24.04 run tests and a non-installing APT
package-resolution check. A separate `ubuntu-latest` probe is informational and non-blocking. The full build waits for
the quality job and both versioned Ubuntu checks to pass.
These gates are useful preflight checks, not a full Android build on every Ubuntu image.

- **`full_build`** performs runner setup, source checks, compilation, and artifact verification. It retains an internal
  workflow artifact even when public release and Telegram delivery are disabled.
- **`package_preflight`** runs tests and package-resolution checks without installing Android runner dependencies,
  changing swap, syncing Android sources, or compiling. The separate quality job uses an ephemeral Python environment for
  its pinned tools.
- **`runner_setup`** performs destructive cleanup of a GitHub-hosted runner, installs dependencies, and configures
  temporary swap, then attempts safe cleanup. It does not sync or compile Android sources.

A full build has a six-hour job timeout. Build phases record start/completion, elapsed duration, and the active failure
phase in `build.log` and the Actions summary. The pinned recovery-source contract is checked before the full manifest
sync and compile; compiled runtime identity is checked immediately after compilation. These gates reduce avoidable late
failures but cannot eliminate failures caused by upstream source changes, network outages, resource limits, or Android
build behavior.

## Build and early-failure checks

The target is fixed to `twrp_miatoll-bp2a-{eng,userdebug,user}` and the Make invocation is equivalent to:

```bash
mka -j"$(nproc --all)" \
  FOX_BUILD_TYPE=Stable \
  FOX_VARIANT=FBEv2 \
  OF_CURRENT_BRANCH=fox_16.0 \
  adbd recoveryimage
```

After manifest initialization and creation of the optional-project trim manifest, the workflow syncs the pinned
`bootable/recovery` project first. It checks that the recovery module compiles `twrp.cpp`, installs to the audited runtime
path, includes `orangefox.mk`, and contains the expected identity-property and branch wiring. The project commit is
recorded. The remaining manifest is then synced, and the workflow refuses to compile if the recovery project changed
from the preflighted commit. This catches source-contract problems before the expensive Android build.

The full source sync has bounded retries and is followed by checks for required and excluded projects, device-tree
configuration, FBEv2 kernel payloads, product/lunch selection, and variant-specific settings. The build audits the
compiled executable at `recovery/root/system/bin/recovery`; the separate `recovery/root/system/bin/twrp` file is an
`orscmd` command wrapper, not the recovery runtime. Runtime identity, installer metadata, SELinux policy, final image
command line, image size, and checksums are verified before packaging.

### SELinux and device properties

The workflow configures and audits recovery SELinux behavior by Android variant:

| Android variant    | Recovery policy                                                                                       | Recovery boot argument           | Expected mode |
| ------------------ | ----------------------------------------------------------------------------------------------------- | -------------------------------- | ------------- |
| `user`             | No permissive recovery-domain declarations                                                            | No permissive override           | Enforcing     |
| `eng`, `userdebug` | Exactly `recovery`, `init`, `logd`, `adbd`, `fastbootd`, and `ueventd`, guarded by `userdebug_or_eng` | `androidboot.selinux=permissive` | Permissive    |

The pre-build checks inspect the source policy, kernel SELinux support and command line, and DTB/DTBO mode overrides.
The post-build checks inspect the compiled policy and unpack the recovery image to validate its command line. These are
**build-artifact checks only**. Actual init/kernel interpretation and enforcement require booting a device and remain
unverified. For a `user` build, verify `getenforce`, `/sys/fs/selinux/enforce`, and `/proc/cmdline` on-device before
claiming runtime enforcement.

The device tree's `ro.adb.secure` is aligned to the selected Android variant (`0` for `eng`, `1` for `userdebug` and
`user`) to avoid conflicting property assignments. The original and adjusted values and file hashes are recorded in
`device-tree-property-adjustment.json`.

## Source sync and provenance

The workflow initializes the [OrangeFox manifest](https://gitlab.com/OrangeFox/Manifest.git) with shallow history and
uses a local manifest to omit optional projects unrelated to miatoll recovery. The trim manifest is written before sync;
required source paths are checked afterward. No incomplete or unexpected source tree is compiled.

The aggressive trim profile removes only optional entries:

- Reference device trees: `device/xiaomi/mondrian`, `device/xiaomi/sm84xx-common`
- Optional web and remote-storage projects: `external/ttyd`, `external/libwebsockets`, `external/libuv`,
  `external/json-c`, `external/rclone`
- Optional toolchains: `prebuilts/fox-go`, `prebuilts/fox-ndk`, `external/fox-cargo`

Required projects, including `external/foxcli`, `external/rust/android-crates-io`, and `prebuilts/fox-rust`, are retained
and verified after sync. The resolved project revisions, build identity, device-tree property report, SELinux reports,
runner information, and artifact digests are recorded for provenance.

## Artifacts and publication

The internal Actions artifact retains the installer ZIP, recovery image, `MD5SUMS.txt`, `SHA256SUMS.txt`,
`build-metadata.json`, `source-manifest.xml`, `ci-trim-manifest.xml`, device-tree and SELinux reports, and
`release-notes.md`. Artifacts are retained for seven days without additional compression.

The publisher runs only after a successful full build and only when `publish_release` is explicitly enabled. It validates
the full version/type, metadata, bounded UTF-8 XML manifests (DTD/entity declarations are rejected), checksums,
recovery-only target, and partition-size limit. Existing tags are never overwritten. A public release contains exactly
three assets:

1. The flashable OrangeFox installer ZIP.
2. The dedicated-partition recovery image.
3. `MD5SUMS.txt`, covering both binaries.

Release tags use the full OrangeFox version, `miatoll`, the Dhaka build-start date, and selected type, for example
`OFox-R12.0_1-miatoll-20261217-unofficial`. `Stable` is marked latest; `Beta` and `Unofficial` are prereleases. If a tag
already exists, publication fails rather than replacing it.

## Optional Telegram delivery

Telegram is disabled by default and runs only after a successful full build when `send_telegram` is explicitly enabled.
It sends one ZIP document post, not start/failure messages. Missing credentials or upload failures do not fail the Android
build or release.

Configure these repository Actions secrets only if delivery is wanted:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_PERSONAL_CHAT_ID`
- `TELEGRAM_CHANNEL_ID`
- `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` for ZIPs larger than 50 MiB

Up to 50 MiB, uploads use Telegram's cloud Bot API. Larger ZIPs use the pinned local Bot API server, require the API
ID/hash, and are limited to 2,000,000,000 bytes. Switching to the local server temporarily affects cloud API access; the
workflow logs the migration and cleanup outcome without printing credentials.

## Runner cleanup, storage, and cache

Destructive setup is restricted to GitHub-hosted Actions runners. It removes explicitly classified unused packages and
payloads, preserves Android build requirements and Actions runtimes, and never runs `apt autoremove`. The runner-provided
`/swapfile` is deactivated and verified inactive before removal. Setup requires at least **31 GiB** of free space before
allocating a fixed **30 GiB** temporary swapfile; it does not silently reduce the allocation. Swap is removed only after
`/proc/swaps` confirms it is inactive.

`clean_build=true` removes only `out/`, including restored ccache; synced source remains. The miatoll `fox_16.0` ccache
is capped at 10 GiB under writable `out/ccache/`. Hosted-runner storage varies, so measured free space and cache status
are reported but do not guarantee that a large sync and compile will fit.

## Repository layout

```text
.
├── .github/workflows/build-orangefox.yml
├── scripts/
│   ├── align_miatoll_system_properties.py
│   ├── audit_miatoll_selinux.py
│   ├── build_artifacts.py
│   ├── build_telegram_bot_api.sh
│   ├── configure_miatoll_selinux.py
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
│   ├── test_audit_miatoll_selinux.py
│   ├── test_build_environment.py
│   ├── test_build_release_notes.py
│   ├── test_extract_orangefox_properties.py
│   ├── test_miatoll_selinux.py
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
└── README.md
```

## Local validation

The production build and destructive runner setup are not required to run the project checks. Use an isolated Python
environment for the pinned Python development tools, then run both validation scripts:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --requirement requirements-dev.txt
bash scripts/validate_project.sh
bash scripts/validate_docs.sh
```

`validate_project.sh` checks shell syntax and ShellCheck, runs the standard-library `unittest` suite, checks Ruff
style/formatting and Mypy types, and runs Bandit on Python scripts. `validate_docs.sh` checks Markdown with pinned
Prettier/Markdownlint tools and the workflow with Prettier/Actionlint; npm may download the tools on first use. Neither
script allocates swap, cleans a runner, syncs Android sources, compiles,
publishes a release, or contacts Telegram. Compatibility gates also test package resolution; they do not replace a full
hosted Android build or on-device validation.

## Troubleshooting

| Symptom                                          | What to inspect                                                                                                                     |
| ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------- |
| Quality job fails                                | Review the tests, ShellCheck, Ruff, Mypy, or Bandit output; run `bash scripts/validate_project.sh` locally.                         |
| Ubuntu compatibility gate fails                  | Review simulated APT resolution and `scripts/runner_cleanup_utils.sh`; the full build is held.                                      |
| Early recovery-source preflight fails            | Check the manifest branch's `bootable/recovery/Android.mk`, `twrp.cpp`, and `orangefox.mk` wiring. No full sync or compile follows. |
| Full sync reports missing required paths         | Review `ci-trim-manifest.xml` and the required source list in `scripts/prepare_minimal_manifest.py`.                                |
| Device-tree identity or payload validation fails | Confirm the `fox_16.0` miatoll branch and FBEv2 `Image.gz`, DTBO, and raw DTB payloads.                                             |
| `ro.adb.secure` is rejected                      | Inspect `device-tree-property-adjustment.json` for the selected Android variant and source-file hashes.                             |
| `ENOSPC` during source sync or compilation       | Review the build log's filesystem snapshots. Hosted storage varies; a suitable SSD-backed runner may be needed.                     |
| Recovery image exceeds 128 MiB                   | The artifact is rejected. Do not bypass the guard or flash it to `boot`.                                                            |
| Release publication is denied                    | Check Actions permissions and allow the publisher job's `GITHUB_TOKEN` to write repository contents.                                |
| A release tag already exists                     | The workflow fails closed; it does not overwrite the existing tag or append a run ID.                                               |
| Telegram delivery is skipped or fails            | Check the opt-in input and required destination/API secrets; build and release verification remain independent.                     |

---

**Build responsibly.** Verify device compatibility, installation instructions, and checksums before flashing.
