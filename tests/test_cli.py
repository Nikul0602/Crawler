"""Regression tests for the remaining CLI modes."""

import subprocess
import sys


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "main.py", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_removed_job_mode_has_migration_guidance():
    result = run_cli("https://example.com", "--mode", "jobs")

    assert result.returncode == 2
    assert "IT job mode was removed" in result.stderr
    assert "pre-job-removal" in result.stderr


def test_help_contains_only_supported_modes():
    result = run_cli("--help")

    assert result.returncode == 0
    assert "--mode {crawl,server}" in result.stdout
    assert "IT job" not in result.stdout
    assert "--all-jobs" not in result.stdout
    assert "--jobs-output" not in result.stdout


def test_supported_modes_are_accepted_by_parser():
    for mode in ("crawl", "server"):
        result = run_cli("--mode", mode, "--help")
        assert result.returncode == 0
