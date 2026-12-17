"""Validate extraction of the identity OrangeFox reports from the built recovery."""

from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from scripts.extract_orangefox_properties import (
    PropertyValidationError,
    inspect_orangefox_build,
    main,
)

EXPECTED_TYPE = "Stable"
VERSION = "R12.0_1"
CODEBASE = "2026-12-11 (39d5a53)"
SOURCE_BRANCH = "fox_16.0"


class OrangeFoxBuildIdentityTests(unittest.TestCase):
    def create_fixture(self, temporary_directory: str) -> tuple[Path, Path, Path]:
        root = Path(temporary_directory)
        product_out = root / "out/target/product/miatoll"
        recovery_root = product_out / "recovery/root"
        (recovery_root / "system/bin").mkdir(parents=True)
        (recovery_root / "prop.default").write_text(
            f"ro.build.fox_codebase={CODEBASE}\n", encoding="utf-8"
        )
        binary = recovery_root / "system/bin/recovery"
        binary.write_bytes(
            b"\0".join(
                value.encode("ascii")
                for value in (
                    "ro.orangefox.type",
                    EXPECTED_TYPE,
                    "ro.orangefox.variant",
                    "FBEv2",
                    "ro.orangefox.release.version",
                    VERSION,
                    SOURCE_BRANCH,
                )
            )
        )
        # The `twrp` applet is orscmd's command wrapper, not the recovery module.
        (recovery_root / "system/bin/twrp").write_bytes(b"orscmd command wrapper")

        installer = root / f"OrangeFox-{VERSION}_FBEv2-{EXPECTED_TYPE}-miatoll.zip"
        with zipfile.ZipFile(installer, "w") as archive:
            archive.writestr(
                "META-INF/com/google/android/update-binary",
                f"RELEASE_VER={VERSION}\n".encode("ascii"),
            )

        source_root = root / "source"
        recovery_source = source_root / "bootable/recovery"
        recovery_source.mkdir(parents=True)
        (recovery_source / "Android.mk").write_text(
            "LOCAL_PATH := $(call my-dir)\n"
            "include $(CLEAR_VARS)\n"
            "LOCAL_SRC_FILES := \\\n"
            "    twrp.cpp \\\n"
            "    other.cpp\n"
            "LOCAL_MODULE := recovery\n"
            "LOCAL_MODULE_PATH := $(TARGET_RECOVERY_ROOT_OUT)/system/bin\n"
            "include $(LOCAL_PATH)/orangefox.mk\n"
            "include $(BUILD_EXECUTABLE)\n",
            encoding="utf-8",
        )
        (recovery_source / "twrp.cpp").write_text(
            'property_set("ro.orangefox.type", FOX_BUILD_TYPE);\n'
            'property_set("ro.orangefox.variant", FOX_VARIANT);\n'
            'property_set("ro.orangefox.release.version", FOX_BUILD);\n'
            'printf("Starting [branch: %s]", OF_CURRENT_BRANCH);\n',
            encoding="utf-8",
        )
        (recovery_source / "orangefox.mk").write_text(
            "OF_CURRENT_BRANCH := $(shell git -C $(call my-dir) branch --show-current 2>/dev/null)\n"
            "ifeq ($(OF_CURRENT_BRANCH),)\n"
            "LOCAL_CFLAGS += -DOF_CURRENT_BRANCH='\\\"(no branch)\\\"'\n"
            "else\n"
            "LOCAL_CFLAGS += -DOF_CURRENT_BRANCH='\\\"$(OF_CURRENT_BRANCH)\\\"'\n"
            "endif\n"
            "LOCAL_CFLAGS += -DFOX_BUILD_TYPE='\\\"$(FOX_BUILD_TYPE)\\\"'\n",
            encoding="utf-8",
        )
        return product_out, installer, source_root

    def test_full_version_variant_and_selected_runtime_type_are_verified(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )

            properties = inspect_orangefox_build(
                product_out, installer, source_root, EXPECTED_TYPE
            )

        self.assertEqual(properties["version"], VERSION)
        self.assertEqual(properties["build_type"], EXPECTED_TYPE)
        self.assertEqual(properties["variant"], "FBEv2")
        self.assertEqual(properties["device"], "miatoll")
        self.assertEqual(properties["codebase"], CODEBASE)
        self.assertEqual(properties["recovery_worktree_branch"], SOURCE_BRANCH)
        self.assertEqual(properties["reported_type_property"], "ro.orangefox.type")
        self.assertEqual(
            properties["recovery_executable"], "recovery/root/system/bin/recovery"
        )

    def test_unreadable_update_binary_is_reported_as_a_validation_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )

            with (
                patch.object(
                    zipfile.ZipFile,
                    "read",
                    side_effect=RuntimeError("encrypted update-binary"),
                ),
                self.assertRaisesRegex(
                    PropertyValidationError, "Could not inspect.*RuntimeError"
                ),
            ):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_source_only_cli_checks_the_recovery_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            _, _, source_root = self.create_fixture(temporary_directory)

            self.assertEqual(main(["--source-only", str(source_root)]), 0)

    def test_source_only_cli_rejects_symlinked_recovery_source_directories(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            _, _, source_root = self.create_fixture(temporary_directory)
            recovery_source = source_root / "bootable/recovery"
            real_source = source_root / "bootable/recovery-source"
            recovery_source.rename(real_source)
            recovery_source.symlink_to(real_source, target_is_directory=True)

            with redirect_stderr(io.StringIO()):
                self.assertEqual(main(["--source-only", str(source_root)]), 1)

    def test_does_not_audit_the_twrp_command_wrapper_as_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            (product_out / "recovery/root/system/bin/recovery").unlink()

            with self.assertRaisesRegex(
                PropertyValidationError,
                "compiled Android recovery executable is missing.*twrp.*command wrapper",
            ):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_a_zip_that_does_not_use_the_selected_build_type(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )

            with self.assertRaisesRegex(PropertyValidationError, "was selected"):
                inspect_orangefox_build(product_out, installer, source_root, "Beta")

    def test_rejects_runtime_binary_without_the_selected_recovery_branch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            binary = product_out / "recovery/root/system/bin/recovery"
            binary.write_bytes(binary.read_bytes().replace(b"fox_16.0", b"detached"))

            with self.assertRaisesRegex(
                PropertyValidationError, "selected recovery worktree branch"
            ):
                inspect_orangefox_build(
                    product_out,
                    installer,
                    source_root,
                    EXPECTED_TYPE,
                    expected_source_branch=SOURCE_BRANCH,
                )

    def test_rejects_source_without_recovery_worktree_branch_compile_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            flags = source_root / "bootable/recovery/orangefox.mk"
            flags.write_text(
                "LOCAL_CFLAGS += -DFOX_BUILD_TYPE='\\\"$(FOX_BUILD_TYPE)\\\"'\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                PropertyValidationError, "worktree branch into recovery"
            ):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_runtime_binary_without_the_selected_type_string(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            binary = product_out / "recovery/root/system/bin/recovery"
            binary.write_bytes(
                b"\\0".join(
                    value.encode("ascii")
                    for value in (
                        "ro.orangefox.type",
                        "Unofficial",
                        "ro.orangefox.variant",
                        "FBEv2",
                        "ro.orangefox.release.version",
                        VERSION,
                        SOURCE_BRANCH,
                    )
                )
            )

            with self.assertRaisesRegex(
                PropertyValidationError,
                "reported type value 'Stable'; canonical type strings present: Unofficial",
            ):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_when_source_does_not_bind_the_property_to_build_type(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            source = source_root / "bootable/recovery/twrp.cpp"
            source.write_text('property_set("ro.orangefox.type", "Unofficial");\n')

            with self.assertRaisesRegex(PropertyValidationError, "no longer reports"):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_identity_setters_that_exist_only_in_cpp_comments(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            source = source_root / "bootable/recovery/twrp.cpp"
            source.write_text(
                source.read_text(encoding="utf-8").replace(
                    'property_set("ro.orangefox.type", FOX_BUILD_TYPE);',
                    '// property_set("ro.orangefox.type", FOX_BUILD_TYPE);',
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(PropertyValidationError, "no longer reports"):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_android_module_that_does_not_compile_twrp_cpp(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            makefile = source_root / "bootable/recovery/Android.mk"
            makefile.write_text(
                makefile.read_text(encoding="utf-8").replace("twrp.cpp", "init.cpp"),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(PropertyValidationError, "does not compile"):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_twrp_cpp_that_is_bound_to_a_different_module(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            makefile = source_root / "bootable/recovery/Android.mk"
            makefile.write_text(
                makefile.read_text(encoding="utf-8").replace(
                    "LOCAL_MODULE := recovery", "LOCAL_MODULE := orscmd"
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                PropertyValidationError, "exactly one recovery executable module"
            ):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_recovery_sources_split_across_different_make_modules(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            makefile = source_root / "bootable/recovery/Android.mk"
            makefile.write_text(
                "LOCAL_PATH := $(call my-dir)\n"
                "include $(CLEAR_VARS)\n"
                "LOCAL_SRC_FILES := twrp.cpp\n"
                "LOCAL_MODULE := orscmd\n"
                "include $(LOCAL_PATH)/orangefox.mk\n"
                "include $(BUILD_EXECUTABLE)\n"
                "include $(CLEAR_VARS)\n"
                "LOCAL_SRC_FILES := recovery.cpp\n"
                "LOCAL_MODULE := recovery\n"
                "LOCAL_MODULE_PATH := $(TARGET_RECOVERY_ROOT_OUT)/system/bin\n"
                "include $(BUILD_EXECUTABLE)\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                PropertyValidationError, "does not compile bootable/recovery/twrp.cpp"
            ):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_android_module_that_outputs_to_a_different_runtime_path(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            makefile = source_root / "bootable/recovery/Android.mk"
            makefile.write_text(
                makefile.read_text(encoding="utf-8").replace(
                    "$(TARGET_RECOVERY_ROOT_OUT)/system/bin",
                    "$(TARGET_OUT_EXECUTABLES)",
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                PropertyValidationError, "not installed in the audited recovery root"
            ):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_make_flags_that_hardcode_a_different_build_type(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            flags = source_root / "bootable/recovery/orangefox.mk"
            flags.write_text(
                "LOCAL_CFLAGS += -DFOX_BUILD_TYPE='\\\"Unofficial\\\"'\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(PropertyValidationError, "make flags"):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )

    def test_rejects_missing_or_malformed_codebase_property(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            product_out, installer, source_root = self.create_fixture(
                temporary_directory
            )
            (product_out / "recovery/root/prop.default").write_text(
                "ro.build.fox_codebase=not-a-date\n", encoding="utf-8"
            )

            with self.assertRaisesRegex(PropertyValidationError, "not a date"):
                inspect_orangefox_build(
                    product_out, installer, source_root, EXPECTED_TYPE
                )


if __name__ == "__main__":
    unittest.main()
