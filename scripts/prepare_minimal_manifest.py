#!/usr/bin/env python3
"""Generate and verify the miatoll-safe, aggressive OrangeFox sync profile."""

from __future__ import annotations

import argparse
import sys

# This module writes a generated manifest; it does not parse external XML.
import xml.etree.ElementTree as ET  # nosec B405
from pathlib import Path

TRIM_PROJECT_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Reference device trees not used by the miatoll target",
        (
            "device/xiaomi/mondrian",
            "device/xiaomi/sm84xx-common",
        ),
    ),
    (
        "Optional web-terminal and remote-storage projects not used by recoveryimage",
        (
            "external/ttyd",
            "external/libwebsockets",
            "external/libuv",
            "external/json-c",
            "external/rclone",
        ),
    ),
    (
        "Optional toolchains not required by the miatoll recovery target",
        (
            "prebuilts/fox-go",
            "prebuilts/fox-ndk",
            "external/fox-cargo",
        ),
    ),
)

TRIM_PROJECT_PATHS: tuple[str, ...] = tuple(
    path for _, paths in TRIM_PROJECT_GROUPS for path in paths
)

# Required paths cover upstream build and miatoll product prerequisites.
# The cloned device tree and FBEv2 payloads are checked separately.
REQUIRED_SOURCE_PATHS: tuple[str, ...] = (
    "build/envsetup.sh",
    "build/make",
    "build/soong",
    "bootable/recovery",
    "system/tools/mkbootimg/unpack_bootimg.py",
    "vendor/recovery",
    "vendor/twrp/config/common.mk",
    "device/qcom/twrp-common",
    "external/foxcli",
    "external/rust/android-crates-io",
    "external/bash",
    "external/libncurses",
    "external/ntfs-3g",
    "external/avb/test/data/testkey_rsa4096.pem",
    "prebuilts/tools-lineage",
    "prebuilts/fox-rust",
)
REQUIRED_SOURCE_FILES = frozenset(
    {
        "build/envsetup.sh",
        "system/tools/mkbootimg/unpack_bootimg.py",
        "vendor/twrp/config/common.mk",
        "external/avb/test/data/testkey_rsa4096.pem",
    }
)
EXPECTED_SOURCE_SYMLINKS = {"build/envsetup.sh": "build/make/envsetup.sh"}


def _validate_profile() -> None:
    """Reject unsafe XML paths or any overlap with a required source path."""
    for path in (*TRIM_PROJECT_PATHS, *REQUIRED_SOURCE_PATHS):
        candidate = Path(path)
        if (
            not path
            or candidate.is_absolute()
            or ".." in candidate.parts
            or "\\" in path
        ):
            raise ValueError(
                f"Manifest project path is not repository-relative: {path!r}"
            )

    overlap = sorted(
        f"{trimmed} overlaps {required}"
        for trimmed in TRIM_PROJECT_PATHS
        for required in REQUIRED_SOURCE_PATHS
        if required == trimmed
        or required.startswith(f"{trimmed}/")
        or trimmed.startswith(f"{required}/")
    )
    if overlap:
        raise ValueError(
            "The minimal profile removes required source paths: " + ", ".join(overlap)
        )


def write_local_manifest(destination: Path) -> None:
    """Write an optional-path local manifest so other fox_16.0 branches remain usable."""
    _validate_profile()
    manifest = ET.Element("manifest")
    for description, paths in TRIM_PROJECT_GROUPS:
        manifest.append(ET.Comment(f" {description}. "))
        for path in paths:
            ET.SubElement(
                manifest,
                "remove-project",
                {"path": path, "optional": "true"},
            )

    ET.indent(manifest, space="  ")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        raise ValueError(
            f"Refusing to overwrite a symlinked local manifest: {destination}"
        )
    ET.ElementTree(manifest).write(
        destination,
        encoding="utf-8",
        xml_declaration=True,
    )
    with destination.open("ab") as output:
        output.write(b"\n")


def _has_symlink_component(source_root: Path, relative_path: str) -> bool:
    """Check every source-tree component so parent symlinks cannot bypass guards."""
    if source_root.is_symlink():
        return True
    current = source_root
    for component in Path(relative_path).parts:
        current /= component
        if current.is_symlink():
            return True
    return False


def _matches_expected_source_symlink(source_root: Path, relative_path: str) -> bool:
    """Allow only a manifest-declared linkfile with its exact in-tree target."""
    target = EXPECTED_SOURCE_SYMLINKS.get(relative_path)
    if target is None or _has_symlink_component(source_root, target):
        return False

    link_path = source_root / relative_path
    if not link_path.is_symlink():
        return False
    try:
        actual_target = link_path.resolve(strict=True)
        expected_target = (source_root / target).resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    return actual_target == expected_target and expected_target.is_file()


def inspect_source_tree(source_root: Path) -> tuple[list[str], list[str]]:
    """Return required paths missing and trim candidates that survived sync."""
    missing = []
    for path in REQUIRED_SOURCE_PATHS:
        candidate = source_root / path
        if path in EXPECTED_SOURCE_SYMLINKS:
            if not _matches_expected_source_symlink(source_root, path):
                missing.append(path)
        elif _has_symlink_component(source_root, path):
            missing.append(path)
        elif path in REQUIRED_SOURCE_FILES:
            if not candidate.is_file():
                missing.append(path)
        elif not candidate.is_dir():
            missing.append(path)

    remaining = [
        path
        for path in TRIM_PROJECT_PATHS
        if _has_symlink_component(source_root, path) or (source_root / path).exists()
    ]
    return missing, remaining


def verify_source_tree(source_root: Path) -> bool:
    """Fail closed if a required project is missing or a trim target survived."""
    if not source_root.is_dir() or source_root.is_symlink():
        print(
            f"::error::Synced source directory is missing or unsafe: {source_root}",
            file=sys.stderr,
        )
        return False

    missing, remaining = inspect_source_tree(source_root)
    if missing:
        print(
            "::error::Manifest has missing, unsafe, or wrong-type miatoll build paths: "
            + " ".join(missing),
            file=sys.stderr,
        )
        print(
            "::error::The trimmed source tree will not be compiled.",
            file=sys.stderr,
        )
        return False

    if remaining:
        print(
            "::error::Aggressive manifest trimming did not remove: "
            + " ".join(remaining),
            file=sys.stderr,
        )
        return False

    print(
        "Verified all "
        f"{len(REQUIRED_SOURCE_PATHS)} required source paths and all "
        f"{len(TRIM_PROJECT_PATHS)} aggressive trim targets."
    )
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    write_parser = subparsers.add_parser("write", help="write the local trim manifest")
    write_parser.add_argument("path", type=Path)
    verify_parser = subparsers.add_parser("verify", help="check the synced source tree")
    verify_parser.add_argument("path", type=Path)
    arguments = parser.parse_args(argv)

    try:
        if arguments.action == "write":
            write_local_manifest(arguments.path)
            print(
                f"Wrote {arguments.path} with "
                f"{len(TRIM_PROJECT_PATHS)} optional project removals."
            )
            return 0
        return 0 if verify_source_tree(arguments.path) else 1
    except (OSError, ValueError) as exc:
        print(
            f"::error::Could not {arguments.action} minimal manifest: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
