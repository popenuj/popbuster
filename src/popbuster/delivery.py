"""Versioned Popbuster library package validation and installation."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from typing import Any

from popbuster.ports import LibraryRefreshResult


PACKAGE_FORMAT = 1
MANIFEST_FILENAME = "popbuster-package.json"
ALLOWED_PREFIXES = (
    PurePosixPath("assets/library"),
    PurePosixPath("assets/videos/home_videos"),
)
REQUIRED_CATALOG_PATHS = frozenset(
    PurePosixPath("assets/library") / filename
    for filename in (
        "locations.yml",
        "occasions.yml",
        "people.yml",
        "pets.yml",
        "tapes.yml",
        "videos.yml",
    )
)


class PackageError(ValueError):
    """A package cannot be trusted or installed safely."""


@dataclass(frozen=True)
class PackageFile:
    path: PurePosixPath
    size: int
    sha256: str


@dataclass(frozen=True)
class LibraryPackage:
    revision: str
    files: tuple[PackageFile, ...]

    @classmethod
    def load(cls, manifest_path: Path) -> "LibraryPackage":
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise PackageError("No media update package is available.") from error
        except json.JSONDecodeError as error:
            raise PackageError("The media update manifest is not valid JSON.") from error

        if raw.get("format") != PACKAGE_FORMAT:
            raise PackageError("This media update package uses an unsupported format.")
        revision = raw.get("revision")
        if not isinstance(revision, str) or not revision.strip():
            raise PackageError("The media update manifest has no revision.")
        raw_files = raw.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            raise PackageError("The media update manifest has no files.")

        files = tuple(_package_file(item) for item in raw_files)
        paths = [item.path for item in files]
        if len(set(paths)) != len(paths):
            raise PackageError("The media update manifest lists a file more than once.")
        missing_catalogs = REQUIRED_CATALOG_PATHS - set(paths)
        if missing_catalogs:
            names = ", ".join(str(path) for path in sorted(missing_catalogs))
            raise PackageError(f"The media update package is missing catalog files: {names}.")
        return cls(revision=revision.strip(), files=files)


class UnconfiguredLibraryUpdater:
    """Avoid network delivery until a package source is configured."""

    def refresh(self) -> LibraryRefreshResult:
        return LibraryRefreshResult(
            succeeded=False,
            detail="Updates are not configured for this Popbuster yet.",
        )


class LibraryPackageUpdater:
    """Install a checksum-verified library package from a local source."""

    def __init__(
        self,
        project_root: Path,
        source_root: Path,
        *,
        state_path: Path | None = None,
    ) -> None:
        self.project_root = project_root
        self.source_root = source_root
        self.state_path = state_path or Path.home() / ".popbuster" / "delivery-state.json"

    def refresh(self) -> LibraryRefreshResult:
        try:
            package = LibraryPackage.load(self.source_root / MANIFEST_FILENAME)
            if self._installed_revision() == package.revision:
                return LibraryRefreshResult(succeeded=True, updated=False)
            self._install(package)
        except PackageError as error:
            return LibraryRefreshResult(succeeded=False, detail=str(error))
        except OSError as error:
            return LibraryRefreshResult(
                succeeded=False,
                detail=f"Could not install the media update: {error}",
            )
        return LibraryRefreshResult(
            succeeded=True,
            updated=True,
            detail=f"Installed library revision {package.revision}.",
        )

    def _installed_revision(self) -> str | None:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        revision = raw.get("revision")
        return revision if isinstance(revision, str) else None

    def _install(self, package: LibraryPackage) -> None:
        staging_parent = self.project_root / ".popbuster-delivery-staging"
        staging_parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="package-", dir=staging_parent) as temporary:
            staging_root = Path(temporary)
            for package_file in package.files:
                source_path = self.source_root.joinpath(*package_file.path.parts)
                staged_path = staging_root.joinpath(*package_file.path.parts)
                _verify_file(source_path, package_file)
                staged_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_path, staged_path)

            media_files = [item for item in package.files if not _is_catalog_file(item.path)]
            catalog_files = [item for item in package.files if _is_catalog_file(item.path)]
            for package_file in (*media_files, *catalog_files):
                staged_path = staging_root.joinpath(*package_file.path.parts)
                destination = self.project_root.joinpath(*package_file.path.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staged_path, destination)

        self._write_state(package.revision)

    def _write_state(self, revision: str) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.state_path.with_suffix(".tmp")
        temporary_path.write_text(
            json.dumps({"revision": revision}, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary_path, self.state_path)


def library_updater_for_source(project_root: Path) -> UnconfiguredLibraryUpdater | LibraryPackageUpdater:
    """Use a local package source only when explicitly configured."""
    source = os.environ.get("POPBUSTER_DELIVERY_SOURCE")
    if not source:
        return UnconfiguredLibraryUpdater()
    return LibraryPackageUpdater(project_root, Path(source).expanduser())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _package_file(raw: Any) -> PackageFile:
    if not isinstance(raw, dict):
        raise PackageError("A media update manifest file entry is invalid.")
    raw_path = raw.get("path")
    raw_size = raw.get("size")
    raw_hash = raw.get("sha256")
    if not isinstance(raw_path, str):
        raise PackageError("A media update manifest file has no path.")
    path = _safe_package_path(raw_path)
    if not isinstance(raw_size, int) or raw_size < 0:
        raise PackageError(f"The manifest size is invalid for {path}.")
    if not isinstance(raw_hash, str) or len(raw_hash) != 64:
        raise PackageError(f"The manifest checksum is invalid for {path}.")
    try:
        int(raw_hash, 16)
    except ValueError as error:
        raise PackageError(f"The manifest checksum is invalid for {path}.") from error
    return PackageFile(path=path, size=raw_size, sha256=raw_hash.lower())


def _safe_package_path(raw_path: str) -> PurePosixPath:
    path = PurePosixPath(raw_path)
    if path.is_absolute() or ".." in path.parts or path == PurePosixPath("."):
        raise PackageError("The media update manifest contains an unsafe path.")
    if not any(path.is_relative_to(prefix) for prefix in ALLOWED_PREFIXES):
        raise PackageError(f"The media update manifest path is not allowed: {raw_path}")
    return path


def _is_catalog_file(path: PurePosixPath) -> bool:
    return path.is_relative_to(PurePosixPath("assets/library"))


def _verify_file(path: Path, package_file: PackageFile) -> None:
    if not path.is_file():
        raise PackageError(f"The media update is missing {package_file.path}.")
    if path.stat().st_size != package_file.size:
        raise PackageError(f"The media update size does not match for {package_file.path}.")
    if sha256_file(path) != package_file.sha256:
        raise PackageError(f"The media update checksum does not match for {package_file.path}.")
