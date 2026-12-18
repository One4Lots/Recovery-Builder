#!/usr/bin/env python3
"""Align miatoll's explicit ADB-security property with the Android build variant."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

ANDROID_VARIANT_DEFAULTS = {"eng": "0", "userdebug": "1", "user": "1"}
PROPERTY_NAME = "ro.adb.secure"
PROPERTY_LINE = re.compile(
    r"(?P<prefix>[ \t]*ro\.adb\.secure[ \t]*=[ \t]*)"
    r"(?P<value>[01])(?P<suffix>[ \t]*(?:\#.*)?)\Z"
)
COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}\Z")


class PropertyAlignmentError(ValueError):
    """The device-tree property file cannot be safely reconciled."""


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _atomic_write_file(path: Path, value: bytes) -> None:
    """Replace a regular file atomically while preserving its mode when present."""
    if path.is_symlink():
        raise PropertyAlignmentError(f"refusing to overwrite a symlink: {path}")
    if path.exists() and not path.is_file():
        raise PropertyAlignmentError(f"refusing to replace a non-file path: {path}")
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary_name = stream.name
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary_name, mode)
        os.replace(temporary_name, path)
    finally:
        if temporary_name is not None:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary_name)


def _line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    if line.endswith("\r"):
        return line[:-1], "\r"
    return line, ""


def align_system_property(
    system_prop: Path, android_variant: str, device_tree_commit: str
) -> dict[str, Any]:
    """Make the explicit property agree with Android's variant default.

    Android 16 rejects conflicting duplicate system-property assignments.
    The miatoll tree currently sets ro.adb.secure=0, while Android's `user`
    and `userdebug` variants generate ro.adb.secure=1. Matching the selected
    variant preserves its normal ADB security policy and prevents the late
    gen_build_prop failure. Any duplicate explicit assignment is rejected,
    even if its values are identical, so the build does not rely on
    undocumented duplicate-property precedence.
    """
    if android_variant not in ANDROID_VARIANT_DEFAULTS:
        raise PropertyAlignmentError(
            f"unsupported Android variant for system-property alignment: {android_variant!r}"
        )
    if not COMMIT_PATTERN.fullmatch(device_tree_commit):
        raise PropertyAlignmentError(
            "device-tree commit must be a full lowercase 40-character Git SHA"
        )
    if system_prop.is_symlink():
        raise PropertyAlignmentError(
            f"refusing to edit a symlinked device property file: {system_prop}"
        )

    target_value = ANDROID_VARIANT_DEFAULTS[android_variant]
    file_exists = system_prop.exists()
    if file_exists and not system_prop.is_file():
        raise PropertyAlignmentError(
            f"device property path is not a regular file: {system_prop}"
        )

    original_bytes = system_prop.read_bytes() if file_exists else None
    source_digest = sha256_bytes(original_bytes) if original_bytes is not None else None
    original_text = original_bytes.decode("utf-8") if original_bytes is not None else ""
    lines = original_text.splitlines(keepends=True)
    assignments: list[tuple[int, str, str, str, str]] = []

    for line_number, line in enumerate(lines, start=1):
        body, ending = _line_ending(line)
        stripped = body.lstrip()
        if not stripped or stripped.startswith("#") or "=" not in body:
            continue
        key = body.partition("=")[0].strip()
        if key != PROPERTY_NAME:
            continue
        match = PROPERTY_LINE.fullmatch(body)
        if match is None:
            raise PropertyAlignmentError(
                f"unsupported {PROPERTY_NAME} assignment at {system_prop}:{line_number}; "
                "expected the value 0 or 1"
            )
        assignments.append(
            (
                line_number,
                match.group("value"),
                match.group("prefix"),
                match.group("suffix"),
                ending,
            )
        )

    if len(assignments) > 1:
        locations = ", ".join(str(item[0]) for item in assignments)
        raise PropertyAlignmentError(
            f"{system_prop} contains multiple {PROPERTY_NAME} assignments "
            f"on lines {locations}; refusing to guess which one Android should use"
        )

    source_value: str | None = assignments[0][1] if assignments else None
    source_line: int | None = assignments[0][0] if assignments else None
    changed = source_value is not None and source_value != target_value
    updated_bytes: bytes | None
    if changed:
        line_number, _old_value, prefix, suffix, ending = assignments[0]
        lines[line_number - 1] = f"{prefix}{target_value}{suffix}{ending}"
        updated_bytes = "".join(lines).encode("utf-8")
        _atomic_write_file(system_prop, updated_bytes)
    else:
        updated_bytes = original_bytes

    updated_digest = sha256_bytes(updated_bytes) if updated_bytes is not None else None
    report: dict[str, Any] = {
        "schema_version": 1,
        "device_tree_commit": device_tree_commit,
        "android_build_variant": android_variant,
        "system_prop_file": {
            "path": "device/xiaomi/miatoll/system.prop",
            "present": file_exists,
            "source_sha256": source_digest,
            "built_sha256": updated_digest,
        },
        "property": {
            "name": PROPERTY_NAME,
            "source_value": source_value,
            "source_line": source_line,
            "variant_default": target_value,
            "built_system_prop_value": target_value
            if source_value is not None
            else None,
            "adjusted": changed,
        },
    }
    return report


def _log_report(report: dict[str, Any], system_prop: Path) -> None:
    property_data = report["property"]
    variant = report["android_build_variant"]
    target = property_data["variant_default"]
    source = property_data["source_value"]
    if source is None:
        print(
            f"No explicit {PROPERTY_NAME} assignment in {system_prop}; "
            f"Android {variant} default ({target}) will apply."
        )
    elif property_data["adjusted"]:
        print(
            f"Aligned {PROPERTY_NAME} in {system_prop} from {source} to {target} "
            f"for Android {variant}; this prevents Android 16's conflicting "
            "system-property assignments."
        )
    else:
        print(
            f"Verified {PROPERTY_NAME}={target} in {system_prop} matches "
            f"Android {variant}'s generated default."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "system_prop", type=Path, help="miatoll device-tree system.prop"
    )
    parser.add_argument(
        "--android-variant",
        choices=tuple(ANDROID_VARIANT_DEFAULTS),
        required=True,
        help="selected Android lunch variant",
    )
    parser.add_argument("--device-tree-commit", required=True)
    parser.add_argument(
        "--report", type=Path, required=True, help="JSON provenance output"
    )
    args = parser.parse_args(argv)

    try:
        if args.report.resolve() == args.system_prop.resolve():
            raise PropertyAlignmentError(
                "report path must not overwrite the device property file"
            )
        if args.report.is_symlink():
            raise PropertyAlignmentError(
                f"refusing to overwrite a symlinked report path: {args.report}"
            )
        if args.report.exists() and not args.report.is_file():
            raise PropertyAlignmentError(
                f"report path is not a regular file: {args.report}"
            )
        if args.system_prop.is_symlink():
            raise PropertyAlignmentError(
                f"refusing to edit a symlinked device property file: {args.system_prop}"
            )
        if args.system_prop.exists() and not args.system_prop.is_file():
            raise PropertyAlignmentError(
                f"device property path is not a regular file: {args.system_prop}"
            )
        original_bytes = (
            args.system_prop.read_bytes() if args.system_prop.exists() else None
        )
        args.report.parent.mkdir(parents=True, exist_ok=True)
        report = align_system_property(
            args.system_prop, args.android_variant, args.device_tree_commit
        )
        report_bytes = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode(
            "utf-8"
        )
        try:
            _atomic_write_file(args.report, report_bytes)
        except (OSError, PropertyAlignmentError) as write_error:
            if report["property"]["adjusted"]:
                if original_bytes is None:
                    raise PropertyAlignmentError(
                        "property report failed after an adjustment, but the original file is unavailable"
                    ) from write_error
                try:
                    _atomic_write_file(args.system_prop, original_bytes)
                except (OSError, PropertyAlignmentError) as rollback_error:
                    raise PropertyAlignmentError(
                        "property report write failed and system.prop rollback also failed "
                        f"({type(rollback_error).__name__})"
                    ) from rollback_error
            raise
    except (OSError, UnicodeError, PropertyAlignmentError) as exc:
        print(
            f"::error::Could not align miatoll system properties: {exc}",
            file=sys.stderr,
        )
        return 1

    _log_report(report, args.system_prop)
    print(f"Property-adjustment provenance: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
