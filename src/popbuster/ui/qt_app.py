from __future__ import annotations

import argparse
import sys
import os
from pathlib import Path
import subprocess

from PySide6.QtCore import QRect, QTime, QTimer, Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPixmap,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from popbuster.app import ApplianceState, HOME_LEFT_COLUMN, PopbusterController
from popbuster.adapters.gpio_buttons import (
    GPIOButtonEvent,
    GPIOButtonReader,
)
from popbuster.adapters.rc522 import RC522TapeReader, RC522Unavailable, rc522_available
from popbuster.catalog import TapeCatalog
from popbuster.config import AppConfig, ConfigStore
from popbuster.delivery import library_updater_for_source
from popbuster.input import InputAction
from popbuster.power import SystemPowerControl
from popbuster.ports import HomeMenuView, PauseMenuView, PlaybackContext, WifiSetupView
from popbuster.resume import ResumeStore
from popbuster.software_update import GithubSoftwareUpdater, NoopSoftwareUpdater
from popbuster.wifi import DemoWifi, NetworkManagerWifi
from popbuster.wifi_launcher import WifiSetupLauncher


PROJECT_ROOT = Path(__file__).resolve().parents[3]
LIBRARY_DIR = PROJECT_ROOT / "assets" / "library"
FONT_PATH = PROJECT_ROOT / "assets" / "fonts" / "Modeseven-L3n5.ttf"
SPINE_FONT_PATH = PROJECT_ROOT / "assets" / "fonts" / "SansPopenuck-Regular.otf"
APP_START_VIDEO_PATH = PROJECT_ROOT / "assets" / "videos" / "app_start.mp4"
DEFAULT_TAPE_SPINE_PATH = PROJECT_ROOT / "assets" / "images" / "default.png"
DEFAULT_TAPE_SPINE_SIZE = (960, 128)
DEFAULT_TAPE_SPINE_TEXT_AREA = QRect(336, 26, 476, 68)
DEFAULT_TAPE_SPINE_TEXT_COLOR = QColor("#24211C")
STARTUP_STATIC_IMAGE_PATH = (
    PROJECT_ROOT / "support" / "plymouth" / "popbuster" / "images" / "static" / "frame_001.png"
)
STATE_DIR = Path(os.environ.get("POPBUSTER_STATE_DIR", Path.home() / ".popbuster"))
RESUME_PATH = STATE_DIR / "resume_positions.json"
CONFIG_PATH = STATE_DIR / "config.json"
APP_FONT_FAMILY = "Menlo"
SPINE_FONT_FAMILY = APP_FONT_FAMILY
DSI_SIZE = (800, 480)
MENU_VISIBLE_ROWS = 8
TRUE_ENV_VALUES = {"1", "true", "yes", "on"}
BLACK = QColor("#000")
WHITE = QColor("#d8d8d0")
MUTED = QColor("#85857f")
DIM = QColor("#3a3a36")
BLUE = QColor("#1f4fc2")
HIGHLIGHT = QColor("#17346f")
WHITE_HEX = "#d8d8d0"
BLUE_HEX = "#1f4fc2"


def format_position(position_ms: int) -> str:
    total_seconds = max(0, position_ms // 1000)
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"


def register_application_fonts() -> None:
    global APP_FONT_FAMILY, SPINE_FONT_FAMILY

    app_font_family = _register_font(FONT_PATH)
    if app_font_family:
        APP_FONT_FAMILY = app_font_family

    spine_font_family = _register_font(SPINE_FONT_PATH)
    if spine_font_family:
        SPINE_FONT_FAMILY = spine_font_family


def _register_font(path: Path) -> str | None:
    if not path.exists():
        return None

    font_id = QFontDatabase.addApplicationFont(str(path))
    if font_id < 0:
        return None

    families = QFontDatabase.applicationFontFamilies(font_id)
    return families[0] if families else None


def appliance_font(size: int, bold: bool = False) -> QFont:
    font = QFont(APP_FONT_FAMILY)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(size)
    font.setBold(bold)
    return font


def spine_font(pixel_size: int) -> QFont:
    font = QFont(SPINE_FONT_FAMILY)
    font.setPixelSize(pixel_size)
    return font


def fullscreen_cursor() -> QCursor:
    # BlankCursor maps to wl_pointer_set_cursor(NULL) on Wayland — no surface to
    # upload, so there's no gap between pointer-enter and the cursor disappearing.
    return QCursor(Qt.CursorShape.BlankCursor)


def select_output_screen(application: QApplication):
    """Prefer a connected HDMI display; otherwise retain Qt's primary screen."""
    screens = application.screens()
    requested_name = os.environ.get("POPBUSTER_OUTPUT_SCREEN", "").strip()
    if requested_name:
        requested = requested_name.casefold()
        for screen in screens:
            if requested in screen.name().casefold():
                print(f"popbuster: using requested display {screen.name()}", flush=True)
                return screen
        print(f"popbuster: requested display not found: {requested_name}", flush=True)

    for screen in screens:
        if "hdmi" in screen.name().casefold():
            print(f"popbuster: preferring HDMI display {screen.name()}", flush=True)
            return screen
    return application.primaryScreen()


def is_hdmi_screen(screen) -> bool:
    return screen is not None and "hdmi" in screen.name().casefold()


def physical_hdmi_connected() -> bool:
    for status_path in Path("/sys/class/drm").glob("card*-HDMI-*/status"):
        try:
            if status_path.read_text(encoding="utf-8").strip() == "connected":
                return True
        except OSError:
            continue
    return False


def desktop_layout_scale(height: int) -> float:
    """Keep the desktop preview comfortable while making a 4K TV readable."""
    return max(0.9, min(2.4, height / 800))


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


class HomeMenuWidget(QWidget):
    def __init__(self, *, appliance_layout: bool = False) -> None:
        super().__init__()
        self.appliance_layout = appliance_layout
        self.view: HomeMenuView | None = None
        self.image_cache: dict[str, QPixmap] = {}
        self.setAutoFillBackground(False)
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(30_000)
        self.clock_timer.timeout.connect(self.update)
        self.clock_timer.start()

    def set_view(self, view: HomeMenuView) -> None:
        self.view = view
        self.update()

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), BLACK)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        if self.view is None:
            painter.setPen(WHITE)
            painter.setFont(appliance_font(18))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "POPBUSTER")
            return

        margin = self._scaled(18, 28)
        gutter = self._scaled(18, 28)
        content = self.rect().adjusted(margin, margin, -margin, -margin)
        header_height = self._scaled(34, 42)
        self._paint_header(painter, QRect(content.left(), content.top(), content.width(), header_height))
        columns = content.adjusted(0, header_height + self._scaled(10, 14), 0, 0)
        left_width = max(self._scaled(245, 320), int(content.width() * 0.34))
        right_width = columns.width() - left_width - gutter
        left_rect = QRect(columns.left(), columns.top(), left_width, columns.height())
        right_rect = QRect(
            left_rect.right() + gutter,
            columns.top(),
            right_width,
            columns.height(),
        )

        self._paint_left_column(painter, left_rect, self.view)
        self._paint_right_column(painter, right_rect, self.view)
        self._paint_scanlines(painter)

    def _paint_header(self, painter: QPainter, rect: QRect) -> None:
        painter.setFont(appliance_font(self._font_size(18, 23)))
        painter.setPen(BLUE)
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "POPBUSTER HOME VIDEO",
        )

        painter.setFont(appliance_font(self._font_size(10, 13)))
        painter.setPen(MUTED)
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            QTime.currentTime().toString("h:mm AP"),
        )

    def _paint_scanlines(self, painter: QPainter) -> None:
        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setPen(QColor(0, 0, 0, 34))
        step = self._scaled(3, 4)
        for y in range(0, self.height(), step):
            painter.drawLine(0, y, self.width(), y)
        painter.setPen(QColor(255, 255, 255, 8))
        for y in range(step // 2, self.height(), step * 2):
            painter.drawLine(0, y, self.width(), y)
        painter.restore()

    def _paint_left_column(self, painter: QPainter, rect: QRect, view: HomeMenuView) -> None:
        header_font = appliance_font(self._font_size(12, 15))
        row_font = appliance_font(self._font_size(11, 13))

        painter.setFont(header_font)
        painter.setPen(BLUE)
        painter.drawText(
            rect.left(),
            rect.top(),
            rect.width(),
            self._scaled(24, 30),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "FILTER BY",
        )

        rows = self._visible_rows(view.left_rows, view.left_selected_index, view.focused_column == "left")
        top = rect.top() + self._scaled(30, 38)
        available_height = max(1, rect.bottom() - top)
        row_height = max(self._scaled(18, 24), available_height // max(1, len(rows)))

        painter.setFont(row_font)
        for index, row in enumerate(rows):
            row_rect = QRect(rect.left(), top + index * row_height, rect.width(), row_height)
            self._paint_left_row(painter, row_rect, row)

    def _paint_left_row(self, painter: QPainter, rect: QRect, row: str) -> None:
        selected = row.startswith(">")
        label = row[1:].strip() if selected else row.strip()
        if selected:
            painter.fillRect(rect.adjusted(0, 1, 0, -1), HIGHLIGHT)

        if label == "...":
            color = MUTED
        elif label.startswith("v ") or label.startswith("> "):
            color = BLUE
        elif label.startswith("+ More"):
            color = WHITE
        elif label.startswith("[x]"):
            color = WHITE
            label = "■ " + label[3:].strip()
        elif label.startswith("[ ]"):
            color = QColor("#b8b8b8")
            label = "□ " + label[3:].strip()
        else:
            color = WHITE

        painter.setPen(color)
        painter.drawText(
            rect.adjusted(self._scaled(6, 8), 0, -self._scaled(4, 6), 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )

    def _paint_right_column(self, painter: QPainter, rect: QRect, view: HomeMenuView) -> None:
        title_font = appliance_font(self._font_size(14, 18))
        row_font = appliance_font(self._font_size(11, 14))
        small_font = appliance_font(self._font_size(7, 9))

        painter.setPen(BLUE)
        painter.setFont(title_font)
        painter.drawText(rect.left(), rect.top(), rect.width(), self._scaled(26, 34), 0, view.right_title.upper())

        visible_rows = self._right_visible_row_count()
        rows = self._visible_rows(
            view.right_rows,
            view.right_selected_index,
            view.focused_column == "right",
            visible_rows=visible_rows,
        )
        start = self._visible_window_start(
            len(view.right_rows),
            view.right_selected_index,
            visible_rows=visible_rows,
        )
        top = rect.top() + self._scaled(38, 46)
        gap = self._scaled(8, 10)
        available_height = max(1, rect.bottom() - top)
        row_height = max(1, (available_height - gap * max(0, len(rows) - 1)) // max(1, len(rows)))

        painter.setFont(row_font)
        source_offset = 0
        for visible_index, row in enumerate(rows):
            label = row[1:].strip() if row.startswith(">") else row.strip()
            row_rect = QRect(
                rect.left(),
                top + visible_index * (row_height + gap),
                rect.width(),
                row_height,
            )
            if label == "...":
                painter.setPen(MUTED)
                painter.drawText(row_rect, Qt.AlignmentFlag.AlignCenter, "...")
                continue

            source_index = start + source_offset
            source_offset += 1
            image_path = (
                view.right_image_paths[source_index]
                if 0 <= source_index < len(view.right_image_paths)
                else None
            )
            spine_label = (
                view.right_spine_labels[source_index]
                if 0 <= source_index < len(view.right_spine_labels)
                else None
            )
            if image_path:
                self._paint_tape_image_row(painter, row_rect, row, image_path)
            else:
                self._paint_tape_text_row(painter, row_rect, row, small_font, spine_label)

    def _paint_tape_image_row(
        self,
        painter: QPainter,
        rect: QRect,
        row: str,
        image_path: str,
    ) -> None:
        selected = row.startswith(">")
        accent_width = self._scaled(7, 9)
        image_rect = rect.adjusted(accent_width + self._scaled(7, 9), 0, 0, 0)
        painter.fillRect(QRect(rect.left(), rect.top(), accent_width, rect.height()), BLUE if selected else BLACK)
        painter.fillRect(image_rect, BLACK)

        pixmap = self._pixmap_for(image_path)
        if pixmap.isNull():
            self._paint_tape_text_row(
                painter,
                rect,
                row,
                appliance_font(self._font_size(7, 9)),
                None,
            )
            return

        scaled = pixmap.scaled(
            image_rect.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = image_rect.left()
        y = image_rect.top() + (image_rect.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)

    def _paint_tape_text_row(
        self,
        painter: QPainter,
        rect: QRect,
        row: str,
        small_font: QFont,
        spine_label: str | None,
    ) -> None:
        selected = row.startswith(">")
        label = row[1:].strip() if selected else row.strip()
        accent_width = self._scaled(7, 9)
        image_rect = rect.adjusted(accent_width + self._scaled(7, 9), 0, 0, 0)
        painter.fillRect(QRect(rect.left(), rect.top(), accent_width, rect.height()), BLUE if selected else BLACK)
        painter.fillRect(image_rect, BLACK)

        if spine_label is None:
            self._paint_missing_spine_card(painter, image_rect, label, selected, small_font)
            return

        pixmap = self._pixmap_for(DEFAULT_TAPE_SPINE_PATH.as_uri())
        if pixmap.isNull():
            self._paint_missing_spine_card(painter, image_rect, label, selected, small_font)
            return

        scaled = pixmap.scaled(
            image_rect.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = image_rect.left()
        y = image_rect.top() + (image_rect.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)

        source_width, source_height = DEFAULT_TAPE_SPINE_SIZE
        text_area = QRect(
            x + round(DEFAULT_TAPE_SPINE_TEXT_AREA.x() * scaled.width() / source_width),
            y + round(DEFAULT_TAPE_SPINE_TEXT_AREA.y() * scaled.height() / source_height),
            max(1, round(DEFAULT_TAPE_SPINE_TEXT_AREA.width() * scaled.width() / source_width)),
            max(1, round(DEFAULT_TAPE_SPINE_TEXT_AREA.height() * scaled.height() / source_height)),
        )
        self._paint_default_spine_label(painter, text_area, spine_label)

    def _paint_missing_spine_card(
        self,
        painter: QPainter,
        rect: QRect,
        label: str,
        selected: bool,
        small_font: QFont,
    ) -> None:
        painter.setPen(BLUE if selected else DIM)
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.setFont(appliance_font(self._font_size(12, 15)))
        painter.setPen(BLUE if selected else WHITE)
        painter.drawText(
            rect.adjusted(self._scaled(12, 16), 0, -self._scaled(10, 14), -self._scaled(16, 20)),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )
        painter.setFont(small_font)
        painter.setPen(MUTED)
        painter.drawText(
            rect.adjusted(self._scaled(12, 16), rect.height() - self._scaled(18, 24), 0, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            "POPBUSTER HOME VIDEO",
        )

    def _paint_default_spine_label(self, painter: QPainter, rect: QRect, label: str) -> None:
        font, lines = self._spine_label_font_and_lines(rect, label)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        line_heights = self._spine_line_heights(lines, metrics)
        line_gap = self._spine_line_gap(font)
        total_height = sum(line_heights) + line_gap * max(0, len(lines) - 1)
        top = rect.top() + max(0, (rect.height() - total_height) // 2)
        painter.setPen(DEFAULT_TAPE_SPINE_TEXT_COLOR)
        for line, line_height in zip(lines, line_heights, strict=True):
            bounds = metrics.tightBoundingRect(line)
            painter.drawText(rect.left(), top - bounds.top(), line)
            top += line_height + line_gap

    def _spine_label_font_and_lines(self, rect: QRect, label: str) -> tuple[QFont, list[str]]:
        for pixel_size in range(max(7, rect.height() * 2), 6, -1):
            font = spine_font(pixel_size)
            metrics = QFontMetrics(font)
            lines = self._wrapped_spine_label_lines(label, rect.width(), metrics)
            line_heights = self._spine_line_heights(lines, metrics)
            total_height = sum(line_heights) + self._spine_line_gap(font) * max(0, len(lines) - 1)
            if len(lines) <= 2 and total_height <= rect.height():
                return font, lines

        font = spine_font(7)
        return font, self._spine_label_lines(label, rect.width(), QFontMetrics(font))

    @staticmethod
    def _spine_label_lines(label: str, width: int, metrics: QFontMetrics) -> list[str]:
        lines = HomeMenuWidget._wrapped_spine_label_lines(label, width, metrics)
        if not lines:
            return [""]
        if len(lines) <= 2:
            return lines
        remaining = " ".join(lines[1:])
        return [lines[0], metrics.elidedText(remaining, Qt.TextElideMode.ElideRight, width)]

    @staticmethod
    def _wrapped_spine_label_lines(label: str, width: int, metrics: QFontMetrics) -> list[str]:
        lines: list[str] = []
        for source_line in label.splitlines() or [label]:
            words = source_line.split()
            if not words:
                continue
            line = words.pop(0)
            for word in words:
                candidate = f"{line} {word}"
                if metrics.horizontalAdvance(candidate) <= width:
                    line = candidate
                else:
                    lines.append(line)
                    line = word
            lines.append(line)
        return lines

    @staticmethod
    def _spine_line_heights(lines: list[str], metrics: QFontMetrics) -> list[int]:
        return [max(1, metrics.tightBoundingRect(line).height()) for line in lines]

    @staticmethod
    def _spine_line_gap(font: QFont) -> int:
        return max(1, round(font.pixelSize() * 0.1))

    def _pixmap_for(self, image_path: str) -> QPixmap:
        pixmap = self.image_cache.get(image_path)
        if pixmap is None:
            pixmap = QPixmap(QUrl(image_path).toLocalFile())
            self.image_cache[image_path] = pixmap
        return pixmap

    def _visible_rows(
        self,
        items: tuple[str, ...],
        selected_index: int,
        focused: bool,
        *,
        visible_rows: int | None = None,
    ) -> list[str]:
        if not items:
            return ["  No items found"]

        selected_index = min(max(0, selected_index), len(items) - 1)
        row_count = visible_rows or self._visible_row_count()
        start = self._visible_window_start(len(items), selected_index, visible_rows=row_count)
        end = min(len(items), start + row_count)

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

    def _visible_window_start(
        self,
        total_rows: int,
        selected_index: int,
        *,
        visible_rows: int | None = None,
    ) -> int:
        row_count = visible_rows or self._visible_row_count()
        if total_rows <= row_count:
            return 0
        half = row_count // 2
        return min(
            max(0, selected_index - half),
            max(0, total_rows - row_count),
        )

    def _right_visible_row_count(self) -> int:
        # Tape labels need enough height to be legible photographs, unlike the
        # denser text-only filter list beside them.
        return 4 if self.appliance_layout else self._visible_row_count()

    def _visible_row_count(self) -> int:
        height = max(1, self.height())
        if self.appliance_layout:
            return max(6, min(15, (height - 94) // 25))
        return max(8, min(18, (height - 122) // 31))

    def _font_size(self, appliance_size: int, desktop_size: int) -> int:
        if self.appliance_layout:
            return max(7, int(appliance_size * max(0.85, min(1.2, self.height() / DSI_SIZE[1]))))
        return max(8, int(desktop_size * desktop_layout_scale(self.height())))

    def _scaled(self, appliance_value: int, desktop_value: int) -> int:
        value = appliance_value if self.appliance_layout else desktop_value
        scale = (
            max(0.85, min(1.2, self.height() / DSI_SIZE[1]))
            if self.appliance_layout
            else desktop_layout_scale(self.height())
        )
        return max(1, int(value * scale))


class PauseMenuWidget(QWidget):
    def __init__(self, *, appliance_layout: bool = False) -> None:
        super().__init__()
        self.appliance_layout = appliance_layout
        self.context: PlaybackContext | None = None
        self.view: PauseMenuView | None = None
        self.position_ms = 0
        self.duration_ms = 0
        self.preview_frame: QPixmap | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(30_000)
        self.clock_timer.timeout.connect(self.update)
        self.clock_timer.start()

    def set_pause(
        self,
        context: PlaybackContext,
        view: PauseMenuView,
        position_ms: int,
        duration_ms: int,
        preview_frame: QPixmap | None = None,
    ) -> None:
        self.context = context
        self.view = view
        self.position_ms = position_ms
        self.duration_ms = duration_ms
        self.preview_frame = preview_frame
        self.update()

    def paintEvent(self, event) -> None:
        del event
        if self.context is None or self.view is None:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(self.rect(), BLACK)

        margin = self._scaled(18, 28)
        content = self.rect().adjusted(margin, margin, -margin, -margin)
        painter.setPen(QColor(216, 216, 208, 70))
        painter.drawRect(content.adjusted(0, 0, -1, -1))

        header_height = self._scaled(42, 54)
        header = QRect(content.left(), content.top(), content.width(), header_height)
        self._paint_header(painter, header)

        body = content.adjusted(
            self._scaled(14, 20),
            header_height + self._scaled(12, 18),
            -self._scaled(14, 20),
            -self._scaled(34, 42),
        )
        side_width = self._scaled(198, 248)
        gutter = self._scaled(10, 14)
        side = QRect(body.left(), body.top(), side_width, body.height())
        main = QRect(side.right() + gutter, body.top(), body.width() - side_width - gutter, body.height())

        self._paint_side_menu(painter, side)
        if self.view.mode == "chapters":
            self._paint_chapters(painter, main)
        else:
            self._paint_playback_panel(painter, main)

        self._paint_footer(painter, content.adjusted(self._scaled(14, 20), 0, -self._scaled(14, 20), 0))
        self._paint_scanlines(painter)

    def _paint_header(self, painter: QPainter, rect: QRect) -> None:
        if self.context is None:
            return
        inset_x = self._scaled(6, 9)
        inset_y = self._scaled(8, 12)
        status_width = self._scaled(150, 220)
        text_rect = QRect(
            rect.left() + inset_x,
            rect.top() + inset_y,
            max(1, rect.width() - status_width - self._scaled(12, 18) - inset_x),
            max(1, rect.height() - inset_y),
        )

        title_size = self._font_size(14, 19)
        title = self.context.tape.title
        min_title_size = self._font_size(10, 14)
        while title_size > min_title_size:
            painter.setFont(appliance_font(title_size))
            if painter.fontMetrics().horizontalAdvance(title) <= text_rect.width():
                break
            title_size -= 1
        painter.setFont(appliance_font(title_size))
        painter.setPen(BLUE)
        title_rect = QRect(
            text_rect.left(),
            text_rect.top(),
            text_rect.width(),
            self._scaled(20, 27),
        )
        title = painter.fontMetrics().elidedText(
            title,
            Qt.TextElideMode.ElideRight,
            title_rect.width(),
        )
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            title,
        )

        painter.setFont(appliance_font(self._font_size(9, 12)))
        painter.setPen(BLUE)
        subtitle_rect = QRect(
            text_rect.left(),
            title_rect.bottom() + self._scaled(2, 3),
            text_rect.width(),
            self._scaled(16, 21),
        )
        subtitle = painter.fontMetrics().elidedText(
            self.context.queue_title,
            Qt.TextElideMode.ElideRight,
            subtitle_rect.width(),
        )
        painter.drawText(
            subtitle_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            subtitle,
        )

        painter.setPen(MUTED)
        status_inset = self._scaled(10, 18)
        painter.drawText(
            rect.adjusted(status_inset, 0, -status_inset, 0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"PAUSED    {QTime.currentTime().toString('h:mm AP')}",
        )

    def _paint_side_menu(self, painter: QPainter, rect: QRect) -> None:
        if self.view is None:
            return
        painter.fillRect(rect, QColor(0, 0, 0, 168))
        painter.setPen(QColor(216, 216, 208, 54))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        row_height = self._scaled(27, 36)
        top = rect.top() + self._scaled(12, 18)
        painter.setFont(appliance_font(self._font_size(10, 13)))
        for index, label in enumerate(self.view.menu_rows):
            row_rect = QRect(
                rect.left() + self._scaled(9, 12),
                top + index * row_height,
                rect.width() - self._scaled(18, 24),
                row_height,
            )
            if index == self.view.selected_menu_index:
                painter.fillRect(row_rect.adjusted(0, 3, 0, -3), HIGHLIGHT)
                painter.setPen(WHITE)
            else:
                painter.setPen(MUTED if index in {4, 5} else QColor("#b8b8b0"))
            painter.drawText(
                row_rect.adjusted(self._scaled(8, 10), 0, 0, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label,
            )
            if index in {3, 5}:
                y = row_rect.bottom() + self._scaled(4, 7)
                painter.setPen(QColor(216, 216, 208, 34))
                painter.drawLine(row_rect.left(), y, row_rect.right(), y)

    def _paint_playback_panel(self, painter: QPainter, rect: QRect) -> None:
        if self.context is None:
            return
        painter.setPen(QColor(216, 216, 208, 68))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        scrub_height = self._scaled(46, 58)
        scrub_rect = QRect(rect.left(), rect.bottom() - scrub_height, rect.width(), scrub_height)
        preview_rect = QRect(
            rect.left(),
            rect.top(),
            rect.width(),
            max(1, rect.height() - scrub_height),
        )
        painter.fillRect(preview_rect.adjusted(1, 1, -1, -1), BLACK)
        if self.preview_frame is not None and not self.preview_frame.isNull():
            scaled = self.preview_frame.scaled(
                preview_rect.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = preview_rect.left() + (preview_rect.width() - scaled.width()) // 2
            y = preview_rect.top() + (preview_rect.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            painter.fillRect(preview_rect.adjusted(1, 1, -1, -1), QColor(0, 0, 0, 84))

        painter.fillRect(scrub_rect, QColor(0, 0, 0, 170))
        painter.setPen(QColor(216, 216, 208, 46))
        painter.drawLine(scrub_rect.left(), scrub_rect.top(), scrub_rect.right(), scrub_rect.top())

        painter.setFont(appliance_font(self._font_size(8, 11)))
        painter.setPen(MUTED)
        scrub_text_inset = self._scaled(18, 28)
        painter.drawText(
            scrub_rect.adjusted(scrub_text_inset, 0, -scrub_text_inset, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"STEREO / {format_position(self.position_ms)} / {format_position(self.duration_ms)}",
        )
        painter.drawText(
            scrub_rect.adjusted(scrub_text_inset, 0, -scrub_text_inset, 0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"CLIP {self.context.item_index} OF {self.context.item_count}",
        )

    def _paint_chapters(self, painter: QPainter, rect: QRect) -> None:
        if self.view is None:
            return
        painter.fillRect(rect, QColor(0, 0, 0, 154))
        painter.setPen(QColor(216, 216, 208, 68))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        detail_rect: QRect | None = None
        list_rect = rect
        if self.view.chapter_detail_visible:
            gutter = self._scaled(10, 14)
            detail_width = max(self._scaled(190, 270), int(rect.width() * 0.34))
            list_rect = QRect(
                rect.left(),
                rect.top(),
                max(1, rect.width() - detail_width - gutter),
                rect.height(),
            )
            detail_rect = QRect(
                list_rect.right() + gutter,
                rect.top(),
                detail_width,
                rect.height(),
            )

        painter.setFont(appliance_font(self._font_size(10, 13)))
        painter.setPen(BLUE)
        painter.drawText(
            list_rect.adjusted(self._scaled(14, 18), self._scaled(8, 12), 0, 0),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
            f"CHAPTERS ({len(self.view.chapter_rows)})",
        )

        row_height = self._scaled(24, 31)
        header_gap = self._scaled(31, 42)
        bottom_gap = self._scaled(2, 4)
        visible_count = max(
            5,
            (list_rect.height() - header_gap - bottom_gap) // row_height,
        )
        rows = self._visible_chapter_rows(
            self.view.chapter_rows,
            self.view.selected_chapter_index,
            visible_count,
        )
        top = list_rect.top() + header_gap
        painter.setFont(appliance_font(self._font_size(9, 12)))
        painter.save()
        painter.setClipRect(
            list_rect.adjusted(0, self._scaled(24, 32), 0, -bottom_gap)
        )
        for visible_index, (source_index, row) in enumerate(rows):
            row_rect = QRect(
                list_rect.left() + self._scaled(12, 16),
                top + visible_index * row_height,
                list_rect.width() - self._scaled(24, 32),
                row_height,
            )
            if source_index is None:
                painter.setPen(MUTED)
                painter.drawText(row_rect, Qt.AlignmentFlag.AlignCenter, "...")
                continue
            if source_index == self.view.selected_chapter_index:
                painter.fillRect(row_rect.adjusted(0, 2, 0, -2), HIGHLIGHT)
                painter.setPen(WHITE)
            else:
                painter.setPen(QColor("#b8b8b0"))
            chapter_label = painter.fontMetrics().elidedText(
                row,
                Qt.TextElideMode.ElideRight,
                row_rect.adjusted(self._scaled(8, 10), 0, -self._scaled(8, 10), 0).width(),
            )
            painter.drawText(
                row_rect.adjusted(self._scaled(8, 10), 0, -self._scaled(8, 10), 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                chapter_label,
            )
        painter.restore()
        if detail_rect is not None:
            self._paint_chapter_detail(painter, detail_rect)

    def _paint_chapter_detail(self, painter: QPainter, rect: QRect) -> None:
        if self.view is None:
            return
        painter.fillRect(rect, QColor(0, 0, 0, 186))
        painter.setPen(QColor(216, 216, 208, 58))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        painter.setFont(appliance_font(self._font_size(10, 13)))
        painter.setPen(BLUE)
        painter.drawText(
            rect.adjusted(self._scaled(12, 16), self._scaled(8, 12), -self._scaled(12, 16), 0),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
            "CHAPTER INFO",
        )

        painter.setFont(appliance_font(self._font_size(8, 11)))
        top = rect.top() + self._scaled(38, 52)
        row_gap = self._scaled(8, 12)
        text_width = rect.width() - self._scaled(24, 32)
        bottom = rect.bottom() - self._scaled(10, 14)
        for index, row in enumerate(self.view.chapter_detail_rows):
            if top > bottom:
                break
            row_rect = QRect(
                rect.left() + self._scaled(12, 16),
                top,
                text_width,
                max(1, bottom - top),
            )
            painter.setPen(WHITE if index == 0 else QColor("#b8b8b0"))
            measured = painter.boundingRect(
                row_rect,
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                row,
            )
            painter.drawText(
                row_rect,
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                row,
            )
            top += max(self._scaled(18, 24), measured.height()) + row_gap

    def _paint_footer(self, painter: QPainter, rect: QRect) -> None:
        footer = QRect(rect.left(), rect.bottom() - self._scaled(28, 34), rect.width(), self._scaled(28, 34))
        painter.setFont(appliance_font(self._font_size(8, 11)))
        painter.setPen(MUTED)
        painter.drawText(
            footer,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._footer_text(),
        )

    def _footer_text(self) -> str:
        if self.view is not None and self.view.mode == "chapters":
            return "▲▼ SELECT    ▶ JUMP    ◀ BACK    ▶ INFO"
        return "▲▼ SELECT    ▶ PLAY/JUMP    ◀▶ PREV/NEXT    HOLD ◀▶ SCRUB"

    def _paint_scanlines(self, painter: QPainter) -> None:
        painter.save()
        painter.setPen(QColor(0, 0, 0, 42))
        step = self._scaled(3, 4)
        for y in range(0, self.height(), step):
            painter.drawLine(0, y, self.width(), y)
        painter.restore()

    def _visible_chapter_rows(
        self,
        items: tuple[str, ...],
        selected_index: int,
        visible_count: int,
    ) -> list[tuple[int | None, str]]:
        if not items:
            return [(None, "No chapters found")]
        selected_index = min(max(0, selected_index), len(items) - 1)
        reserve_before = 1 if selected_index > 0 else 0
        reserve_after = 1 if selected_index < len(items) - 1 else 0
        window_count = max(1, visible_count - reserve_before - reserve_after)
        start = self._visible_window_start(len(items), selected_index, window_count)
        end = min(len(items), start + window_count)
        rows: list[tuple[int | None, str]] = []
        if start > 0:
            rows.append((None, "..."))
        rows.extend((index, items[index]) for index in range(start, end))
        if end < len(items):
            rows.append((None, "..."))
        return rows

    def _visible_window_start(self, total_rows: int, selected_index: int, visible_count: int) -> int:
        if total_rows <= visible_count:
            return 0
        half = visible_count // 2
        return min(max(0, selected_index - half), max(0, total_rows - visible_count))

    def _font_size(self, appliance_size: int, desktop_size: int) -> int:
        if self.appliance_layout:
            return max(7, int(appliance_size * max(0.85, min(1.2, self.height() / DSI_SIZE[1]))))
        return max(8, int(desktop_size * desktop_layout_scale(self.height())))

    def _scaled(self, appliance_value: int, desktop_value: int) -> int:
        value = appliance_value if self.appliance_layout else desktop_value
        scale = (
            max(0.85, min(1.2, self.height() / DSI_SIZE[1]))
            if self.appliance_layout
            else desktop_layout_scale(self.height())
        )
        return max(1, int(value * scale))


class OutputWindow(KeyWindow):
    def __init__(self, *, appliance_layout: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("PopBuster Output / TV")
        self.appliance_layout = appliance_layout
        self.resize(*DSI_SIZE if self.appliance_layout else (960, 540))
        self.message_padding = 0

        self.stack = QStackedWidget()
        self.message = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setFont(appliance_font(20 if self.appliance_layout else 24))
        self.message.setStyleSheet(
            f"background: #000; color: {WHITE_HEX}; padding: {self.message_padding}px;"
        )
        self.home_menu = HomeMenuWidget(appliance_layout=self.appliance_layout)

        self.current_image: QPixmap | None = None
        self.image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background: #000;")
        self.pause_menu = PauseMenuWidget(appliance_layout=self.appliance_layout)
        self.pause_menu.setParent(self.stack)
        self.pause_menu.hide()

        self.stack.addWidget(self.message)
        self.stack.addWidget(self.home_menu)
        self.stack.addWidget(self.image)
        self.setCentralWidget(self.stack)

        self.volume_overlay = QLabel(self.stack, alignment=Qt.AlignmentFlag.AlignCenter)
        self.volume_overlay.setFont(appliance_font(13))
        self.volume_overlay.setStyleSheet(
            f"background: #000; color: {BLUE_HEX}; border: 1px solid {BLUE_HEX}; padding: 4px 10px;"
        )
        self.volume_overlay.setWordWrap(True)
        self.playback_overlay_expanded = False
        self.volume_overlay.hide()
        self._apply_layout_metrics()

    def show_message(self, text: str, blue: bool = False) -> None:
        self.hide_pause_menu()
        self._apply_layout_metrics()
        color = BLUE_HEX if blue else WHITE_HEX
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setStyleSheet(
            f"background: #000; color: {color}; padding: {self.message_padding}px;"
        )
        self.message.setText(text)
        self.stack.setCurrentWidget(self.message)

    def show_home_menu(self, view: HomeMenuView) -> None:
        self.hide_pause_menu()
        self.home_menu.set_view(view)
        self.stack.setCurrentWidget(self.home_menu)

    def show_video(self) -> None:
        self.stack.setCurrentWidget(self.image)
        self.hide_pause_menu()
        self._raise_volume_overlay()

    def show_pause_menu(
        self,
        context: PlaybackContext,
        view: PauseMenuView,
        position_ms: int,
        duration_ms: int,
    ) -> None:
        self.stack.setCurrentWidget(self.image)
        self.pause_menu.setGeometry(self.stack.rect())
        self.pause_menu.set_pause(context, view, position_ms, duration_ms, self.current_image)
        self.pause_menu.show()
        self.pause_menu.raise_()
        self._raise_volume_overlay()

    def hide_pause_menu(self) -> None:
        self.pause_menu.hide()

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
        if self.pause_menu.isVisible():
            self.pause_menu.preview_frame = pixmap
            self.pause_menu.update()
        self._refresh_image()
        self.stack.setCurrentWidget(self.image)
        if self.pause_menu.isVisible():
            self.pause_menu.raise_()
        self._raise_volume_overlay()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_layout_metrics()
        self._refresh_image()
        self.pause_menu.setGeometry(self.stack.rect())
        self._position_volume_overlay()

    def _apply_layout_metrics(self) -> None:
        if self.appliance_layout:
            scale = max(0.85, min(1.2, self.height() / DSI_SIZE[1]))
            message_size = 20
            padding = 18
            overlay_size = 13
        else:
            scale = desktop_layout_scale(self.height())
            message_size = 24
            padding = 28
            overlay_size = 13
        self.message_padding = max(1, int(padding * scale))
        self.message.setFont(appliance_font(max(8, int(message_size * scale))))
        self.volume_overlay.setFont(appliance_font(max(8, int(overlay_size * scale))))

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
        scale = (
            max(0.85, min(1.2, self.height() / DSI_SIZE[1]))
            if self.appliance_layout
            else desktop_layout_scale(self.height())
        )
        if self.playback_overlay_expanded:
            width = min(int(360 * scale), max(int(240 * scale), self.stack.width() * 3 // 5))
            height = int(112 * scale)
        else:
            width = min(int(240 * scale), max(int(120 * scale), self.stack.width() // 3))
            height = int(38 * scale)
        self.volume_overlay.setGeometry(
            (self.stack.width() - width) // 2,
            max(int(12 * scale), self.stack.height() - height - int(22 * scale)),
            width,
            height,
        )

    def _raise_volume_overlay(self) -> None:
        if self.volume_overlay.isVisible():
            self.volume_overlay.raise_()


class InternalWindow(KeyWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PopBuster Internal Display")
        self.resize(480, 288)

        self.stack = QStackedWidget()
        self.logo = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.logo.setWordWrap(True)
        self.logo.setFont(appliance_font(18))
        self.logo.setStyleSheet(f"background: #000; color: {WHITE_HEX}; padding: 20px;")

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
        color = BLUE_HEX if blue else WHITE_HEX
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
        self.playback_info_timer = QTimer()
        self.playback_info_timer.setSingleShot(True)
        self.playback_info_timer.setInterval(4000)
        self.playback_info_timer.timeout.connect(self._hide_volume_notice)
        self.paused_position_ms: int | None = None
        self.paused_duration_ms = 0
        self.paused_context: PlaybackContext | None = None
        self.paused_view: PauseMenuView | None = None
        self.audio.setVolume(1.0)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._video_frame_changed)

    def use_default_audio_output(self) -> None:
        """Rebind after PipeWire's default sink changes on HDMI hot-plug."""
        device = QMediaDevices.defaultAudioOutput()
        if not device.isNull():
            self.audio.setDevice(device)

    def show_boot(self, message: str) -> None:
        self._clear_playback_feedback()
        self.output.show_message(message)
        self.internal.show_status(message)

    def show_idle(self) -> None:
        self._clear_playback_feedback()
        self.output.show_message("POPBUSTER", blue=True)
        self.internal.show_status("POPBUSTER", blue=True)

    def show_bumper(self) -> None:
        self._clear_playback_feedback()
        self.output.show_message("PHV\nPOPBUSTER HOME VIDEO", blue=True)
        self.internal.show_status("PHV\nPOPBUSTER HOME VIDEO", blue=True)

    def show_playing(self, context: PlaybackContext, resumed: bool) -> None:
        self._clear_playback_feedback()
        self.output.show_video()
        self.internal.show_video()
        self.output.show_playback_overlay(self._now_playing_text(context), expanded=True)
        self.playback_info_timer.start()

    def show_paused(self, context: PlaybackContext, view: PauseMenuView) -> None:
        self.output.show_video()
        self.internal.show_video()
        self.paused_context = context
        self.paused_view = view
        self.paused_position_ms = self.player.position()
        self.paused_duration_ms = self.duration_ms()
        self._show_paused_overlay(view)

    def show_status(self, message: str) -> None:
        self._clear_playback_feedback()
        self.output.show_message(message)
        self.internal.show_status(message)

    def show_volume(self, percent: int) -> None:
        self.playback_info_timer.stop()
        self.output.show_volume(percent)
        self.volume_notice_timer.start()

    def show_playback_feedback(
        self, direction: int, position_ms: int, duration_ms: int
    ) -> None:
        self.playback_info_timer.stop()
        marker = ">>" if direction > 0 else "<<"
        if self.paused_position_ms is not None:
            self.paused_position_ms = position_ms
            self.paused_duration_ms = duration_ms
            if self.paused_context is not None and self.paused_view is not None:
                self.output.show_pause_menu(
                    self.paused_context,
                    self.paused_view,
                    self.paused_position_ms,
                    self.paused_duration_ms,
                )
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
        self.output.show_home_menu(view)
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
            f"{'>' if selected_index == 0 else ' '} Power off",
            f"{'>' if selected_index == 1 else ' '} Wi-Fi setup",
            f"{'>' if selected_index == 2 else ' '} Opening jingle   {opening_jingle}",
            f"{'>' if selected_index == 3 else ' '} Commercials      {commercials}",
            f"{'>' if selected_index == 4 else ' '} Back",
        )
        self.show_status("\n".join(("Settings", *rows)))

    def show_wifi_setup(self, view: WifiSetupView) -> None:
        self.show_status(
            "\n".join(
                (
                    "WI-FI SETUP",
                    "",
                    "On your phone, join:",
                    view.ssid,
                    "",
                    "Password:",
                    view.password,
                    "",
                    "Then open:",
                    view.url.removeprefix("http://"),
                    "",
                    "Select or Left to close",
                )
            )
        )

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
        self.output.hide_volume()

    def _clear_playback_feedback(self) -> None:
        self.paused_position_ms = None
        self.paused_duration_ms = 0
        self.paused_context = None
        self.paused_view = None
        self.volume_notice_timer.stop()
        self.playback_info_timer.stop()
        self.output.hide_volume()
        self.output.hide_pause_menu()

    def _now_playing_text(self, context: PlaybackContext) -> str:
        return "\n".join(
            (
                "NOW PLAYING",
                context.tape.title,
                context.queue_title,
                f"{context.item_index} OF {context.item_count}",
            )
        )

    def _show_paused_overlay(self, view: PauseMenuView) -> None:
        if self.paused_context is None or self.paused_position_ms is None:
            return
        self.output.show_pause_menu(
            self.paused_context,
            view,
            self.paused_position_ms,
            self.paused_duration_ms,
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
        self.output_screen = select_output_screen(self.qt)
        if self.fullscreen:
            self.qt.setOverrideCursor(self.blank_cursor)

        self.output = OutputWindow(appliance_layout=self.single_display)
        if self.output_screen is not None:
            self.output.setScreen(self.output_screen)
        self.internal = InternalWindow()
        self.qt.screenAdded.connect(self._screen_topology_changed)
        self.qt.screenRemoved.connect(self._screen_topology_changed)
        self.media_devices = QMediaDevices()
        self.media_devices.audioOutputsChanged.connect(self._audio_outputs_changed)
        self.hdmi_connected = physical_hdmi_connected()
        self.hdmi_restart_prompt = False
        self.hdmi_prompt_was_playing = False
        self.hdmi_prompt_dismissed = False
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
            wifi_setup=WifiSetupLauncher(PROJECT_ROOT),
            wifi=DemoWifi() if sys.platform == "darwin" else NetworkManagerWifi(),
            library_updater=library_updater_for_source(PROJECT_ROOT),
            software_updater=(
                GithubSoftwareUpdater(PROJECT_ROOT)
                if sys.platform.startswith("linux")
                else NoopSoftwareUpdater()
            ),
            catalog_loader=load_catalog,
            power=SystemPowerControl(enabled=sys.platform.startswith("linux")),
        )
        self.qt.aboutToQuit.connect(self.controller.shutdown)
        self.qt.aboutToQuit.connect(self._close_gpio_buttons)

        self.background_timer = QTimer()
        self.background_timer.setInterval(1_000)
        self.background_timer.timeout.connect(self.controller.poll_background)
        self.background_timer.start()

        self.hdmi_timer = QTimer()
        self.hdmi_timer.setInterval(1_000)
        self.hdmi_timer.timeout.connect(self._poll_hdmi_connection)
        self.hdmi_timer.start()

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

        self.vertical_navigation_action: InputAction | None = None
        self.vertical_navigation_hold_timer = QTimer()
        self.vertical_navigation_hold_timer.setSingleShot(True)
        self.vertical_navigation_hold_timer.setInterval(400)
        self.vertical_navigation_hold_timer.timeout.connect(self._start_vertical_navigation_repeat)
        self.vertical_navigation_repeat_timer = QTimer()
        self.vertical_navigation_repeat_timer.setInterval(115)
        self.vertical_navigation_repeat_timer.timeout.connect(self._repeat_vertical_navigation)

        self.rfid_reader: RC522TapeReader | None = None
        self.present_rfid_uid: str | None = None
        self.handled_rfid_uid: str | None = None
        self.rfid_timer = QTimer()
        self.rfid_timer.setInterval(250)
        self.rfid_timer.timeout.connect(self._poll_rfid)

        self.gpio_buttons: GPIOButtonReader | None = None
        self.gpio_button_timer = QTimer()
        self.gpio_button_timer.setInterval(20)
        self.gpio_button_timer.timeout.connect(self._poll_gpio_buttons)

        self.adapter.player.mediaStatusChanged.connect(self._media_status_changed)
        self.adapter.player.errorOccurred.connect(self._media_error)
        self.output.key_handler = self._handle_key
        self.output.key_release_handler = self._handle_key_release
        self.internal.key_handler = self._handle_key
        self.internal.key_release_handler = self._handle_key_release

    def run(self) -> int:
        if not self.skip_startup:
            self._show_startup_static()
        self._show_output_window()

        if not self.single_display:
            self.internal.show()
        self._start_rfid_reader()
        self._start_gpio_buttons()
        if self.skip_startup:
            QTimer.singleShot(50, self._finish_startup_skip)
        else:
            QTimer.singleShot(250, self._start_app_intro)
        QTimer.singleShot(0, self._refresh_output_routing)
        # PipeWire may create the MAX98357A sink after the first event-loop
        # turn. Retry after its devices settle so the selected sink reaches
        # Popbuster's intended full system level instead of PipeWire's 40%.
        QTimer.singleShot(1_000, self._refresh_output_routing)
        QTimer.singleShot(3_000, self._refresh_output_routing)
        return self.qt.exec()

    def _show_startup_static(self) -> None:
        if not STARTUP_STATIC_IMAGE_PATH.exists():
            return
        pixmap = QPixmap(str(STARTUP_STATIC_IMAGE_PATH))
        if pixmap.isNull():
            return
        self.output.show_image(pixmap)
        self.internal.show_image(pixmap)

    def _screen_topology_changed(self, _screen) -> None:
        if self._offer_hdmi_restart_if_needed():
            return
        # A reconnected TV initially reports its native mode and PipeWire may
        # register its audio sink after the screen itself. Reapply the HDMI
        # mode, then retry output/audio routing while both settle.
        QTimer.singleShot(250, self._configure_external_display)
        QTimer.singleShot(1_000, self._refresh_output_routing)
        QTimer.singleShot(2_000, self._refresh_output_routing)

    def _poll_hdmi_connection(self) -> None:
        connected = physical_hdmi_connected()
        if not connected:
            if self.hdmi_restart_prompt:
                self._dismiss_hdmi_restart_prompt()
            self.hdmi_prompt_dismissed = False
        if connected and not self.hdmi_connected:
            self._offer_hdmi_restart_if_needed()
        self.hdmi_connected = connected

    def _offer_hdmi_restart_if_needed(self, *, force: bool = False) -> bool:
        if (
            (not force and not physical_hdmi_connected())
            or self.hdmi_restart_prompt
            or self.hdmi_prompt_dismissed
            or is_hdmi_screen(self.output_screen)
            or self.controller.state
            not in {
                ApplianceState.PLAYING,
                ApplianceState.PAUSED,
                ApplianceState.MENU,
                ApplianceState.TAPES,
                ApplianceState.SETTINGS,
                ApplianceState.VIDEO_FILTERS,
                ApplianceState.FILTER_VALUES,
            }
        ):
            return False

        self.hdmi_restart_prompt = True
        self.hdmi_prompt_dismissed = True
        self.hdmi_prompt_was_playing = self.controller.state == ApplianceState.PLAYING
        if self.hdmi_prompt_was_playing:
            self.controller.toggle_play_pause()
        self._show_hdmi_restart_prompt()
        return True

    def _show_hdmi_restart_prompt(self) -> None:
        # Labwc may move a fullscreen window to a newly active HDMI output.
        # Keep this confirmation on the current appliance display until the
        # user explicitly chooses to restart into the external TV mode.
        self._show_output_window()
        message = "\n".join(
            (
                "HDMI CONNECTED",
                "",
                "RESTART TV TO PLAY THROUGH HDMI?",
                "",
                "▲  RESTART TV",
                "▼  CANCEL",
            )
        )
        self.output.show_message(message, blue=True)
        self.internal.show_status(message, blue=True)

    def _dismiss_hdmi_restart_prompt(self) -> None:
        self.hdmi_restart_prompt = False
        if self.hdmi_prompt_was_playing:
            self.controller.toggle_play_pause()
        else:
            self.controller.redraw_current_screen()

    def _restart_for_hdmi(self) -> None:
        power = self.controller.power
        if power is None or not power.restart():
            self.hdmi_restart_prompt = False
            self.output.show_message("UNABLE TO RESTART\n\nPLEASE TRY AGAIN.")
            return
        self.controller.shutdown()
        self.output.show_message("RESTARTING TV...\n\nWAIT FOR THE SCREEN TO GO DARK.", blue=True)

    def _audio_outputs_changed(self) -> None:
        # HDMI audio can appear or disappear without Wayland replacing the
        # corresponding screen object, so react to PipeWire's device event too.
        QTimer.singleShot(500, self._refresh_output_routing)

    def _configure_external_display(self) -> None:
        display_selector = PROJECT_ROOT / "scripts" / "select-popbuster-display"
        if not display_selector.is_file() or not os.access(display_selector, os.X_OK):
            return
        try:
            subprocess.run(
                [str(display_selector)],
                check=False,
                timeout=2,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def _show_output_window(self) -> None:
        """Map the native window before asking Wayland to fullscreen it on a screen."""
        if self.output_screen is not None:
            self.output.setScreen(self.output_screen)
        if not self.fullscreen:
            self.output.show()
            return

        self._hide_cursor()
        self.output.show()
        window = self.output.windowHandle()
        if window is not None and self.output_screen is not None:
            window.setScreen(self.output_screen)
        self.output.showFullScreen()

    def _refresh_output_routing(self) -> None:
        if self.hdmi_restart_prompt or self._offer_hdmi_restart_if_needed():
            return
        output_screen = select_output_screen(self.qt)
        if output_screen is not self.output_screen:
            self.output_screen = output_screen
            if output_screen is not None:
                print(f"popbuster: moving output to {output_screen.name()}", flush=True)
                self._show_output_window()

        audio_selector = PROJECT_ROOT / "scripts" / "select-popbuster-audio"
        if audio_selector.is_file() and os.access(audio_selector, os.X_OK):
            environment = os.environ.copy()
            environment["POPBUSTER_AUDIO_OUTPUT"] = (
                "hdmi" if is_hdmi_screen(output_screen) else "internal"
            )
            try:
                subprocess.run(
                    [str(audio_selector)],
                    check=False,
                    timeout=2,
                    env=environment,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass
        QTimer.singleShot(250, self.adapter.use_default_audio_output)
        QTimer.singleShot(1_000, self.adapter.use_default_audio_output)
        QTimer.singleShot(2_000, self.adapter.use_default_audio_output)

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
        # Some Qt/FFmpeg combinations do not emit EndOfMedia for this short
        # startup clip. Never leave the appliance on its black video surface.
        QTimer.singleShot(8_000, self._finish_stalled_app_intro)

    def _finish_stalled_app_intro(self) -> None:
        if not self.playing_app_start_video:
            return
        print("popbuster: app-start fallback finished", flush=True)
        self._start_boot_sequence()

    def _finish_startup_skip(self) -> None:
        self.playing_app_start_video = False
        self.adapter.stop()
        self.boot_timer.stop()
        self.controller.state = ApplianceState.IDLE
        self.controller.open_menu()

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
        elif key == Qt.Key.Key_H:
            self._offer_hdmi_restart_if_needed(force=True)
        elif key in (Qt.Key.Key_M, Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.primary_hold_timer.start()
            self._dispatch_input(InputAction.PRIMARY)
        elif key == Qt.Key.Key_Up:
            self._handle_vertical_navigation_press(InputAction.UP)
        elif key == Qt.Key.Key_Down:
            self._handle_vertical_navigation_press(InputAction.DOWN)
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
        elif event.key() == Qt.Key.Key_Up:
            self._handle_vertical_navigation_release(InputAction.UP)
        elif event.key() == Qt.Key.Key_Down:
            self._handle_vertical_navigation_release(InputAction.DOWN)
        elif event.key() == Qt.Key.Key_Left:
            self._handle_seek_release(-1, InputAction.LEFT)
        elif event.key() == Qt.Key.Key_Right:
            self._handle_seek_release(1, InputAction.RIGHT)

    def _handle_primary_hold(self) -> None:
        self._dispatch_input(InputAction.PRIMARY_HOLD)

    def _handle_seek_press(self, direction: int, tap_action: InputAction) -> None:
        if self.hdmi_restart_prompt:
            self._dispatch_input(tap_action)
            return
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
        if not self.controller.can_scrub():
            return
        self._scrub_once()
        self.seek_repeat_timer.start()

    def _scrub_once(self) -> None:
        if self.seek_direction is not None and self.controller.can_scrub():
            self.controller.scrub(self.seek_direction)

    def _handle_vertical_navigation_press(self, action: InputAction) -> None:
        self._dispatch_input(action)
        if self._can_repeat_vertical_navigation():
            self.vertical_navigation_action = action
            self.vertical_navigation_hold_timer.start()

    def _handle_vertical_navigation_release(self, action: InputAction) -> None:
        if self.vertical_navigation_action != action:
            return
        self._stop_vertical_navigation_repeat()

    def _start_vertical_navigation_repeat(self) -> None:
        if not self._can_repeat_vertical_navigation():
            self._stop_vertical_navigation_repeat()
            return
        self._repeat_vertical_navigation()
        self.vertical_navigation_repeat_timer.start()

    def _repeat_vertical_navigation(self) -> None:
        action = self.vertical_navigation_action
        if action is None or not self._can_repeat_vertical_navigation():
            self._stop_vertical_navigation_repeat()
            return
        self._dispatch_input(action)

    def _stop_vertical_navigation_repeat(self) -> None:
        self.vertical_navigation_action = None
        self.vertical_navigation_hold_timer.stop()
        self.vertical_navigation_repeat_timer.stop()

    def _can_repeat_vertical_navigation(self) -> bool:
        return (
            not self.hdmi_restart_prompt
            and self.controller.state == ApplianceState.MENU
            and self.controller.home_focused_column == HOME_LEFT_COLUMN
        )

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

    def _start_gpio_buttons(self) -> None:
        try:
            self.gpio_buttons = GPIOButtonReader()
        except Exception as error:
            print(f"popbuster: GPIO buttons unavailable ({error})", flush=True)
            return
        print("popbuster: GPIO buttons ready", flush=True)
        self.gpio_button_timer.start()

    def _close_gpio_buttons(self) -> None:
        self.gpio_button_timer.stop()
        if self.gpio_buttons is not None:
            self.gpio_buttons.close()
            self.gpio_buttons = None

    def _poll_gpio_buttons(self) -> None:
        if self.gpio_buttons is None:
            return
        try:
            events = self.gpio_buttons.poll()
        except Exception as error:
            print(f"popbuster: GPIO button read failed ({error})", flush=True)
            self._close_gpio_buttons()
            return
        for event in events:
            self._handle_gpio_button(event)

    def _handle_gpio_button(self, event: GPIOButtonEvent) -> None:
        action = event.action
        print(
            f"popbuster: GPIO button {action.name.lower()} "
            f"{'pressed' if event.pressed else 'released'}",
            flush=True,
        )
        if action == InputAction.PRIMARY:
            if event.pressed:
                self.primary_hold_timer.start()
                self._dispatch_input(InputAction.PRIMARY)
            else:
                self.primary_hold_timer.stop()
            return
        if action == InputAction.LEFT:
            if event.pressed:
                self._handle_seek_press(-1, InputAction.LEFT)
            else:
                self._handle_seek_release(-1, InputAction.LEFT)
            return
        if action == InputAction.RIGHT:
            if event.pressed:
                self._handle_seek_press(1, InputAction.RIGHT)
            else:
                self._handle_seek_release(1, InputAction.RIGHT)
            return
        if action in {InputAction.UP, InputAction.DOWN}:
            if event.pressed:
                self._handle_vertical_navigation_press(action)
            else:
                self._handle_vertical_navigation_release(action)
            return
        if event.pressed:
            self._dispatch_input(action)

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
            or self.controller.state not in {
                ApplianceState.IDLE,
                ApplianceState.ERROR,
                ApplianceState.MENU,
            }
        ):
            return

        self.handled_rfid_uid = tag.uid
        self.controller.insert_rfid_tag(tag.uid)
        if self.controller.state == ApplianceState.BUMPER:
            self.bumper_timer.start()

    def _dispatch_input(self, action: InputAction) -> None:
        if self.hdmi_restart_prompt:
            self._handle_hdmi_restart_input(action)
            return
        self.controller.handle_input(action)
        if self.controller.state == ApplianceState.BUMPER:
            self.bumper_timer.start()

    def _handle_hdmi_restart_input(self, action: InputAction) -> None:
        if action == InputAction.UP:
            self._restart_for_hdmi()
        elif action in {InputAction.DOWN, InputAction.LEFT, InputAction.MENU, InputAction.PRIMARY_HOLD}:
            self._dismiss_hdmi_restart_prompt()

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
