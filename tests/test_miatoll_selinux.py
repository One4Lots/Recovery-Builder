"""Regression tests for miatoll's variant-specific recovery SELinux configuration."""

from __future__ import annotations

import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import configure_miatoll_selinux as selinux_config
from scripts.configure_miatoll_selinux import (
    PERMISSIVE_RECOVERY_DOMAINS,
    SELINUX_MODES,
    SelinuxConfigurationError,
    configure_miatoll_selinux,
)

DEVICE_TREE_COMMIT = "10c6022a54c0e26d5f4cf9ae0a32100a258d5e46"
SYSTEM_SEPOLICY_COMMIT = "9" * 40

BOARD_CONFIG_SOURCE = (
    "# Kernel\n"
    "BOARD_KERNEL_CMDLINE := console=ttyMSM0,115200n8 \\\n"
    "\tandroidboot.hardware=qcom \\\n"
    "\tcgroup.memory=nokmem,nosocket \\\n"
    "\tandroidboot.selinux=permissive \\\n"
    "\tandroidboot.init_fatal_reboot_target=recovery\n"
    "\n"
    "BOARD_KERNEL_IMAGE_NAME := Image\n"
    "BOARD_KERNEL_PAGESIZE := 4096\n"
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
    "  allow kernel unlabeled:file rw_file_perms;\n"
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


def write_kernel_fixture(
    directory: Path, config: bytes = KERNEL_CONFIG
) -> tuple[Path, Path, Path]:
    kernel = directory / "Image.gz"
    embedded_image = b"kernel-body" + b"IKCFG_ST" + gzip.compress(config) + b"IKCFG_ED"
    kernel.write_bytes(gzip.compress(embedded_image))
    dtb = directory / "dtb"
    dtb.write_bytes(b"\xd0\x0d\xfe\xedfixture-dtb")
    dtbo = directory / "dtbo"
    dtbo.write_bytes(b"\xd7\xb7\xab\x1efixture-dtbo")
    return kernel, dtb, dtbo


def configure_fixture(
    directory: Path,
    variant: str,
    *,
    board_config_source: str = BOARD_CONFIG_SOURCE,
    twrp_policy_source: str = TWRP_POLICY_SOURCE,
    kernel_config: bytes = KERNEL_CONFIG,
    dtb_payload: bytes | None = None,
) -> tuple[dict[str, object], Path, Path, Path, Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    board_config = directory / "BoardConfig.mk"
    board_config.write_text(board_config_source, encoding="utf-8")
    policy = directory / "twrp.te"
    policy.write_text(twrp_policy_source, encoding="utf-8")
    kernel, dtb, dtbo = write_kernel_fixture(directory, kernel_config)
    if dtb_payload is not None:
        dtb.write_bytes(dtb_payload)
    report_path = directory / "selinux-configuration.json"
    report = configure_miatoll_selinux(
        board_config,
        policy,
        kernel,
        dtb,
        dtbo,
        variant,
        DEVICE_TREE_COMMIT,
        SYSTEM_SEPOLICY_COMMIT,
        report_path,
    )
    return report, board_config, policy, kernel, dtb, dtbo


class MiatollSelinuxConfigurationTests(unittest.TestCase):
    def test_debug_permissive_domain_contract_is_exact(self) -> None:
        self.assertEqual(
            PERMISSIVE_RECOVERY_DOMAINS,
            ("recovery", "init", "logd", "adbd", "fastbootd", "ueventd"),
        )

    def test_user_is_enforcing_and_debug_variants_keep_permissive_policy(self) -> None:
        for variant, expected_mode in SELINUX_MODES.items():
            with (
                self.subTest(variant=variant),
                tempfile.TemporaryDirectory() as temporary,
            ):
                report, board, policy, _kernel, _dtb, _dtbo = configure_fixture(
                    Path(temporary), variant
                )
                board_text = board.read_text(encoding="utf-8")
                policy_text = policy.read_text(encoding="utf-8")

                self.assertEqual(report["selinux_mode"], expected_mode)
                self.assertEqual(report["android_build_variant"], variant)
                self.assertEqual(
                    report["recovery_policy"]["permissive_domains"],
                    list(PERMISSIVE_RECOVERY_DOMAINS),
                )
                self.assertIn(
                    "ifneq ($(filter eng userdebug,$(TARGET_BUILD_VARIANT)),)",
                    board_text,
                )
                self.assertEqual(board_text.count("androidboot.selinux=permissive"), 1)
                self.assertIn("userdebug_or_eng(`", policy_text)
                self.assertIn("    permissive recovery;", policy_text)
                self.assertNotIn("permissive postinstall;", policy_text)
                self.assertEqual(report["kernel_cmdline"]["changed"], True)
                self.assertEqual(report["recovery_policy"]["changed"], True)
                self.assertEqual(
                    report["kernel_cmdline"]["source_sha256"],
                    hashlib.sha256(BOARD_CONFIG_SOURCE.encode()).hexdigest(),
                )
                self.assertEqual(
                    report["recovery_policy"]["source_sha256"],
                    hashlib.sha256(TWRP_POLICY_SOURCE.encode()).hexdigest(),
                )

    def test_source_transform_is_idempotent_and_reported_by_hash(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            first, board, policy, kernel, dtb, dtbo = configure_fixture(
                directory, "user"
            )
            board_after_first = board.read_bytes()
            policy_after_first = policy.read_bytes()
            second = configure_miatoll_selinux(
                board,
                policy,
                kernel,
                dtb,
                dtbo,
                "user",
                DEVICE_TREE_COMMIT,
                SYSTEM_SEPOLICY_COMMIT,
                directory / "second-report.json",
            )

            self.assertFalse(second["kernel_cmdline"]["changed"])
            self.assertFalse(second["recovery_policy"]["changed"])
            self.assertEqual(
                second["kernel_cmdline"]["source_sha256"],
                second["kernel_cmdline"]["built_sha256"],
            )
            self.assertEqual(
                second["recovery_policy"]["source_sha256"],
                second["recovery_policy"]["built_sha256"],
            )
            self.assertEqual(board.read_bytes(), board_after_first)
            self.assertEqual(policy.read_bytes(), policy_after_first)
            self.assertTrue(first["kernel_cmdline"]["changed"])

    def test_report_write_error_rolls_back_policy_source_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            board = directory / "BoardConfig.mk"
            board.write_text(BOARD_CONFIG_SOURCE, encoding="utf-8")
            policy = directory / "twrp.te"
            policy.write_text(TWRP_POLICY_SOURCE, encoding="utf-8")
            kernel, dtb, dtbo = write_kernel_fixture(directory)
            original_board = board.read_bytes()
            original_policy = policy.read_bytes()
            report = directory / "selinux-configuration.json"
            atomic_write = selinux_config._atomic_write

            def fail_report_write(path: Path, value: bytes) -> None:
                if path == report:
                    raise SelinuxConfigurationError("injected report write failure")
                atomic_write(path, value)

            with (
                patch(
                    "scripts.configure_miatoll_selinux._atomic_write",
                    side_effect=fail_report_write,
                ),
                self.assertRaisesRegex(
                    SelinuxConfigurationError, "injected report write failure"
                ),
            ):
                configure_miatoll_selinux(
                    board,
                    policy,
                    kernel,
                    dtb,
                    dtbo,
                    "userdebug",
                    DEVICE_TREE_COMMIT,
                    SYSTEM_SEPOLICY_COMMIT,
                    report,
                )

            self.assertEqual(board.read_bytes(), original_board)
            self.assertEqual(policy.read_bytes(), original_policy)
            self.assertFalse(report.exists())

    def test_partial_policy_change_fails_without_editing_board_config(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            board = directory / "BoardConfig.mk"
            board.write_text(BOARD_CONFIG_SOURCE, encoding="utf-8")
            policy = directory / "twrp.te"
            policy.write_text(
                TWRP_POLICY_SOURCE.replace("permissive logd;\n", ""), encoding="utf-8"
            )
            kernel, dtb, dtbo = write_kernel_fixture(directory)
            original_board = board.read_bytes()

            with self.assertRaisesRegex(SelinuxConfigurationError, "reviewed upstream"):
                configure_miatoll_selinux(
                    board,
                    policy,
                    kernel,
                    dtb,
                    dtbo,
                    "user",
                    DEVICE_TREE_COMMIT,
                    SYSTEM_SEPOLICY_COMMIT,
                    directory / "report.json",
                )

            self.assertEqual(board.read_bytes(), original_board)

    def test_unknown_board_command_line_shape_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            bad_board = BOARD_CONFIG_SOURCE.replace(
                "\tandroidboot.selinux=permissive \\\n",
                "\tandroidboot.selinux=permissive extra=unknown \\\n",
            )
            with self.assertRaisesRegex(
                SelinuxConfigurationError, "unexpected Makefile"
            ):
                configure_fixture(directory, "user", board_config_source=bad_board)

    def test_kernel_that_disables_selinux_is_rejected_without_source_edits(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            board = directory / "BoardConfig.mk"
            board.write_text(BOARD_CONFIG_SOURCE, encoding="utf-8")
            policy = directory / "twrp.te"
            policy.write_text(TWRP_POLICY_SOURCE, encoding="utf-8")
            config = KERNEL_CONFIG.replace(
                b"# CONFIG_SECURITY_SELINUX_DISABLE is not set\n",
                b"CONFIG_SECURITY_SELINUX_DISABLE=y\n",
            )
            kernel, dtb, dtbo = write_kernel_fixture(directory, config)
            original_board = board.read_bytes()
            original_policy = policy.read_bytes()

            with self.assertRaisesRegex(
                SelinuxConfigurationError, "allows SELinux to be disabled"
            ):
                configure_miatoll_selinux(
                    board,
                    policy,
                    kernel,
                    dtb,
                    dtbo,
                    "user",
                    DEVICE_TREE_COMMIT,
                    SYSTEM_SEPOLICY_COMMIT,
                    directory / "report.json",
                )

            self.assertEqual(board.read_bytes(), original_board)
            self.assertEqual(policy.read_bytes(), original_policy)

    def test_corrupt_outer_or_embedded_gzip_returns_a_configuration_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            board = directory / "BoardConfig.mk"
            board.write_text(BOARD_CONFIG_SOURCE, encoding="utf-8")
            policy = directory / "twrp.te"
            policy.write_text(TWRP_POLICY_SOURCE, encoding="utf-8")
            kernel, dtb, dtbo = write_kernel_fixture(directory)
            original_board = board.read_bytes()
            original_policy = policy.read_bytes()
            corrupt_payloads = {
                "outer gzip stream": bytes((0x1F, 0x8B, 0x08, 0x00))
                + bytes([0xFF]) * 20,
                "embedded IKCONFIG stream": gzip.compress(
                    b"kernel-body" + b"IKCFG_ST" + bytes([0xFF]) * 20 + b"IKCFG_ED"
                ),
            }

            for label, payload in corrupt_payloads.items():
                with self.subTest(payload=label):
                    kernel.write_bytes(payload)
                    with self.assertRaisesRegex(
                        SelinuxConfigurationError,
                        "could not decompress|IKCONFIG is malformed",
                    ):
                        configure_miatoll_selinux(
                            board,
                            policy,
                            kernel,
                            dtb,
                            dtbo,
                            "user",
                            DEVICE_TREE_COMMIT,
                            SYSTEM_SEPOLICY_COMMIT,
                            directory / "report.json",
                        )
                    self.assertEqual(board.read_bytes(), original_board)
                    self.assertEqual(policy.read_bytes(), original_policy)

    def test_boot_overlay_with_static_permissive_override_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaisesRegex(
                SelinuxConfigurationError, "static SELinux mode override"
            ):
                configure_fixture(
                    directory,
                    "user",
                    dtb_payload=b"\xd0\x0d\xfe\xedandroidboot.selinux=permissive\x00",
                )

    def test_boot_overlay_with_static_enforcing_override_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaisesRegex(
                SelinuxConfigurationError, "static SELinux mode override"
            ):
                configure_fixture(
                    directory,
                    "user",
                    dtb_payload=b"\xd0\x0d\xfe\xedandroidboot.selinux=enforcing\x00",
                )

    def test_symlinked_source_and_invalid_commit_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            board = directory / "BoardConfig.mk"
            board.write_text(BOARD_CONFIG_SOURCE, encoding="utf-8")
            policy_target = directory / "twrp-target.te"
            policy_target.write_text(TWRP_POLICY_SOURCE, encoding="utf-8")
            policy = directory / "twrp.te"
            policy.symlink_to(policy_target)
            kernel, dtb, dtbo = write_kernel_fixture(directory)

            with self.assertRaisesRegex(SelinuxConfigurationError, "symlinked"):
                configure_miatoll_selinux(
                    board,
                    policy,
                    kernel,
                    dtb,
                    dtbo,
                    "eng",
                    DEVICE_TREE_COMMIT,
                    SYSTEM_SEPOLICY_COMMIT,
                    directory / "report.json",
                )
            policy.unlink()
            policy.write_text(TWRP_POLICY_SOURCE, encoding="utf-8")
            with self.assertRaisesRegex(SelinuxConfigurationError, "full lowercase"):
                configure_miatoll_selinux(
                    board,
                    policy,
                    kernel,
                    dtb,
                    dtbo,
                    "eng",
                    DEVICE_TREE_COMMIT,
                    "deadbeef",
                    directory / "report.json",
                )

    def test_report_is_valid_json_with_kernel_capability_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            report, _board, _policy, _kernel, _dtb, _dtbo = configure_fixture(
                directory, "user"
            )
            persisted = json.loads(
                (directory / "selinux-configuration.json").read_text(encoding="utf-8")
            )

        self.assertEqual(persisted, report)
        self.assertTrue(persisted["prebuilt_kernel"]["selinux_enabled"])
        self.assertFalse(persisted["prebuilt_kernel"]["selinux_disable_allowed"])
        self.assertFalse(persisted["prebuilt_kernel"]["cmdline_force"])
        self.assertTrue(persisted["prebuilt_kernel"]["cmdline_extend"])
        self.assertEqual(persisted["prebuilt_boot_assets"]["mode_overrides"], [])


if __name__ == "__main__":
    unittest.main()
