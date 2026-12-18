"""Unit tests for release metadata and public release-note generation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.build_artifacts import (
    BuildArtifactError,
    build_metadata,
    render_release_notes,
    write_build_artifacts,
)


def sample_environment() -> dict[str, str]:
    return {
        "META_DEVICE_CODENAME": "miatoll",
        "META_DEVICE_TREE_REPO": "https://github.com/One4Lots/device_xiaomi_miatoll.git",
        "META_DEVICE_TREE_BRANCH": "fox_16.0",
        "META_DEVICE_TREE_COMMIT": "a" * 40,
        "META_DEVICE_TREE_PROPERTY_REPORT_SHA256": "b" * 64,
        "META_SELINUX_RUNTIME_MODE": "permissive",
        "META_SELINUX_CONFIGURATION_REPORT_SHA256": "c" * 64,
        "META_SELINUX_AUDIT_REPORT_SHA256": "d" * 64,
        "META_MANIFEST_URL": "https://gitlab.com/OrangeFox/Manifest.git",
        "META_MANIFEST_BRANCH": "fox_16.0",
        "META_MANIFEST_COMMIT": "e" * 40,
        "META_SOURCE_MANIFEST_SHA256": "f" * 64,
        "META_TRIM_PROFILE": "aggressive",
        "META_TRIM_MANIFEST_SHA256": "1" * 64,
        "META_ANDROID_RELEASE_CONFIG": "bp2a",
        "META_ANDROID_VARIANT": "eng",
        "META_FOX_BUILD_TYPE": "Unofficial",
        "META_FOX_VARIANT": "FBEv2",
        "META_FOX_CODEBASE": "2026-12-11 (39d5a53)",
        "META_RECOVERY_WORKTREE_BRANCH": "fox_16.0",
        "META_BUILD_TARGET": "recoveryimage",
        "META_LUNCH_TARGET": "twrp_miatoll-bp2a-eng",
        "META_ORANGEFOX_VERSION": "R12.0_1",
        "META_RELEASE_TAG": "OFox-R12.0_1-miatoll-20261217-unofficial",
        "META_BUILD_DATE": "20261217",
        "META_BUILD_DATE_ISO": "2026-12-17",
        "META_BUILD_TIME": "09:42 PM UTC+06:00 (Asia/Dhaka)",
        "META_BUILD_STARTED_AT": "17 Dec 2026, 07:28 PM UTC+06:00 (Asia/Dhaka)",
        "META_BUILD_FINISHED_AT": "17 Dec 2026, 09:42 PM UTC+06:00 (Asia/Dhaka)",
        "META_BUILD_DURATION_SECONDS": "8043",
        "META_BUILD_DURATION_HUMAN": "2h 14m 03s",
        "META_TIMEZONE": "Asia/Dhaka",
        "META_RUN_URL": "https://github.com/example/repo/actions/runs/123",
        "META_RUNNER_LABEL": "ubuntu-24.04",
        "META_IMAGE_OS": "ubuntu24",
        "META_IMAGE_VERSION": "image-1",
        "META_RUNNER_ARCH": "X64",
        "META_RUNNER_IMAGE": "ubuntu-24.04 → ubuntu24 image-1 (X64)",
        "META_ZIP_NAME": "OFox-R12.0_1-miatoll-20261217-unofficial.zip",
        "META_ZIP_MD5": "2" * 32,
        "META_ZIP_SHA256": "3" * 64,
        "META_ZIP_SIZE_BYTES": "1288490189",
        "META_ZIP_SIZE_HUMAN": "1.20 GiB",
        "META_IMAGE_NAME": "OFox-R12.0_1-miatoll-20261217-unofficial-recovery.img",
        "META_IMAGE_MD5": "4" * 32,
        "META_IMAGE_SHA256": "5" * 64,
        "META_IMAGE_SIZE_BYTES": "67108864",
        "META_IMAGE_SIZE_HUMAN": "64.00 MiB",
    }


class BuildArtifactTests(unittest.TestCase):
    def test_metadata_preserves_release_provenance_and_safety_fields(self) -> None:
        metadata = build_metadata(sample_environment())

        self.assertEqual(metadata["device"]["codename"], "miatoll")
        self.assertEqual(
            metadata["device"]["partition_layout"]["recovery_partition_bytes"],
            134217728,
        )
        self.assertEqual(metadata["orangefox"]["version"], "R12.0_1")
        self.assertEqual(metadata["orangefox"]["recovery_worktree_branch"], "fox_16.0")
        self.assertEqual(metadata["selinux"]["runtime_mode"], "permissive")
        self.assertEqual(metadata["selinux"]["device_validation"], "not_performed")
        self.assertEqual(metadata["build"]["targets"], ["adbd", "recoveryimage"])
        self.assertEqual(metadata["runner"]["architecture"], "X64")
        self.assertEqual(metadata["artifacts"][0]["size_bytes"], 1288490189)
        self.assertEqual(metadata["artifacts"][1]["sha256"], "5" * 64)

    def test_rejects_variant_and_selinux_mode_mismatch(self) -> None:
        environment = sample_environment()
        environment["META_ANDROID_VARIANT"] = "user"

        with self.assertRaisesRegex(BuildArtifactError, "user requires enforcing"):
            build_metadata(environment)

    def test_rejects_inconsistent_lunch_branch_and_timezone_metadata(self) -> None:
        environment = sample_environment()
        environment["META_LUNCH_TARGET"] = "twrp_miatoll-bp2a-user"
        with self.assertRaisesRegex(BuildArtifactError, "lunch target"):
            build_metadata(environment)

        environment = sample_environment()
        environment["META_RECOVERY_WORKTREE_BRANCH"] = "branch-not-in-manifest"
        with self.assertRaisesRegex(BuildArtifactError, "does not match the manifest"):
            build_metadata(environment)

        environment = sample_environment()
        environment["META_TIMEZONE"] = "UTC"
        with self.assertRaisesRegex(BuildArtifactError, "Asia/Dhaka"):
            build_metadata(environment)

    def test_rejects_unsafe_build_target_and_invalid_checksum(self) -> None:
        environment = sample_environment()
        environment["META_BUILD_TARGET"] = "bootimage"
        with self.assertRaisesRegex(BuildArtifactError, "recoveryimage"):
            build_metadata(environment)

        environment = sample_environment()
        environment["META_ZIP_MD5"] = "not-a-digest"
        with self.assertRaisesRegex(BuildArtifactError, "invalid digest"):
            build_metadata(environment)

    def test_accepts_a_valid_https_workflow_url(self) -> None:
        environment = sample_environment()

        metadata = build_metadata(environment)

        self.assertEqual(metadata["build"]["workflow_run"], environment["META_RUN_URL"])

    def test_rejects_invalid_workflow_url_metadata(self) -> None:
        environment = sample_environment()
        environment["META_RUN_URL"] = "http://github.com/example/run"
        with self.assertRaisesRegex(BuildArtifactError, "HTTPS URL"):
            build_metadata(environment)

        environment = sample_environment()
        environment["META_RUN_URL"] = "https://github.com/example/run with spaces"
        with self.assertRaisesRegex(BuildArtifactError, "HTTPS URL"):
            build_metadata(environment)

        for invalid_url in (
            "https:///missing-host/run",
            "https://user:password@example.com/repo/run",
            "https://github.com/example/run?redirect=elsewhere",
        ):
            with self.subTest(url=invalid_url):
                environment = sample_environment()
                environment["META_RUN_URL"] = invalid_url
                with self.assertRaisesRegex(BuildArtifactError, "HTTPS URL"):
                    build_metadata(environment)

    def test_rejects_multiline_workflow_url_metadata(self) -> None:
        environment = sample_environment()
        environment["META_RUN_URL"] = "https://github.com/example/run\nInjected value"

        with self.assertRaisesRegex(BuildArtifactError, "control characters"):
            build_metadata(environment)

    def test_rejects_missing_metadata_and_zero_byte_release_assets(self) -> None:
        environment = sample_environment()
        del environment["META_MANIFEST_COMMIT"]
        with self.assertRaisesRegex(BuildArtifactError, "META_MANIFEST_COMMIT"):
            build_metadata(environment)

        environment = sample_environment()
        environment["META_IMAGE_SIZE_BYTES"] = "0"
        with self.assertRaisesRegex(BuildArtifactError, "greater than zero"):
            build_metadata(environment)

    def test_release_notes_include_identity_checksums_and_device_warnings(self) -> None:
        notes = render_release_notes(sample_environment())

        self.assertIn("OrangeFox R12.0_1", notes)
        self.assertIn("Unofficial", notes)
        self.assertIn("FBEv2", notes)
        self.assertIn("2026-12-11 (39d5a53)", notes)
        self.assertIn("ro.orangefox.type", notes)
        self.assertIn("MD5SUMS.txt", notes)
        self.assertIn("md5sum -c MD5SUMS.txt", notes)
        self.assertIn("`adbd recoveryimage`", notes)
        self.assertIn("128 MiB", notes)
        self.assertIn("Recovery SELinux mode", notes)
        self.assertIn(
            "runtime SELinux enforcement was not validated on a device", notes
        )
        self.assertIn("ubuntu-24.04 → ubuntu24 image-1 (X64)", notes)
        self.assertIn("2" * 32, notes)
        self.assertNotIn("SHA-256", notes)
        self.assertNotIn("build-metadata.json", notes)
        self.assertNotIn("source-manifest.xml", notes)

    def test_writer_outputs_json_and_notes_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "artifacts"
            write_build_artifacts(output_directory, sample_environment())
            metadata = json.loads(
                (output_directory / "build-metadata.json").read_text(encoding="utf-8")
            )
            notes = (output_directory / "release-notes.md").read_text(encoding="utf-8")

        self.assertEqual(
            metadata["build"]["release_tag"], "OFox-R12.0_1-miatoll-20261217-unofficial"
        )
        self.assertIn(
            "[Open run](https://github.com/example/repo/actions/runs/123)", notes
        )

    def test_local_release_notes_have_no_fabricated_workflow_link(self) -> None:
        environment = sample_environment()
        environment["META_RUN_URL"] = ""

        notes = render_release_notes(environment)

        self.assertIn("| 🔎 Workflow | Local build |", notes)
        self.assertNotIn("[Open run]", notes)


if __name__ == "__main__":
    unittest.main()
