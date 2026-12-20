"""Safe application-release updates for a running Popbuster Pi."""

from __future__ import annotations

from pathlib import Path
import subprocess

from popbuster.ports import SoftwareUpdateResult


class GithubSoftwareUpdater:
    """Runs the established GitHub update script and reports whether it changed code."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root
        self.update_script = project_root / "scripts" / "update-from-github"

    def refresh(self) -> SoftwareUpdateResult:
        if not self.update_script.is_file():
            return SoftwareUpdateResult(False, detail="Update script is unavailable.")

        before = self._revision()
        if before is None:
            return SoftwareUpdateResult(False, detail="GitHub updates are not configured.")

        try:
            result = subprocess.run(
                [str(self.update_script)],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        except OSError as error:
            return SoftwareUpdateResult(False, detail=str(error))
        except subprocess.TimeoutExpired:
            return SoftwareUpdateResult(False, detail="GitHub update check timed out.")

        detail = (result.stderr.strip() or result.stdout.strip()).replace("\n", " ")
        if result.returncode != 0:
            return SoftwareUpdateResult(False, detail=detail or "GitHub update check failed.")

        after = self._revision()
        if after is None:
            return SoftwareUpdateResult(False, detail="Updated revision could not be determined.")
        return SoftwareUpdateResult(
            True,
            updated=before != after,
            detail=after[:12] if before != after else "",
        )

    def _revision(self) -> str | None:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout.strip() if result.returncode == 0 else None


class NoopSoftwareUpdater:
    """Keeps macOS development and unconfigured appliances offline-safe."""

    def refresh(self) -> SoftwareUpdateResult:
        return SoftwareUpdateResult(True)
