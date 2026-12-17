#!/usr/bin/env python3
"""Audit OrangeFox's compiled recovery identity and extract its displayed version."""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
import zlib
from datetime import date
from pathlib import Path
from typing import NoReturn

VERSION_PATTERN = re.compile(r"R[0-9]+(?:\.[0-9]+)+(?:_[A-Za-z0-9.+-]+)?\Z")
ZIP_NAME_PATTERN = re.compile(
    r"OrangeFox-(?P<version>R[0-9]+(?:\.[0-9]+)+(?:_[A-Za-z0-9.+-]+)?)_"
    r"(?P<variant>FBEv2)-(?P<build_type>Stable|Beta|Unofficial)-"
    r"(?P<device>miatoll)\.zip\Z"
)
CODEBASE_PATTERN = re.compile(
    r"(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2}) \((?P<commit>[0-9a-f]{7,40})\)\Z"
)
SOURCE_BRANCH_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}\Z")
BUILD_TYPES = {"Stable", "Beta", "Unofficial"}
PROPERTY_FILENAMES = {"prop.default", "default.prop", "build.prop"}
RECOVERY_EXECUTABLE_RELATIVE_PATH = Path("recovery/root/system/bin/recovery")
UPDATER_BINARY = "META-INF/com/google/android/update-binary"


class PropertyValidationError(ValueError):
    """The compiled OrangeFox build does not report the selected identity."""


def fail(message: str) -> NoReturn:
    raise PropertyValidationError(message)


def _has_symlink_component(root: Path, relative_path: Path) -> bool:
    if root.is_symlink():
        return True
    current = root
    for component in relative_path.parts:
        current /= component
        if current.is_symlink():
            return True
    return False


def _source_contract(source_root: Path) -> None:
    recovery_source = source_root / "bootable/recovery"
    type_source = recovery_source / "twrp.cpp"
    flags_source = recovery_source / "orangefox.mk"
    android_makefile = recovery_source / "Android.mk"
    source_files = (type_source, flags_source, android_makefile)
    if not source_root.is_dir() or source_root.is_symlink():
        fail(f"OrangeFox source root is missing or unsafe: {source_root}")
    if any(
        _has_symlink_component(source_root, path.relative_to(source_root))
        for path in source_files
    ):
        fail("OrangeFox recovery source files must not use symlinked paths.")
    if not all(path.is_file() for path in source_files):
        fail(
            "OrangeFox recovery source is missing Android.mk, twrp.cpp, or orangefox.mk."
        )

    twrp_text = type_source.read_text(encoding="utf-8", errors="replace")
    flags_text = flags_source.read_text(encoding="utf-8", errors="replace")
    android_text = android_makefile.read_text(encoding="utf-8", errors="replace")
    # Ignore comments so stale examples cannot satisfy the source contract.
    twrp_text = re.sub(r"/\*.*?\*/|//[^\r\n]*", "", twrp_text, flags=re.DOTALL)
    flags_text = re.sub(r"(?m)#.*$", "", flags_text)
    android_text = re.sub(r"(?m)#.*$", "", android_text)
    logical_makefile = re.sub(r"\\\r?\n[ \t]*", " ", android_text)
    clear_vars = re.compile(r"^\s*include\s+\$\(\s*CLEAR_VARS\s*\)\s*$")
    build_executable = re.compile(r"^\s*include\s+\$\(\s*BUILD_EXECUTABLE\s*\)\s*$")
    module_blocks: list[str] = []
    active_block: list[str] | None = None
    for line in logical_makefile.splitlines():
        if clear_vars.fullmatch(line):
            active_block = [line]
            continue
        if active_block is not None:
            active_block.append(line)
            if build_executable.fullmatch(line):
                module_blocks.append("\n".join(active_block))
                active_block = None

    recovery_blocks = [
        block
        for block in module_blocks
        if re.search(r"(?m)^\s*LOCAL_MODULE\s*:?=\s*recovery\s*$", block)
    ]
    if len(recovery_blocks) != 1:
        fail(
            "OrangeFox's Android.mk must define exactly one recovery executable module."
        )
    recovery_block = recovery_blocks[0]

    if not re.search(r"(?ms)^\s*LOCAL_SRC_FILES\s*:?=.*?\btwrp\.cpp\b", recovery_block):
        fail("OrangeFox's recovery module does not compile bootable/recovery/twrp.cpp.")
    if not re.search(
        r"(?m)^\s*LOCAL_MODULE_PATH\s*:?=\s*\$\(TARGET_RECOVERY_ROOT_OUT\)/system/bin\s*$",
        recovery_block,
    ):
        fail(
            "OrangeFox's recovery module is not installed in the audited recovery root."
        )
    if not re.search(
        r"(?m)^\s*include\s+\$\(LOCAL_PATH\)/orangefox\.mk\s*$",
        recovery_block,
    ):
        fail("OrangeFox's recovery module does not include orangefox.mk.")
    if not re.search(
        r'property_set\s*\(\s*"ro\.orangefox\.type"\s*,\s*FOX_BUILD_TYPE\s*\)',
        twrp_text,
    ):
        fail(
            "OrangeFox source no longer reports ro.orangefox.type from FOX_BUILD_TYPE."
        )
    if not re.search(r"-DFOX_BUILD_TYPE=.*FOX_BUILD_TYPE", flags_text):
        fail("OrangeFox make flags do not compile FOX_BUILD_TYPE into recovery.")
    if not re.search(
        r'property_set\s*\(\s*"ro\.orangefox\.variant"\s*,\s*FOX_VARIANT\s*\)',
        twrp_text,
    ):
        fail(
            "OrangeFox source no longer reports ro.orangefox.variant from FOX_VARIANT."
        )
    if not re.search(
        r'property_set\s*\(\s*"ro\.orangefox\.release\.version"\s*,\s*FOX_BUILD\s*\)',
        twrp_text,
    ):
        fail("OrangeFox source no longer reports its full FOX_BUILD release version.")
    if (
        not re.search(r"branch:\s*%s", twrp_text)
        or "OF_CURRENT_BRANCH" not in twrp_text
    ):
        fail(
            "OrangeFox recovery source does not display its current Git branch in the startup banner."
        )
    if not re.search(
        r"OF_CURRENT_BRANCH\s*:?=\s*\$\(shell\s+git\s+-C\s+\$\(call\s+my-dir\)\s+branch\s+--show-current",
        flags_text,
    ) or not re.search(r"-DOF_CURRENT_BRANCH=.*OF_CURRENT_BRANCH", flags_text):
        fail(
            "OrangeFox make flags do not compile the recovery worktree branch into recovery."
        )


def _recovery_executable(product_out: Path) -> Path:
    # OrangeFox's Android.mk builds the twrp.cpp main() into the `recovery`
    # module at this path. The separate `twrp` command is orscmd (LOCAL_MODULE
    # `orscmd`, LOCAL_MODULE_STEM `twrp`) and is not the recovery runtime.
    candidate = product_out / RECOVERY_EXECUTABLE_RELATIVE_PATH
    if candidate.is_symlink():
        fail(
            "The compiled Android recovery executable is a symlink; refusing to "
            "audit an ambiguous runtime binary."
        )
    if not candidate.is_file():
        fail(
            "The compiled Android recovery executable is missing at "
            f"'{RECOVERY_EXECUTABLE_RELATIVE_PATH.as_posix()}'; the separate "
            "'twrp' command wrapper is not the recovery runtime."
        )

    root = product_out.resolve()
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError):
        fail("The compiled Android recovery executable resolves outside PRODUCT_OUT.")
    if not resolved.is_file() or resolved.is_symlink():
        fail(
            "The compiled Android recovery executable is not a regular file inside PRODUCT_OUT."
        )
    return resolved


def _read_codebase(product_out: Path) -> str:
    recovery_root = product_out / "recovery/root"
    if not recovery_root.is_dir():
        fail("The recovery ramdisk root is missing from PRODUCT_OUT.")

    values: set[str] = set()
    for path in recovery_root.rglob("*"):
        if (
            path.name not in PROPERTY_FILENAMES
            or path.is_symlink()
            or not path.is_file()
        ):
            continue
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                continue
            contents = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in contents.splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() == "ro.build.fox_codebase":
                values.add(value.strip())

    if len(values) != 1:
        fail(
            "Expected one consistent ro.build.fox_codebase value in the recovery ramdisk."
        )
    codebase = values.pop()
    match = CODEBASE_PATTERN.fullmatch(codebase)
    if not match:
        fail("ro.build.fox_codebase is not a date plus OrangeFox commit identifier.")
    try:
        date.fromisoformat(match.group("date"))
    except ValueError:
        fail("ro.build.fox_codebase contains an invalid codebase date.")
    return codebase


def inspect_orangefox_build(
    product_out: Path,
    zip_path: Path,
    source_root: Path,
    expected_build_type: str,
    expected_variant: str = "FBEv2",
    expected_device: str = "miatoll",
    expected_source_branch: str = "fox_16.0",
) -> dict[str, str]:
    """Verify the generated runtime identity and return values for packaging."""
    if expected_build_type not in BUILD_TYPES:
        fail("Expected OrangeFox build type must be Stable, Beta, or Unofficial.")
    if expected_variant != "FBEv2" or expected_device != "miatoll":
        fail("This recovery builder only supports the FBEv2 miatoll target.")
    if (
        not SOURCE_BRANCH_PATTERN.fullmatch(expected_source_branch)
        or ".." in expected_source_branch
    ):
        fail("Expected recovery worktree branch is not a safe branch label.")
    if not product_out.is_dir() or product_out.is_symlink():
        fail("PRODUCT_OUT is missing or unsafe.")
    if zip_path.is_symlink() or not zip_path.is_file() or zip_path.stat().st_size == 0:
        fail("The generated OrangeFox installer ZIP is missing, empty, or unsafe.")

    match = ZIP_NAME_PATTERN.fullmatch(zip_path.name)
    if not match:
        fail(
            "OrangeFox's generated ZIP name does not match the expected full-version, "
            "FBEv2, build-type, and miatoll format."
        )
    version = match.group("version")
    build_type = match.group("build_type")
    variant = match.group("variant")
    device = match.group("device")
    if not VERSION_PATTERN.fullmatch(version):
        fail("OrangeFox's generated release version contains unsupported characters.")
    if build_type != expected_build_type:
        fail(
            f"OrangeFox generated a {build_type} ZIP, but {expected_build_type} was selected."
        )
    if variant != expected_variant or device != expected_device:
        fail(
            "OrangeFox's generated ZIP does not match the selected FBEv2 miatoll target."
        )

    _source_contract(source_root)
    recovery_executable = _recovery_executable(product_out)
    try:
        binary = recovery_executable.read_bytes()
    except OSError as exc:
        fail(
            f"Could not inspect the compiled Android recovery executable ({type(exc).__name__})."
        )
    binary_errors: list[str] = []
    if expected_source_branch.encode("ascii") not in binary:
        binary_errors.append(
            "The compiled Android recovery executable is missing the selected "
            f"recovery worktree branch {expected_source_branch!r}; the startup "
            "banner may still report '(branch: (no branch))'."
        )
    for label, value in (
        ("reported type", build_type),
        ("reported variant", variant),
        ("reported full version", version),
        ("ro.orangefox.type property key", "ro.orangefox.type"),
        ("ro.orangefox.variant property key", "ro.orangefox.variant"),
        ("ro.orangefox.release.version property key", "ro.orangefox.release.version"),
    ):
        if value.encode("ascii") not in binary:
            if label == "reported type":
                present_types = sorted(
                    build_type
                    for build_type in BUILD_TYPES
                    if build_type.encode("ascii") in binary
                )
                present_types_text = ", ".join(present_types) or "none"
                binary_errors.append(
                    f"The compiled Android recovery executable is missing the {label} value "
                    f"{value!r}; canonical type strings present: {present_types_text}."
                )
            else:
                binary_errors.append(
                    f"The compiled Android recovery executable is missing the {label} value {value!r}."
                )
    if binary_errors:
        fail(" ".join(binary_errors))

    try:
        with zipfile.ZipFile(zip_path) as archive:
            if UPDATER_BINARY not in archive.namelist():
                fail("OrangeFox installer ZIP has no standard update-binary.")
            updater = archive.read(UPDATER_BINARY)
    except (
        OSError,
        zipfile.BadZipFile,
        KeyError,
        RuntimeError,
        NotImplementedError,
        EOFError,
        zlib.error,
    ) as exc:
        fail(f"Could not inspect the OrangeFox installer ZIP ({type(exc).__name__}).")
    if version.encode("ascii") not in updater:
        fail("The full OrangeFox release version is not embedded in the installer ZIP.")

    codebase = _read_codebase(product_out)
    return {
        "version": version,
        "build_type": build_type,
        "variant": variant,
        "device": device,
        "codebase": codebase,
        "recovery_worktree_branch": expected_source_branch,
        "reported_type_property": "ro.orangefox.type",
        "reported_version_property": "ro.orangefox.release.version",
        "reported_variant_property": "ro.orangefox.variant",
        "recovery_executable": str(
            recovery_executable.relative_to(product_out.resolve())
        ),
    }


def _append_github_output(path: Path, properties: dict[str, str]) -> None:
    mapping = {
        "orangefox_version": properties["version"],
        "fox_build_type": properties["build_type"],
        "fox_variant": properties["variant"],
        "fox_codebase": properties["codebase"],
    }
    with path.open("a", encoding="utf-8") as output:
        for key, value in mapping.items():
            if "\n" in value or "\r" in value:
                fail(f"Refusing a multiline GitHub output value for {key}.")
            output.write(f"{key}={value}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product_out", type=Path, nargs="?")
    parser.add_argument("installer_zip", type=Path, nargs="?")
    parser.add_argument("source_root", type=Path, nargs="?")
    parser.add_argument(
        "--source-only",
        type=Path,
        metavar="SOURCE_ROOT",
        help="validate the synced OrangeFox source contract without inspecting build outputs",
    )
    parser.add_argument("--expected-build-type")
    parser.add_argument("--expected-variant")
    parser.add_argument("--expected-device")
    parser.add_argument("--expected-source-branch")
    parser.add_argument("--json-output", type=Path)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args(argv)

    if args.source_only is not None:
        if any(
            value is not None
            for value in (
                args.product_out,
                args.installer_zip,
                args.source_root,
                args.expected_build_type,
                args.expected_variant,
                args.expected_device,
                args.expected_source_branch,
                args.json_output,
                args.github_output,
            )
        ):
            parser.error(
                "--source-only cannot be combined with build-output arguments."
            )
        try:
            _source_contract(args.source_only)
        except (OSError, PropertyValidationError) as exc:
            print(f"::error::{exc}", file=sys.stderr)
            return 1
        print(f"Verified OrangeFox recovery source contract in {args.source_only}.")
        return 0

    if any(
        value is None
        for value in (
            args.product_out,
            args.installer_zip,
            args.source_root,
            args.expected_build_type,
            args.json_output,
        )
    ):
        parser.error(
            "build-output mode requires PRODUCT_OUT, INSTALLER_ZIP, SOURCE_ROOT, "
            "--expected-build-type, and --json-output."
        )

    try:
        properties = inspect_orangefox_build(
            args.product_out,
            args.installer_zip,
            args.source_root,
            args.expected_build_type,
            args.expected_variant if args.expected_variant is not None else "FBEv2",
            args.expected_device if args.expected_device is not None else "miatoll",
            args.expected_source_branch
            if args.expected_source_branch is not None
            else "fox_16.0",
        )
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(
            json.dumps(properties, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        if args.github_output:
            _append_github_output(args.github_output, properties)
    except (OSError, PropertyValidationError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    print(
        "Verified OrangeFox runtime properties: "
        f"{properties['version']} · {properties['build_type']} · "
        f"{properties['variant']} · {properties['codebase']} · "
        f"recovery branch {properties['recovery_worktree_branch']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
