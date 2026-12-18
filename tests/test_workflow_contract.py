"""Static acceptance checks for the manual, least-privilege build workflow."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = REPOSITORY_ROOT / ".github/workflows/build-orangefox.yml"


class WorkflowContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = WORKFLOW_PATH.read_text(encoding="utf-8")

    def test_quality_job_runs_security_and_style_checks_before_build(self) -> None:
        quality = self.workflow.split("  quality:\n", 1)[1].split(
            "\n  runner-compatibility:", 1
        )[0]
        build = self.workflow.split("  build:\n", 1)[1].split("\n  publish:", 1)[0]

        self.assertIn("requirements-dev.txt", quality)
        self.assertIn("scripts/validate_project.sh", quality)
        self.assertIn("scripts/validate_docs.sh", quality)
        docs_script = (REPOSITORY_ROOT / "scripts/validate_docs.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("prettier@3.6.2", docs_script)
        self.assertIn("markdownlint-cli2@0.18.1", docs_script)
        self.assertIn("@kjanat/actionlint@1.17.1", docs_script)
        requirements = (REPOSITORY_ROOT / "requirements-dev.txt").read_text()
        self.assertIn("shellcheck-py==0.12.0.1", requirements)
        self.assertIn("ruff==0.17.8", requirements)
        self.assertIn("bandit==1.9.2", requirements)
        self.assertIn("mypy==1.20.2", requirements)
        project_script = (REPOSITORY_ROOT / "scripts/validate_project.sh").read_text()
        self.assertIn("mypy scripts", project_script)
        self.assertIn(
            "shellcheck --external-sources --severity=style scripts/*.sh",
            project_script,
        )
        self.assertIn("needs: [quality, runner-compatibility]", build)
        self.assertIn("${BUILD_PHASE:-not started}", self.workflow)
        self.assertIn("${BUILD_PHASE_STATUS:-unknown}", self.workflow)
        self.assertIn("Last build phase:", self.workflow)

    def test_workflow_is_manual_and_defaults_to_ubuntu_24_04(self) -> None:
        self.assertRegex(self.workflow, re.compile(r"(?m)^on:\n  workflow_dispatch:"))
        self.assertIn("default: ubuntu-24.04", self.workflow)
        self.assertIn("execution_mode:", self.workflow)
        self.assertIn("default: full_build", self.workflow)
        publish_input = self.workflow.split("      publish_release:\n", 1)[1].split(
            "      send_telegram:", 1
        )[0]
        self.assertIn("default: false", publish_input)
        telegram_input = self.workflow.split("      send_telegram:\n", 1)[1].split(
            "      telegram_destination:", 1
        )[0]
        self.assertIn("default: false", telegram_input)
        self.assertIn("inputs.execution_mode != 'package_preflight'", self.workflow)
        self.assertIn("- ubuntu-22.04", self.workflow)
        self.assertIn("- ubuntu-latest", self.workflow)

    def test_versioned_ubuntu_images_gate_build_and_latest_is_observational(
        self,
    ) -> None:
        compatibility = self.workflow.split("  runner-compatibility:\n", 1)[1].split(
            "\n  latest-runner-smoke:", 1
        )[0]
        latest = self.workflow.split("  latest-runner-smoke:\n", 1)[1].split(
            "\n  build:", 1
        )[0]
        build = self.workflow.split("  build:\n", 1)[1].split("\n  publish:", 1)[0]

        self.assertIn("- ubuntu-22.04", compatibility)
        self.assertIn("- ubuntu-24.04", compatibility)
        self.assertIn("continue-on-error: true", latest)
        self.assertIn("needs: [quality, runner-compatibility]", build)
        self.assertIn("needs.quality.result == 'success'", build)
        self.assertIn("needs.runner-compatibility.result == 'success'", build)
        self.assertIn("if: inputs.execution_mode == 'full_build'", build)
        self.assertIn("runner_setup", self.workflow)

    def test_execution_modes_separate_preflight_setup_build_and_publish(self) -> None:
        build = self.workflow.split("  build:\n", 1)[1].split("\n  publish:", 1)[0]
        publisher = self.workflow.split("  publish:\n", 1)[1].split("\n  telegram:", 1)[
            0
        ]
        telegram = self.workflow.split("  telegram:\n", 1)[1]

        self.assertIn("- package_preflight", self.workflow)
        self.assertIn("- runner_setup", self.workflow)
        self.assertIn(
            "needs.quality.result == 'success' && needs.runner-compatibility.result == 'success'",
            self.workflow,
        )
        self.assertIn("inputs.execution_mode != 'package_preflight'", self.workflow)
        self.assertIn("if: inputs.execution_mode == 'full_build'", build)
        self.assertIn("if: always() && steps.setup.outputs.swap_file != ''", build)
        self.assertIn("inputs.execution_mode == 'full_build'", publisher)
        self.assertIn("inputs.publish_release", publisher)
        self.assertIn(
            "inputs.execution_mode == 'full_build' && inputs.send_telegram", telegram
        )
        self.assertIn("--logout-cloud", telegram)
        self.assertIn(
            "fromJSON(needs.build.outputs.zip_size_bytes) > 52428800", telegram
        )
        self.assertIn('--zip "$ZIP_PATH"', telegram)
        self.assertNotIn("--event started", telegram)
        self.assertNotIn("--event failed", telegram)

    def test_build_is_read_only_and_publisher_has_write_permission(self) -> None:
        build = self.workflow.split("  build:\n", 1)[1].split("\n  publish:", 1)[0]
        publisher = self.workflow.split("  publish:\n", 1)[1].split("\n  telegram:", 1)[
            0
        ]

        self.assertIn("permissions:\n      contents: read", build)
        self.assertIn("permissions:\n      contents: write", publisher)
        self.assertLess(
            publisher.index("Check out the release verifier"),
            publisher.index("Download the build bundle"),
        )
        self.assertLess(
            publisher.index("Verify checksums and device-safety metadata"),
            publisher.index("Create a draft, verify three assets, and publish"),
        )
        self.assertIn("--draft", publisher)
        self.assertIn("--draft=false --latest", publisher)

    def test_release_exposes_exactly_three_public_assets_and_type_semantics(
        self,
    ) -> None:
        publisher = self.workflow.split("  publish:\n", 1)[1].split("\n  telegram:", 1)[
            0
        ]
        public_assets = publisher.split("release_assets=(", 1)[1].split(")", 1)[0]

        self.assertIn("${RELEASE_TAG}.zip", public_assets)
        self.assertIn("${RELEASE_TAG}-recovery.img", public_assets)
        self.assertIn("MD5SUMS.txt", public_assets)
        self.assertNotIn("SHA256SUMS.txt", public_assets)
        self.assertNotIn("build-metadata.json", public_assets)
        self.assertIn("--draft", publisher)
        self.assertIn("--draft=false --latest", publisher)
        self.assertIn("--prerelease", publisher)
        self.assertIn("refusing to overwrite it", publisher)

    def test_telegram_migrates_large_uploads_and_sends_only_one_zip_post(self) -> None:
        telegram = self.workflow.split("  telegram:\n", 1)[1]
        self.assertLess(
            telegram.index("--logout-cloud"),
            telegram.index("Start the loopback-only local Bot API server"),
        )
        self.assertLess(
            telegram.index("Start the loopback-only local Bot API server"),
            telegram.index("Send one ZIP document"),
        )
        self.assertLess(
            telegram.index("Send one ZIP document"), telegram.index("--logout-local")
        )
        self.assertLess(
            telegram.index("--logout-local"),
            telegram.index("Stop the temporary local Bot API server"),
        )
        self.assertEqual(telegram.count("scripts/notify_telegram.py --zip"), 1)
        self.assertIn("TELEGRAM_PERSONAL_CHAT_ID", telegram)
        self.assertIn("TELEGRAM_CHANNEL_ID", telegram)
        self.assertIn("TELEGRAM_API_ID", telegram)
        self.assertIn("TELEGRAM_API_HASH", telegram)
        self.assertIn("--http-ip-address=127.0.0.1", telegram)

    def test_workflow_actions_are_pinned_to_full_commit_shas(self) -> None:
        action_references = re.findall(r"(?m)^\s+uses:\s+([^\s]+)", self.workflow)
        self.assertGreaterEqual(len(action_references), 5)
        for reference in action_references:
            with self.subTest(action=reference):
                self.assertRegex(
                    reference,
                    re.compile(r"@[0-9a-f]{40}$"),
                    "Third-party actions must be pinned to immutable SHAs.",
                )

    def test_pinned_github_actions_match_the_reviewed_node24_releases(self) -> None:
        for action_reference in (
            "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1 · Node 24",
            "actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0 · Node 24",
            "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2 · Node 24",
            "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2 · Node 24",
        ):
            with self.subTest(action=action_reference):
                self.assertIn(action_reference, self.workflow)

    def test_moving_alias_outputs_reference_the_declared_step_id(self) -> None:
        self.assertIn("id: package_check", self.workflow)
        self.assertGreaterEqual(self.workflow.count("steps.package_check.outcome"), 2)
        self.assertNotIn("steps.package-check.", self.workflow)

    def test_failed_build_diagnostics_include_device_property_and_selinux_reports(
        self,
    ) -> None:
        build_script = (REPOSITORY_ROOT / "scripts/sync_and_build.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("artifacts/device-tree-property-adjustment.json", self.workflow)
        self.assertIn("artifacts/selinux-configuration.json", self.workflow)
        self.assertIn("artifacts/selinux-audit.json", self.workflow)
        self.assertIn("align_miatoll_system_properties.py", build_script)

    def test_variant_specific_selinux_is_configured_and_audited_before_packaging(
        self,
    ) -> None:
        build_script = (REPOSITORY_ROOT / "scripts/sync_and_build.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("SELINUX_RUNTIME_MODE='enforcing'", build_script)
        self.assertIn("SELINUX_RUNTIME_MODE='permissive'", build_script)
        self.assertIn("configure_miatoll_selinux.py", build_script)
        self.assertIn("audit_miatoll_selinux.py", build_script)
        self.assertIn("get_build_var BOARD_KERNEL_CMDLINE", build_script)
        self.assertIn("--check-command-line-only", build_script)
        self.assertIn("recovery/root/sepolicy", build_script)
        self.assertIn("sepolicy-analyze", build_script)
        self.assertIn(
            "selinux_mode: ${{ steps.compile.outputs.selinux_mode }}", self.workflow
        )
        self.assertIn("runtime requires on-device validation", self.workflow)

    def test_build_target_and_swap_contract_remain_explicit(self) -> None:
        self.assertIn("BUILD_TARGET: recoveryimage", self.workflow)
        self.assertIn("allocate 30 GiB swap", self.workflow)
        self.assertIn(
            "mka -j",
            (REPOSITORY_ROOT / "scripts/sync_and_build.sh").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "adbd recoveryimage",
            (REPOSITORY_ROOT / "scripts/sync_and_build.sh").read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
