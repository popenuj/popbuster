"""Safe placeholder for the future Popbuster library delivery service."""

from __future__ import annotations

from popbuster.ports import LibraryRefreshResult


class UnconfiguredLibraryUpdater:
    """Avoid network delivery until the token-gated service exists.

    The controller owns the refresh flow now, but this adapter deliberately has
    no network credentials or fallback download behavior. The eventual adapter
    will authenticate with a per-unit token and atomically update the cache.
    """

    def refresh(self) -> LibraryRefreshResult:
        return LibraryRefreshResult(
            succeeded=False,
            detail="Updates are not configured for this Popbuster yet.",
        )
