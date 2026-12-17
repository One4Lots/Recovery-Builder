#!/usr/bin/env python3
"""Fail closed on an incomplete or unsafe miatoll release bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
import zlib
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

MAX_RECOVERY_IMAGE_BYTES = 134_217_728
SAFE_FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
TAG_PATTERN = re.compile(
    r"OFox-(?P<version>R[0-9]+(?:\.[0-9]+)+(?:_[A-Za-z0-9.+-]+)?)-"
    r"miatoll-(?P<date>[0-9]{8})-(?P<type>stable|beta|unofficial)\Z"
)
FOX_TYPES = {"stable": "Stable", "beta": "Beta", "unofficial": "Unofficial"}
ANDROID_VARIANT_ADB_SECURE_DEFAULTS = {"eng": "0", "userdebug": "1"}
CODEBASE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} \([0-9a-f]{7,40}\)\Z")
BRANCH_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}\Z")
BUILD_TIME_PATTERN = re.compile(
    r"(?:0[1-9]|1[0-2]):[0-5][0-9] (?:AM|PM) UTC\+06:00 \(Asia/Dhaka\)\Z"
)
if TYPE_CHECKING:
    from scripts.xml_safety import SafeXmlError, parse_xml_file
elif __package__:
    from .xml_safety import SafeXmlError, parse_xml_file
else:
    from xml_safety import SafeXmlError, parse_xml_file


class BundleValidationError(ValueError):
    """The candidate release bundle does not satisfy a publication invariant."""


def fail(message: str) -> NoReturn:
    raise BundleValidationError(message)


def digest_file(path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    return digest_file(path, "sha256")


def md5_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_regular_file(directory: Path, name: str) -> Path:
    path = directory / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        fail(f"Required release file is missing, empty, or not regular: {name}")
    return path


def parse_checksum_file(
    path: Path, expected_names: set[str], digest_length: int
) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        fail(f"Could not read checksum file {path.name}: {type(exc).__name__}")

    records: dict[str, str] = {}
    digest_pattern = re.compile(
        rf"([0-9a-f]{{{digest_length}}})  ([A-Za-z0-9][A-Za-z0-9._+-]*)\Z"
    )
    for line in lines:
        match = digest_pattern.fullmatch(line)
        if not match:
            fail(f"Malformed checksum entry in {path.name}.")
        digest, name = match.groups()
        if name in records:
            fail(f"Duplicate checksum entry for {name} in {path.name}.")
        records[name] = digest

    if set(records) != expected_names:
        fail(
            f"Checksum file {path.name} must list exactly: "
            + ", ".join(sorted(expected_names))
        )
    return records


def require_manifest(path: Path) -> None:
    try:
        root = parse_xml_file(path)
    except SafeXmlError as exc:
        fail(f"Invalid XML in {path.name}: {exc}")
    if root.tag != "manifest":
        fail(f"{path.name} must have a <manifest> root element.")


def verify_device_tree_property_report(
    directory: Path,
    tree: dict[str, Any],
    android_variant: str,
) -> None:
    """Validate provenance for the Android-variant-specific property fix."""
    report_name = "device-tree-property-adjustment.json"
    report_path = require_regular_file(directory, report_name)
    if tree.get("property_adjustment_report") != report_name:
        fail("Build metadata does not identify the device-tree property report.")
    report_digest = tree.get("property_adjustment_report_sha256")
    if report_digest != sha256_file(report_path):
        fail("Device-tree property-adjustment report SHA-256 does not match metadata.")

    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        fail(f"Invalid {report_name}: {type(exc).__name__}")
    if not isinstance(report, dict) or report.get("schema_version") != 1:
        fail("Device-tree property-adjustment report has an unsupported schema.")
    if report.get("device_tree_commit") != tree.get("commit"):
        fail("Device-tree property report commit does not match build metadata.")
    if report.get("android_build_variant") != android_variant:
        fail("Device-tree property report does not match the selected Android variant.")

    system_prop = report.get("system_prop_file")
    prop = report.get("property")
    if not isinstance(system_prop, dict) or not isinstance(prop, dict):
        fail("Device-tree property-adjustment report has malformed sections.")
    if system_prop.get("path") != "device/xiaomi/miatoll/system.prop":
        fail("Device-tree property report points to an unexpected property file.")
    if prop.get("name") != "ro.adb.secure":
        fail("Device-tree property report does not describe ro.adb.secure.")

    expected_value = ANDROID_VARIANT_ADB_SECURE_DEFAULTS.get(android_variant)
    if expected_value is None or prop.get("variant_default") != expected_value:
        fail(
            "Device-tree property report does not match Android's selected-variant default."
        )
    source_value = prop.get("source_value")
    built_value = prop.get("built_system_prop_value")
    adjusted = prop.get("adjusted")
    if source_value not in (None, "0", "1") or not isinstance(adjusted, bool):
        fail(
            "Device-tree property report contains an invalid source value or adjustment flag."
        )
    if source_value is None:
        if prop.get("source_line") is not None or built_value is not None or adjusted:
            fail(
                "Device-tree property report claims a change without an explicit source assignment."
            )
    else:
        source_line = prop.get("source_line")
        if (
            not isinstance(source_line, int)
            or isinstance(source_line, bool)
            or source_line < 1
            or built_value != expected_value
            or adjusted != (source_value != expected_value)
        ):
            fail(
                "Device-tree property report does not show the expected variant-aligned value."
            )

    file_present = system_prop.get("present")
    source_digest = system_prop.get("source_sha256")
    built_digest = system_prop.get("built_sha256")
    if not isinstance(file_present, bool):
        fail("Device-tree property report has no valid system.prop presence flag.")
    if not file_present and source_value is not None:
        fail(
            "Device-tree property report has a source assignment but system.prop is absent."
        )
    for digest_name, digest in (("source", source_digest), ("built", built_digest)):
        if file_present:
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                fail(
                    f"Device-tree property report has an invalid {digest_name} system.prop hash."
                )
        elif digest is not None:
            fail(
                "Device-tree property report hashes a system.prop file that is absent."
            )
    if adjusted and source_digest == built_digest:
        fail(
            "Device-tree property report claims an adjustment but the file hash is unchanged."
        )
    if not adjusted and source_digest != built_digest:
        fail("Device-tree property report shows unexplained changes to system.prop.")


def verify_release_bundle(
    directory: Path, expected_tag: str, expected_build_type: str | None = None
) -> list[Path]:
    """Verify the internal bundle and return only the three public release assets."""
    if not directory.is_dir() or directory.is_symlink():
        fail(f"Release bundle directory is missing or unsafe: {directory}")

    tag_match = TAG_PATTERN.fullmatch(expected_tag)
    if not tag_match:
        fail(
            "Release tag must be OFox-<full OrangeFox version>-miatoll-<YYYYMMDD>-"
            "<stable|beta|unofficial>, with no run or attempt suffix."
        )
    try:
        datetime.strptime(tag_match.group("date"), "%Y%m%d")
    except ValueError:
        fail("Release tag contains an invalid build date.")
    expected_type = FOX_TYPES[tag_match.group("type")]
    if expected_build_type is not None and expected_build_type != expected_type:
        fail("Selected OrangeFox build type does not match the release tag.")

    zip_files = sorted(path for path in directory.glob("*.zip") if path.is_file())
    recovery_images = sorted(
        path for path in directory.glob("*-recovery.img") if path.is_file()
    )
    if len(zip_files) != 1:
        fail("Expected exactly one flashable OrangeFox ZIP.")
    if len(recovery_images) != 1:
        fail("Expected exactly one dedicated recovery image.")

    zip_path = zip_files[0]
    image_path = recovery_images[0]
    expected_zip_name = f"{expected_tag}.zip"
    expected_image_name = f"{expected_tag}-recovery.img"
    if zip_path.name != expected_zip_name:
        fail(f"Flashable ZIP must be named exactly {expected_zip_name}.")
    if image_path.name != expected_image_name:
        fail(f"Recovery image must be named exactly {expected_image_name}.")
    for path in (zip_path, image_path):
        if (
            path.is_symlink()
            or not path.is_file()
            or not SAFE_FILENAME_PATTERN.fullmatch(path.name)
        ):
            fail(
                f"Release asset is missing, unsafe, or not a regular file: {path.name}"
            )

    try:
        with zipfile.ZipFile(zip_path) as installer:
            members = installer.namelist()
            if not members:
                fail("The OrangeFox installer ZIP contains no entries.")
            if "META-INF/com/google/android/update-binary" not in members:
                fail("The OrangeFox installer ZIP has no standard update-binary.")
            corrupted_member = installer.testzip()
    except (
        OSError,
        zipfile.BadZipFile,
        RuntimeError,
        NotImplementedError,
        EOFError,
        zlib.error,
    ) as exc:
        fail(f"The OrangeFox installer ZIP is corrupt: {type(exc).__name__}")
    if corrupted_member is not None:
        fail(
            f"The OrangeFox installer ZIP contains a corrupt member: {corrupted_member!r}"
        )

    image_size = image_path.stat().st_size
    if not 0 < image_size <= MAX_RECOVERY_IMAGE_BYTES:
        fail(
            f"Recovery image is {image_size} bytes; the miatoll partition limit is "
            f"{MAX_RECOVERY_IMAGE_BYTES} bytes."
        )

    metadata_path = require_regular_file(directory, "build-metadata.json")
    require_regular_file(directory, "release-notes.md")
    source_manifest_path = require_regular_file(directory, "source-manifest.xml")
    trim_manifest_path = require_regular_file(directory, "ci-trim-manifest.xml")
    md5_sums_path = require_regular_file(directory, "MD5SUMS.txt")
    sha256_sums_path = require_regular_file(directory, "SHA256SUMS.txt")

    try:
        metadata: dict[str, Any] = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        fail(f"Invalid build-metadata.json: {type(exc).__name__}")
    if not isinstance(metadata, dict):
        fail("Build metadata must contain a JSON object.")

    try:
        device = metadata["device"]
        partition = device["partition_layout"]
        build = metadata["build"]
        runner = metadata["runner"]
        orangefox = metadata["orangefox"]
        tree = metadata["device_tree"]
    except (KeyError, TypeError) as exc:
        fail(f"Build metadata is missing a required section: {exc}")

    sections = {
        "device": device,
        "partition_layout": partition,
        "build": build,
        "runner": runner,
        "orangefox": orangefox,
        "device_tree": tree,
    }
    malformed = [
        name for name, value in sections.items() if not isinstance(value, dict)
    ]
    if malformed:
        fail(
            "Build metadata contains malformed object section(s): "
            + ", ".join(malformed)
        )

    if device.get("codename") != "miatoll":
        fail("Build metadata device codename must be miatoll.")
    if device.get("platform") != "Qualcomm SM7125 (atoll)":
        fail("Build metadata platform must identify Qualcomm SM7125 / atoll.")
    if (
        partition.get("dynamic_partitions") is not True
        or partition.get("slot_layout") != "A-only"
    ):
        fail("Build metadata must confirm miatoll's dynamic A-only partition layout.")
    if partition.get("boot_partition_bytes") != MAX_RECOVERY_IMAGE_BYTES:
        fail("Build metadata boot partition must be exactly 128 MiB.")
    if partition.get("recovery_partition_bytes") != MAX_RECOVERY_IMAGE_BYTES:
        fail("Build metadata recovery partition must be exactly 128 MiB.")
    if partition.get("recovery_as_boot") is not False:
        fail("Build metadata must confirm recovery-as-boot is disabled.")
    if build.get("targets") != ["adbd", "recoveryimage"]:
        fail("Build metadata must list only the required adbd recoveryimage targets.")

    android_variant = build.get("android_build_variant")
    if not isinstance(android_variant, str) or android_variant not in {
        "eng",
        "userdebug",
    }:
        fail("Build metadata contains an unsupported Android lunch variant.")
    if build.get("android_release_config") != "bp2a":
        fail("Build metadata Android release configuration must be bp2a.")
    if build.get("lunch_target") != f"twrp_miatoll-bp2a-{android_variant}":
        fail("Build metadata lunch target does not match the miatoll bp2a variant.")
    if build.get("timezone") != "Asia/Dhaka":
        fail("Build metadata timezone must be Asia/Dhaka.")
    verify_device_tree_property_report(directory, tree, android_variant)
    if build.get("release_tag") != expected_tag:
        fail("Build metadata release tag does not match the release being published.")
    if build.get("build_date") != tag_match.group("date"):
        fail("Build metadata date does not match the release tag date.")
    iso_date = build.get("build_date_iso")
    if not isinstance(iso_date, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", iso_date
    ):
        fail("Build metadata does not contain a valid ISO build date.")
    try:
        parsed_iso_date = date.fromisoformat(iso_date)
    except ValueError:
        fail("Build metadata contains an invalid ISO build date.")
    if parsed_iso_date.strftime("%Y%m%d") != tag_match.group("date"):
        fail("ISO build date does not match the release tag date.")
    if not isinstance(build.get("build_time"), str) or not BUILD_TIME_PATTERN.fullmatch(
        build["build_time"]
    ):
        fail("Build metadata has no valid Asia/Dhaka build time.")

    if orangefox.get("version") != tag_match.group("version"):
        fail(
            "Build metadata OrangeFox version does not match the full release-tag version."
        )
    if (
        orangefox.get("type") != expected_type
        or build.get("fox_build_type") != expected_type
    ):
        fail(
            "Build metadata OrangeFox build type does not match the selected release type."
        )
    if orangefox.get("variant") != "FBEv2" or build.get("fox_variant") != "FBEv2":
        fail("Build metadata OrangeFox variant must be the verified FBEv2 variant.")
    codebase = orangefox.get("codebase")
    if not isinstance(codebase, str) or not CODEBASE_PATTERN.fullmatch(codebase):
        fail("Build metadata contains an invalid OrangeFox codebase version.")
    try:
        date.fromisoformat(codebase[:10])
    except ValueError:
        fail("Build metadata contains an invalid OrangeFox codebase date.")
    manifest_branch = orangefox.get("manifest_branch")
    recovery_worktree_branch = orangefox.get("recovery_worktree_branch")
    if (
        not isinstance(manifest_branch, str)
        or not BRANCH_PATTERN.fullmatch(manifest_branch)
        or ".." in manifest_branch
        or recovery_worktree_branch != manifest_branch
    ):
        fail(
            "OrangeFox recovery worktree branch must match the selected manifest branch."
        )
    if build.get("base") != manifest_branch:
        fail("Build metadata base branch does not match the OrangeFox manifest branch.")
    if tree.get("branch") != "fox_16.0":
        fail("Build metadata device-tree branch must be fox_16.0.")
    for field, expected_property in (
        ("reported_type_property", "ro.orangefox.type"),
        ("reported_variant_property", "ro.orangefox.variant"),
        ("reported_version_property", "ro.orangefox.release.version"),
    ):
        if orangefox.get(field) != expected_property:
            fail(
                f"Build metadata does not identify the audited OrangeFox property "
                f"{expected_property}."
            )

    if not all(
        isinstance(runner.get(field), str) and runner[field]
        for field in (
            "requested_image",
            "resolved_image",
            "image_version",
            "architecture",
        )
    ):
        fail(
            "Build metadata is missing the requested/resolved runner image provenance."
        )
    for section_name, section in (("device_tree", tree), ("orangefox", orangefox)):
        commit = (
            section.get("commit")
            if section_name == "device_tree"
            else section.get("manifest_commit")
        )
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            fail(f"Build metadata has no valid pinned {section_name} commit.")

    artifacts = metadata.get("artifacts")
    if not isinstance(artifacts, list) or len(artifacts) != 2:
        fail("Build metadata must describe exactly two binary artifacts.")
    artifact_records: dict[str, dict[str, Any]] = {}
    for item in artifacts:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            fail("Build metadata contains a malformed artifact entry.")
        name = item["name"]
        if name in artifact_records:
            fail(f"Build metadata repeats the artifact name {name}.")
        artifact_records[name] = item
    if set(artifact_records) != {zip_path.name, image_path.name}:
        fail("Build metadata artifact names do not match the ZIP and recovery image.")

    if orangefox.get("pinned_source_manifest") != "source-manifest.xml":
        fail("Build metadata identifies an unexpected pinned source manifest.")
    require_manifest(source_manifest_path)
    require_manifest(trim_manifest_path)
    source_digest = sha256_file(source_manifest_path)
    trim_digest = sha256_file(trim_manifest_path)
    if orangefox.get("pinned_source_manifest_sha256") != source_digest:
        fail("Pinned source manifest SHA-256 does not match build metadata.")
    trim_metadata = orangefox.get("manifest_trim")
    if (
        not isinstance(trim_metadata, dict)
        or trim_metadata.get("profile") != "aggressive"
        or trim_metadata.get("local_manifest") != "ci-trim-manifest.xml"
        or trim_metadata.get("local_manifest_sha256") != trim_digest
    ):
        fail("Trim-manifest profile or SHA-256 does not match build metadata.")

    expected_names = {zip_path.name, image_path.name}
    md5_records = parse_checksum_file(md5_sums_path, expected_names, 32)
    sha256_records = parse_checksum_file(sha256_sums_path, expected_names, 64)
    for path in (zip_path, image_path):
        actual_md5 = md5_file(path)
        actual_sha256 = sha256_file(path)
        if md5_records[path.name] != actual_md5:
            fail(f"MD5 checksum does not match {path.name}.")
        if sha256_records[path.name] != actual_sha256:
            fail(f"Internal SHA-256 checksum does not match {path.name}.")
        record = artifact_records[path.name]
        if record.get("md5") != actual_md5:
            fail(f"Build metadata MD5 does not match {path.name}.")
        if record.get("sha256") != actual_sha256:
            fail(f"Build metadata SHA-256 does not match {path.name}.")
        artifact_size = record.get("size_bytes")
        if (
            not isinstance(artifact_size, int)
            or isinstance(artifact_size, bool)
            or artifact_size != path.stat().st_size
        ):
            fail(f"Build metadata size does not match {path.name}.")

    print(
        "Verified miatoll recovery-only target, 128 MiB cap, OrangeFox runtime type/version/branch, "
        "runner/source provenance, XML manifests, MD5, and internal SHA-256."
    )
    return [zip_path, image_path, md5_sums_path]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="downloaded artifact directory")
    parser.add_argument("release_tag", help="expected unique release tag")
    parser.add_argument(
        "expected_build_type",
        nargs="?",
        choices=tuple(FOX_TYPES.values()),
        help="the selected OrangeFox build classification",
    )
    arguments = parser.parse_args(argv)
    try:
        verify_release_bundle(
            arguments.bundle, arguments.release_tag, arguments.expected_build_type
        )
    except (BundleValidationError, OSError) as exc:
        print(f"::error::Could not verify release bundle: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
