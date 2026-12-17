"""Tests for the miatoll-safe minimal local manifest and post-sync guardrails."""

from __future__ import annotations

import io
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr
from pathlib import Path

from scripts import prepare_minimal_manifest


class MinimalManifestTests(unittest.TestCase):
    def test_manifest_removes_only_optional_reference_profile_projects(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            destination = (
                Path(temporary_directory) / ".repo/local_manifests/00-ci-trim.xml"
            )
            prepare_minimal_manifest.write_local_manifest(destination)

            root = ET.parse(destination).getroot()
            removals = root.findall("remove-project")

        self.assertEqual(root.tag, "manifest")
        self.assertEqual(
            [element.attrib["path"] for element in removals],
            list(prepare_minimal_manifest.TRIM_PROJECT_PATHS),
        )
        self.assertTrue(
            all(element.attrib["optional"] == "true" for element in removals)
        )
        self.assertFalse(
            set(prepare_minimal_manifest.TRIM_PROJECT_PATHS)
            & set(prepare_minimal_manifest.REQUIRED_SOURCE_PATHS)
        )
        self.assertIn(
            "prebuilts/fox-rust", prepare_minimal_manifest.REQUIRED_SOURCE_PATHS
        )
        self.assertNotIn(
            "system/sepolicy/private/twrp.te",
            prepare_minimal_manifest.REQUIRED_SOURCE_PATHS,
        )
        self.assertIn(
            "system/tools/mkbootimg/unpack_bootimg.py",
            prepare_minimal_manifest.REQUIRED_SOURCE_PATHS,
        )

    def test_manifest_writer_refuses_a_symlink_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            target = root / "target.xml"
            target.write_text("<manifest />\n", encoding="utf-8")
            destination = root / "local-manifest.xml"
            destination.symlink_to(target)

            with self.assertRaisesRegex(ValueError, "symlinked local manifest"):
                prepare_minimal_manifest.write_local_manifest(destination)

            self.assertEqual(target.read_text(encoding="utf-8"), "<manifest />\n")

    def test_source_tree_guard_accepts_all_required_paths_and_no_trim_targets(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source_root = Path(temporary_directory)
            for relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_PATHS:
                if relative_path == "build/envsetup.sh":
                    continue
                path = source_root / relative_path
                if relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_FILES:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"fixture")
                else:
                    path.mkdir(parents=True, exist_ok=True)
            (source_root / "build/make/envsetup.sh").write_bytes(b"fixture")
            (source_root / "build/envsetup.sh").symlink_to("make/envsetup.sh")

            missing, remaining = prepare_minimal_manifest.inspect_source_tree(
                source_root
            )

        self.assertEqual(missing, [])
        self.assertEqual(remaining, [])

    def test_source_tree_guard_rejects_required_paths_with_the_wrong_type(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source_root = Path(temporary_directory)
            for relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_PATHS:
                if relative_path == "build/envsetup.sh":
                    continue
                path = source_root / relative_path
                if relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_FILES:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"fixture")
                else:
                    path.mkdir(parents=True, exist_ok=True)
            (source_root / "build/make/envsetup.sh").write_bytes(b"fixture")
            (source_root / "build/envsetup.sh").symlink_to("make/envsetup.sh")
            (source_root / "build/envsetup.sh").unlink()
            (source_root / "build/envsetup.sh").mkdir()

            missing, remaining = prepare_minimal_manifest.inspect_source_tree(
                source_root
            )

        self.assertIn("build/envsetup.sh", missing)
        self.assertEqual(remaining, [])

    def test_source_tree_guard_rejects_symlinked_required_path_ancestors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source_root = root / "source"
            source_root.mkdir()
            external_build = root / "external-build"
            (external_build / "make").mkdir(parents=True)
            (external_build / "soong").mkdir()
            (external_build / "envsetup.sh").write_bytes(b"fixture")

            for relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_PATHS:
                if relative_path.startswith("build/"):
                    continue
                path = source_root / relative_path
                if relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_FILES:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"fixture")
                else:
                    path.mkdir(parents=True, exist_ok=True)
            (source_root / "build").symlink_to(external_build, target_is_directory=True)

            missing, remaining = prepare_minimal_manifest.inspect_source_tree(
                source_root
            )

        self.assertEqual(
            {"build/envsetup.sh", "build/make", "build/soong"} & set(missing),
            {"build/envsetup.sh", "build/make", "build/soong"},
        )
        self.assertEqual(remaining, [])

    def test_source_tree_guard_rejects_unexpected_envsetup_link_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source_root = root / "source"
            source_root.mkdir()
            external_envsetup = root / "envsetup.sh"
            external_envsetup.write_bytes(b"outside source tree")

            for relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_PATHS:
                if relative_path == "build/envsetup.sh":
                    continue
                path = source_root / relative_path
                if relative_path in prepare_minimal_manifest.REQUIRED_SOURCE_FILES:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"fixture")
                else:
                    path.mkdir(parents=True, exist_ok=True)
            (source_root / "build/make/envsetup.sh").write_bytes(b"fixture")
            (source_root / "build/envsetup.sh").symlink_to(external_envsetup)

            missing, remaining = prepare_minimal_manifest.inspect_source_tree(
                source_root
            )

        self.assertIn("build/envsetup.sh", missing)
        self.assertEqual(remaining, [])

    def test_source_tree_guard_reports_missing_and_untrimmed_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source_root = Path(temporary_directory)
            surviving_trim_path = prepare_minimal_manifest.TRIM_PROJECT_PATHS[0]
            (source_root / surviving_trim_path).mkdir(parents=True)

            missing, remaining = prepare_minimal_manifest.inspect_source_tree(
                source_root
            )

        self.assertIn("build/envsetup.sh", missing)
        self.assertEqual(remaining, [surviving_trim_path])

    def test_verification_rejects_a_missing_source_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source_root = Path(temporary_directory) / "missing-source"
            with redirect_stderr(io.StringIO()):
                self.assertFalse(
                    prepare_minimal_manifest.verify_source_tree(source_root)
                )


if __name__ == "__main__":
    unittest.main()
