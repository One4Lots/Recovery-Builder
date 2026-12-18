#!/usr/bin/env python3
"""Configure and record miatoll's variant-specific recovery SELinux mode."""

from __future__ import annotations

import argparse
import ast
import contextlib
import gzip
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any

ANDROID_VARIANTS = ("eng", "userdebug", "user")
SELINUX_MODES = {
    "eng": "permissive",
    "userdebug": "permissive",
    "user": "enforcing",
}
# The compiled debug policy is limited to this reviewed six-domain allowlist.
PERMISSIVE_RECOVERY_DOMAINS = (
    "recovery",
    "init",
    "logd",
    "adbd",
    "fastbootd",
    "ueventd",
)
# Upstream may declare postinstall permissive; it is deliberately excluded below.
UPSTREAM_PERMISSIVE_RECOVERY_DOMAINS = (
    "recovery",
    "init",
    "logd",
    "adbd",
    "fastbootd",
    "postinstall",
    "ueventd",
)
POLICY_PATH = "system/sepolicy/private/twrp.te"
BOARD_CONFIG_PATH = "device/xiaomi/miatoll/BoardConfig.mk"
KERNEL_IMAGE_PATH = "device/xiaomi/miatoll/prebuilt/fbev2/Image.gz"
DTB_PATH = "device/xiaomi/miatoll/prebuilt/fbev2/dtb"
DTBO_PATH = "device/xiaomi/miatoll/prebuilt/fbev2/dtbo"
COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
PERMISSIVE_DIRECTIVE = re.compile(
    r"(?m)^[ \t]*permissive[ \t]+([A-Za-z0-9_]+)[ \t]*;[ \t]*(?:\#.*)?$"
)
BOOT_MODE_PATTERN = re.compile(
    rb"(?<![A-Za-z0-9_.-])(?:androidboot\.)?selinux=[^\s\x00\"']+"
    rb"|(?<![A-Za-z0-9_.-])enforcing=0"
    rb"|(?<![A-Za-z0-9_.-])security=none"
)


class SelinuxConfigurationError(ValueError):
    """A pinned source cannot be changed without guessing or weakening policy."""


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _line_ending(text: str) -> str:
    endings = set(re.findall(r"\r\n|\n|\r", text))
    if len(endings) > 1:
        raise SelinuxConfigurationError(
            "source uses mixed line endings; refusing to rewrite it"
        )
    return next(iter(endings), "\n")


def _read_regular_file(path: Path, label: str) -> bytes:
    if path.is_symlink():
        raise SelinuxConfigurationError(f"refusing to read a symlinked {label}: {path}")
    if not path.is_file():
        raise SelinuxConfigurationError(
            f"required {label} is missing or not a regular file: {path}"
        )
    return path.read_bytes()


def _atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise SelinuxConfigurationError(f"refusing to overwrite a symlink: {path}")
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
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
        if temporary_name is not None and os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _make_policy_blocks(newline: str) -> tuple[tuple[str, ...], str]:
    unwrapped_variants = tuple(
        "".join(f"  permissive {domain};{newline}" for domain in domains)
        for domains in (
            PERMISSIVE_RECOVERY_DOMAINS,
            UPSTREAM_PERMISSIVE_RECOVERY_DOMAINS,
        )
    )
    wrapped = (
        f"  userdebug_or_eng(`{newline}"
        + "".join(
            f"    permissive {domain};{newline}"
            for domain in PERMISSIVE_RECOVERY_DOMAINS
        )
        + f"  '){newline}"
    )
    return unwrapped_variants, wrapped


def _verify_twrp_policy(text: str, newline: str) -> None:
    _unwrapped_variants, wrapped = _make_policy_blocks(newline)
    if text.count(wrapped) != 1:
        raise SelinuxConfigurationError(
            "TWRP recovery permissive domains are not inside exactly one userdebug_or_eng guard"
        )
    if len(PERMISSIVE_DIRECTIVE.findall(text)) != len(PERMISSIVE_RECOVERY_DOMAINS):
        raise SelinuxConfigurationError(
            "TWRP policy contains unexpected or duplicate permissive-domain directives"
        )
    found_domains = PERMISSIVE_DIRECTIVE.findall(text)
    if tuple(found_domains) != PERMISSIVE_RECOVERY_DOMAINS:
        raise SelinuxConfigurationError(
            "TWRP permissive-domain list differs from the reviewed pinned policy"
        )
    recovery_start = text.find("recovery_only(`")
    recovery_end = text.find("')", recovery_start + 1)
    variant_start = text.find("userdebug_or_eng(`")
    variant_end = text.find(f"  '){newline}", variant_start + 1)
    if not (0 <= recovery_start < variant_start < variant_end < recovery_end):
        raise SelinuxConfigurationError(
            "TWRP's userdebug_or_eng guard is not nested inside recovery_only"
        )


def _configure_twrp_policy(text: str) -> tuple[str, bool]:
    newline = _line_ending(text)
    unwrapped_variants, wrapped = _make_policy_blocks(newline)
    unwrapped_counts = [text.count(block) for block in unwrapped_variants]
    wrapped_count = text.count(wrapped)
    matching_source_blocks = [
        block
        for block, count in zip(unwrapped_variants, unwrapped_counts, strict=True)
        if count == 1
    ]
    if (
        len(matching_source_blocks) == 1
        and all(count <= 1 for count in unwrapped_counts)
        and wrapped_count == 0
    ):
        updated = text.replace(matching_source_blocks[0], wrapped, 1)
        changed = True
    elif not any(unwrapped_counts) and wrapped_count == 1:
        updated = text
        changed = False
    else:
        raise SelinuxConfigurationError(
            "private/twrp.te does not match the reviewed upstream permissive block; "
            "refusing a partial or ambiguous edit"
        )

    if updated.count("recovery_only(`") != 1:
        raise SelinuxConfigurationError(
            "private/twrp.te must contain exactly one recovery_only block"
        )
    _verify_twrp_policy(updated, newline)
    return updated, changed


def _line_content(line: str) -> str:
    return line.rstrip("\r\n")


def _is_make_continuation(line: str) -> bool:
    return _line_content(line).rstrip().endswith("\\")


def _selinux_make_block(newline: str) -> str:
    return (
        f"# Recovery SELinux mode follows the Android build variant.{newline}"
        f"ifneq ($(filter eng userdebug,$(TARGET_BUILD_VARIANT)),){newline}"
        f"BOARD_KERNEL_CMDLINE += androidboot.selinux=permissive{newline}"
        f"endif{newline}{newline}"
    )


def _active_selinux_mode_lines(lines: list[str]) -> list[int]:
    result: list[int] = []
    for index, line in enumerate(lines):
        active_text = _line_content(line).split("#", 1)[0]
        if "androidboot.selinux=permissive" in active_text:
            result.append(index)
    return result


def _configure_board_config(text: str) -> tuple[str, bool]:
    newline = _line_ending(text)
    lines = text.splitlines(keepends=True)
    assignment_indices = [
        index
        for index, line in enumerate(lines)
        if re.match(r"^[ \t]*BOARD_KERNEL_CMDLINE[ \t]*:?=", _line_content(line))
    ]
    if len(assignment_indices) != 1:
        raise SelinuxConfigurationError(
            "BoardConfig.mk must have exactly one BOARD_KERNEL_CMDLINE assignment"
        )

    marker = "BOARD_KERNEL_IMAGE_NAME := Image"
    if text.count(marker) != 1:
        raise SelinuxConfigurationError(
            "BoardConfig.mk no longer has the reviewed kernel-image insertion point"
        )
    block = _selinux_make_block(newline)
    active_mode_lines = _active_selinux_mode_lines(lines)
    block_count = text.count(block)

    if block_count == 1:
        if len(active_mode_lines) != 1:
            raise SelinuxConfigurationError(
                "conditional SELinux block has a missing or duplicate permissive argument"
            )
        token_line = active_mode_lines[0]
        block_start_line = text[: text.index(block)].count(newline)
        block_end_line = block_start_line + len(block.splitlines())
        if not block_start_line <= token_line < block_end_line:
            raise SelinuxConfigurationError(
                "androidboot.selinux=permissive is not confined to the debug-variant guard"
            )
        updated = text
        changed = False
    elif block_count == 0 and len(active_mode_lines) == 1:
        token_index = active_mode_lines[0]
        assignment_index = assignment_indices[0]
        if token_index <= assignment_index:
            raise SelinuxConfigurationError(
                "permissive kernel argument is not inside BOARD_KERNEL_CMDLINE"
            )

        cmdline_end = assignment_index
        while cmdline_end < len(lines) - 1 and _is_make_continuation(
            lines[cmdline_end]
        ):
            cmdline_end += 1
        if not assignment_index <= token_index <= cmdline_end:
            raise SelinuxConfigurationError(
                "permissive kernel argument is not inside BOARD_KERNEL_CMDLINE"
            )
        token_body = _line_content(lines[token_index])
        if not re.fullmatch(
            r"[ \t]*androidboot\.selinux=permissive[ \t]*\\[ \t]*", token_body
        ):
            raise SelinuxConfigurationError(
                "permissive SELinux argument has an unexpected Makefile expression"
            )
        if token_index == assignment_index or not _is_make_continuation(
            lines[token_index - 1]
        ):
            raise SelinuxConfigurationError(
                "removing the permissive argument would break the kernel command-line continuation"
            )

        del lines[token_index]
        updated_without_block = "".join(lines)
        insertion_point = updated_without_block.index(marker)
        if updated_without_block.index(marker) <= updated_without_block.index(
            "BOARD_KERNEL_CMDLINE"
        ):
            raise SelinuxConfigurationError(
                "kernel command-line conditional would be placed before its assignment"
            )
        updated = (
            updated_without_block[:insertion_point]
            + block
            + updated_without_block[insertion_point:]
        )
        changed = True
    else:
        raise SelinuxConfigurationError(
            "BoardConfig.mk has an unguarded, missing, duplicated, or partially edited "
            "androidboot.selinux=permissive setting"
        )

    updated_lines = updated.splitlines(keepends=True)
    if len(_active_selinux_mode_lines(updated_lines)) != 1:
        raise SelinuxConfigurationError(
            "BoardConfig.mk must contain exactly one conditional permissive SELinux argument"
        )
    if updated.count(block) != 1:
        raise SelinuxConfigurationError(
            "BoardConfig.mk conditional SELinux block is malformed"
        )
    if len(assignment_indices) != 1:
        raise SelinuxConfigurationError(
            "BOARD_KERNEL_CMDLINE assignment became ambiguous"
        )
    return updated, changed


def _parse_kernel_config(image_gz: Path) -> tuple[dict[str, str], bytes, bytes]:
    raw = _read_regular_file(image_gz, "prebuilt kernel image")
    if not raw.startswith(b"\x1f\x8b\x08"):
        raise SelinuxConfigurationError(
            "prebuilt kernel is not a gzip-compressed image"
        )
    try:
        image = gzip.decompress(raw)
    except (EOFError, OSError, zlib.error) as exc:
        raise SelinuxConfigurationError(
            "could not decompress the prebuilt kernel image"
        ) from exc

    start_marker = b"IKCFG_ST"
    end_marker = b"IKCFG_ED"
    start = image.find(start_marker)
    end = image.find(end_marker, start + len(start_marker)) if start >= 0 else -1
    if start < 0 or end <= start or image.find(start_marker, start + 1) >= 0:
        raise SelinuxConfigurationError(
            "prebuilt kernel does not contain one unambiguous embedded IKCONFIG"
        )
    compressed_config = image[start + len(start_marker) : end]
    try:
        config_bytes = gzip.decompress(compressed_config)
        config_text = config_bytes.decode("utf-8")
    except (EOFError, OSError, UnicodeDecodeError, zlib.error) as exc:
        raise SelinuxConfigurationError(
            "prebuilt kernel IKCONFIG is malformed or not UTF-8"
        ) from exc

    config: dict[str, str] = {}
    for line in config_text.splitlines():
        set_match = re.fullmatch(r"(CONFIG_[A-Z0-9_]+)=(.*)", line)
        unset_match = re.fullmatch(r"# (CONFIG_[A-Z0-9_]+) is not set", line)
        if set_match:
            key, value = set_match.groups()
        elif unset_match:
            key, value = unset_match.group(1), "n"
        else:
            continue
        if key in config:
            raise SelinuxConfigurationError(f"duplicate kernel config entry: {key}")
        config[key] = value

    for required_key in (
        "CONFIG_SECURITY",
        "CONFIG_SECURITY_SELINUX",
        "CONFIG_SECURITY_SELINUX_DISABLE",
        "CONFIG_CMDLINE_FROM_BOOTLOADER",
        "CONFIG_CMDLINE_EXTEND",
        "CONFIG_CMDLINE_FORCE",
        "CONFIG_CMDLINE",
    ):
        if required_key not in config:
            raise SelinuxConfigurationError(
                f"prebuilt kernel IKCONFIG is missing {required_key}"
            )

    if config["CONFIG_SECURITY"] != "y" or config["CONFIG_SECURITY_SELINUX"] != "y":
        raise SelinuxConfigurationError("prebuilt kernel does not enable SELinux")
    if config["CONFIG_SECURITY_SELINUX_DISABLE"] == "y":
        raise SelinuxConfigurationError("prebuilt kernel allows SELinux to be disabled")
    if config["CONFIG_CMDLINE_FORCE"] == "y":
        raise SelinuxConfigurationError(
            "prebuilt kernel forces its built-in command line and could ignore the image mode"
        )
    if not (
        config["CONFIG_CMDLINE_FROM_BOOTLOADER"] == "y"
        or config["CONFIG_CMDLINE_EXTEND"] == "y"
    ):
        raise SelinuxConfigurationError(
            "prebuilt kernel does not consume or append the boot-image command line"
        )

    try:
        embedded_command_line = ast.literal_eval(config["CONFIG_CMDLINE"])
    except (SyntaxError, ValueError) as exc:
        raise SelinuxConfigurationError(
            "prebuilt kernel CONFIG_CMDLINE is malformed"
        ) from exc
    if not isinstance(embedded_command_line, str):
        raise SelinuxConfigurationError(
            "prebuilt kernel CONFIG_CMDLINE is not a string"
        )
    if BOOT_MODE_PATTERN.search(embedded_command_line.encode("utf-8")):
        raise SelinuxConfigurationError(
            "prebuilt kernel CONFIG_CMDLINE contains a hard-coded SELinux mode override"
        )
    return config, raw, config_bytes


def _audit_static_boot_asset(path: Path, label: str) -> tuple[bytes, list[str]]:
    raw = _read_regular_file(path, label)
    mode_overrides = sorted(
        {match.decode("ascii") for match in BOOT_MODE_PATTERN.findall(raw)}
    )
    if mode_overrides:
        raise SelinuxConfigurationError(
            f"{label} contains a static SELinux mode override: {', '.join(mode_overrides)}"
        )
    return raw, mode_overrides


def _configure(
    board_config: Path,
    twrp_policy: Path,
    kernel_image: Path,
    dtb: Path,
    dtbo: Path,
    android_variant: str,
    device_tree_commit: str,
    system_sepolicy_commit: str,
) -> tuple[dict[str, Any], dict[Path, bytes], dict[Path, bytes]]:
    if android_variant not in SELINUX_MODES:
        raise SelinuxConfigurationError(
            f"unsupported Android build variant: {android_variant!r}"
        )
    for label, commit in (
        ("device-tree", device_tree_commit),
        ("system/sepolicy", system_sepolicy_commit),
    ):
        if not COMMIT_PATTERN.fullmatch(commit):
            raise SelinuxConfigurationError(
                f"{label} commit must be a full lowercase 40-character Git SHA"
            )

    source_bytes = {
        board_config: _read_regular_file(board_config, "BoardConfig.mk"),
        twrp_policy: _read_regular_file(twrp_policy, "TWRP SELinux policy"),
    }
    kernel_config, kernel_bytes, kernel_config_bytes = _parse_kernel_config(
        kernel_image
    )
    dtb_bytes, _ = _audit_static_boot_asset(dtb, "prebuilt FDT/DTB")
    dtbo_bytes, _ = _audit_static_boot_asset(dtbo, "prebuilt Android DTBO")

    try:
        board_text = source_bytes[board_config].decode("utf-8")
        policy_text = source_bytes[twrp_policy].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SelinuxConfigurationError(
            "SELinux source files must be UTF-8 text"
        ) from exc

    updated_board_text, board_changed = _configure_board_config(board_text)
    updated_policy_text, policy_changed = _configure_twrp_policy(policy_text)
    updated_bytes = {
        board_config: updated_board_text.encode("utf-8"),
        twrp_policy: updated_policy_text.encode("utf-8"),
    }

    mode = SELINUX_MODES[android_variant]
    embedded_command_line = ast.literal_eval(kernel_config["CONFIG_CMDLINE"])
    kernel_config_values = {
        "security_enabled": kernel_config["CONFIG_SECURITY"] == "y",
        "selinux_enabled": kernel_config["CONFIG_SECURITY_SELINUX"] == "y",
        "selinux_disable_allowed": kernel_config["CONFIG_SECURITY_SELINUX_DISABLE"]
        == "y",
        "cmdline_from_bootloader": kernel_config["CONFIG_CMDLINE_FROM_BOOTLOADER"]
        == "y",
        "cmdline_extend": kernel_config["CONFIG_CMDLINE_EXTEND"] == "y",
        "cmdline_force": kernel_config["CONFIG_CMDLINE_FORCE"] == "y",
        "embedded_cmdline": embedded_command_line,
    }
    report: dict[str, Any] = {
        "schema_version": 1,
        "device_tree_commit": device_tree_commit,
        "system_sepolicy_commit": system_sepolicy_commit,
        "android_build_variant": android_variant,
        "selinux_mode": mode,
        "variant_mode_matrix": dict(SELINUX_MODES),
        "recovery_policy": {
            "path": POLICY_PATH,
            "guard": "recovery_only + userdebug_or_eng",
            "permissive_domains": list(PERMISSIVE_RECOVERY_DOMAINS),
            "source_sha256": sha256_bytes(source_bytes[twrp_policy]),
            "built_sha256": sha256_bytes(updated_bytes[twrp_policy]),
            "changed": policy_changed,
        },
        "kernel_cmdline": {
            "path": BOARD_CONFIG_PATH,
            "debug_argument": "androidboot.selinux=permissive",
            "variant_condition": "$(filter eng userdebug,$(TARGET_BUILD_VARIANT))",
            "source_sha256": sha256_bytes(source_bytes[board_config]),
            "built_sha256": sha256_bytes(updated_bytes[board_config]),
            "changed": board_changed,
        },
        "prebuilt_kernel": {
            "path": KERNEL_IMAGE_PATH,
            "sha256": sha256_bytes(kernel_bytes),
            "ikconfig_sha256": sha256_bytes(kernel_config_bytes),
            **kernel_config_values,
        },
        "prebuilt_boot_assets": {
            "dtb": {"path": DTB_PATH, "sha256": sha256_bytes(dtb_bytes)},
            "dtbo": {"path": DTBO_PATH, "sha256": sha256_bytes(dtbo_bytes)},
            "mode_overrides": [],
        },
    }
    return report, source_bytes, updated_bytes


def configure_miatoll_selinux(
    board_config: Path,
    twrp_policy: Path,
    kernel_image: Path,
    dtb: Path,
    dtbo: Path,
    android_variant: str,
    device_tree_commit: str,
    system_sepolicy_commit: str,
    report_path: Path,
) -> dict[str, Any]:
    report, original_files, updated_files = _configure(
        board_config,
        twrp_policy,
        kernel_image,
        dtb,
        dtbo,
        android_variant,
        device_tree_commit,
        system_sepolicy_commit,
    )
    if report_path.is_symlink():
        raise SelinuxConfigurationError(
            f"refusing to overwrite a symlinked SELinux report: {report_path}"
        )
    source_paths = {path.resolve() for path in original_files}
    if report_path.resolve() in source_paths:
        raise SelinuxConfigurationError(
            "SELinux report path collides with a policy source file"
        )

    report_bytes = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")
    written: list[Path] = []
    try:
        for path, updated in updated_files.items():
            if updated != original_files[path]:
                _atomic_write(path, updated)
                written.append(path)
        _atomic_write(report_path, report_bytes)
    except (OSError, SelinuxConfigurationError):
        for path in reversed(written):
            with contextlib.suppress(OSError, SelinuxConfigurationError):
                _atomic_write(path, original_files[path])
        raise
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board-config", type=Path, required=True)
    parser.add_argument("--twrp-policy", type=Path, required=True)
    parser.add_argument("--kernel-image", type=Path, required=True)
    parser.add_argument("--dtb", type=Path, required=True)
    parser.add_argument("--dtbo", type=Path, required=True)
    parser.add_argument("--android-variant", choices=ANDROID_VARIANTS, required=True)
    parser.add_argument("--device-tree-commit", required=True)
    parser.add_argument("--system-sepolicy-commit", required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        report = configure_miatoll_selinux(
            args.board_config,
            args.twrp_policy,
            args.kernel_image,
            args.dtb,
            args.dtbo,
            args.android_variant,
            args.device_tree_commit,
            args.system_sepolicy_commit,
            args.report,
        )
    except (
        OSError,
        UnicodeError,
        gzip.BadGzipFile,
        zlib.error,
        SelinuxConfigurationError,
        ValueError,
    ) as exc:
        print(
            f"::error::Could not configure miatoll SELinux mode: {exc}", file=sys.stderr
        )
        return 1

    print(
        "Configured miatoll recovery SELinux mode: "
        f"Android {args.android_variant} => {report['selinux_mode']}; "
        "eng/userdebug retain permissive behavior and user is enforcing."
    )
    print(
        "SELinux policy provenance: "
        f"device tree {report['device_tree_commit']}; "
        f"system/sepolicy {report['system_sepolicy_commit']}"
    )
    print(f"SELinux configuration report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
