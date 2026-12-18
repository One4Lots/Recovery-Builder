#!/usr/bin/env python3
"""Write validated build provenance and human-readable release notes."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

BUILD_TYPES = {"Stable", "Beta", "Unofficial"}
ANDROID_VARIANTS = {"eng", "userdebug", "user"}
SHA1_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
MD5_PATTERN = re.compile(r"[0-9a-f]{32}\Z")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


class BuildArtifactError(ValueError):
    """Build provenance cannot be written because required data is invalid."""


def _optional(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name, "")
    if "\n" in value or "\r" in value or "\0" in value:
        raise BuildArtifactError(f"Build metadata contains control characters: {name}.")
    return value.strip()


def _required(environment: Mapping[str, str], name: str) -> str:
    value = _optional(environment, name)
    if not value:
        raise BuildArtifactError(f"Required build metadata is missing: {name}.")
    return value


def _integer(environment: Mapping[str, str], name: str, *, allow_zero: bool) -> int:
    value = _required(environment, name)
    if not re.fullmatch(r"[0-9]+", value):
        raise BuildArtifactError(
            f"Build metadata must be a non-negative integer: {name}."
        )
    parsed = int(value)
    if not allow_zero and parsed == 0:
        raise BuildArtifactError(f"Build metadata must be greater than zero: {name}.")
    return parsed


def _validate_digest(
    environment: Mapping[str, str], name: str, pattern: re.Pattern[str]
) -> str:
    value = _required(environment, name)
    if not pattern.fullmatch(value):
        raise BuildArtifactError(f"Build metadata has an invalid digest: {name}.")
    return value


def build_metadata(environment: Mapping[str, str]) -> dict[str, Any]:
    """Construct the stable internal metadata schema from validated build facts."""
    device = _required(environment, "META_DEVICE_CODENAME")
    if device != "miatoll":
        raise BuildArtifactError("This build-artifact writer only supports miatoll.")

    fox_type = _required(environment, "META_FOX_BUILD_TYPE")
    if fox_type not in BUILD_TYPES:
        raise BuildArtifactError(
            "OrangeFox build type must be Stable, Beta, or Unofficial."
        )
    fox_variant = _required(environment, "META_FOX_VARIANT")
    if fox_variant != "FBEv2":
        raise BuildArtifactError("OrangeFox variant must be FBEv2 for miatoll.")

    android_variant = _required(environment, "META_ANDROID_VARIANT")
    if android_variant not in ANDROID_VARIANTS:
        raise BuildArtifactError(
            "Android build variant must be eng, userdebug, or user."
        )
    selinux_mode = _required(environment, "META_SELINUX_RUNTIME_MODE")
    expected_selinux_mode = "enforcing" if android_variant == "user" else "permissive"
    if selinux_mode != expected_selinux_mode:
        raise BuildArtifactError(
            "SELinux mode does not match the selected Android variant "
            f"({android_variant} requires {expected_selinux_mode})."
        )

    if _required(environment, "META_BUILD_TARGET") != "recoveryimage":
        raise BuildArtifactError("The build target must remain recoveryimage.")

    release_config = _required(environment, "META_ANDROID_RELEASE_CONFIG")
    if release_config != "bp2a":
        raise BuildArtifactError(
            "The miatoll Android release configuration must be bp2a."
        )
    lunch_target = _required(environment, "META_LUNCH_TARGET")
    expected_lunch_target = f"twrp_miatoll-{release_config}-{android_variant}"
    if lunch_target != expected_lunch_target:
        raise BuildArtifactError(
            "Android lunch target does not match the selected variant."
        )

    manifest_branch = _required(environment, "META_MANIFEST_BRANCH")
    recovery_branch = _required(environment, "META_RECOVERY_WORKTREE_BRANCH")
    if recovery_branch != manifest_branch:
        raise BuildArtifactError(
            "Recovery worktree branch does not match the manifest branch."
        )
    device_tree_branch = _required(environment, "META_DEVICE_TREE_BRANCH")
    if device_tree_branch != "fox_16.0":
        raise BuildArtifactError("The miatoll device tree must remain on fox_16.0.")
    timezone = _required(environment, "META_TIMEZONE")
    if timezone != "Asia/Dhaka":
        raise BuildArtifactError("Build timestamps must use the Asia/Dhaka timezone.")
    run_url = _optional(environment, "META_RUN_URL")
    if run_url:
        try:
            parsed_run_url = urlsplit(run_url)
            _ = (
                parsed_run_url.port
            )  # Validate any explicit port is numeric and in range.
        except ValueError as exc:
            raise BuildArtifactError("Workflow run URL is malformed.") from exc
        if (
            not re.fullmatch(r"https://\S+", run_url)
            or parsed_run_url.scheme != "https"
            or not parsed_run_url.hostname
            or not parsed_run_url.path
            or parsed_run_url.username is not None
            or parsed_run_url.password is not None
            or parsed_run_url.query
            or parsed_run_url.fragment
        ):
            raise BuildArtifactError(
                "Workflow run URL must be a valid HTTPS URL without whitespace, "
                "credentials, query, or fragment."
            )

    artifact_names = {
        "zip": _required(environment, "META_ZIP_NAME"),
        "image": _required(environment, "META_IMAGE_NAME"),
    }
    digests = {
        "zip_md5": _validate_digest(environment, "META_ZIP_MD5", MD5_PATTERN),
        "zip_sha256": _validate_digest(environment, "META_ZIP_SHA256", SHA256_PATTERN),
        "image_md5": _validate_digest(environment, "META_IMAGE_MD5", MD5_PATTERN),
        "image_sha256": _validate_digest(
            environment, "META_IMAGE_SHA256", SHA256_PATTERN
        ),
    }
    commits = {
        "device_tree": _validate_digest(
            environment, "META_DEVICE_TREE_COMMIT", SHA1_PATTERN
        ),
        "manifest": _validate_digest(environment, "META_MANIFEST_COMMIT", SHA1_PATTERN),
    }
    duration_seconds = _integer(
        environment, "META_BUILD_DURATION_SECONDS", allow_zero=True
    )
    zip_size_bytes = _integer(environment, "META_ZIP_SIZE_BYTES", allow_zero=False)
    image_size_bytes = _integer(environment, "META_IMAGE_SIZE_BYTES", allow_zero=False)

    return {
        "device": {
            "codename": device,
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
            "version": _required(environment, "META_ORANGEFOX_VERSION"),
            "type": fox_type,
            "variant": fox_variant,
            "codebase": _required(environment, "META_FOX_CODEBASE"),
            "recovery_worktree_branch": recovery_branch,
            "reported_type_property": "ro.orangefox.type",
            "reported_variant_property": "ro.orangefox.variant",
            "reported_version_property": "ro.orangefox.release.version",
            "manifest_url": _required(environment, "META_MANIFEST_URL"),
            "manifest_branch": manifest_branch,
            "manifest_commit": commits["manifest"],
            "pinned_source_manifest": "source-manifest.xml",
            "pinned_source_manifest_sha256": _validate_digest(
                environment, "META_SOURCE_MANIFEST_SHA256", SHA256_PATTERN
            ),
            "manifest_trim": {
                "profile": _required(environment, "META_TRIM_PROFILE"),
                "local_manifest": "ci-trim-manifest.xml",
                "local_manifest_sha256": _validate_digest(
                    environment, "META_TRIM_MANIFEST_SHA256", SHA256_PATTERN
                ),
            },
        },
        "device_tree": {
            "repository": _required(environment, "META_DEVICE_TREE_REPO"),
            "branch": device_tree_branch,
            "commit": commits["device_tree"],
            "property_adjustment_report": "device-tree-property-adjustment.json",
            "property_adjustment_report_sha256": _validate_digest(
                environment, "META_DEVICE_TREE_PROPERTY_REPORT_SHA256", SHA256_PATTERN
            ),
        },
        "selinux": {
            "runtime_mode": selinux_mode,
            "configuration_report": "selinux-configuration.json",
            "configuration_report_sha256": _validate_digest(
                environment, "META_SELINUX_CONFIGURATION_REPORT_SHA256", SHA256_PATTERN
            ),
            "audit_report": "selinux-audit.json",
            "audit_report_sha256": _validate_digest(
                environment, "META_SELINUX_AUDIT_REPORT_SHA256", SHA256_PATTERN
            ),
            "device_validation": "not_performed",
        },
        "build": {
            "base": manifest_branch,
            "android_release_config": release_config,
            "android_build_variant": android_variant,
            "fox_build_type": fox_type,
            "fox_variant": fox_variant,
            "lunch_target": lunch_target,
            "targets": ["adbd", "recoveryimage"],
            "release_tag": _required(environment, "META_RELEASE_TAG"),
            "build_date": _required(environment, "META_BUILD_DATE"),
            "build_date_iso": _required(environment, "META_BUILD_DATE_ISO"),
            "build_time": _required(environment, "META_BUILD_TIME"),
            "started_at": _required(environment, "META_BUILD_STARTED_AT"),
            "finished_at": _required(environment, "META_BUILD_FINISHED_AT"),
            "duration_seconds": duration_seconds,
            "duration": _required(environment, "META_BUILD_DURATION_HUMAN"),
            "timezone": timezone,
            "workflow_run": run_url,
        },
        "runner": {
            "requested_image": _required(environment, "META_RUNNER_LABEL"),
            "resolved_image": _required(environment, "META_IMAGE_OS"),
            "image_version": _required(environment, "META_IMAGE_VERSION"),
            "architecture": _required(environment, "META_RUNNER_ARCH"),
        },
        "artifacts": [
            {
                "name": artifact_names["zip"],
                "kind": "OrangeFox flashable recovery installer",
                "size_bytes": zip_size_bytes,
                "md5": digests["zip_md5"],
                "sha256": digests["zip_sha256"],
            },
            {
                "name": artifact_names["image"],
                "kind": "recovery.img for the dedicated recovery partition",
                "size_bytes": image_size_bytes,
                "md5": digests["image_md5"],
                "sha256": digests["image_sha256"],
            },
        ],
    }


def render_release_notes(environment: Mapping[str, str]) -> str:
    """Render the public release description from the same build inputs as metadata."""
    device = _required(environment, "META_DEVICE_CODENAME")
    fox_type = _required(environment, "META_FOX_BUILD_TYPE")
    fox_variant = _required(environment, "META_FOX_VARIANT")
    version = _required(environment, "META_ORANGEFOX_VERSION")
    codebase = _required(environment, "META_FOX_CODEBASE")
    lunch_target = _required(environment, "META_LUNCH_TARGET")
    selinux_mode = _required(environment, "META_SELINUX_RUNTIME_MODE")
    tree_branch = _required(environment, "META_DEVICE_TREE_BRANCH")
    tree_commit = _required(environment, "META_DEVICE_TREE_COMMIT")
    manifest_branch = _required(environment, "META_MANIFEST_BRANCH")
    manifest_commit = _required(environment, "META_MANIFEST_COMMIT")
    runner_image = _required(environment, "META_RUNNER_IMAGE")
    build_date = _required(environment, "META_BUILD_DATE_ISO")
    build_time = _required(environment, "META_BUILD_TIME")
    duration = _required(environment, "META_BUILD_DURATION_HUMAN")
    zip_name = _required(environment, "META_ZIP_NAME")
    zip_size = _required(environment, "META_ZIP_SIZE_HUMAN")
    zip_md5 = _required(environment, "META_ZIP_MD5")
    image_name = _required(environment, "META_IMAGE_NAME")
    image_size = _required(environment, "META_IMAGE_SIZE_HUMAN")
    image_md5 = _required(environment, "META_IMAGE_MD5")
    run_url = _optional(environment, "META_RUN_URL")
    workflow_run = f"[Open run]({run_url})" if run_url else "Local build"

    return f"""# 🦊 OrangeFox Recovery · Xiaomi {device}

> ✨ **OrangeFox {version}** · **{fox_type}** · **{fox_variant}** · **{build_date}**
>
> 🛡️ Dedicated recovery image for **{device}**. Verified against the **128 MiB recovery-partition limit**.

## 🧭 Build overview

| Detail | Build information |
|---|---|
| 📱 Device | **{device}** · Qualcomm SM7125 / atoll |
| 🦊 OrangeFox type | **{fox_type}** · reported by `ro.orangefox.type` |
| 🧬 OrangeFox variant | **{fox_variant}** |
| 🦊 OrangeFox version | **{version}** |
| 🧩 Codebase | **{codebase}** |
| 🎛️ Android lunch target | **{lunch_target}** |
| 🔒 Recovery SELinux mode | **{selinux_mode}** · compiled policy and image command line audited |
| 🧰 Make targets | **`adbd recoveryimage`** — recovery only |
| 🌳 Device tree | **{tree_branch}** · `{tree_commit}` |
| 🧩 OrangeFox manifest | **{manifest_branch}** · `{manifest_commit}` |
| 🖥️ Runner image | **{runner_image}** |
| 🕒 Built | **{build_date}** · **{build_time}** |
| ⏱️ Duration | **{duration}** |
| 🔎 Workflow | {workflow_run} |

## 📥 Release downloads

| Asset | Purpose | Size | MD5 |
|---|---|---:|---|
| **{zip_name}** | Flashable OrangeFox installer | {zip_size} | `{zip_md5}` |
| **{image_name}** | Dedicated-partition `recovery.img` | {image_size} | `{image_md5}` |

`MD5SUMS.txt` contains checksums for both binaries. Verify before flashing:

```sh
md5sum -c MD5SUMS.txt
```

## 🛡️ Device layout & flashing

miatoll uses **dynamic partitions** on an **A-only** layout with a dedicated **128 MiB recovery partition**. This workflow builds `recoveryimage`—never `bootimage`—and rejects an image larger than **134,217,728 bytes**. The image is for the recovery partition, **not** the boot partition.

```sh
fastboot flash recovery {image_name}
```

The device tree's FBEv2 kernel payload is **Image.gz + Android DTBO + raw FDT `dtb`**, passed directly to mkbootimg as `--dtb`.

The build expects recovery SELinux mode **{selinux_mode}** and audits the compiled policy plus the final recovery-image command line. This is a build-time check only; **runtime SELinux enforcement was not validated on a device**.

> ⚠️ Confirm your exact device model, review device-specific installation instructions, keep a full backup, and verify the published MD5 before flashing. Installation is at your own risk.
"""


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        os.fchmod(file_descriptor, 0o644)
        with os.fdopen(file_descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(file_descriptor)
        with contextlib.suppress(OSError):
            temporary_path.unlink(missing_ok=True)
        raise


def write_build_artifacts(
    output_directory: Path, environment: Mapping[str, str]
) -> None:
    """Atomically write build-metadata.json and release-notes.md."""
    metadata = build_metadata(environment)
    notes = render_release_notes(environment)
    _atomic_write(
        output_directory / "build-metadata.json",
        json.dumps(metadata, indent=2, sort_keys=True) + "\n",
    )
    _atomic_write(output_directory / "release-notes.md", notes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path)
    args = parser.parse_args(argv)

    try:
        write_build_artifacts(args.output_directory, os.environ)
    except (BuildArtifactError, OSError, ValueError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    print(
        f"Wrote validated build metadata and release notes to {args.output_directory}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
