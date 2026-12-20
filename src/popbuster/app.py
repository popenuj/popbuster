from __future__ import annotations

import random
from enum import Enum, auto
from pathlib import Path
from typing import Callable

from popbuster.catalog import Tape, TapeCatalog
from popbuster.config import AppConfig, ConfigStore
from popbuster.input import InputAction
from popbuster.ports import (
    DisplayPort,
    HomeMenuView,
    LibraryUpdaterPort,
    PauseMenuView,
    PlaybackContext,
    PowerPort,
    SoftwareUpdaterPort,
    VideoPort,
    WifiSetupPort,
)
from popbuster.resume import ResumeStore
from popbuster.wifi import WifiPort


class ApplianceState(Enum):
    BOOTING = auto()
    IDLE = auto()
    BUMPER = auto()
    PLAYING = auto()
    PAUSED = auto()
    MENU = auto()
    TAPES = auto()
    SETTINGS = auto()
    WIFI_SETUP = auto()
    VIDEO_FILTERS = auto()
    FILTER_VALUES = auto()
    ERROR = auto()


BOOT_MESSAGES = (
    "PopBuster BIOS 0.1",
    "CHECKING TAPE BAY...",
    "SPINNING UP PHV DECK...",
    "RETICULATING SPLINES...",
    "READY.",
)

SETTINGS_COUNT = 4
POWER_OFF_SETTING = 0
WIFI_SETUP_SETTING = 1
WIFI_SETUP_CONNECTION = "popbuster-setup"
OPENING_JINGLE_SETTING = 2
COMMERCIALS_SETTING = 3
MENU_ITEMS = ("Tapes", "Video filters", "Shuffle all videos", "Settings")
BACK_ITEM = "Back"
CLOSE_ITEM = "Close"
SCRUB_STEP_MS = 5_000
HOME_FILTER_ORDER = ("people", "locations", "occasions", "year", "pets")
MULTI_SELECT_FILTERS = {"people", "pets"}
HOME_LEFT_COLUMN = "left"
HOME_RIGHT_COLUMN = "right"
HOME_CATEGORY_COLLAPSED = "collapsed"
HOME_CATEGORY_PREVIEW = "preview"
HOME_CATEGORY_FULL = "full"
HOME_CATEGORY_PREVIEW_COUNT = 6
HOME_RESULT_PLAY_ALL = "play_all"
HOME_RESULT_TAPE = "tape"
HOME_RESULT_CLEAR_FILTERS = "clear_filters"
PAUSE_MODE_CONTROLS = "controls"
PAUSE_MODE_CHAPTERS = "chapters"
PAUSE_MENU_RESUME = "resume"
PAUSE_MENU_PREVIOUS = "previous"
PAUSE_MENU_NEXT = "next"
PAUSE_MENU_STOP = "stop"
PAUSE_MENU_CHAPTERS = "chapters"
PAUSE_MENU_EJECT = "eject"
PAUSE_MENU_ITEMS = (
    (PAUSE_MENU_RESUME, "▶ Resume"),
    (PAUSE_MENU_PREVIOUS, "◀◀ Previous clip"),
    (PAUSE_MENU_NEXT, "▶▶ Next clip"),
    (PAUSE_MENU_STOP, "■ Stop playback"),
    (PAUSE_MENU_CHAPTERS, "☷ Chapters"),
    (PAUSE_MENU_EJECT, "▴ Eject tape"),
)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
TAPE_LABEL_IMAGE_DIR = PROJECT_ROOT / "assets" / "images"


class PopbusterController:
    def __init__(
        self,
        catalog: TapeCatalog,
        resume_store: ResumeStore,
        config_store: ConfigStore,
        display: DisplayPort,
        video: VideoPort,
        wifi_setup: WifiSetupPort,
        wifi: WifiPort,
        library_updater: LibraryUpdaterPort,
        software_updater: SoftwareUpdaterPort,
        catalog_loader: Callable[[], TapeCatalog],
        power: PowerPort | None = None,
    ) -> None:
        self.catalog = catalog
        self.resume_store = resume_store
        self.config_store = config_store
        self.config: AppConfig = config_store.load()
        self.display = display
        self.video = video
        self.wifi_setup = wifi_setup
        self.wifi = wifi
        self.library_updater = library_updater
        self.software_updater = software_updater
        self.catalog_loader = catalog_loader
        self.power = power
        self.video.set_volume(self.config.playback_volume_percent / 100)
        self.state = ApplianceState.BOOTING
        self.current_tape: Tape | None = None
        self.playback_queue: list[Tape] = []
        self.playback_history: list[Tape] = []
        self.playback_title = ""
        self.playback_index = 0
        self.playback_total = 0
        self.previous_state = ApplianceState.IDLE
        self.selected_menu_item = 0
        self.selected_tape = 0
        self.selected_setting = 0
        self.selected_filter_category = 0
        self.selected_filter_value = 0
        self.home_focused_column = HOME_LEFT_COLUMN
        self.selected_home_left_row = 0
        self.selected_home_right_row = 0
        self.pause_menu_mode = PAUSE_MODE_CONTROLS
        self.selected_pause_menu_item = 0
        self.selected_pause_chapter = 0
        self.pause_chapter_detail_visible = False
        self.home_category_modes = {
            category_id: HOME_CATEGORY_PREVIEW
            for category_id in HOME_FILTER_ORDER
        }
        self.active_home_filters: dict[str, tuple[str | int, ...]] = {}
        self.pending_rfid_uid: str | None = None
        self.wifi_setup_return_state = ApplianceState.SETTINGS
        self.wifi_setup_seen_network_change = False
        self.wifi_setup_connection_attempted = False
        self.last_wifi_connected: bool | None = None
        self.software_update_check_pending = False

    def boot_message(self, index: int) -> bool:
        if index >= len(BOOT_MESSAGES):
            self._show_idle_home_menu()
            return False
        self.display.show_boot(BOOT_MESSAGES[index])
        return True

    def insert_default_tape(self) -> None:
        tape = self.catalog.first_available()
        if tape is None:
            self._error("NO TAPES CONFIGURED")
            return
        print("popbuster: inserting default tape", flush=True)
        self.insert_tape(tape.id)

    def insert_tape(self, tape_id: str) -> None:
        if self.state not in {ApplianceState.IDLE, ApplianceState.MENU, ApplianceState.ERROR}:
            return

        queue = self.catalog.queue_for_tape(tape_id)
        if not queue:
            self._error(f"UNKNOWN TAPE: {tape_id}")
            return

        print(f"popbuster: inserting tape {tape_id}", flush=True)
        self._start_queue(queue, self.catalog.title_for_tape(tape_id))

    def insert_rfid_tag(self, uid: str) -> None:
        """Insert a configured physical tag by its immutable hardware UID."""
        tape_id = self.catalog.tape_id_for_rfid_uid(uid)
        if tape_id is None:
            if self.state in {ApplianceState.IDLE, ApplianceState.ERROR, ApplianceState.MENU}:
                self._error("UNKNOWN TAPE\n\nCALL CUSTOMER SUPPORT")
            return
        print(f"popbuster: recognized RFID UID {uid!r} as {tape_id}", flush=True)
        if self.catalog.queue_for_tape(tape_id):
            self.insert_tape(tape_id)
        elif self.state in {ApplianceState.IDLE, ApplianceState.ERROR, ApplianceState.MENU}:
            self._request_library_refresh(uid)

    def start_shuffle_playback(self) -> None:
        if self.state not in {ApplianceState.IDLE, ApplianceState.ERROR, ApplianceState.MENU}:
            return

        tapes = self.catalog.available()
        if not tapes:
            self._error("NO LOCAL VIDEOS FOUND")
            return

        print("popbuster: starting shuffled playback", flush=True)
        random.shuffle(tapes)
        self._start_queue(tapes, "Shuffle all videos")

    def bumper_finished(self) -> None:
        if self.state != ApplianceState.BUMPER or self.current_tape is None:
            return

        tape = self.current_tape
        resume_position = self.resume_store.load_ms(tape.id)
        self.video.load(tape.video_path)
        if resume_position > 0:
            self.video.seek_ms(resume_position)
        self.video.play()
        self.state = ApplianceState.PLAYING
        self.display.show_playing(self._playback_context(), resumed=resume_position > 0)

    def toggle_play_pause(self) -> None:
        if self.current_tape is None:
            return
        if self.state == ApplianceState.PLAYING:
            self.video.pause()
            self.resume_store.save_ms(self.current_tape.id, self.video.position_ms())
            self.state = ApplianceState.PAUSED
            self.pause_menu_mode = PAUSE_MODE_CONTROLS
            self.selected_pause_menu_item = 0
            self.selected_pause_chapter = max(0, self.playback_index - 1)
            self._show_paused()
        elif self.state == ApplianceState.PAUSED:
            self.video.play()
            self.state = ApplianceState.PLAYING
            self.display.show_playing(self._playback_context(), resumed=True)

    def handle_input(self, action: InputAction) -> None:
        """Apply an appliance control without knowing which hardware produced it."""
        if action == InputAction.UP:
            self._handle_up_down(1)
        elif action == InputAction.DOWN:
            self._handle_up_down(-1)
        elif action == InputAction.LEFT:
            self._handle_left()
        elif action == InputAction.RIGHT:
            self._handle_right()
        elif action == InputAction.PRIMARY:
            self._handle_primary()
        elif action == InputAction.PRIMARY_HOLD:
            self.eject()
        elif action == InputAction.MENU:
            self.open_or_close_menu()

    def open_or_close_menu(self) -> None:
        """Use the dedicated front-panel Menu button as a safe menu/back key."""
        if self.state == ApplianceState.PLAYING:
            self.toggle_play_pause()
        elif self.state == ApplianceState.PAUSED:
            if self.pause_menu_mode == PAUSE_MODE_CHAPTERS:
                self._handle_left()
            else:
                self.toggle_play_pause()
        elif self.state == ApplianceState.WIFI_SETUP:
            self.close_wifi_setup()
        elif self.state == ApplianceState.MENU:
            self.state = ApplianceState.SETTINGS
            self.selected_setting = 0
            self.display.show_settings(self.config, self.selected_setting)
        elif self.state in {
            ApplianceState.TAPES,
            ApplianceState.SETTINGS,
            ApplianceState.VIDEO_FILTERS,
            ApplianceState.FILTER_VALUES,
        }:
            self.close_menu()
        elif self.state in {ApplianceState.IDLE, ApplianceState.ERROR}:
            self.open_menu()

    def _handle_up_down(self, volume_direction: int) -> None:
        if self.state == ApplianceState.PLAYING:
            self.adjust_volume(volume_direction)
            return
        if self.state == ApplianceState.PAUSED:
            self.move_pause_selection(-volume_direction)
            return
        self.move_menu_selection(-volume_direction)

    def adjust_volume(self, direction: int) -> None:
        """Persist a five-percent playback-volume change and acknowledge it onscreen."""
        if self.state not in {ApplianceState.PLAYING, ApplianceState.PAUSED}:
            return
        volume = min(100, max(5, self.config.playback_volume_percent + direction * 5))
        if volume != self.config.playback_volume_percent:
            self.config.playback_volume_percent = volume
            self.config_store.save(self.config)
            self.video.set_volume(volume / 100)
        self.display.show_volume(volume)

    def _handle_left(self) -> None:
        if self.state == ApplianceState.WIFI_SETUP:
            self.close_wifi_setup()
        elif self.state == ApplianceState.SETTINGS:
            self.adjust_selected_setting(-1)
        elif self.state == ApplianceState.PAUSED and self.pause_menu_mode == PAUSE_MODE_CHAPTERS:
            if self.pause_chapter_detail_visible:
                self.pause_chapter_detail_visible = False
            else:
                self.pause_menu_mode = PAUSE_MODE_CONTROLS
            self._show_paused()
        elif self.state in {ApplianceState.PLAYING, ApplianceState.PAUSED}:
            self.skip_previous()
        elif self.state == ApplianceState.MENU:
            if self.home_focused_column == HOME_RIGHT_COLUMN:
                self.home_focused_column = HOME_LEFT_COLUMN
                self._show_home_menu()
            else:
                self.close_menu()
        elif self.state in {
            ApplianceState.TAPES,
            ApplianceState.VIDEO_FILTERS,
            ApplianceState.FILTER_VALUES,
        }:
            self.close_menu()

    def _handle_right(self) -> None:
        if self.state == ApplianceState.SETTINGS:
            self.adjust_selected_setting(1)
        elif self.state == ApplianceState.PAUSED and self.pause_menu_mode == PAUSE_MODE_CHAPTERS:
            self.pause_chapter_detail_visible = True
            self._show_paused()
        elif self.state in {ApplianceState.PLAYING, ApplianceState.PAUSED}:
            self.skip_next()
        elif self.state == ApplianceState.MENU:
            if self.home_focused_column == HOME_LEFT_COLUMN and self._home_right_rows():
                self.home_focused_column = HOME_RIGHT_COLUMN
                self._show_home_menu()
            else:
                self.activate_menu_selection()
        elif self.state in {
            ApplianceState.TAPES,
            ApplianceState.VIDEO_FILTERS,
            ApplianceState.FILTER_VALUES,
        }:
            self.activate_menu_selection()

    def _handle_primary(self) -> None:
        if self.state == ApplianceState.WIFI_SETUP:
            self.close_wifi_setup()
        elif self.state in {ApplianceState.IDLE, ApplianceState.ERROR}:
            self.open_menu()
        elif self.state in {
            ApplianceState.MENU,
            ApplianceState.TAPES,
            ApplianceState.SETTINGS,
            ApplianceState.VIDEO_FILTERS,
            ApplianceState.FILTER_VALUES,
        }:
            self.activate_menu_selection()
        elif self.state == ApplianceState.PAUSED:
            self.activate_pause_selection()
        else:
            self.toggle_play_pause()

    def _show_paused(self) -> None:
        if self.current_tape is None:
            return
        self.display.show_paused(self._playback_context(), self._pause_menu_view())

    def move_pause_selection(self, direction: int) -> None:
        if self.state != ApplianceState.PAUSED:
            return
        if self.pause_menu_mode == PAUSE_MODE_CHAPTERS:
            chapters = self._playback_chapter_rows()
            if chapters:
                self.selected_pause_chapter = (
                    self.selected_pause_chapter + direction
                ) % len(chapters)
        else:
            self.selected_pause_menu_item = (
                self.selected_pause_menu_item + direction
            ) % len(PAUSE_MENU_ITEMS)
        self._show_paused()

    def activate_pause_selection(self) -> None:
        if self.state != ApplianceState.PAUSED:
            return
        if self.pause_menu_mode == PAUSE_MODE_CHAPTERS:
            self._jump_to_chapter(self.selected_pause_chapter)
            return

        item_id = PAUSE_MENU_ITEMS[self.selected_pause_menu_item][0]
        if item_id == PAUSE_MENU_RESUME:
            self.toggle_play_pause()
        elif item_id == PAUSE_MENU_PREVIOUS:
            self.skip_previous()
        elif item_id == PAUSE_MENU_NEXT:
            self.skip_next()
        elif item_id == PAUSE_MENU_STOP:
            self._stop_playback()
        elif item_id == PAUSE_MENU_CHAPTERS:
            self.pause_menu_mode = PAUSE_MODE_CHAPTERS
            self.selected_pause_chapter = max(0, self.playback_index - 1)
            self.pause_chapter_detail_visible = False
            self._show_paused()
        elif item_id == PAUSE_MENU_EJECT:
            self.eject()

    def open_menu(self) -> None:
        if self.state not in {ApplianceState.IDLE, ApplianceState.PAUSED, ApplianceState.ERROR}:
            return
        self.previous_state = self.state
        self.state = ApplianceState.MENU
        self._show_home_menu()

    def close_menu(self) -> None:
        if self.state not in {
            ApplianceState.MENU,
            ApplianceState.TAPES,
            ApplianceState.SETTINGS,
            ApplianceState.VIDEO_FILTERS,
            ApplianceState.FILTER_VALUES,
        }:
            return
        if self.state == ApplianceState.FILTER_VALUES:
            self.state = ApplianceState.VIDEO_FILTERS
            self.display.show_video_filters(
                self._filter_category_titles() or ("No filters found",),
                self.selected_filter_category,
            )
            return
        if self.state in {ApplianceState.TAPES, ApplianceState.SETTINGS, ApplianceState.VIDEO_FILTERS}:
            self.state = ApplianceState.MENU
            self._show_home_menu()
            return
        self.state = self.previous_state
        if self.state == ApplianceState.PAUSED and self.current_tape is not None:
            self._show_paused()
        elif self.state == ApplianceState.ERROR:
            self._show_idle_home_menu()
        elif self.state == ApplianceState.IDLE:
            self._show_idle_home_menu()
        else:
            self.display.show_idle()

    def redraw_current_screen(self) -> None:
        """Restore the current UI after a temporary system-level prompt."""
        if self.state == ApplianceState.MENU:
            self._show_home_menu()
        elif self.state == ApplianceState.TAPES:
            self.display.show_tapes(self._tape_menu_rows(), self.selected_tape)
        elif self.state == ApplianceState.SETTINGS:
            self.display.show_settings(self.config, self.selected_setting)
        elif self.state == ApplianceState.VIDEO_FILTERS:
            self.display.show_video_filters(
                self._filter_category_titles(), self.selected_filter_category
            )
        elif self.state == ApplianceState.FILTER_VALUES:
            self.display.show_video_filter_values(
                self._selected_filter_values(), self.selected_filter_value
            )
        elif self.state == ApplianceState.PAUSED:
            self._show_paused()

    def toggle_commercials(self) -> None:
        if self.state != ApplianceState.SETTINGS:
            return
        self.config.commercials_enabled = not self.config.commercials_enabled
        self.config_store.save(self.config)
        self.display.show_settings(self.config, self.selected_setting)

    def toggle_opening_jingle(self) -> None:
        if self.state != ApplianceState.SETTINGS:
            return
        self.config.opening_jingle_enabled = not self.config.opening_jingle_enabled
        self.config_store.save(self.config)
        self.display.show_settings(self.config, self.selected_setting)

    def move_settings_selection(self, direction: int) -> None:
        if self.state != ApplianceState.SETTINGS:
            return
        self.selected_setting = (self.selected_setting + direction) % (SETTINGS_COUNT + 1)
        self.display.show_settings(self.config, self.selected_setting)

    def move_menu_selection(self, direction: int) -> None:
        if self.state == ApplianceState.MENU:
            if self.home_focused_column == HOME_RIGHT_COLUMN:
                rows = self._home_right_rows()
                if not rows:
                    self.home_focused_column = HOME_LEFT_COLUMN
                else:
                    self.selected_home_right_row = (
                        self.selected_home_right_row + direction
                    ) % len(rows)
            else:
                rows = self._home_left_items()
                if rows:
                    self.selected_home_left_row = (
                        self.selected_home_left_row + direction
                    ) % len(rows)
            self._show_home_menu()
        elif self.state == ApplianceState.TAPES:
            tapes = self._tape_menu_rows()
            if not tapes:
                self.display.show_tapes(("No playable tapes found",), 0)
                return
            self.selected_tape = (self.selected_tape + direction) % len(tapes)
            self.display.show_tapes(tapes, self.selected_tape)
        elif self.state == ApplianceState.SETTINGS:
            self.move_settings_selection(direction)
        elif self.state == ApplianceState.VIDEO_FILTERS:
            filter_categories = self._filter_category_titles()
            if not filter_categories:
                self.display.show_video_filters(("No filters found",), 0)
                return
            self.selected_filter_category = (
                self.selected_filter_category + direction
            ) % len(filter_categories)
            self.display.show_video_filters(filter_categories, self.selected_filter_category)
        elif self.state == ApplianceState.FILTER_VALUES:
            values = self._selected_filter_values()
            if not values:
                self.display.show_video_filter_values(("No values found",), 0)
                return
            self.selected_filter_value = (self.selected_filter_value + direction) % len(values)
            self.display.show_video_filter_values(values, self.selected_filter_value)

    def activate_menu_selection(self) -> None:
        if self.state == ApplianceState.MENU:
            self._activate_home_menu_selection()
        elif self.state == ApplianceState.TAPES:
            queue = self._queue_for_selected_tape()
            if self.selected_tape >= len(self.catalog.tape_menu_items()):
                self.close_menu()
                return
            if not queue:
                self._error("NO VIDEOS FOUND")
                return
            item = self.catalog.tape_menu_items()[self.selected_tape]
            self._start_queue(queue, item.title)
        elif self.state == ApplianceState.VIDEO_FILTERS:
            categories = self.catalog.filter_categories()
            if self.selected_filter_category >= len(categories):
                self.close_menu()
                return
            if not categories:
                self.display.show_video_filters(("No filters found",), 0)
                return
            self.selected_filter_category = min(
                self.selected_filter_category,
                len(categories) - 1,
            )
            self.selected_filter_value = 0
            self.state = ApplianceState.FILTER_VALUES
            self.display.show_video_filter_values(
                self._selected_filter_values() or ("No values found",),
                self.selected_filter_value,
            )
        elif self.state == ApplianceState.FILTER_VALUES:
            values = self._selected_filter_values()
            if self.selected_filter_value >= len(values) - 1:
                self.close_menu()
                return
            queue = self._queue_for_selected_filter_value()
            if not queue:
                self._error("NO VIDEOS FOUND")
                return
            self._start_queue(queue, self._selected_filter_title())
        elif self.state == ApplianceState.SETTINGS:
            if self.selected_setting >= SETTINGS_COUNT:
                self.close_menu()
                return
            if self.selected_setting == WIFI_SETUP_SETTING:
                self.open_wifi_setup()
                return
            if self.selected_setting == POWER_OFF_SETTING:
                self.power_off()
                return
            self.adjust_selected_setting(1)

    def adjust_selected_setting(self, direction: int) -> None:
        if self.state != ApplianceState.SETTINGS:
            return
        if self.selected_setting == WIFI_SETUP_SETTING:
            return
        if self.selected_setting == OPENING_JINGLE_SETTING:
            self.config.opening_jingle_enabled = not self.config.opening_jingle_enabled
        elif self.selected_setting == COMMERCIALS_SETTING:
            self.config.commercials_enabled = not self.config.commercials_enabled
        self.config_store.save(self.config)
        self.display.show_settings(self.config, self.selected_setting)

    def power_off(self) -> None:
        """Stop local work and ask the operating system for a clean shutdown."""
        self.video.stop()
        self.shutdown()
        self.display.show_status("POWERING OFF...\n\nWAIT FOR THE SCREEN TO GO DARK.")
        if self.power is None or not self.power.power_off():
            self.display.show_error(
                "UNABLE TO POWER OFF\n\nPLEASE TRY AGAIN."
            )

    def open_wifi_setup(self, *, return_state: ApplianceState = ApplianceState.SETTINGS) -> None:
        if self.state not in {ApplianceState.SETTINGS, ApplianceState.IDLE, ApplianceState.MENU, ApplianceState.ERROR}:
            return
        try:
            view = self.wifi_setup.start()
        except OSError as error:
            self._error(f"WI-FI SETUP FAILED: {error}")
            return
        self.wifi_setup_return_state = return_state
        self.wifi_setup_seen_network_change = False
        self.wifi_setup_connection_attempted = False
        self.state = ApplianceState.WIFI_SETUP
        self.display.show_wifi_setup(view)

    def close_wifi_setup(self) -> None:
        if self.state != ApplianceState.WIFI_SETUP:
            return
        self.wifi_setup.stop()
        self.pending_rfid_uid = None
        self.wifi_setup_seen_network_change = False
        self.wifi_setup_connection_attempted = False
        self._return_from_wifi_setup()

    def poll_background(self) -> None:
        """React to household Wi-Fi becoming available without interrupting playback."""
        status = self.wifi.status()
        connected_to_household_wifi = (
            status.connected and status.ssid != WIFI_SETUP_CONNECTION
        )
        if self.state == ApplianceState.WIFI_SETUP:
            setup_status = self.wifi_setup.status()
            if setup_status is not None and setup_status.detail == "Connecting...":
                self.wifi_setup_connection_attempted = True
            elif (
                self.wifi_setup_connection_attempted
                and setup_status is not None
                and not setup_status.connected
            ):
                self.wifi_setup.stop()
                self._error("WI-FI CONNECTION FAILED\n\nCHECK THE PASSWORD AND TRY AGAIN.")
                return
            if not connected_to_household_wifi:
                self.wifi_setup_seen_network_change = True
                return
            if not self.wifi_setup_seen_network_change:
                return
            self.wifi_setup.stop()
            self.state = self.wifi_setup_return_state
            self._queue_software_update_check()
            if self._install_pending_software_update():
                return
            if self.pending_rfid_uid is not None:
                self._refresh_pending_library()
            else:
                self._return_from_wifi_setup()
                self._refresh_connected_library()
            self.last_wifi_connected = True
            return

        if self.last_wifi_connected is False and connected_to_household_wifi:
            self._queue_software_update_check()
            if self._install_pending_software_update():
                return
            self._refresh_connected_library()
        self.last_wifi_connected = connected_to_household_wifi
        self._install_pending_software_update()

    def shutdown(self) -> None:
        self.wifi_setup.stop()

    def _request_library_refresh(self, uid: str) -> None:
        self.pending_rfid_uid = uid
        status = self.wifi.status()
        if status.connected and status.ssid != WIFI_SETUP_CONNECTION:
            self._refresh_pending_library()
            return
        self.open_wifi_setup(return_state=self.state)

    def _refresh_pending_library(self) -> None:
        if self.pending_rfid_uid is None:
            return
        uid = self.pending_rfid_uid
        self.display.show_status("CHECKING FOR TAPE UPDATES...")
        result = self.library_updater.refresh()
        if not result.succeeded:
            self.pending_rfid_uid = None
            self._error(f"UPDATE CHECK FAILED: {result.detail}")
            return

        self.catalog = self.catalog_loader()
        self.pending_rfid_uid = None
        tape_id = self.catalog.tape_id_for_rfid_uid(uid)
        if tape_id is not None and self.catalog.queue_for_tape(tape_id):
            self.insert_tape(tape_id)
            return
        self._error("TAPE NOT AVAILABLE\nCALL CUSTOMER SUPPORT")

    def _refresh_connected_library(self) -> None:
        """Refresh silently after ordinary Wi-Fi setup or a reconnection."""
        result = self.library_updater.refresh()
        if result.succeeded:
            self.catalog = self.catalog_loader()
            print(
                f"popbuster: library refresh complete; updated={result.updated}",
                flush=True,
            )
        else:
            print(
                f"popbuster: library refresh skipped: {result.detail}",
                flush=True,
            )

    def _queue_software_update_check(self) -> None:
        self.software_update_check_pending = True

    def _install_pending_software_update(self) -> bool:
        if not self.software_update_check_pending:
            return False
        if self.state in {ApplianceState.BOOTING, ApplianceState.BUMPER, ApplianceState.PLAYING, ApplianceState.PAUSED}:
            return False

        self.software_update_check_pending = False
        result = self.software_updater.refresh()
        if not result.succeeded:
            print(f"popbuster: software update skipped: {result.detail}", flush=True)
            return False
        if not result.updated:
            return False

        print(f"popbuster: software update installed ({result.detail})", flush=True)
        self.video.stop()
        self.display.show_status("SOFTWARE UPDATE INSTALLED...\n\nRESTARTING TV.")
        if self.power is not None and self.power.restart():
            return True
        self._error("UPDATE INSTALLED\n\nPLEASE RESTART TV.")
        return False

    def _return_from_wifi_setup(self) -> None:
        self.state = self.wifi_setup_return_state
        if self.state == ApplianceState.SETTINGS:
            self.display.show_settings(self.config, self.selected_setting)
        else:
            self._show_idle_home_menu()

    def eject(self) -> None:
        if self.state == ApplianceState.WIFI_SETUP:
            self.close_wifi_setup()
            return
        if self.state in {
            ApplianceState.MENU,
            ApplianceState.TAPES,
            ApplianceState.SETTINGS,
            ApplianceState.VIDEO_FILTERS,
            ApplianceState.FILTER_VALUES,
        }:
            self.close_menu()
            return
        if self.current_tape is not None:
            self.resume_store.save_ms(self.current_tape.id, self.video.position_ms())
        self.video.stop()
        self.current_tape = None
        self.playback_queue = []
        self.playback_history = []
        self._clear_playback_context()
        self._show_idle_home_menu()

    def playback_finished(self) -> None:
        if self.current_tape is not None:
            self.resume_store.clear(self.current_tape.id)
            self.playback_history.append(self.current_tape)
        if self.playback_queue:
            self.current_tape = self.playback_queue.pop(0)
            self.playback_index += 1
            self.video.load(self.current_tape.video_path)
            self.video.play()
            self.state = ApplianceState.PLAYING
            self.display.show_playing(self._playback_context(), resumed=False)
            return
        self.video.stop()
        self.current_tape = None
        self.playback_queue = []
        self._clear_playback_context()
        self._show_idle_home_menu()

    def skip_next(self) -> None:
        if self.state not in {ApplianceState.PLAYING, ApplianceState.PAUSED}:
            return
        was_paused = self.state == ApplianceState.PAUSED
        if self.current_tape is not None:
            self.resume_store.clear(self.current_tape.id)
            self.playback_history.append(self.current_tape)
        if not self.playback_queue:
            self.video.stop()
            self.current_tape = None
            self.playback_history = []
            self._clear_playback_context()
            self._show_idle_home_menu()
            return
        self.current_tape = self.playback_queue.pop(0)
        self.playback_index += 1
        self.video.load(self.current_tape.video_path)
        if was_paused:
            self.video.pause()
            self.state = ApplianceState.PAUSED
            self.pause_menu_mode = PAUSE_MODE_CONTROLS
            self.selected_pause_menu_item = 0
            self.selected_pause_chapter = max(0, self.playback_index - 1)
            self.pause_chapter_detail_visible = False
            self._show_paused()
        else:
            self.video.play()
            self.state = ApplianceState.PLAYING
            self.display.show_playing(self._playback_context(), resumed=False)

    def skip_previous(self) -> None:
        if (
            self.state not in {ApplianceState.PLAYING, ApplianceState.PAUSED}
            or self.current_tape is None
        ):
            return
        was_paused = self.state == ApplianceState.PAUSED
        if self.video.position_ms() > 3000 or not self.playback_history:
            self.video.seek_ms(0)
            if self.state == ApplianceState.PLAYING:
                self.video.play()
                self.display.show_playing(self._playback_context(), resumed=False)
            else:
                self._show_paused()
            return
        self.playback_queue.insert(0, self.current_tape)
        self.current_tape = self.playback_history.pop()
        self.playback_index = max(1, self.playback_index - 1)
        self.video.load(self.current_tape.video_path)
        if was_paused:
            self.video.pause()
            self.state = ApplianceState.PAUSED
            self.pause_menu_mode = PAUSE_MODE_CONTROLS
            self.selected_pause_menu_item = 0
            self.selected_pause_chapter = max(0, self.playback_index - 1)
            self.pause_chapter_detail_visible = False
            self._show_paused()
        else:
            self.video.play()
            self.state = ApplianceState.PLAYING
            self.display.show_playing(self._playback_context(), resumed=False)

    def scrub(self, direction: int) -> None:
        """Seek through the current clip without changing the playback queue."""
        if self.state not in {ApplianceState.PLAYING, ApplianceState.PAUSED}:
            return
        position = max(0, self.video.position_ms() + direction * SCRUB_STEP_MS)
        self.video.seek_ms(position)
        self.display.show_playback_feedback(direction, position, self.video.duration_ms())
        if self.state == ApplianceState.PLAYING:
            self.video.play()

    def _stop_playback(self) -> None:
        if self.current_tape is not None:
            self.resume_store.save_ms(self.current_tape.id, self.video.position_ms())
        self.video.stop()
        self.current_tape = None
        self.playback_queue = []
        self.playback_history = []
        self._clear_playback_context()
        self._show_idle_home_menu()

    def _jump_to_chapter(self, chapter_index: int) -> None:
        chapters = self._playback_chapters()
        if not chapters:
            return
        chapter_index = min(max(0, chapter_index), len(chapters) - 1)
        self.playback_history = chapters[:chapter_index]
        self.current_tape = chapters[chapter_index]
        self.playback_queue = chapters[chapter_index + 1 :]
        self.playback_index = chapter_index + 1
        self.playback_total = len(chapters)
        self.video.load(self.current_tape.video_path)
        self.video.play()
        self.state = ApplianceState.PLAYING
        self.pause_menu_mode = PAUSE_MODE_CONTROLS
        self.pause_chapter_detail_visible = False
        self.display.show_playing(self._playback_context(), resumed=False)

    def _playback_chapters(self) -> list[Tape]:
        chapters = [*self.playback_history]
        if self.current_tape is not None:
            chapters.append(self.current_tape)
        chapters.extend(self.playback_queue)
        return chapters

    def _playback_chapter_rows(self) -> tuple[str, ...]:
        return tuple(
            f"{index:02d}  {chapter.title}"
            for index, chapter in enumerate(self._playback_chapters(), start=1)
        )

    def _pause_menu_view(self) -> PauseMenuView:
        selected_menu_index = self.selected_pause_menu_item
        if self.pause_menu_mode == PAUSE_MODE_CHAPTERS:
            selected_menu_index = next(
                index
                for index, item in enumerate(PAUSE_MENU_ITEMS)
                if item[0] == PAUSE_MENU_CHAPTERS
            )
        return PauseMenuView(
            mode=self.pause_menu_mode,
            menu_rows=tuple(label for _, label in PAUSE_MENU_ITEMS),
            selected_menu_index=selected_menu_index,
            chapter_rows=self._playback_chapter_rows(),
            selected_chapter_index=self.selected_pause_chapter,
            chapter_detail_visible=self.pause_chapter_detail_visible,
            chapter_detail_rows=self._selected_chapter_detail_rows(),
        )

    def can_scrub(self) -> bool:
        return not (
            self.state == ApplianceState.PAUSED
            and self.pause_menu_mode == PAUSE_MODE_CHAPTERS
        )

    def _selected_chapter_detail_rows(self) -> tuple[str, ...]:
        chapters = self._playback_chapters()
        if not chapters:
            return ()
        chapter = chapters[min(max(0, self.selected_pause_chapter), len(chapters) - 1)]
        rows = [chapter.title]
        if chapter.year is not None:
            rows.append(f"Year: {chapter.year}")
        rows.extend(self._metadata_rows("People", chapter.people))
        rows.extend(self._metadata_rows("Places", chapter.locations))
        rows.extend(self._metadata_rows("Occasion", chapter.occasions))
        rows.extend(self._metadata_rows("Pets", chapter.pets))
        return tuple(rows)

    def _metadata_rows(self, label: str, values: tuple[str, ...]) -> list[str]:
        if not values:
            return []
        return [f"{label}: {', '.join(self._display_slug(value) for value in values)}"]

    def _display_slug(self, value: object) -> str:
        return str(value).replace("_", " ").title()

    def _error(self, message: str) -> None:
        self.state = ApplianceState.ERROR
        self.display.show_error(message)

    def _show_idle_home_menu(self) -> None:
        self.previous_state = ApplianceState.IDLE
        self.state = ApplianceState.MENU
        self._show_home_menu()

    def _show_home_menu(self) -> None:
        left_items = self._home_left_items()
        right_rows = self._home_right_rows()
        if left_items:
            self.selected_home_left_row = min(self.selected_home_left_row, len(left_items) - 1)
        else:
            self.selected_home_left_row = 0
        if right_rows:
            self.selected_home_right_row = min(self.selected_home_right_row, len(right_rows) - 1)
        else:
            self.selected_home_right_row = 0
            self.home_focused_column = HOME_LEFT_COLUMN

        self.display.show_home_menu(
            HomeMenuView(
                left_title="PopBuster",
                left_rows=tuple(str(item["label"]) for item in left_items),
                left_selected_index=self.selected_home_left_row,
                right_title=self._home_right_title(),
                right_rows=right_rows,
                right_image_paths=self._home_right_image_paths(),
                right_spine_labels=self._home_right_spine_labels(),
                right_selected_index=self.selected_home_right_row,
                focused_column=self.home_focused_column,
            )
        )

    def _activate_home_menu_selection(self) -> None:
        if self.home_focused_column == HOME_RIGHT_COLUMN:
            self._activate_home_result()
            return

        items = self._home_left_items()
        if not items:
            self.close_menu()
            return
        item = items[min(self.selected_home_left_row, len(items) - 1)]
        item_type = item["type"]
        if item_type == "settings":
            self.state = ApplianceState.SETTINGS
            self.display.show_settings(self.config, self.selected_setting)
        elif item_type == "category":
            category_id = str(item["category_id"])
            if self.home_category_modes.get(category_id) == HOME_CATEGORY_COLLAPSED:
                self.home_category_modes[category_id] = HOME_CATEGORY_PREVIEW
            else:
                self.home_category_modes[category_id] = HOME_CATEGORY_COLLAPSED
            self._show_home_menu()
        elif item_type == "more":
            self.home_category_modes[str(item["category_id"])] = HOME_CATEGORY_FULL
            self._show_home_menu()
        elif item_type == "value":
            self._toggle_home_filter(str(item["category_id"]), item["value_id"])
            self.selected_home_right_row = 0
            self._show_home_menu()

    def _activate_home_result(self) -> None:
        items = self._home_result_items()
        if not items:
            self.close_menu()
            return
        item = items[min(self.selected_home_right_row, len(items) - 1)]
        item_type = item["type"]
        if item_type == HOME_RESULT_CLEAR_FILTERS:
            self.active_home_filters = {}
            self.home_focused_column = HOME_LEFT_COLUMN
            self._show_home_menu()
            return
        if item_type == HOME_RESULT_PLAY_ALL:
            queue = self._home_matching_videos()
            title = self._active_filter_summary()
        else:
            tape_id = str(item["tape_id"])
            queue = self._queue_for_home_tape(tape_id)
            title = str(item["title"])
        if not queue:
            self._error("NO VIDEOS FOUND")
            return
        self._start_queue(queue, title)

    def _home_left_items(self) -> tuple[dict[str, object], ...]:
        items: list[dict[str, object]] = []
        categories = {category.id: category for category in self.catalog.filter_categories()}
        for category_id in HOME_FILTER_ORDER:
            category = categories.get(category_id)
            if category is None:
                continue
            mode = self.home_category_modes.get(category_id, HOME_CATEGORY_PREVIEW)
            expanded = mode != HOME_CATEGORY_COLLAPSED
            # marker = "v" if expanded else ">"
            items.append(
                {
                    "type": "category",
                    "category_id": category_id,
                    "label": f"{category.title}",
                }
            )
            if expanded:
                values = category.values
                if mode == HOME_CATEGORY_PREVIEW:
                    values = values[:HOME_CATEGORY_PREVIEW_COUNT]
                for value in values:
                    selected = value.id in self.active_home_filters.get(category_id, ())
                    checkbox = "[x]" if selected else "[ ]"
                    items.append(
                        {
                            "type": "value",
                            "category_id": category_id,
                            "value_id": value.id,
                            "label": f"  {checkbox} {value.title}",
                        }
                    )
                if mode == HOME_CATEGORY_PREVIEW and len(category.values) > HOME_CATEGORY_PREVIEW_COUNT:
                    remaining = len(category.values) - HOME_CATEGORY_PREVIEW_COUNT
                    items.append(
                        {
                            "type": "more",
                            "category_id": category_id,
                            "label": f"  + More ({remaining})",
                        }
                    )
        items.append({"type": "settings", "label": "Settings"})
        return tuple(items)

    def _home_right_title(self) -> str:
        if self.active_home_filters:
            if not self._home_matching_videos():
                return "No tapes found"
            return "Selection"
        return "Tapes"

    def _home_right_rows(self) -> tuple[str, ...]:
        return tuple(str(item["label"]) for item in self._home_result_items())

    def _home_result_items(self) -> tuple[dict[str, object], ...]:
        matching_videos = self._home_matching_videos()
        if not matching_videos:
            if self.active_home_filters:
                return ({"type": HOME_RESULT_CLEAR_FILTERS, "label": "Clear filters"},)
            return ()

        items: list[dict[str, object]] = [
            {
                "type": HOME_RESULT_PLAY_ALL,
                "label": f"Play all {len(matching_videos)} clips",
                "title": self._active_filter_summary(),
            }
        ]
        for tape_item in self.catalog.tape_menu_items():
            queue = self._queue_for_home_tape(tape_item.id)
            if not queue:
                continue
            items.append(
                {
                    "type": HOME_RESULT_TAPE,
                    "tape_id": tape_item.id,
                    "label": f"{tape_item.title} ({len(queue)})",
                    "title": tape_item.title,
                    "image_path": self._home_tape_image_path(tape_item.id),
                    "spine_label": tape_item.spine_label,
                }
            )
        return tuple(items)

    def _home_matching_videos(self) -> list[Tape]:
        if self.active_home_filters:
            return self.catalog.filter_videos(self.active_home_filters)
        return self.catalog.available()

    def _home_right_image_paths(self) -> tuple[str | None, ...]:
        return tuple(
            item.get("image_path") if isinstance(item.get("image_path"), str) else None
            for item in self._home_result_items()
        )

    def _home_right_spine_labels(self) -> tuple[str | None, ...]:
        return tuple(
            item.get("spine_label") if isinstance(item.get("spine_label"), str) else None
            for item in self._home_result_items()
        )

    def _queue_for_home_tape(self, tape_id: str) -> list[Tape]:
        queue = self.catalog.queue_for_tape(tape_id)
        if not self.active_home_filters:
            return queue
        matching_ids = {tape.id for tape in self._home_matching_videos()}
        return [tape for tape in queue if tape.id in matching_ids]

    def _home_tape_image_path(self, tape_id: str) -> str | None:
        path = TAPE_LABEL_IMAGE_DIR / f"{tape_id}.jpg"
        return path.as_uri() if path.exists() else None

    def _toggle_home_filter(self, category_id: str, value_id: object) -> None:
        current = tuple(self.active_home_filters.get(category_id, ()))
        if category_id in MULTI_SELECT_FILTERS:
            if value_id in current:
                updated = tuple(value for value in current if value != value_id)
            else:
                updated = (*current, value_id)
        else:
            updated = () if current == (value_id,) else (value_id,)

        if updated:
            self.active_home_filters[category_id] = updated
        else:
            self.active_home_filters.pop(category_id, None)

    def _active_filter_summary(self) -> str:
        if not self.active_home_filters:
            return "All videos"

        categories = {category.id: category for category in self.catalog.filter_categories()}
        parts: list[str] = []
        for category_id in HOME_FILTER_ORDER:
            selected_values = self.active_home_filters.get(category_id)
            category = categories.get(category_id)
            if not selected_values or category is None:
                continue
            titles = [
                value.title
                for value in category.values
                if value.id in selected_values
            ]
            if not titles:
                continue
            if category_id in MULTI_SELECT_FILTERS:
                parts.append(" + ".join(titles))
            else:
                parts.append(titles[0])
        return " / ".join(parts) or "Selected videos"

    def _filter_category_titles(self) -> tuple[str, ...]:
        return tuple(category.title for category in self.catalog.filter_categories()) + (BACK_ITEM,)

    def _main_menu_rows(self) -> tuple[str, ...]:
        return (*MENU_ITEMS, CLOSE_ITEM)

    def _tape_menu_rows(self) -> tuple[str, ...]:
        return tuple(
            item.title
            for item in self.catalog.tape_menu_items()
        ) + (BACK_ITEM,)

    def _queue_for_selected_tape(self) -> list[Tape]:
        items = self.catalog.tape_menu_items()
        if not items:
            return []
        self.selected_tape = min(self.selected_tape, len(items))
        if self.selected_tape >= len(items):
            return []
        item = items[self.selected_tape]
        return self.catalog.queue_for_tape(item.id)

    def _selected_filter_values(self) -> tuple[str, ...]:
        categories = self.catalog.filter_categories()
        if not categories:
            return (BACK_ITEM,)
        if self.selected_filter_category >= len(categories):
            return (BACK_ITEM,)
        category = categories[self.selected_filter_category]
        return tuple(f"{value.title} ({value.count})" for value in category.values) + (BACK_ITEM,)

    def _queue_for_selected_filter_value(self) -> list[Tape]:
        categories = self.catalog.filter_categories()
        if not categories:
            return []
        if self.selected_filter_category >= len(categories):
            return []
        category = categories[self.selected_filter_category]
        if not category.values:
            return []
        if self.selected_filter_value >= len(category.values):
            return []
        value = category.values[self.selected_filter_value]
        return self.catalog.filter_videos({category.id: (value.id,)})

    def _selected_filter_title(self) -> str:
        categories = self.catalog.filter_categories()
        if self.selected_filter_category >= len(categories):
            return "Video filters"
        category = categories[self.selected_filter_category]
        if self.selected_filter_value >= len(category.values):
            return category.title
        return f"{category.title}: {category.values[self.selected_filter_value].title}"

    def _start_queue(self, queue: list[Tape], title: str) -> None:
        self.current_tape = queue[0]
        self.playback_queue = queue[1:]
        self.playback_history = []
        self.playback_title = title
        self.playback_index = 1
        self.playback_total = len(queue)
        self.state = ApplianceState.BUMPER
        print(
            "popbuster: queued "
            f"{len(queue)} video(s); first={self.current_tape.id}",
            flush=True,
        )
        self.display.show_bumper()

    def _playback_context(self) -> PlaybackContext:
        if self.current_tape is None:
            raise RuntimeError("Playback context requested without a current tape")
        return PlaybackContext(
            tape=self.current_tape,
            queue_title=self.playback_title,
            item_index=self.playback_index,
            item_count=self.playback_total,
        )

    def _clear_playback_context(self) -> None:
        self.playback_title = ""
        self.playback_index = 0
        self.playback_total = 0
