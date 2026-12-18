#!/usr/bin/env python3
"""Audit the compiled miatoll recovery SELinux policy and boot-image mode."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex

# Subprocesses use fixed argument arrays, no shell, and explicit timeouts.
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from scripts.configure_miatoll_selinux import (
        ANDROID_VARIANTS,
        PERMISSIVE_RECOVERY_DOMAINS,
        SELINUX_MODES,
        SelinuxConfigurationError,
        sha256_bytes,
    )
elif __package__:
    from .configure_miatoll_selinux import (
        ANDROID_VARIANTS,
        PERMISSIVE_RECOVERY_DOMAINS,
        SELINUX_MODES,
        SelinuxConfigurationError,
        sha256_bytes,
    )
else:
    from configure_miatoll_selinux import (
        ANDROID_VARIANTS,
        PERMISSIVE_RECOVERY_DOMAINS,
        SELINUX_MODES,
        SelinuxConfigurationError,
        sha256_bytes,
    )


class SelinuxAuditError(ValueError):
    """The compiled recovery does not match its requested SELinux mode."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path, label: str) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise SelinuxAuditError(
            f"{label} is missing, empty, or not a regular file: {path}"
        )
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SelinuxAuditError(
            f"could not parse {label}: {type(exc).__name__}"
        ) from exc
    if not isinstance(value, dict):
        raise SelinuxAuditError(f"{label} must be a JSON object")
    return value


def _require_regular(path: Path, label: str) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise SelinuxAuditError(
            f"{label} is missing, empty, or not a regular file: {path}"
        )


def _kernel_mode_tokens(command_line: str) -> list[str]:
    try:
        tokens = shlex.split(command_line, posix=True)
    except ValueError as exc:
        raise SelinuxAuditError(
            "kernel command line contains malformed shell quoting"
        ) from exc
    return tokens


def _verify_command_line(command_line: str, android_variant: str, label: str) -> None:
    tokens = _kernel_mode_tokens(command_line)
    selinux_values = [
        token.partition("=")[2]
        for token in tokens
        if token.startswith("androidboot.selinux=")
    ]
    if len(selinux_values) > 1:
        raise SelinuxAuditError(
            f"{label} contains duplicate androidboot.selinux arguments"
        )
    generic_selinux = sorted(token for token in tokens if token.startswith("selinux="))
    if generic_selinux:
        raise SelinuxAuditError(
            f"{label} contains an unexpected kernel SELinux argument: {', '.join(generic_selinux)}"
        )
    forbidden = sorted(
        token for token in tokens if token in {"enforcing=0", "security=none"}
    )
    if forbidden:
        raise SelinuxAuditError(
            f"{label} contains SELinux-disabling argument(s): {', '.join(forbidden)}"
        )

    if SELINUX_MODES[android_variant] == "permissive":
        if selinux_values != ["permissive"]:
            raise SelinuxAuditError(
                f"{label} must contain exactly one androidboot.selinux=permissive "
                f"argument for Android {android_variant}"
            )
    elif selinux_values not in ([], ["enforcing"]):
        raise SelinuxAuditError(
            f"{label} must omit the permissive SELinux override for Android user"
        )


def _extract_boot_image_command_line(
    unpack_bootimg: Path, recovery_image: Path
) -> tuple[str, int]:
    _require_regular(unpack_bootimg, "pinned unpack_bootimg.py")
    _require_regular(recovery_image, "built recovery image")
    with tempfile.TemporaryDirectory(prefix="miatoll-selinux-unpack-") as temporary:
        output_dir = Path(temporary) / "unpacked"
        try:
            # The invoked Python script and output paths are validated above.
            result = subprocess.run(  # nosec B603
                [
                    sys.executable,
                    str(unpack_bootimg),
                    "--boot_img",
                    str(recovery_image),
                    "--out",
                    str(output_dir),
                ],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SelinuxAuditError(
                f"could not unpack the recovery image: {type(exc).__name__}"
            ) from exc
        if result.returncode != 0:
            diagnostic = (result.stderr or result.stdout).strip().splitlines()
            tail = diagnostic[-1] if diagnostic else "no diagnostic output"
            raise SelinuxAuditError(
                f"pinned unpack_bootimg.py failed (exit={result.returncode}): {tail}"
            )

    info: dict[str, str] = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.partition(": ")
        if separator and key in {
            "boot magic",
            "boot image header version",
            "command line args",
            "additional command line args",
        }:
            if key in info:
                raise SelinuxAuditError(f"unpack_bootimg.py repeated its {key!r} field")
            info[key] = value

    if info.get("boot magic") != "ANDROID!":
        raise SelinuxAuditError(
            "recovery image does not contain an Android boot-image header"
        )
    if info.get("boot image header version") != "2":
        raise SelinuxAuditError(
            "miatoll recovery image must use the configured Android boot header version 2"
        )
    if "command line args" not in info:
        raise SelinuxAuditError(
            "unpack_bootimg.py did not report the recovery command line"
        )
    command_line = info["command line args"]
    extra = info.get("additional command line args", "")
    if extra:
        command_line = f"{command_line} {extra}".strip()
    return command_line, 2


def _verify_configuration_report(
    report_path: Path,
    android_variant: str,
    kernel_image: Path,
    dtb: Path,
    dtbo: Path,
) -> dict[str, Any]:
    report = _read_json(report_path, "SELinux configuration report")
    if report.get("schema_version") != 1:
        raise SelinuxAuditError(
            "SELinux configuration report has an unsupported schema"
        )
    if report.get("android_build_variant") != android_variant:
        raise SelinuxAuditError(
            "SELinux configuration report has the wrong Android variant"
        )
    if report.get("selinux_mode") != SELINUX_MODES[android_variant]:
        raise SelinuxAuditError(
            "SELinux configuration report has the wrong runtime mode"
        )
    if report.get("variant_mode_matrix") != SELINUX_MODES:
        raise SelinuxAuditError(
            "SELinux configuration report has an unexpected variant-mode matrix"
        )

    recovery_policy = report.get("recovery_policy")
    kernel = report.get("prebuilt_kernel")
    boot_assets = report.get("prebuilt_boot_assets")
    if not isinstance(recovery_policy, dict) or not isinstance(kernel, dict):
        raise SelinuxAuditError(
            "SELinux configuration report has malformed policy/kernel sections"
        )
    if not isinstance(boot_assets, dict):
        raise SelinuxAuditError(
            "SELinux configuration report has malformed boot assets"
        )
    if recovery_policy.get("permissive_domains") != list(PERMISSIVE_RECOVERY_DOMAINS):
        raise SelinuxAuditError(
            "SELinux configuration report has an unexpected TWRP domain list"
        )
    if recovery_policy.get("guard") != "recovery_only + userdebug_or_eng":
        raise SelinuxAuditError(
            "TWRP permissive domains are not reported as variant-guarded"
        )

    if kernel.get("sha256") != sha256_file(kernel_image):
        raise SelinuxAuditError(
            "prebuilt kernel changed after SELinux configuration preflight"
        )
    for name, path in (("dtb", dtb), ("dtbo", dtbo)):
        asset = boot_assets.get(name)
        if not isinstance(asset, dict) or asset.get("sha256") != sha256_file(path):
            raise SelinuxAuditError(
                f"prebuilt {name} changed after SELinux configuration preflight"
            )
    if boot_assets.get("mode_overrides") != []:
        raise SelinuxAuditError(
            "SELinux configuration report records a static DTB/DTBO mode override"
        )

    for key, expected in (
        ("security_enabled", True),
        ("selinux_enabled", True),
        ("selinux_disable_allowed", False),
        ("cmdline_force", False),
    ):
        if kernel.get(key) is not expected:
            raise SelinuxAuditError(
                f"prebuilt kernel configuration fails the {key} SELinux check"
            )
    if (
        kernel.get("cmdline_extend") is not True
        and kernel.get("cmdline_from_bootloader") is not True
    ):
        raise SelinuxAuditError(
            "prebuilt kernel does not accept the recovery boot-image command line"
        )
    return report


def _permissive_domains(sepolicy_analyze: Path, policy_binary: Path) -> list[str]:
    _require_regular(sepolicy_analyze, "sepolicy-analyze")
    _require_regular(policy_binary, "compiled recovery SELinux policy")
    try:
        # The analyzer and policy are validated regular files; no shell is used.
        result = subprocess.run(  # nosec B603
            [str(sepolicy_analyze), str(policy_binary), "permissive"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SelinuxAuditError(
            f"could not inspect the compiled recovery policy: {type(exc).__name__}"
        ) from exc
    if result.returncode != 0:
        diagnostic = (result.stderr or result.stdout).strip().splitlines()
        tail = diagnostic[-1] if diagnostic else "no diagnostic output"
        raise SelinuxAuditError(
            f"sepolicy-analyze failed (exit={result.returncode}): {tail}"
        )
    domains = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if any(re.fullmatch(r"[A-Za-z0-9_]+", domain) is None for domain in domains):
        raise SelinuxAuditError("sepolicy-analyze returned a malformed domain name")
    if len(domains) != len(set(domains)):
        raise SelinuxAuditError(
            "sepolicy-analyze returned duplicate permissive domains"
        )
    return sorted(domains)


def audit_miatoll_selinux(
    android_variant: str,
    configuration_report: Path,
    policy_binary: Path,
    sepolicy_analyze: Path,
    recovery_image: Path,
    unpack_bootimg: Path,
    kernel_image: Path,
    dtb: Path,
    dtbo: Path,
    configured_kernel_cmdline: str,
    report_path: Path,
) -> dict[str, Any]:
    if android_variant not in SELINUX_MODES:
        raise SelinuxAuditError(
            f"unsupported Android build variant: {android_variant!r}"
        )
    configuration = _verify_configuration_report(
        configuration_report, android_variant, kernel_image, dtb, dtbo
    )
    _verify_command_line(
        configured_kernel_cmdline,
        android_variant,
        "evaluated BOARD_KERNEL_CMDLINE",
    )
    image_command_line, header_version = _extract_boot_image_command_line(
        unpack_bootimg, recovery_image
    )
    _verify_command_line(
        image_command_line, android_variant, "built recovery-image command line"
    )

    domains = _permissive_domains(sepolicy_analyze, policy_binary)
    if SELINUX_MODES[android_variant] == "enforcing":
        if domains:
            raise SelinuxAuditError(
                "Android user recovery policy is not enforcing; permissive domains remain: "
                + ", ".join(domains)
            )
    else:
        expected_domains = sorted(PERMISSIVE_RECOVERY_DOMAINS)
        if domains != expected_domains:
            missing = sorted(set(expected_domains).difference(domains))
            unexpected = sorted(set(domains).difference(expected_domains))
            details = []
            if missing:
                details.append("missing: " + ", ".join(missing))
            if unexpected:
                details.append("unexpected: " + ", ".join(unexpected))
            raise SelinuxAuditError(
                "Android eng/userdebug recovery policy must contain exactly the reviewed "
                "permissive domains (" + "; ".join(details) + ")"
            )

    recovery_image_sha256 = sha256_file(recovery_image)
    policy_sha256 = sha256_file(policy_binary)
    configured_cmdline_sha256 = sha256_bytes(configured_kernel_cmdline.encode("utf-8"))
    image_cmdline_sha256 = sha256_bytes(image_command_line.encode("utf-8"))
    report: dict[str, Any] = {
        "schema_version": 1,
        "device_tree_commit": configuration["device_tree_commit"],
        "system_sepolicy_commit": configuration["system_sepolicy_commit"],
        "android_build_variant": android_variant,
        "selinux_mode": SELINUX_MODES[android_variant],
        "configuration_report_sha256": sha256_file(configuration_report),
        "recovery_policy": {
            "sha256": policy_sha256,
            "permissive_domains": domains,
        },
        "kernel_command_line": {
            "configured": configured_kernel_cmdline,
            "configured_sha256": configured_cmdline_sha256,
            "recovery_image": image_command_line,
            "recovery_image_sha256": image_cmdline_sha256,
            "recovery_image_header_version": header_version,
            "permissive_argument_expected": SELINUX_MODES[android_variant]
            == "permissive",
            "permissive_argument_in_configured": "androidboot.selinux=permissive"
            in _kernel_mode_tokens(configured_kernel_cmdline),
            "permissive_argument_in_image": "androidboot.selinux=permissive"
            in _kernel_mode_tokens(image_command_line),
        },
        "prebuilt_kernel": {
            "path": configuration["prebuilt_kernel"]["path"],
            "sha256": configuration["prebuilt_kernel"]["sha256"],
            "ikconfig_sha256": configuration["prebuilt_kernel"]["ikconfig_sha256"],
            "selinux_enabled": configuration["prebuilt_kernel"]["selinux_enabled"],
            "selinux_disable_allowed": configuration["prebuilt_kernel"][
                "selinux_disable_allowed"
            ],
            "cmdline_extend": configuration["prebuilt_kernel"]["cmdline_extend"],
            "cmdline_from_bootloader": configuration["prebuilt_kernel"][
                "cmdline_from_bootloader"
            ],
            "cmdline_force": configuration["prebuilt_kernel"]["cmdline_force"],
        },
        "prebuilt_boot_assets": configuration["prebuilt_boot_assets"],
        "recovery_image": {
            "sha256": recovery_image_sha256,
            "bytes": recovery_image.stat().st_size,
        },
        "checks": {
            "source_configuration": "passed",
            "prebuilt_kernel_selinux": "passed",
            "compiled_policy_domains": "passed",
            "recovery_image_command_line": "passed",
        },
        "device_validation": {
            "status": "not_performed",
            "note": "Build-time artifacts were audited; runtime enforcement requires on-device validation.",
        },
    }
    if report_path.is_symlink():
        raise SelinuxAuditError(
            f"refusing to overwrite a symlinked report: {report_path}"
        )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{report_path.name}.",
            suffix=".tmp",
            dir=report_path.parent,
            delete=False,
        ) as stream:
            temporary_name = stream.name
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, report_path)
    finally:
        if temporary_name is not None and os.path.exists(temporary_name):
            os.unlink(temporary_name)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--android-variant", choices=ANDROID_VARIANTS, required=True)
    parser.add_argument("--check-command-line-only", action="store_true")
    parser.add_argument("--configuration-report", type=Path)
    parser.add_argument("--policy-binary", type=Path)
    parser.add_argument("--sepolicy-analyze", type=Path)
    parser.add_argument("--recovery-image", type=Path)
    parser.add_argument("--unpack-bootimg", type=Path)
    parser.add_argument("--kernel-image", type=Path)
    parser.add_argument("--dtb", type=Path)
    parser.add_argument("--dtbo", type=Path)
    parser.add_argument("--configured-kernel-cmdline")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)

    if args.check_command_line_only:
        if args.configured_kernel_cmdline is None:
            parser.error(
                "--check-command-line-only requires --configured-kernel-cmdline"
            )
        try:
            _verify_command_line(
                args.configured_kernel_cmdline,
                args.android_variant,
                "evaluated BOARD_KERNEL_CMDLINE",
            )
        except SelinuxAuditError as exc:
            print(
                f"::error::miatoll SELinux command-line check failed: {exc}",
                file=sys.stderr,
            )
            return 1
        print(f"Validated BOARD_KERNEL_CMDLINE for Android {args.android_variant}.")
        return 0

    required_values = {
        "--configuration-report": args.configuration_report,
        "--policy-binary": args.policy_binary,
        "--sepolicy-analyze": args.sepolicy_analyze,
        "--recovery-image": args.recovery_image,
        "--unpack-bootimg": args.unpack_bootimg,
        "--kernel-image": args.kernel_image,
        "--dtb": args.dtb,
        "--dtbo": args.dtbo,
        "--configured-kernel-cmdline": args.configured_kernel_cmdline,
        "--report": args.report,
    }
    missing_arguments = [
        option for option, value in required_values.items() if value is None
    ]
    if missing_arguments:
        parser.error("missing required arguments: " + ", ".join(missing_arguments))

    try:
        report = audit_miatoll_selinux(
            args.android_variant,
            args.configuration_report,
            args.policy_binary,
            args.sepolicy_analyze,
            args.recovery_image,
            args.unpack_bootimg,
            args.kernel_image,
            args.dtb,
            args.dtbo,
            args.configured_kernel_cmdline,
            args.report,
        )
    except (OSError, SelinuxAuditError, SelinuxConfigurationError, ValueError) as exc:
        print(f"::error::miatoll SELinux audit failed: {exc}", file=sys.stderr)
        return 1

    print(
        "Verified compiled miatoll SELinux build artifacts: "
        f"Android {report['android_build_variant']} => {report['selinux_mode']}; "
        f"permissive recovery domains={len(report['recovery_policy']['permissive_domains'])}."
    )
    print(
        "On-device SELinux runtime enforcement was not validated by this build audit."
    )
    print(f"SELinux audit report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
