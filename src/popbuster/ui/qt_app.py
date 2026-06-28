from __future__ import annotations

import argparse
from html import escape
import sys
import os
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtGui import QCursor, QFont, QFontDatabase, QKeyEvent, QKeySequence, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from popbuster.app import ApplianceState, PopbusterController
from popbuster.adapters.rc522 import RC522TapeReader, RC522Unavailable, rc522_available
from popbuster.catalog import TapeCatalog
from popbuster.config import AppConfig, ConfigStore
from popbuster.input import InputAction
from popbuster.ports import HomeMenuView, PlaybackContext
from popbuster.resume import ResumeStore


PROJECT_ROOT = Path(__file__).resolve().parents[3]
LIBRARY_DIR = PROJECT_ROOT / "assets" / "library"
FONT_PATH = PROJECT_ROOT / "assets" / "fonts" / "Modeseven-L3n5.ttf"
APP_START_VIDEO_PATH = PROJECT_ROOT / "assets" / "videos" / "app_start.mp4"
STARTUP_STATIC_IMAGE_PATH = (
    PROJECT_ROOT / "support" / "plymouth" / "popbuster" / "images" / "static" / "frame_001.png"
)
STATE_DIR = Path(os.environ.get("POPBUSTER_STATE_DIR", Path.home() / ".popbuster"))
RESUME_PATH = STATE_DIR / "resume_positions.json"
CONFIG_PATH = STATE_DIR / "config.json"
APP_FONT_FAMILY = "Menlo"
DSI_SIZE = (800, 480)
MENU_VISIBLE_ROWS = 8
HOME_VISIBLE_ROWS = 14
TRUE_ENV_VALUES = {"1", "true", "yes", "on"}


def format_position(position_ms: int) -> str:
    total_seconds = max(0, position_ms // 1000)
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"


def register_application_fonts() -> None:
    global APP_FONT_FAMILY

    if not FONT_PATH.exists():
        return

    font_id = QFontDatabase.addApplicationFont(str(FONT_PATH))
    if font_id < 0:
        return

    families = QFontDatabase.applicationFontFamilies(font_id)
    if families:
        APP_FONT_FAMILY = families[0]


def appliance_font(size: int, bold: bool = False) -> QFont:
    font = QFont(APP_FONT_FAMILY)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(size)
    font.setBold(bold)
    return font


def fullscreen_cursor() -> QCursor:
    # BlankCursor maps to wl_pointer_set_cursor(NULL) on Wayland — no surface to
    # upload, so there's no gap between pointer-enter and the cursor disappearing.
    return QCursor(Qt.CursorShape.BlankCursor)


class KeyWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.key_handler = None
        self.key_release_handler = None

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.key_handler is not None:
            self.key_handler(event)
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if self.key_release_handler is not None:
            self.key_release_handler(event)
            return
        super().keyReleaseEvent(event)


class OutputWindow(KeyWindow):
    def __init__(self, *, appliance_layout: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("Popbuster Output / TV")
        self.appliance_layout = appliance_layout
        self.resize(*DSI_SIZE if self.appliance_layout else (960, 540))
        self.message_padding = 18 if self.appliance_layout else 28

        self.stack = QStackedWidget()
        self.message = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setFont(appliance_font(20 if self.appliance_layout else 24))
        self.message.setStyleSheet(
            f"background: #000; color: #f7f7f7; padding: {self.message_padding}px;"
        )

        self.current_image: QPixmap | None = None
        self.image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background: #000;")

        self.stack.addWidget(self.message)
        self.stack.addWidget(self.image)
        self.setCentralWidget(self.stack)

        self.volume_overlay = QLabel(self.stack, alignment=Qt.AlignmentFlag.AlignCenter)
        self.volume_overlay.setFont(appliance_font(13))
        self.volume_overlay.setStyleSheet(
            "background: #000; color: #150df7; border: 1px solid #150df7; padding: 4px 10px;"
        )
        self.volume_overlay.setWordWrap(True)
        self.playback_overlay_expanded = False
        self.volume_overlay.hide()

    def show_message(self, text: str, blue: bool = False) -> None:
        color = "#150df7" if blue else "#f7f7f7"
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setFont(appliance_font(20 if self.appliance_layout else 24))
        self.message.setStyleSheet(
            f"background: #000; color: {color}; padding: {self.message_padding}px;"
        )
        self.message.setText(text)
        self.stack.setCurrentWidget(self.message)

    def show_home_menu(self, html: str) -> None:
        self.message.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.message.setFont(appliance_font(12 if self.appliance_layout else 14))
        self.message.setStyleSheet(
            f"background: #000; color: #f7f7f7; padding: {self.message_padding}px;"
        )
        self.message.setText(html)
        self.stack.setCurrentWidget(self.message)

    def show_video(self) -> None:
        self.stack.setCurrentWidget(self.image)
        self._raise_volume_overlay()

    def show_volume(self, percent: int) -> None:
        self.show_playback_overlay(f"VOLUME {percent}%")

    def show_playback_overlay(self, text: str, *, expanded: bool = False) -> None:
        self.playback_overlay_expanded = expanded
        self.volume_overlay.setText(text)
        self._position_volume_overlay()
        self.volume_overlay.show()
        self.volume_overlay.raise_()

    def hide_volume(self) -> None:
        self.volume_overlay.hide()

    def show_image(self, pixmap: QPixmap) -> None:
        self.current_image = pixmap
        self._refresh_image()
        self.stack.setCurrentWidget(self.image)
        self._raise_volume_overlay()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_image()
        self._position_volume_overlay()

    def _refresh_image(self) -> None:
        if self.current_image is None:
            return
        self.image.setPixmap(
            self.current_image.scaled(
                self.image.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _position_volume_overlay(self) -> None:
        if self.playback_overlay_expanded:
            width = min(360, max(240, self.stack.width() * 3 // 5))
            height = 112
        else:
            width = min(240, max(120, self.stack.width() // 3))
            height = 38
        self.volume_overlay.setGeometry(
            (self.stack.width() - width) // 2,
            max(12, self.stack.height() - height - 22),
            width,
            height,
        )

    def _raise_volume_overlay(self) -> None:
        if self.volume_overlay.isVisible():
            self.volume_overlay.raise_()


class InternalWindow(KeyWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Popbuster Internal Display")
        self.resize(480, 288)

        self.stack = QStackedWidget()
        self.logo = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.logo.setWordWrap(True)
        self.logo.setFont(appliance_font(18))
        self.logo.setStyleSheet("background: #000; color: #f7f7f7; padding: 20px;")

        self.current_image: QPixmap | None = None
        self.image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background: #000;")

        self.stack.addWidget(self.logo)
        self.stack.addWidget(self.image)

        root = QWidget()
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)
        root.setLayout(layout)
        self.setCentralWidget(root)

    def show_status(self, text: str, blue: bool = False) -> None:
        color = "#150df7" if blue else "#f7f7f7"
        self.logo.setStyleSheet(f"background: #000; color: {color}; padding: 20px;")
        self.logo.setText(text)
        self.stack.setCurrentWidget(self.logo)

    def show_video(self) -> None:
        self.stack.setCurrentWidget(self.image)

    def show_image(self, pixmap: QPixmap) -> None:
        self.current_image = pixmap
        self._refresh_image()
        self.stack.setCurrentWidget(self.image)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_image()

    def _refresh_image(self) -> None:
        if self.current_image is None:
            return
        self.image.setPixmap(
            self.current_image.scaled(
                self.image.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )


class QtDisplayVideoAdapter:
    def __init__(
        self,
        output: OutputWindow,
        internal: InternalWindow,
        mirror_enabled: bool,
    ) -> None:
        self.output = output
        self.internal = internal
        self.mirror_enabled = mirror_enabled
        self.player = QMediaPlayer()
        self.audio = QAudioOutput()
        self.video_sink = QVideoSink()
        self.volume_notice_timer = QTimer()
        self.volume_notice_timer.setSingleShot(True)
        self.volume_notice_timer.setInterval(1200)
        self.volume_notice_timer.timeout.connect(self._hide_volume_notice)
        self.paused_position_ms: int | None = None
        self.paused_duration_ms = 0
        self.paused_context: PlaybackContext | None = None
        self.audio.setVolume(1.0)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._video_frame_changed)

    def show_boot(self, message: str) -> None:
        self._clear_playback_feedback()
        self.output.show_message(message)
        self.internal.show_status(message)

    def show_idle(self) -> None:
        self._clear_playback_feedback()
        self.output.show_message("INSERT TAPE", blue=True)
        self.internal.show_status("INSERT TAPE", blue=True)

    def show_bumper(self) -> None:
        self._clear_playback_feedback()
        self.output.show_message("PHV\nPOPBUSTER HOME VIDEO", blue=True)
        self.internal.show_status("PHV\nPOPBUSTER HOME VIDEO", blue=True)

    def show_playing(self, context: PlaybackContext, resumed: bool) -> None:
        self._clear_playback_feedback()
        self.output.show_video()
        self.internal.show_video()
        self.output.show_playback_overlay(self._now_playing_text(context), expanded=True)
        self.volume_notice_timer.start()

    def show_paused(self, context: PlaybackContext) -> None:
        self.output.show_video()
        self.internal.show_video()
        self.paused_context = context
        self.paused_position_ms = self.player.position()
        self.paused_duration_ms = self.duration_ms()
        self._show_paused_overlay()

    def show_status(self, message: str) -> None:
        self._clear_playback_feedback()
        self.output.show_message(message)
        self.internal.show_status(message)

    def show_volume(self, percent: int) -> None:
        self.output.show_volume(percent)
        self.volume_notice_timer.start()

    def show_playback_feedback(
        self, direction: int, position_ms: int, duration_ms: int
    ) -> None:
        marker = ">>" if direction > 0 else "<<"
        if self.paused_position_ms is not None:
            self.paused_position_ms = position_ms
            self.paused_duration_ms = duration_ms
        self.output.show_playback_overlay(
            f"{marker}  {format_position(position_ms)} / {format_position(duration_ms)}"
        )
        self.volume_notice_timer.start()

    def show_error(self, message: str) -> None:
        self._clear_playback_feedback()
        self.output.show_message(message)
        self.internal.show_status(message)

    def show_home_menu(self, view: HomeMenuView) -> None:
        self._clear_playback_feedback()
        self.output.show_home_menu(self._home_menu_html(view))
        self.internal.show_status(self._home_menu_summary(view))

    def show_main_menu(self, items: tuple[str, ...], selected_index: int) -> None:
        self.show_status(
            self._selection_text(
                "Menu",
                items,
                selected_index,
            )
        )

    def show_settings(self, config: AppConfig, selected_index: int) -> None:
        commercials = "On" if config.commercials_enabled else "Off"
        opening_jingle = "On" if config.opening_jingle_enabled else "Off"
        rows = (
            f"{'>' if selected_index == 0 else ' '} Opening jingle   {opening_jingle}",
            f"{'>' if selected_index == 1 else ' '} Commercials      {commercials}",
            f"{'>' if selected_index == 2 else ' '} Back",
        )
        self.show_status("\n".join(("Settings", *rows)))

    def show_tapes(self, items: tuple[str, ...], selected_index: int) -> None:
        self.show_status(
            self._selection_text(
                "Tapes",
                items,
                selected_index,
            )
        )

    def show_video_filters(self, items: tuple[str, ...], selected_index: int) -> None:
        self.show_status(
            self._selection_text(
                "Video filters",
                items,
                selected_index,
            )
        )

    def show_video_filter_values(self, items: tuple[str, ...], selected_index: int) -> None:
        self.show_status(
            self._selection_text(
                "Select filter",
                items,
                selected_index,
            )
        )

    def _selection_text(
        self,
        title: str,
        items: tuple[str, ...],
        selected_index: int,
    ) -> str:
        if not items:
            return "\n".join((title, "No items found"))

        selected_index = min(max(0, selected_index), len(items) - 1)
        half_window = MENU_VISIBLE_ROWS // 2
        start = max(0, selected_index - half_window)
        end = min(len(items), start + MENU_VISIBLE_ROWS)
        start = max(0, end - MENU_VISIBLE_ROWS)

        rows = []
        if start > 0:
            rows.append("  ...")
        rows.extend(
            f"{'>' if index == selected_index else ' '} {item}"
            for index, item in enumerate(items[start:end], start=start)
        )
        if end < len(items):
            rows.append("  ...")

        return "\n".join((title, *rows))

    def _home_menu_text(self, view: HomeMenuView) -> str:
        left_rows = self._visible_menu_rows(
            view.left_rows,
            view.left_selected_index,
            focused=view.focused_column == "left",
        )
        right_rows = self._visible_menu_rows(
            view.right_rows,
            view.right_selected_index,
            focused=view.focused_column == "right",
        )
        width = 34
        row_count = max(len(left_rows), len(right_rows))
        rows = [
            f"{view.left_title:<{width}} {view.right_title}",
            f"{'-' * 12:<{width}} {'-' * 9}",
        ]
        for index in range(row_count):
            left = left_rows[index] if index < len(left_rows) else ""
            right = right_rows[index] if index < len(right_rows) else ""
            rows.append(f"{left:<{width}} {right}")
        return "\n".join(rows)

    def _home_menu_html(self, view: HomeMenuView) -> str:
        left_rows = self._visible_menu_rows(
            view.left_rows,
            view.left_selected_index,
            focused=view.focused_column == "left",
        )
        right_rows = self._visible_menu_rows(
            view.right_rows,
            view.right_selected_index,
            focused=view.focused_column == "right",
        )
        left_html = "".join(
            self._home_left_row_html(row)
            for row in left_rows
        )
        right_html = "".join(
            self._home_tape_label_html(row, self._image_for_visible_row(index, row, view))
            for index, row in enumerate(right_rows)
        )
        return f"""
        <html>
          <body style="background:#000; color:#f7f7f7;">
            <table width="100%" cellspacing="0" cellpadding="0">
              <tr>
                <td width="36%" valign="top" style="padding-right:18px;">
                  <div style="font-size:16pt; color:#150df7;">POPBUSTER</div>
                  <div style="font-size:9pt; color:#777; margin-bottom:10px;">HOME VIDEO</div>
                  {left_html}
                </td>
                <td width="64%" valign="top">
                  <div style="font-size:14pt; color:#150df7; margin-bottom:10px;">{escape(view.right_title).upper()}</div>
                  {right_html}
                </td>
              </tr>
            </table>
          </body>
        </html>
        """

    def _home_left_row_html(self, row: str) -> str:
        selected = row.startswith(">")
        label = row[1:].strip() if selected else row.strip()
        if label == "...":
            color = "#777"
            prefix = ""
        elif label.startswith("v ") or label.startswith("> "):
            color = "#150df7"
            prefix = ""
        elif label.startswith("+ More"):
            color = "#f7f7f7"
            prefix = ""
        elif label.startswith("[x]"):
            color = "#f7f7f7"
            prefix = ""
            label = "■ " + label[3:].strip()
        elif label.startswith("[ ]"):
            color = "#a8a8a8"
            prefix = ""
            label = "□ " + label[3:].strip()
        else:
            color = "#f7f7f7"
            prefix = ""
        background = "#153f8a" if selected else "#000"
        border = "1px solid #150df7" if selected else "1px solid #000"
        return (
            f'<div style="background:{background}; border:{border}; color:{color}; '
            f'padding:4px 8px; margin:2px 0;">{prefix}{escape(label)}</div>'
        )

    def _home_tape_label_html(self, row: str, image_path: str | None) -> str:
        selected = row.startswith(">")
        label = row[1:].strip() if selected else row.strip()
        if label == "...":
            return '<div style="color:#777; padding:4px 10px;">...</div>'
        background = "#000"
        color = "#f7f7f7"
        subtitle_color = "#777"
        accent = "#1f6dff" if selected else "#000"
        border = "#150df7" if selected else "#444"
        title_color = "#150df7" if selected else color
        title = escape(label)
        if image_path is not None:
            image = escape(image_path)
            return f"""
            <table width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:8px; background:#000;">
              <tr>
                <td width="7" style="background:{accent};"></td>
                <td style="background:#000; padding-left:7px;">
                  <img src="{image}" width="450" />
                </td>
              </tr>
            </table>
            """
        return f"""
        <table width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:8px; background:#000;">
          <tr>
            <td width="7" style="background:{accent};"></td>
            <td style="background:{background}; color:{color}; border:1px solid {border}; padding:11px 12px;">
              <div style="font-size:13pt; color:{title_color};">{title}</div>
            </td>
          </tr>
        </table>
        """

    def _image_for_visible_row(
        self,
        visible_index: int,
        row: str,
        view: HomeMenuView,
    ) -> str | None:
        label = row[1:].strip() if row.startswith(">") else row.strip()
        if label == "...":
            return None
        if visible_index < 0:
            return None
        start = self._visible_window_start(
            len(view.right_rows),
            view.right_selected_index,
        )
        if start > 0:
            visible_index -= 1
        source_index = start + visible_index
        if source_index < 0 or source_index >= len(view.right_image_paths):
            return None
        return view.right_image_paths[source_index]

    def _visible_window_start(self, total_rows: int, selected_index: int) -> int:
        if total_rows <= HOME_VISIBLE_ROWS:
            return 0
        half = HOME_VISIBLE_ROWS // 2
        return min(
            max(0, selected_index - half),
            max(0, total_rows - HOME_VISIBLE_ROWS),
        )

    def _home_menu_summary(self, view: HomeMenuView) -> str:
        rows = view.right_rows if view.focused_column == "right" else view.left_rows
        selected_index = (
            view.right_selected_index
            if view.focused_column == "right"
            else view.left_selected_index
        )
        if not rows:
            return "POPBUSTER"
        selected_index = min(max(0, selected_index), len(rows) - 1)
        return f"POPBUSTER\n{rows[selected_index]}"

    def _visible_menu_rows(
        self,
        items: tuple[str, ...],
        selected_index: int,
        *,
        focused: bool,
    ) -> list[str]:
        if not items:
            return ["  No items found"]

        selected_index = min(max(0, selected_index), len(items) - 1)
        visible_rows = HOME_VISIBLE_ROWS
        half_window = visible_rows // 2
        start = max(0, selected_index - half_window)
        end = min(len(items), start + visible_rows)
        start = max(0, end - visible_rows)

        rows: list[str] = []
        if start > 0:
            rows.append("  ...")
        rows.extend(
            f"{'>' if focused and index == selected_index else ' '} {item}"
            for index, item in enumerate(items[start:end], start=start)
        )
        if end < len(items):
            rows.append("  ...")
        return rows

    def load(self, path: Path) -> None:
        source = QUrl.fromLocalFile(str(path))
        self.player.setSource(source)

    def play(self) -> None:
        self.player.play()

    def pause(self) -> None:
        self.player.pause()

    def stop(self) -> None:
        self.player.stop()

    def seek_ms(self, position_ms: int) -> None:
        self.player.setPosition(position_ms)

    def position_ms(self) -> int:
        return self.player.position()

    def duration_ms(self) -> int:
        return self.player.duration()

    def set_volume(self, volume: float) -> None:
        self.audio.setVolume(min(1.0, max(0.0, volume)))

    def _hide_volume_notice(self) -> None:
        if self.paused_position_ms is None or self.paused_context is None:
            self.output.hide_volume()
            return
        self._show_paused_overlay()

    def _clear_playback_feedback(self) -> None:
        self.paused_position_ms = None
        self.paused_duration_ms = 0
        self.paused_context = None
        self.volume_notice_timer.stop()
        self.output.hide_volume()

    def _now_playing_text(self, context: PlaybackContext) -> str:
        return "\n".join(
            (
                "NOW PLAYING",
                context.tape.title,
                context.queue_title,
                f"{context.item_index} OF {context.item_count}",
            )
        )

    def _show_paused_overlay(self) -> None:
        if self.paused_context is None or self.paused_position_ms is None:
            return
        self.output.show_playback_overlay(
            "\n".join(
                (
                    "PAUSED",
                    self.paused_context.tape.title,
                    self.paused_context.queue_title,
                    (
                        f"{format_position(self.paused_position_ms)} / "
                        f"{format_position(self.paused_duration_ms)}"
                        f"    {self.paused_context.item_index} OF "
                        f"{self.paused_context.item_count}"
                    ),
                )
            ),
            expanded=True,
        )

    def _video_frame_changed(self, frame: QVideoFrame) -> None:
        image = frame.toImage()
        if image.isNull():
            return

        pixmap = QPixmap.fromImage(image)
        self.output.show_image(pixmap)
        if self.mirror_enabled:
            self.internal.show_image(pixmap)


class DesktopApp:
    def __init__(
        self,
        *,
        fullscreen: bool = False,
        single_display: bool = False,
        skip_startup: bool = False,
        open_menu: bool = False,
    ) -> None:
        self.qt = QApplication(sys.argv)
        register_application_fonts()
        self.fullscreen = fullscreen
        self.single_display = single_display
        self.skip_startup = skip_startup
        self.open_menu_on_start = open_menu
        self.blank_cursor = fullscreen_cursor()
        if self.fullscreen:
            self.qt.setOverrideCursor(self.blank_cursor)

        self.output = OutputWindow(appliance_layout=self.single_display)
        self.internal = InternalWindow()
        if self.fullscreen:
            self._hide_cursor()

        self.adapter = QtDisplayVideoAdapter(
            self.output,
            self.internal,
            mirror_enabled=not self.single_display,
        )
        self.playing_app_start_video = False
        self.controller = PopbusterController(
            catalog=load_catalog(),
            resume_store=ResumeStore(RESUME_PATH),
            config_store=ConfigStore(CONFIG_PATH),
            display=self.adapter,
            video=self.adapter,
        )

        self.boot_index = 0
        self.boot_timer = QTimer()
        self.boot_timer.setInterval(850)
        self.boot_timer.timeout.connect(self._boot_tick)

        self.bumper_timer = QTimer()
        self.bumper_timer.setSingleShot(True)
        self.bumper_timer.setInterval(1800)
        self.bumper_timer.timeout.connect(self.controller.bumper_finished)

        self.primary_hold_timer = QTimer()
        self.primary_hold_timer.setSingleShot(True)
        self.primary_hold_timer.setInterval(1200)
        self.primary_hold_timer.timeout.connect(self._handle_primary_hold)

        self.seek_direction: int | None = None
        self.seek_holding = False
        self.seek_hold_timer = QTimer()
        self.seek_hold_timer.setSingleShot(True)
        self.seek_hold_timer.setInterval(450)
        self.seek_hold_timer.timeout.connect(self._start_scrubbing)
        self.seek_repeat_timer = QTimer()
        self.seek_repeat_timer.setInterval(180)
        self.seek_repeat_timer.timeout.connect(self._scrub_once)

        self.rfid_reader: RC522TapeReader | None = None
        self.present_rfid_uid: str | None = None
        self.handled_rfid_uid: str | None = None
        self.rfid_timer = QTimer()
        self.rfid_timer.setInterval(250)
        self.rfid_timer.timeout.connect(self._poll_rfid)

        self.adapter.player.mediaStatusChanged.connect(self._media_status_changed)
        self.adapter.player.errorOccurred.connect(self._media_error)
        self.output.key_handler = self._handle_key
        self.output.key_release_handler = self._handle_key_release
        self.internal.key_handler = self._handle_key
        self.internal.key_release_handler = self._handle_key_release

    def run(self) -> int:
        if not self.skip_startup:
            self._show_startup_static()
        if self.fullscreen:
            self._hide_cursor()
            self.output.showFullScreen()
        else:
            self.output.show()

        if not self.single_display:
            self.internal.show()
        self._start_rfid_reader()
        if self.skip_startup:
            QTimer.singleShot(50, self._finish_startup_skip)
        else:
            QTimer.singleShot(250, self._start_app_intro)
        return self.qt.exec()

    def _show_startup_static(self) -> None:
        if not STARTUP_STATIC_IMAGE_PATH.exists():
            return
        pixmap = QPixmap(str(STARTUP_STATIC_IMAGE_PATH))
        if pixmap.isNull():
            return
        self.output.show_image(pixmap)
        self.internal.show_image(pixmap)

    def _hide_cursor(self) -> None:
        for window in (self.output, self.internal):
            window.setCursor(self.blank_cursor)
            for widget in window.findChildren(QWidget):
                widget.setCursor(self.blank_cursor)

    def _start_app_intro(self) -> None:
        if (
            not self.controller.config.opening_jingle_enabled
            or not APP_START_VIDEO_PATH.exists()
        ):
            self._start_boot_sequence()
            return

        self.playing_app_start_video = True
        self.output.show_video()
        self.internal.show_video()
        self.adapter.load(APP_START_VIDEO_PATH)
        self.adapter.play()

    def _finish_startup_skip(self) -> None:
        self.playing_app_start_video = False
        self.adapter.stop()
        self.boot_timer.stop()
        self.controller.state = ApplianceState.IDLE
        if self.open_menu_on_start:
            self.controller.open_menu()
        else:
            self.controller.display.show_idle()

    def _start_boot_sequence(self) -> None:
        self.playing_app_start_video = False
        self.adapter.stop()
        self._boot_tick()
        self.boot_timer.start()

    def _boot_tick(self) -> None:
        if self.controller.boot_message(self.boot_index):
            self.boot_index += 1
        else:
            self.boot_timer.stop()
            self.controller.open_menu()

    def _handle_key(self, event: QKeyEvent) -> None:
        if event.isAutoRepeat():
            return

        key = event.key()
        key_name = QKeySequence(key).toString() or str(key)
        print(
            f"popbuster: key press {key_name}; state={self.controller.state.name}",
            flush=True,
        )
        if key in (Qt.Key.Key_I, Qt.Key.Key_1):
            self.controller.insert_default_tape()
            if self.controller.current_tape is not None:
                self.bumper_timer.start()
        elif key in (Qt.Key.Key_M, Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.primary_hold_timer.start()
            self._dispatch_input(InputAction.PRIMARY)
        elif key == Qt.Key.Key_Up:
            self._dispatch_input(InputAction.UP)
        elif key == Qt.Key.Key_Down:
            self._dispatch_input(InputAction.DOWN)
        elif key == Qt.Key.Key_Left:
            self._handle_seek_press(-1, InputAction.LEFT)
        elif key == Qt.Key.Key_Right:
            self._handle_seek_press(1, InputAction.RIGHT)
        elif key in (Qt.Key.Key_E, Qt.Key.Key_Backspace, Qt.Key.Key_Escape):
            self._dispatch_input(InputAction.PRIMARY_HOLD)
        elif key == Qt.Key.Key_Q:
            self.controller.eject()
            self.qt.quit()

    def _handle_key_release(self, event: QKeyEvent) -> None:
        if event.isAutoRepeat():
            return

        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.primary_hold_timer.stop()
        elif event.key() == Qt.Key.Key_Left:
            self._handle_seek_release(-1, InputAction.LEFT)
        elif event.key() == Qt.Key.Key_Right:
            self._handle_seek_release(1, InputAction.RIGHT)

    def _handle_primary_hold(self) -> None:
        self._dispatch_input(InputAction.PRIMARY_HOLD)

    def _handle_seek_press(self, direction: int, tap_action: InputAction) -> None:
        if self.controller.state not in {ApplianceState.PLAYING, ApplianceState.PAUSED}:
            self._dispatch_input(tap_action)
            return
        self.seek_direction = direction
        self.seek_holding = False
        self.seek_hold_timer.start()

    def _handle_seek_release(self, direction: int, tap_action: InputAction) -> None:
        if self.seek_direction != direction:
            return
        self.seek_hold_timer.stop()
        self.seek_repeat_timer.stop()
        if not self.seek_holding:
            self._dispatch_input(tap_action)
        self.seek_direction = None
        self.seek_holding = False

    def _start_scrubbing(self) -> None:
        if self.seek_direction is None:
            return
        self.seek_holding = True
        self._scrub_once()
        self.seek_repeat_timer.start()

    def _scrub_once(self) -> None:
        if self.seek_direction is not None:
            self.controller.scrub(self.seek_direction)

    def _start_rfid_reader(self) -> None:
        if not rc522_available():
            return
        try:
            self.rfid_reader = RC522TapeReader()
        except (OSError, RC522Unavailable) as error:
            print(f"popbuster: RFID reader unavailable ({error})", flush=True)
            return
        print("popbuster: RFID reader ready", flush=True)
        self.rfid_timer.start()

    def _poll_rfid(self) -> None:
        if self.rfid_reader is None:
            return
        try:
            tag = self.rfid_reader.read_tag()
        except OSError as error:
            print(f"popbuster: RFID read failed ({error})", flush=True)
            self.rfid_timer.stop()
            self.rfid_reader.close()
            self.rfid_reader = None
            return

        if tag is None:
            self.present_rfid_uid = None
            self.handled_rfid_uid = None
            return

        if tag.uid != self.present_rfid_uid:
            self.present_rfid_uid = tag.uid
            print(f"popbuster: RFID tape presented (UID {tag.uid})", flush=True)

        if (
            tag.uid == self.handled_rfid_uid
            or self.controller.state not in {ApplianceState.IDLE, ApplianceState.ERROR}
        ):
            return

        self.handled_rfid_uid = tag.uid
        self.controller.insert_rfid_tag(tag.uid, tag.payload)
        if self.controller.state == ApplianceState.BUMPER:
            self.bumper_timer.start()

    def _dispatch_input(self, action: InputAction) -> None:
        self.controller.handle_input(action)
        if self.controller.state == ApplianceState.BUMPER:
            self.bumper_timer.start()

    def _media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if self.playing_app_start_video and status in {
            QMediaPlayer.MediaStatus.EndOfMedia,
            QMediaPlayer.MediaStatus.InvalidMedia,
        }:
            print(f"popbuster: app-start media finished ({status.name})")
            self._start_boot_sequence()
            return

        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.controller.playback_finished()

    def _media_error(self, error: QMediaPlayer.Error, message: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            print(f"popbuster: media error ({error.name}): {message}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Popbuster prototype.")
    parser.add_argument(
        "--fullscreen",
        action="store_true",
        help="Open the main output window fullscreen.",
    )
    parser.add_argument(
        "--single-display",
        action="store_true",
        help="Use one display window instead of the mirrored development pair.",
    )
    parser.add_argument(
        "--skip-startup",
        action="store_true",
        help="Skip startup static, app-start video, and boot messages.",
    )
    parser.add_argument(
        "--open-menu",
        action="store_true",
        help="Open the home menu immediately after startup.",
    )
    return parser.parse_args(argv)


def load_catalog() -> TapeCatalog:
    return TapeCatalog.from_library(LIBRARY_DIR)


def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    skip_startup = args.skip_startup or _env_enabled("POPBUSTER_SKIP_STARTUP")
    open_menu = args.open_menu or _env_enabled("POPBUSTER_OPEN_MENU")
    return DesktopApp(
        fullscreen=args.fullscreen,
        single_display=args.single_display,
        skip_startup=skip_startup,
        open_menu=open_menu,
    ).run()


def _env_enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in TRUE_ENV_VALUES
