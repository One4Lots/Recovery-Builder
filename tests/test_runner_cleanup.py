"""Regression tests for the runner's build-safe cleanup allowlists."""

from __future__ import annotations

import os
import re
import subprocess
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CLEANUP_UTILS = REPOSITORY_ROOT / "scripts/runner_cleanup_utils.sh"
SETUP_SCRIPT = REPOSITORY_ROOT / "scripts/setup_runner.sh"
PACKAGE_CHECK = REPOSITORY_ROOT / "scripts/validate_runner_packages.sh"


class RunnerCleanupTests(unittest.TestCase):
    def classify(self, function_name: str, value: str) -> bool:
        result = subprocess.run(
            [
                "bash",
                "-c",
                'source "$1"; "$2" "$3"',
                "bash",
                str(CLEANUP_UTILS),
                function_name,
                value,
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.returncode == 0

    def test_unneeded_desktop_language_and_service_packages_are_selected(self) -> None:
        for package in (
            "firefox:amd64",
            "google-chrome-stable",
            "azure-cli",
            "libmono-system4.0-cil",
            "r-cran-data.table",
            "ruby-full",
            "dotnet-sdk-8.0",
            "libreoffice-common",
            "postgresql-16",
            "containerd.io",
            "rustc",
            "rust-src",
            "libghc-base-dev",
            "golang-go",
            "android-sdk-platform-tools",
        ):
            with self.subTest(package=package):
                self.assertTrue(self.classify("is_optional_package", package))

    def test_android_build_and_workflow_packages_are_not_selected(self) -> None:
        for package in (
            "openjdk-17-jdk",
            "nodejs",
            "npm",
            "python3",
            "python-is-python3",
            "rust-coreutils",
            "coreutils-from-uutils",
            "git",
            "git-lfs",
            "gh",
            "gcc",
            "g++",
            "gcc-multilib",
            "build-essential",
            "curl",
            "wget",
            "ccache",
            "ninja-build",
            "libncurses-dev",
            "libssl-dev",
            "zstd",
        ):
            with self.subTest(package=package):
                self.assertFalse(self.classify("is_optional_package", package))

    def test_android_dependencies_avoid_legacy_package_names(self) -> None:
        helper_script = CLEANUP_UTILS.read_text(encoding="utf-8")
        setup_script = SETUP_SCRIPT.read_text(encoding="utf-8")
        required_packages = set(
            helper_script.split("ANDROID_REQUIRED_PACKAGES=(", 1)[1]
            .split(")", 1)[0]
            .split()
        )

        self.assertNotIn("liblz4-tool", required_packages)
        self.assertNotIn("libxml2", required_packages)
        self.assertIn("lz4", required_packages)
        self.assertIn("libxml2-utils", required_packages)
        self.assertIn('"${ANDROID_REQUIRED_PACKAGES[@]}"', setup_script)
        self.assertIn('"${ANDROID_OPTIONAL_PACKAGES[@]}"', setup_script)

    def test_runner_package_probe_is_a_non_installing_apt_simulation(self) -> None:
        script = PACKAGE_CHECK.read_text(encoding="utf-8")

        self.assertIn(
            "apt-get install --simulate --yes --no-install-recommends", script
        )
        self.assertIn(
            "Check Android package resolution on hosted Ubuntu without installing packages.",
            script,
        )
        self.assertIn("RUNNER_ENVIRONMENT:-}", script)
        self.assertNotIn("EXECUTION_MODE", script)
        self.assertNotRegex(script, re.compile(r"apt-get\s+install\s+-y\b"))
        self.assertIn('source "${SCRIPT_DIR}/runner_cleanup_utils.sh"', script)

    def test_toolcache_keeps_actions_runtimes_but_drops_optional_stacks(self) -> None:
        for tool in (
            "Java_Temurin-Hotspot_jdk",
            "Node",
            "Git",
            "GitHubCLI",
            "actions",
            "runner",
        ):
            with self.subTest(tool=tool):
                self.assertTrue(self.classify("is_core_toolcache_entry", tool))

        for tool in ("Python", "PyPy", "Go", "Ruby", "Rust", "Perl", "PHP", "CodeQL"):
            with self.subTest(tool=tool):
                self.assertFalse(self.classify("is_core_toolcache_entry", tool))

    def test_optional_package_collection_preserves_ubuntu_uutils_coreutils(
        self,
    ) -> None:
        result = subprocess.run(
            [
                "bash",
                "-c",
                (
                    'source "$1"; '
                    "dpkg-query() { printf 'installed\\t%s\\n' "
                    "'rust-coreutils' 'coreutils-from-uutils' 'libreoffice-common' 'rustc'; }; "
                    "collect_optional_packages selected; printf '%s\\n' \"${selected[@]}\""
                ),
                "bash",
                str(CLEANUP_UTILS),
            ],
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["libreoffice-common", "rustc"])

    def test_destructive_setup_refuses_non_hosted_environments(self) -> None:
        environment = os.environ.copy()
        environment.pop("GITHUB_ACTIONS", None)
        environment.pop("RUNNER_ENVIRONMENT", None)
        result = subprocess.run(
            ["bash", str(SETUP_SCRIPT)],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "Refusing destructive cleanup outside a GitHub-hosted Actions runner",
            result.stderr,
        )
        self.assertNotIn("apt-get", result.stdout + result.stderr)

    def test_package_probe_refuses_non_hosted_environments(self) -> None:
        environment = os.environ.copy()
        environment["GITHUB_ACTIONS"] = "true"
        environment["RUNNER_ENVIRONMENT"] = "self-hosted"
        result = subprocess.run(
            ["bash", str(PACKAGE_CHECK)],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn("intended for GitHub-hosted Actions runners", result.stderr)
        self.assertNotIn("apt-get", result.stdout + result.stderr)

    def test_setup_uses_explicit_purges_and_checks_core_commands(self) -> None:
        script = SETUP_SCRIPT.read_text(encoding="utf-8")

        self.assertIn('source "${SCRIPT_DIR}/runner_cleanup_utils.sh"', script)
        self.assertIn('if mountpoint -q "$path"', script)
        self.assertIn("collect_optional_packages PURGE_PRESENT", script)
        self.assertIn("GITHUB_ACTIONS", script)
        self.assertIn("RUNNER_ENVIRONMENT", script)
        self.assertIn("apt-get purge", script)
        self.assertNotRegex(script, re.compile(r"\bapt-get\s+autoremove\b"))
        self.assertIn("systemctl show --property=Version --value", script)
        self.assertIn('if [[ "$OPTIONAL_DATA_SAFE" == true ]]; then', script)
        cleanup_paths = script.split("UNUSED_PATHS=(", 1)[1].split(")", 1)[0]
        self.assertNotIn("/usr/lib/jvm", cleanup_paths)
        self.assertRegex(
            script,
            re.compile(r"for command in[^\n]*\bnode\b[^\n]*\bjava\b[^\n]*\bjavac\b"),
        )
        self.assertIn(
            "for command in git curl wget node python3 repo ccache gh java javac gcc g++ make lz4 xmllint; do",
            script,
        )


if __name__ == "__main__":
    unittest.main()
