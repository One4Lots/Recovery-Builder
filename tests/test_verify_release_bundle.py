"""Tests for fail-closed verification and the exact three public release assets."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from scripts.verify_release_bundle import (
    BundleValidationError,
    main,
    verify_release_bundle,
)

RELEASE_TAG = "OFox-R12.0_1-miatoll-20261217-unofficial"


def digest(path: Path, algorithm: str) -> str:
    if algorithm == "md5":
        return hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_bundle(directory: Path) -> tuple[Path, Path]:
    zip_path = directory / f"{RELEASE_TAG}.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("META-INF/com/google/android/update-binary", b"fixture")

    image_path = directory / f"{RELEASE_TAG}-recovery.img"
    image_path.write_bytes(b"miatoll recovery image fixture")
    source_manifest = directory / "source-manifest.xml"
    source_manifest.write_text('<?xml version="1.0"?><manifest />\n', encoding="utf-8")
    trim_manifest = directory / "ci-trim-manifest.xml"
    trim_manifest.write_text('<?xml version="1.0"?><manifest />\n', encoding="utf-8")
    system_prop_hash = hashlib.sha256(b"ro.adb.secure=0\n").hexdigest()
    property_report_path = directory / "device-tree-property-adjustment.json"
    property_report_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "device_tree_commit": "a" * 40,
                "android_build_variant": "eng",
                "system_prop_file": {
                    "path": "device/xiaomi/miatoll/system.prop",
                    "present": True,
                    "source_sha256": system_prop_hash,
                    "built_sha256": system_prop_hash,
                },
                "property": {
                    "name": "ro.adb.secure",
                    "source_value": "0",
                    "source_line": 1,
                    "variant_default": "0",
                    "built_system_prop_value": "0",
                    "adjusted": False,
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    (directory / "MD5SUMS.txt").write_text(
        f"{digest(zip_path, 'md5')}  {zip_path.name}\n"
        f"{digest(image_path, 'md5')}  {image_path.name}\n",
        encoding="ascii",
    )
    (directory / "SHA256SUMS.txt").write_text(
        f"{digest(zip_path, 'sha256')}  {zip_path.name}\n"
        f"{digest(image_path, 'sha256')}  {image_path.name}\n",
        encoding="ascii",
    )
    (directory / "release-notes.md").write_text(
        "# OrangeFox Recovery · Xiaomi miatoll\n", encoding="utf-8"
    )

    metadata = {
        "device": {
            "codename": "miatoll",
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
            "version": "R12.0_1",
            "type": "Unofficial",
            "variant": "FBEv2",
            "codebase": "2026-12-11 (39d5a53)",
            "recovery_worktree_branch": "fox_16.0",
            "reported_type_property": "ro.orangefox.type",
            "reported_variant_property": "ro.orangefox.variant",
            "reported_version_property": "ro.orangefox.release.version",
            "manifest_branch": "fox_16.0",
            "manifest_commit": "b" * 40,
            "pinned_source_manifest": "source-manifest.xml",
            "pinned_source_manifest_sha256": digest(source_manifest, "sha256"),
            "manifest_trim": {
                "profile": "aggressive",
                "local_manifest": "ci-trim-manifest.xml",
                "local_manifest_sha256": digest(trim_manifest, "sha256"),
            },
        },
        "device_tree": {
            "branch": "fox_16.0",
            "commit": "a" * 40,
            "property_adjustment_report": property_report_path.name,
            "property_adjustment_report_sha256": digest(property_report_path, "sha256"),
        },
        "build": {
            "base": "fox_16.0",
            "targets": ["adbd", "recoveryimage"],
            "android_build_variant": "eng",
            "fox_build_type": "Unofficial",
            "fox_variant": "FBEv2",
            "lunch_target": "twrp_miatoll-bp2a-eng",
            "release_tag": RELEASE_TAG,
            "build_date": "20261217",
            "build_date_iso": "2026-12-17",
            "build_time": "09:42 PM UTC+06:00 (Asia/Dhaka)",
            "android_release_config": "bp2a",
            "timezone": "Asia/Dhaka",
        },
        "runner": {
            "requested_image": "ubuntu-latest",
            "resolved_image": "ubuntu24",
            "image_version": "fixture-1",
            "architecture": "X64",
        },
        "artifacts": [
            {
                "name": zip_path.name,
                "md5": digest(zip_path, "md5"),
                "sha256": digest(zip_path, "sha256"),
                "size_bytes": zip_path.stat().st_size,
            },
            {
                "name": image_path.name,
                "md5": digest(image_path, "md5"),
                "sha256": digest(image_path, "sha256"),
                "size_bytes": image_path.stat().st_size,
            },
        ],
    }
    (directory / "build-metadata.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    return zip_path, image_path


class ReleaseBundleTests(unittest.TestCase):
    def test_cli_reports_operating_system_errors_without_a_traceback(self) -> None:
        stderr = io.StringIO()
        with (
            patch(
                "scripts.verify_release_bundle.verify_release_bundle",
                side_effect=OSError("injected storage failure"),
            ),
            redirect_stderr(stderr),
        ):
            self.assertEqual(main(["bundle", RELEASE_TAG]), 1)

        self.assertIn("injected storage failure", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_accepts_only_zip_image_and_one_md5_file_as_public_assets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            zip_path, image_path = make_bundle(directory)

            assets = verify_release_bundle(directory, RELEASE_TAG, "Unofficial")
        self.assertEqual(
            [path.name for path in assets],
            [zip_path.name, image_path.name, "MD5SUMS.txt"],
        )
        self.assertNotIn(directory / "build-metadata.json", assets)
        self.assertNotIn(directory / "SHA256SUMS.txt", assets)
        self.assertNotIn(directory / "source-manifest.xml", assets)
        self.assertNotIn(directory / "ci-trim-manifest.xml", assets)
        self.assertNotIn(directory / "device-tree-property-adjustment.json", assets)

    def test_accepts_the_variant_aligned_userdebug_property_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            _zip_path, _image_path = make_bundle(directory)
            source_hash = hashlib.sha256(b"ro.adb.secure=0\n").hexdigest()
            built_hash = hashlib.sha256(b"ro.adb.secure=1\n").hexdigest()
            report_path = directory / "device-tree-property-adjustment.json"
            report_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "device_tree_commit": "a" * 40,
                        "android_build_variant": "userdebug",
                        "system_prop_file": {
                            "path": "device/xiaomi/miatoll/system.prop",
                            "present": True,
                            "source_sha256": source_hash,
                            "built_sha256": built_hash,
                        },
                        "property": {
                            "name": "ro.adb.secure",
                            "source_value": "0",
                            "source_line": 1,
                            "variant_default": "1",
                            "built_system_prop_value": "1",
                            "adjusted": True,
                        },
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["build"]["android_build_variant"] = "userdebug"
            metadata["build"]["lunch_target"] = "twrp_miatoll-bp2a-userdebug"
            metadata["device_tree"]["property_adjustment_report_sha256"] = digest(
                report_path, "sha256"
            )
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            assets = verify_release_bundle(directory, RELEASE_TAG, "Unofficial")

        self.assertEqual(
            [path.name for path in assets],
            [
                f"{RELEASE_TAG}.zip",
                f"{RELEASE_TAG}-recovery.img",
                "MD5SUMS.txt",
            ],
        )

    def test_rejects_a_property_report_for_the_wrong_android_variant(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            report_path = directory / "device-tree-property-adjustment.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["property"]["variant_default"] = "1"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["device_tree"]["property_adjustment_report_sha256"] = digest(
                report_path, "sha256"
            )
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(
                BundleValidationError, "selected-variant default"
            ):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_tampered_device_tree_property_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            report_path = directory / "device-tree-property-adjustment.json"
            report_path.write_text("{}\n", encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "report SHA-256"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_recovery_worktree_branch_that_differs_from_manifest_branch(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["orangefox"]["recovery_worktree_branch"] = "(no branch)"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(
                BundleValidationError, "worktree branch must match"
            ):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_inconsistent_provenance_configuration_metadata(self) -> None:
        cases = (
            ("build", "android_release_config", "aosp", "release configuration"),
            ("build", "timezone", "UTC", "timezone"),
            (
                "build",
                "build_time",
                "09:42 PM UTC+00:00 (Asia/Dhaka)",
                "build time",
            ),
            ("build", "base", "other-branch", "base branch"),
            ("device_tree", "branch", "other-branch", "device-tree branch"),
            (
                "orangefox",
                "reported_version_property",
                "ro.orangefox.version",
                "audited OrangeFox property",
            ),
        )
        for section, key, value, error in cases:
            with (
                self.subTest(section=section, key=key),
                tempfile.TemporaryDirectory() as temporary_directory,
            ):
                directory = Path(temporary_directory)
                make_bundle(directory)
                metadata_path = directory / "build-metadata.json"
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                metadata[section][key] = value
                metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

                with self.assertRaisesRegex(BundleValidationError, error):
                    verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_a_bootimage_or_extra_build_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["build"]["targets"] = ["adbd", "bootimage"]
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "only the required"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_malformed_android_variant_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["build"]["android_build_variant"] = ["eng"]
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "Android lunch variant"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_non_integer_artifact_size_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            _, image_path = make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["artifacts"][1]["size_bytes"] = float(image_path.stat().st_size)
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "size does not match"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_recovery_image_larger_than_the_partition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            _, image_path = make_bundle(directory)
            with image_path.open("wb") as image:
                image.truncate(134217729)

            with self.assertRaisesRegex(BundleValidationError, "partition limit"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_md5_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            zip_path, _ = make_bundle(directory)
            checksum_path = directory / "MD5SUMS.txt"
            checksum_path.write_text(
                f"{'0' * 32}  {zip_path.name}\n"
                f"{digest(directory / f'{RELEASE_TAG}-recovery.img', 'md5')}  "
                f"{RELEASE_TAG}-recovery.img\n",
                encoding="ascii",
            )

            with self.assertRaisesRegex(BundleValidationError, "MD5 checksum"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_a_sha256_checksum_mismatch_in_internal_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            (directory / "SHA256SUMS.txt").write_text(
                f"{'0' * 64}  {RELEASE_TAG}.zip\n"
                f"{'1' * 64}  {RELEASE_TAG}-recovery.img\n",
                encoding="ascii",
            )

            with self.assertRaisesRegex(BundleValidationError, "Internal SHA-256"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_a_manifest_digest_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["orangefox"]["pinned_source_manifest_sha256"] = "0" * 64
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(
                BundleValidationError, "Pinned source manifest"
            ):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_type_version_or_date_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["orangefox"]["type"] = "Beta"
            metadata["build"]["fox_build_type"] = "Beta"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "build type"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_a_truncated_or_inconsistent_orangefox_version(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["orangefox"]["version"] = "R12.0"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "OrangeFox version"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_an_invalid_orangefox_codebase_date(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["orangefox"]["codebase"] = "2026-13-11 (39d5a53)"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "codebase date"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_iso_build_date_that_does_not_match_release_tag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            metadata_path = directory / "build-metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["build"]["build_date_iso"] = "2026-12-18"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            with self.assertRaisesRegex(BundleValidationError, "ISO build date"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_installer_archive_without_standard_update_binary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            zip_path, _ = make_bundle(directory)
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("README.txt", b"not a flashable installer")

            with self.assertRaisesRegex(
                BundleValidationError, "standard update-binary"
            ):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_a_corrupt_installer_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            zip_path, _ = make_bundle(directory)
            zip_path.write_bytes(b"not an installer archive")

            with self.assertRaisesRegex(BundleValidationError, "ZIP is corrupt"):
                verify_release_bundle(directory, RELEASE_TAG)

    def test_rejects_run_or_attempt_suffixes_and_unsafe_tags(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)
            for tag in (
                f"{RELEASE_TAG}-run123-attempt-1",
                "../nightly",
                "OFox-R12.0-miatoll-20261217-unofficial",
            ):
                with self.subTest(tag=tag), self.assertRaises(BundleValidationError):
                    verify_release_bundle(directory, tag)

    def test_rejects_selected_type_that_differs_from_tag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            make_bundle(directory)

            with self.assertRaisesRegex(BundleValidationError, "does not match"):
                verify_release_bundle(directory, RELEASE_TAG, "Stable")


if __name__ == "__main__":
    unittest.main()
