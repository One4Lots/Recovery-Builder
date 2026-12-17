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
        self.assertNotIn("sepolicy-analyze", build_command)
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

    def test_pinned_recovery_source_is_preflighted_before_full_sync_and_compile(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        preflight_section = script.index(
            "section 'Preflight pinned OrangeFox recovery source before the full manifest sync'"
        )
        partial_sync = script.index(
            'repo sync "${recovery_sync_args[@]}" bootable/recovery',
            preflight_section,
        )
        source_audit = script.index('--source-only "$SRC_DIR"', partial_sync)
        full_sync = script.index(
            "section 'Shallow-sync the trimmed manifest", preflight_section
        )
        commit_comparison = script.index(
            '"$RECOVERY_SOURCE_COMMIT" == "$RECOVERY_PREFLIGHT_COMMIT"', full_sync
        )
        compile_start = script.index('run_logged mka -j"$BUILD_JOBS"')

        self.assertLess(preflight_section, partial_sync)
        self.assertLess(partial_sync, source_audit)
        self.assertLess(source_audit, full_sync)
        self.assertLess(full_sync, commit_comparison)
        self.assertLess(commit_comparison, compile_start)

    def test_build_phases_report_elapsed_time_and_failures(self) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("CURRENT_PHASE_STARTED_AT", script)
        self.assertIn("Completed build phase", script)
        self.assertIn("record_phase_failure", script)
        self.assertIn("write_phase_state failed", script)
        self.assertIn("GITHUB_STEP_SUMMARY", script)

    def test_metadata_and_release_notes_use_the_testable_artifact_writer(self) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        writer = REPOSITORY_ROOT / "scripts/build_artifacts.py"
        test = REPOSITORY_ROOT / "tests/test_build_release_notes.py"

        self.assertIn("scripts/build_artifacts.py", script)
        self.assertIn('"$ARTIFACT_DIR"', script)
        self.assertTrue(writer.is_file())
        self.assertIn("build_metadata", test.read_text(encoding="utf-8"))
        self.assertNotIn('cat > "$ARTIFACT_DIR/release-notes.md" <<EOF', script)
        self.assertNotIn(
            "/usr/bin/python3 - \"$ARTIFACT_DIR/build-metadata.json\" <<'PY'", script
        )
        writer_call = script.index("scripts/build_artifacts.py")
        verifier_call = script.index("scripts/verify_release_bundle.py")
        output_call = script.index("write_output 'release_tag'")
        self.assertLess(writer_call, verifier_call)
        self.assertLess(verifier_call, output_call)
        self.assertIn('"$ARTIFACT_DIR" "$RELEASE_TAG" "$FOX_BUILD_TYPE"', script)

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
            "status --porcelain --untracked-files=all",
            branch_setup,
        )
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

    def test_prebuilt_kernel_payload_signatures_are_checked_before_compilation(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        preflight = script.index('od -An -tx1 -N3 "$KERNEL_DIR/Image.gz"')
        compile_start = script.index('run_logged mka -j"$BUILD_JOBS"')

        self.assertIn("[[ \"$IMAGE_GZ_MAGIC\" == '1f8b08' ]]", script)
        self.assertIn("[[ \"$DTB_MAGIC\" == 'd00dfeed' ]]", script)
        self.assertIn("[[ \"$DTBO_MAGIC\" == 'd7b7ab1e' ]]", script)
        self.assertLess(preflight, compile_start)

    def test_build_uses_supported_variants_and_leaves_source_policy_unmanaged(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        workflow = (
            REPOSITORY_ROOT / ".github/workflows/build-orangefox.yml"
        ).read_text(encoding="utf-8")

        self.assertIn('ANDROID_VARIANT="${ANDROID_VARIANT:-eng}"', script)
        self.assertIn("^(eng|userdebug)$", script)
        self.assertIn("default: eng", workflow)
        self.assertIn("- userdebug", workflow)
        self.assertNotIn("- user\n", workflow)
        self.assertNotIn("configure_miatoll_selinux.py", script)
        self.assertNotIn("audit_miatoll_selinux.py", script)
        self.assertNotIn("selinux", script.lower())
        self.assertNotIn("selinux", workflow.lower())

    def test_dynamic_partition_validation_is_anchored_to_active_assignment(
        self,
    ) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("grep -Eq '^[[:space:]]*PRODUCT_USE_DYNAMIC_PARTITIONS", script)
        self.assertNotIn("grep -Fq 'PRODUCT_USE_DYNAMIC_PARTITIONS := true'", script)


if __name__ == "__main__":
    unittest.main()
