"""Offline compatibility tests for active-swap detection through /proc/swaps."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SWAP_UTILS = REPOSITORY_ROOT / "scripts/swap_utils.sh"


class SwapUtilsTests(unittest.TestCase):
    def test_workflow_uses_proc_swaps_not_incompatible_swapon_output_flags(
        self,
    ) -> None:
        setup_script = (REPOSITORY_ROOT / "scripts/setup_runner.sh").read_text(
            encoding="utf-8"
        )
        workflow = (
            REPOSITORY_ROOT / ".github/workflows/build-orangefox.yml"
        ).read_text(encoding="utf-8")

        for content in (setup_script, workflow):
            self.assertNotIn("--output=NAME", content)
            self.assertNotIn("--output-all", content)

    def test_host_swap_is_disabled_and_removed_before_new_swap_allocation(self) -> None:
        setup_script = (REPOSITORY_ROOT / "scripts/setup_runner.sh").read_text(
            encoding="utf-8"
        )

        self.assertLess(
            setup_script.index('run_sudo swapoff "$OLD_SWAP_FILE"'),
            setup_script.index('run_sudo rm -f -- "$OLD_SWAP_FILE"'),
        )
        self.assertLess(
            setup_script.index('run_sudo rm -f -- "$OLD_SWAP_FILE"'),
            setup_script.index(
                'run_sudo fallocate -l "${SWAP_SIZE_GIB}G" "$SWAP_FILE"'
            ),
        )
        self.assertIn('swap_path_is_active "$OLD_SWAP_FILE"', setup_script)

    def test_build_swap_is_configured_for_30_gib_with_headroom(self) -> None:
        setup_script = (REPOSITORY_ROOT / "scripts/setup_runner.sh").read_text(
            encoding="utf-8"
        )

        self.assertIn("readonly SWAP_SIZE_GIB=30", setup_script)
        self.assertIn("readonly SWAP_MIN_FREE_GIB=$((SWAP_SIZE_GIB + 1))", setup_script)
        self.assertIn(
            "readonly SWAP_MIN_FREE_BYTES=$((SWAP_MIN_FREE_GIB * BYTES_PER_GIB))",
            setup_script,
        )
        self.assertIn("df -B1 --output=avail", setup_script)
        self.assertIn('count="$((SWAP_SIZE_GIB * 1024))"', setup_script)
        self.assertIn(
            "EXPECTED_SWAP_BYTES=$((SWAP_SIZE_GIB * 1024 * 1024 * 1024))",
            setup_script,
        )
        self.assertIn('echo "swap_gib=${SWAP_SIZE_GIB}"', setup_script)

    def run_swap_check(
        self, path: str, swaps_file: Path
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "bash",
                "-c",
                'source "$1"; swap_path_is_active "$2" "$3"',
                "bash",
                str(SWAP_UTILS),
                path,
                str(swaps_file),
            ],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_detects_exact_active_swap_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            swaps_file = Path(temporary_directory) / "swaps"
            swaps_file.write_text(
                "Filename\tType\tSize\tUsed\tPriority\n/swapfile file 3145724 0 -2\n",
                encoding="utf-8",
            )

            result = self.run_swap_check("/swapfile", swaps_file)

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_does_not_match_a_similar_inactive_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            swaps_file = Path(temporary_directory) / "swaps"
            swaps_file.write_text(
                "Filename\tType\tSize\tUsed\tPriority\n"
                "/swapfile.backup file 3145724 0 -2\n",
                encoding="utf-8",
            )

            result = self.run_swap_check("/swapfile", swaps_file)

        self.assertEqual(result.returncode, 1, result.stderr)

    def test_reports_an_unreadable_or_missing_proc_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            missing_file = Path(temporary_directory) / "missing-swaps"
            result = self.run_swap_check("/swapfile", missing_file)

        self.assertEqual(result.returncode, 2, result.stderr)


if __name__ == "__main__":
    unittest.main()
