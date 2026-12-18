"""Guard Android envsetup probes from the workflow's fatal ERR logger."""

from __future__ import annotations

import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPOSITORY_ROOT / "scripts/sync_and_build.sh"


class BuildEnvironmentTests(unittest.TestCase):
    def test_ccache_is_placed_under_the_android_writable_output_directory(self) -> None:
        build_script = BUILD_SCRIPT.read_text(encoding="utf-8")
        setup_script = (REPOSITORY_ROOT / "scripts/setup_runner.sh").read_text(
            encoding="utf-8"
        )
        workflow = (
            REPOSITORY_ROOT / ".github/workflows/build-orangefox.yml"
        ).read_text(encoding="utf-8")

        self.assertIn('OUT_DIR="${BUILD_ROOT}/out"', build_script)
        self.assertIn(
            'CCACHE_DIR="${CCACHE_DIR:-${OUT_DIR}/ccache/miatoll-fox_16.0}"',
            build_script,
        )
        self.assertIn('CCACHE_DIR="${OUT_DIR}/ccache/miatoll-fox_16.0"', setup_script)
        self.assertIn('"$OUT_DIR"/*)', build_script)
        self.assertIn("CCACHE_DIR must be below OUT_DIR", build_script)
        self.assertIn(
            'mkdir -p "$BUILD_ROOT" "$OUT_DIR" "$CCACHE_DIR" "$SWAP_PARENT"',
            setup_script,
        )
        self.assertIn("path: ${{ steps.setup.outputs.ccache_dir }}", workflow)
        self.assertIn("CCACHE_DIR: ${{ steps.setup.outputs.ccache_dir }}", workflow)

    def test_err_trap_is_suspended_during_envsetup_and_restored_after_lunch(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        suspend = script.index(
            "trap - ERR", script.index("Android environment setup sources")
        )
        source_make = script.index("source build/envsetup.sh", suspend)
        source_device = script.index(
            'source "$DEVICE_TREE_PATH/vendorsetup.sh"', source_make
        )
        select_lunch = script.index('lunch "$LUNCH_TARGET"', source_device)
        restore = script.index("trap on_error ERR", select_lunch)

        self.assertLess(suspend, source_make)
        self.assertLess(source_make, source_device)
        self.assertLess(source_device, select_lunch)
        self.assertLess(select_lunch, restore)
        self.assertIn("ENVSETUP_STATUS=$?", script[source_make:source_device])
        self.assertIn("VENDORSETUP_STATUS=$?", script[source_device:select_lunch])
        self.assertIn("LUNCH_STATUS=$?", script[select_lunch:restore])

    def test_selected_orangefox_identity_is_resolved_and_passed_to_android_make(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("get_build_var FOX_BUILD_TYPE", script)
        self.assertIn("get_build_var FOX_VARIANT", script)
        self.assertIn("explicit values will be supplied to the build command.", script)
        build_command = script.split('run_logged mka -j"$BUILD_JOBS"', 1)[1].split(
            "ccache -s", 1
        )[0]
        self.assertIn('"FOX_BUILD_TYPE=$EXPECTED_FOX_BUILD_TYPE"', build_command)
        self.assertIn("'FOX_VARIANT=FBEv2'", build_command)
        self.assertIn(
            '"OF_CURRENT_BRANCH=$ACTUAL_RECOVERY_SOURCE_BRANCH"', build_command
        )
        self.assertIn("adbd recoveryimage", build_command)
        self.assertLess(
            build_command.index("FOX_BUILD_TYPE"), build_command.index("adbd")
        )
        self.assertLess(
            build_command.index("OF_CURRENT_BRANCH"), build_command.index("adbd")
        )
        self.assertNotIn("ANDROID_VARIANT", build_command)
        self.assertIn(
            'LUNCH_TARGET="twrp_miatoll-${ANDROID_RELEASE_CONFIG}-${ANDROID_VARIANT}"',
            script,
        )

    def test_device_properties_are_aligned_and_reported_before_expensive_compilation(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        workflow = (
            REPOSITORY_ROOT / ".github/workflows/build-orangefox.yml"
        ).read_text(encoding="utf-8")
        alignment = script.index("align_miatoll_system_properties.py")
        compile_start = script.index('run_logged mka -j"$BUILD_JOBS"')

        self.assertLess(alignment, compile_start)
        self.assertIn('--android-variant "$ANDROID_VARIANT"', script)
        self.assertIn('--device-tree-commit "$DEVICE_TREE_COMMIT"', script)
        self.assertIn('"$ARTIFACT_DIR/device-tree-property-adjustment.json"', script)
        self.assertIn("artifacts/device-tree-property-adjustment.json", workflow)

    def test_recovery_source_gets_the_manifest_branch_label_without_changing_commit(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        sync_complete = script.index('[[ "$SYNC_OK" == true ]] || fail')
        branch_section = script.index(
            "section 'Attach the OrangeFox recovery source to the selected manifest branch'"
        )
        manifest_section = script.index("section 'Record exact manifest revisions'")
        envsetup_section = script.index("source build/envsetup.sh")
        branch_setup = script[branch_section:manifest_section]

        self.assertLess(sync_complete, branch_section)
        self.assertLess(branch_section, manifest_section)
        self.assertLess(branch_section, envsetup_section)
        self.assertIn(
            'switch --force-create "$SYNC_BRANCH" "$RECOVERY_SOURCE_COMMIT"',
            branch_setup,
        )
        self.assertIn("branch --show-current", branch_setup)
        self.assertIn(
            '"$ACTUAL_RECOVERY_SOURCE_COMMIT" == "$RECOVERY_SOURCE_COMMIT"',
            branch_setup,
        )
        self.assertIn('--expected-source-branch "$SYNC_BRANCH"', script)
        self.assertIn("recovery_worktree_branch", script)
        self.assertIn('"FOX_BUILD_TYPE=$EXPECTED_FOX_BUILD_TYPE"', script)


if __name__ == "__main__":
    unittest.main()
