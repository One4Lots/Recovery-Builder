"""Smoke-test the shell-generated release description and published file list."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPOSITORY_ROOT / "scripts/sync_and_build.sh"
START_MARKER = 'cat > "$ARTIFACT_DIR/release-notes.md" <<EOF\n'


class ReleaseNotesTests(unittest.TestCase):
    def test_release_notes_use_full_version_type_codebase_and_md5_assets(self) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        start = script.index(START_MARKER)
        end = script.index("\nEOF\n", start) + len("\nEOF")
        heredoc = script[start:end]

        with tempfile.TemporaryDirectory() as temporary_directory:
            environment = os.environ.copy()
            environment.update(
                {
                    "ARTIFACT_DIR": temporary_directory,
                    "FOX_VERSION": "R12.0_1",
                    "FOX_BUILD_TYPE": "Unofficial",
                    "FOX_VARIANT": "FBEv2",
                    "FOX_CODEBASE": "2026-12-11 (39d5a53)",
                    "SYNC_BRANCH": "fox_16.0",
                    "ANDROID_RELEASE_CONFIG": "bp2a",
                    "BUILD_DATE_ISO": "2026-12-17",
                    "BUILD_TIME": "09:42 PM UTC+06:00 (Asia/Dhaka)",
                    "DEVICE_CODENAME": "miatoll",
                    "LUNCH_TARGET": "twrp_miatoll-bp2a-eng",
                    "SELINUX_RUNTIME_MODE": "permissive",
                    "ACTUAL_TREE_BRANCH": "fox_16.0",
                    "DEVICE_TREE_COMMIT": "a" * 40,
                    "MANIFEST_COMMIT": "b" * 40,
                    "META_RUNNER_IMAGE": "ubuntu-24.04 → ubuntu24 image-1 (X64)",
                    "BUILD_FINISHED_AT": "17 Dec 2026, 09:42 PM UTC+06:00 (Asia/Dhaka)",
                    "BUILD_DURATION_HUMAN": "2h 14m 03s",
                    "WORKFLOW_RUN_MARKDOWN": "[Open run](https://github.com/example/run)",
                    "ZIP_NAME": "OFox-R12.0_1-miatoll-20261217-unofficial.zip",
                    "ZIP_SIZE_HUMAN": "1.20 GiB",
                    "ZIP_MD5": "c" * 32,
                    "IMAGE_NAME": "OFox-R12.0_1-miatoll-20261217-unofficial-recovery.img",
                    "IMAGE_SIZE_HUMAN": "64.00 MiB",
                    "IMAGE_MD5": "d" * 32,
                }
            )
            result = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", heredoc],
                check=False,
                capture_output=True,
                text=True,
                env=environment,
            )
            notes = (Path(temporary_directory) / "release-notes.md").read_text(
                encoding="utf-8"
            )

        self.assertEqual(result.returncode, 0, result.stderr)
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
        self.assertIn("c" * 32, notes)
        self.assertNotIn("SHA-256", notes)
        self.assertNotIn("build-metadata.json", notes)
        self.assertNotIn("source-manifest.xml", notes)


if __name__ == "__main__":
    unittest.main()
