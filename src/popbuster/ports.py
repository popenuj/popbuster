from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from popbuster.catalog import Tape
from popbuster.config import AppConfig
from popbuster.wifi import WifiStatus


@dataclass(frozen=True)
class PlaybackContext:
    tape: Tape
    queue_title: str
    item_index: int
    item_count: int


@dataclass(frozen=True)
class HomeMenuView:
    left_title: str
    left_rows: tuple[str, ...]
    left_selected_index: int
    right_title: str
    right_rows: tuple[str, ...]
    right_image_paths: tuple[str | None, ...]
    right_spine_labels: tuple[str | None, ...]
    right_selected_index: int
    focused_column: str


@dataclass(frozen=True)
class PauseMenuView:
    mode: str
    menu_rows: tuple[str, ...]
    selected_menu_index: int
    chapter_rows: tuple[str, ...]
    selected_chapter_index: int
    chapter_detail_visible: bool = False
    chapter_detail_rows: tuple[str, ...] = ()


@dataclass(frozen=True)
class WifiSetupView:
    """The temporary network details shown on the TV during phone onboarding."""

    ssid: str
    password: str
    url: str


@dataclass(frozen=True)
class LibraryRefreshResult:
    """Outcome of asking the delivery service for the latest local library."""

    succeeded: bool
    updated: bool = False
    detail: str = ""


@dataclass(frozen=True)
class SoftwareUpdateResult:
    """Outcome of checking the approved Popbuster application release."""

    succeeded: bool
    updated: bool = False
    detail: str = ""


class DisplayPort(Protocol):
    def show_boot(self, message: str) -> None: ...

    def show_idle(self) -> None: ...

    def show_bumper(self) -> None: ...

    def show_playing(self, context: PlaybackContext, resumed: bool) -> None: ...

    def show_paused(self, context: PlaybackContext, view: PauseMenuView) -> None: ...

    def show_status(self, message: str) -> None: ...

    def show_volume(self, percent: int) -> None: ...

    def show_playback_feedback(
        self, direction: int, position_ms: int, duration_ms: int
    ) -> None: ...

    def show_error(self, message: str) -> None: ...

    def show_home_menu(self, view: HomeMenuView) -> None: ...

    def show_main_menu(self, items: tuple[str, ...], selected_index: int) -> None: ...

    def show_settings(self, config: AppConfig, selected_index: int) -> None: ...

    def show_wifi_setup(self, view: WifiSetupView) -> None: ...

    def show_tapes(self, items: tuple[str, ...], selected_index: int) -> None: ...

    def show_video_filters(self, items: tuple[str, ...], selected_index: int) -> None: ...

    def show_video_filter_values(self, items: tuple[str, ...], selected_index: int) -> None: ...


class VideoPort(Protocol):
    def load(self, path: Path) -> None: ...

    def play(self) -> None: ...

    def pause(self) -> None: ...

    def stop(self) -> None: ...

    def seek_ms(self, position_ms: int) -> None: ...

    def position_ms(self) -> int: ...

    def duration_ms(self) -> int: ...

    def set_volume(self, volume: float) -> None: ...


class WifiSetupPort(Protocol):
    """Starts and stops the temporary phone onboarding service."""

    def start(self) -> WifiSetupView: ...

    def status(self) -> WifiStatus | None: ...

    def stop(self) -> None: ...


class LibraryUpdaterPort(Protocol):
    """Refreshes the local catalog and media cache from the delivery service."""

    def refresh(self) -> LibraryRefreshResult: ...


class SoftwareUpdaterPort(Protocol):
    """Checks for and installs the approved Popbuster application release."""

    def refresh(self) -> SoftwareUpdateResult: ...


class PowerPort(Protocol):
    """Requests a clean operating-system power transition."""

    def power_off(self) -> bool: ...

    def restart(self) -> bool: ...
