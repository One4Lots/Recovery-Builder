"""Tests for post-build SELinux policy and recovery-image mode audits."""

from __future__ import annotations

import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.audit_miatoll_selinux import (
    SelinuxAuditError,
    audit_miatoll_selinux,
    main,
)
from scripts.configure_miatoll_selinux import (
    PERMISSIVE_RECOVERY_DOMAINS,
    configure_miatoll_selinux,
)

DEVICE_TREE_COMMIT = "10c6022a54c0e26d5f4cf9ae0a32100a258d5e46"
SYSTEM_SEPOLICY_COMMIT = "9" * 40
BOARD_CONFIG_SOURCE = (
    "BOARD_KERNEL_CMDLINE := console=ttyMSM0 \\\n"
    "\tandroidboot.selinux=permissive \\\n"
    "\tandroidboot.init_fatal_reboot_target=recovery\n"
    "BOARD_KERNEL_IMAGE_NAME := Image\n"
)
TWRP_POLICY_SOURCE = (
    "recovery_only(`\n"
    "  permissive recovery;\n"
    "  permissive init;\n"
    "  permissive logd;\n"
    "  permissive adbd;\n"
    "  permissive fastbootd;\n"
    "  permissive postinstall;\n"
    "  permissive ueventd;\n"
    "')\n"
)
KERNEL_CONFIG = (
    b"CONFIG_SECURITY=y\n"
    b"CONFIG_SECURITY_SELINUX=y\n"
    b"# CONFIG_SECURITY_SELINUX_DISABLE is not set\n"
    b"# CONFIG_CMDLINE_FROM_BOOTLOADER is not set\n"
    b"CONFIG_CMDLINE_EXTEND=y\n"
    b"# CONFIG_CMDLINE_FORCE is not set\n"
    b'CONFIG_CMDLINE="cgroup_disable=pressure"\n'
)


def make_inputs(directory: Path, variant: str) -> dict[str, Path | str]:
    board = directory / "BoardConfig.mk"
    board.write_text(BOARD_CONFIG_SOURCE, encoding="utf-8")
    twrp = directory / "twrp.te"
    twrp.write_text(TWRP_POLICY_SOURCE, encoding="utf-8")
    kernel = directory / "Image.gz"
    embedded = b"kernel" + b"IKCFG_ST" + gzip.compress(KERNEL_CONFIG) + b"IKCFG_ED"
    kernel.write_bytes(gzip.compress(embedded))
    dtb = directory / "dtb"
    dtb.write_bytes(b"\xd0\x0d\xfe\xedfixture-dtb")
    dtbo = directory / "dtbo"
    dtbo.write_bytes(b"\xd7\xb7\xab\x1efixture-dtbo")
    configuration_report = directory / "selinux-configuration.json"
    configure_miatoll_selinux(
        board,
        twrp,
        kernel,
        dtb,
        dtbo,
        variant,
        DEVICE_TREE_COMMIT,
        SYSTEM_SEPOLICY_COMMIT,
        configuration_report,
    )

    mode_arg = (
        " androidboot.selinux=permissive" if variant in {"eng", "userdebug"} else ""
    )
    configured_cmdline = f"console=ttyMSM0{mode_arg}"
    fake_unpack = directory / "unpack_bootimg.py"
    fake_unpack.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "command_line = " + repr(configured_cmdline) + "\n"
        "print('boot magic: ANDROID!')\n"
        "print('boot image header version: 2')\n"
        "print('command line args: ' + command_line)\n"
        "print('additional command line args: ')\n",
        encoding="utf-8",
    )
    fake_unpack.chmod(0o755)
    recovery_image = directory / "recovery.img"
    recovery_image.write_bytes(b"test-recovery-image")
    policy_binary = directory / "sepolicy"
    policy_binary.write_bytes(b"compiled-policy-binary")
    analyzer = directory / "sepolicy-analyze"
    domain_output = "\n".join(PERMISSIVE_RECOVERY_DOMAINS if variant != "user" else ())
    analyzer.write_text(
        "#!/usr/bin/env python3\n" + "print(" + repr(domain_output) + ")\n",
        encoding="utf-8",
    )
    analyzer.chmod(0o755)
    return {
        "variant": variant,
        "configuration_report": configuration_report,
        "kernel": kernel,
        "dtb": dtb,
        "dtbo": dtbo,
        "configured_cmdline": configured_cmdline,
        "unpack": fake_unpack,
        "recovery_image": recovery_image,
        "policy_binary": policy_binary,
        "analyzer": analyzer,
        "board": board,
        "twrp": twrp,
    }


def audit_inputs(
    directory: Path, inputs: dict[str, Path | str], report: Path
) -> dict[str, object]:
    return audit_miatoll_selinux(
        str(inputs["variant"]),
        Path(inputs["configuration_report"]),
        Path(inputs["policy_binary"]),
        Path(inputs["analyzer"]),
        Path(inputs["recovery_image"]),
        Path(inputs["unpack"]),
        Path(inputs["kernel"]),
        Path(inputs["dtb"]),
        Path(inputs["dtbo"]),
        str(inputs["configured_cmdline"]),
        report,
    )


class MiatollSelinuxAuditTests(unittest.TestCase):
    def test_user_policy_and_final_image_must_both_be_enforcing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "user")
            report = audit_inputs(directory, inputs, directory / "selinux-audit.json")
            persisted = json.loads(
                (directory / "selinux-audit.json").read_text(encoding="utf-8")
            )

        self.assertEqual(report, persisted)
        self.assertEqual(report["selinux_mode"], "enforcing")
        self.assertEqual(report["recovery_policy"]["permissive_domains"], [])
        self.assertFalse(
            report["kernel_command_line"]["permissive_argument_in_configured"]
        )
        self.assertFalse(report["kernel_command_line"]["permissive_argument_in_image"])
        self.assertEqual(
            report["recovery_image"]["sha256"],
            hashlib.sha256(b"test-recovery-image").hexdigest(),
        )

    def test_eng_and_userdebug_keep_permissive_policy_and_kernel_argument(self) -> None:
        for variant in ("eng", "userdebug"):
            with (
                self.subTest(variant=variant),
                tempfile.TemporaryDirectory() as temporary,
            ):
                directory = Path(temporary)
                inputs = make_inputs(directory, variant)
                report = audit_inputs(
                    directory, inputs, directory / "selinux-audit.json"
                )

            self.assertEqual(report["selinux_mode"], "permissive")
            self.assertEqual(
                set(report["recovery_policy"]["permissive_domains"]),
                set(PERMISSIVE_RECOVERY_DOMAINS),
            )
            self.assertTrue(
                report["kernel_command_line"]["permissive_argument_in_configured"]
            )
            self.assertTrue(
                report["kernel_command_line"]["permissive_argument_in_image"]
            )

    def test_user_build_rejects_any_permissive_policy_domain(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "user")
            Path(inputs["analyzer"]).write_text(
                "#!/usr/bin/env python3\nprint('adbd')\n", encoding="utf-8"
            )
            Path(inputs["analyzer"]).chmod(0o755)
            with self.assertRaisesRegex(
                SelinuxAuditError, "permissive domains remain: adbd"
            ):
                audit_inputs(directory, inputs, directory / "audit.json")

    def test_user_build_rejects_permissive_mode_in_recovery_image(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "user")
            Path(inputs["unpack"]).write_text(
                "#!/usr/bin/env python3\n"
                "print('boot magic: ANDROID!')\n"
                "print('boot image header version: 2')\n"
                "print('command line args: androidboot.selinux=permissive')\n"
                "print('additional command line args: ')\n",
                encoding="utf-8",
            )
            Path(inputs["unpack"]).chmod(0o755)
            with self.assertRaisesRegex(
                SelinuxAuditError, "built recovery-image command line"
            ):
                audit_inputs(directory, inputs, directory / "audit.json")

    def test_debug_variant_requires_the_expected_permissive_domains(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "eng")
            Path(inputs["analyzer"]).write_text(
                "#!/usr/bin/env python3\nprint('recovery')\n", encoding="utf-8"
            )
            Path(inputs["analyzer"]).chmod(0o755)
            with self.assertRaisesRegex(
                SelinuxAuditError,
                "must contain exactly the reviewed permissive domains",
            ):
                audit_inputs(directory, inputs, directory / "audit.json")

    def test_build_command_line_and_image_command_line_must_agree_on_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "user")
            inputs["configured_cmdline"] = (
                "console=ttyMSM0 androidboot.selinux=permissive"
            )
            with self.assertRaisesRegex(
                SelinuxAuditError, "evaluated BOARD_KERNEL_CMDLINE"
            ):
                audit_inputs(directory, inputs, directory / "audit.json")

    def test_user_build_rejects_generic_kernel_selinux_argument(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "user")
            inputs["configured_cmdline"] = "console=ttyMSM0 selinux=permissive"
            with self.assertRaisesRegex(
                SelinuxAuditError, "unexpected kernel SELinux argument"
            ):
                audit_inputs(directory, inputs, directory / "audit.json")

    def test_prebuild_command_line_only_cli_validates_both_expected_modes(self) -> None:
        user_result = main(
            [
                "--android-variant",
                "user",
                "--check-command-line-only",
                "--configured-kernel-cmdline",
                "console=ttyMSM0",
            ]
        )
        eng_result = main(
            [
                "--android-variant",
                "eng",
                "--check-command-line-only",
                "--configured-kernel-cmdline",
                "console=ttyMSM0 androidboot.selinux=permissive",
            ]
        )

        self.assertEqual(user_result, 0)
        self.assertEqual(eng_result, 0)

    def test_debug_variant_rejects_unexpected_permissive_policy_domains(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "eng")
            domain_output = "\n".join(PERMISSIVE_RECOVERY_DOMAINS + ("extra_domain",))
            Path(inputs["analyzer"]).write_text(
                "#!/usr/bin/env python3\nprint(" + repr(domain_output) + ")\n",
                encoding="utf-8",
            )
            Path(inputs["analyzer"]).chmod(0o755)
            with self.assertRaisesRegex(
                SelinuxAuditError,
                "must contain exactly the reviewed permissive domains",
            ):
                audit_inputs(directory, inputs, directory / "audit.json")

    def test_preflight_report_must_match_the_selected_variant(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            inputs = make_inputs(directory, "user")
            report_path = Path(inputs["configuration_report"])
            configuration = json.loads(report_path.read_text(encoding="utf-8"))
            configuration["android_build_variant"] = "eng"
            report_path.write_text(json.dumps(configuration), encoding="utf-8")
            with self.assertRaisesRegex(SelinuxAuditError, "wrong Android variant"):
                audit_inputs(directory, inputs, directory / "audit.json")


if __name__ == "__main__":
    unittest.main()
