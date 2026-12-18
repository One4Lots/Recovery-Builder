"""Regression tests for variant-specific Android system-property collisions."""

from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from scripts import align_miatoll_system_properties as property_alignment
from scripts.align_miatoll_system_properties import (
    PropertyAlignmentError,
    align_system_property,
)

DEVICE_TREE_COMMIT = "10c6022a54c0e26d5f4cf9ae0a32100a258d5e46"


class MiatollSystemPropertyTests(unittest.TestCase):
    def test_user_variant_reconciles_the_known_android_16_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            original = (
                "ro.display.series=Redmi Note 9S\n"
                "ro.adb.secure=0\n"
                "ro.boot.dynamic_partitions=true\n"
            )
            system_prop.write_text(original, encoding="utf-8")

            report = align_system_property(system_prop, "user", DEVICE_TREE_COMMIT)

            self.assertEqual(
                system_prop.read_text(encoding="utf-8"),
                original.replace("ro.adb.secure=0", "ro.adb.secure=1"),
            )

        self.assertEqual(report["property"]["name"], "ro.adb.secure")
        self.assertEqual(report["property"]["source_value"], "0")
        self.assertEqual(report["property"]["variant_default"], "1")
        self.assertEqual(report["property"]["built_system_prop_value"], "1")
        self.assertTrue(report["property"]["adjusted"])
        self.assertNotEqual(
            report["system_prop_file"]["source_sha256"],
            report["system_prop_file"]["built_sha256"],
        )

    def test_userdebug_variant_gets_the_secure_android_default(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            system_prop.write_text("ro.adb.secure=0\n", encoding="utf-8")

            report = align_system_property(system_prop, "userdebug", DEVICE_TREE_COMMIT)

            self.assertEqual(
                system_prop.read_text(encoding="utf-8"), "ro.adb.secure=1\n"
            )
        self.assertTrue(report["property"]["adjusted"])
        self.assertEqual(report["property"]["variant_default"], "1")

    def test_eng_variant_keeps_the_existing_matching_value_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            original = "# existing comments remain\nro.adb.secure=0\n"
            system_prop.write_text(original, encoding="utf-8")

            report = align_system_property(system_prop, "eng", DEVICE_TREE_COMMIT)

            self.assertEqual(system_prop.read_text(encoding="utf-8"), original)
        self.assertFalse(report["property"]["adjusted"])
        self.assertEqual(report["property"]["source_value"], "0")
        self.assertEqual(
            report["system_prop_file"]["source_sha256"],
            report["system_prop_file"]["built_sha256"],
        )

    def test_replacement_preserves_tabs_inline_comment_and_crlf(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            original = b"\tro.adb.secure \t= \t0  # Android 16 compatibility\r\n"
            system_prop.write_bytes(original)

            report = align_system_property(system_prop, "user", DEVICE_TREE_COMMIT)

            self.assertEqual(
                system_prop.read_bytes(),
                b"\tro.adb.secure \t= \t1  # Android 16 compatibility\r\n",
            )
        self.assertEqual(report["property"]["source_line"], 1)

    def test_missing_system_prop_uses_platform_default_without_creating_file(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"

            report = align_system_property(system_prop, "user", DEVICE_TREE_COMMIT)

            self.assertFalse(system_prop.exists())
        self.assertFalse(report["system_prop_file"]["present"])
        self.assertIsNone(report["property"]["source_value"])
        self.assertIsNone(report["property"]["built_system_prop_value"])
        self.assertFalse(report["property"]["adjusted"])

    def test_duplicate_assignments_fail_without_editing_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            original = "ro.adb.secure=0\nro.adb.secure=1\n"
            system_prop.write_text(original, encoding="utf-8")

            with self.assertRaisesRegex(PropertyAlignmentError, "multiple"):
                align_system_property(system_prop, "user", DEVICE_TREE_COMMIT)

            self.assertEqual(system_prop.read_text(encoding="utf-8"), original)

    def test_cli_rolls_back_property_change_if_provenance_write_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            report_path = Path(temporary_directory) / "reports/property.json"
            original = "ro.adb.secure=0\n"
            system_prop.write_text(original, encoding="utf-8")
            atomic_write = property_alignment._atomic_write_file

            def fail_report_write(path: Path, value: bytes) -> None:
                if path == report_path:
                    raise OSError("simulated provenance disk error")
                atomic_write(path, value)

            with (
                patch.object(
                    property_alignment,
                    "_atomic_write_file",
                    side_effect=fail_report_write,
                ),
                redirect_stderr(io.StringIO()),
            ):
                result = property_alignment.main(
                    [
                        str(system_prop),
                        "--android-variant",
                        "user",
                        "--device-tree-commit",
                        DEVICE_TREE_COMMIT,
                        "--report",
                        str(report_path),
                    ]
                )

            self.assertEqual(result, 1)
            self.assertEqual(system_prop.read_text(encoding="utf-8"), original)
            self.assertFalse(report_path.exists())

    def test_report_path_cannot_replace_the_device_property_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            original = "ro.adb.secure=0\n"
            system_prop.write_text(original, encoding="utf-8")

            with redirect_stderr(io.StringIO()):
                result = property_alignment.main(
                    [
                        str(system_prop),
                        "--android-variant",
                        "user",
                        "--device-tree-commit",
                        DEVICE_TREE_COMMIT,
                        "--report",
                        str(system_prop),
                    ]
                )

            self.assertEqual(result, 1)
            self.assertEqual(system_prop.read_text(encoding="utf-8"), original)

    def test_identical_duplicate_assignments_are_also_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            original = "ro.adb.secure=1\nro.adb.secure=1\n"
            system_prop.write_text(original, encoding="utf-8")

            with self.assertRaisesRegex(PropertyAlignmentError, "multiple"):
                align_system_property(system_prop, "user", DEVICE_TREE_COMMIT)

            self.assertEqual(system_prop.read_text(encoding="utf-8"), original)

    def test_unsupported_value_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            system_prop.write_text("ro.adb.secure=true\n", encoding="utf-8")

            with self.assertRaisesRegex(
                PropertyAlignmentError, "expected the value 0 or 1"
            ):
                align_system_property(system_prop, "user", DEVICE_TREE_COMMIT)

    def test_invalid_variant_and_non_full_commit_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            system_prop.write_text("ro.adb.secure=0\n", encoding="utf-8")

            with self.assertRaisesRegex(
                PropertyAlignmentError, "unsupported Android variant"
            ):
                align_system_property(system_prop, "debug", DEVICE_TREE_COMMIT)
            with self.assertRaisesRegex(
                PropertyAlignmentError, "full lowercase 40-character"
            ):
                align_system_property(system_prop, "user", "deadbeef")

    def test_commented_out_assignment_is_not_changed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            system_prop = Path(temporary_directory) / "system.prop"
            original = "# ro.adb.secure=0\nro.display.series=Redmi Note 9S\n"
            system_prop.write_text(original, encoding="utf-8")

            report = align_system_property(system_prop, "user", DEVICE_TREE_COMMIT)

            self.assertEqual(system_prop.read_text(encoding="utf-8"), original)
        self.assertIsNone(report["property"]["source_value"])


if __name__ == "__main__":
    unittest.main()
