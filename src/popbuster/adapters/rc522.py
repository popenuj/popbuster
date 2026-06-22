"""RC522 reader adapter for UID-based Popbuster tapes.

Every supported tag provides a UID. MIFARE Classic fobs can additionally carry
a legacy test payload in block 4, but normal appliance operation needs no tag
writes or tag-family-specific memory access.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import site


COMMAND_REG = 0x01
COM_I_EN_REG = 0x02
COM_IRQ_REG = 0x04
DIV_IRQ_REG = 0x05
ERROR_REG = 0x06
FIFO_DATA_REG = 0x09
FIFO_LEVEL_REG = 0x0A
CONTROL_REG = 0x0C
BIT_FRAMING_REG = 0x0D
STATUS2_REG = 0x08
TX_CONTROL_REG = 0x14
TX_ASK_REG = 0x15
CRC_RESULT_REG_H = 0x21
CRC_RESULT_REG_L = 0x22
T_MODE_REG = 0x2A
T_PRESCALER_REG = 0x2B
T_RELOAD_REG_H = 0x2C
T_RELOAD_REG_L = 0x2D
VERSION_REG = 0x37

PCD_IDLE = 0x00
PCD_AUTHENT = 0x0E
PCD_CALC_CRC = 0x03
PCD_TRANSCEIVE = 0x0C
PCD_SOFT_RESET = 0x0F
PICC_REQA = 0x26
PICC_ANTICOLL = 0x93
PICC_SELECT = 0x93
PICC_AUTH_KEY_A = 0x60
PICC_READ = 0x30

MIFARE_DEFAULT_KEY = [0xFF] * 6


class RC522Unavailable(RuntimeError):
    """The optional Pi reader cannot be used on this machine."""


@dataclass(frozen=True)
class RC522Tag:
    uid: str
    payload: str | None = None


class RC522:
    def __init__(self, bus: int = 0, device: int = 0) -> None:
        # Raspberry Pi OS packages live outside a normal virtual environment.
        # The Pi's venv uses the same interpreter ABI, so expose the distro
        # package without making macOS development depend on spidev.
        system_site_packages = Path("/usr/lib/python3/dist-packages")
        if system_site_packages.exists():
            site.addsitedir(str(system_site_packages))
        try:
            import spidev
        except ModuleNotFoundError as error:
            raise RC522Unavailable("python3-spidev is not installed") from error

        self.spi: Any = spidev.SpiDev()
        self.spi.open(bus, device)
        self.spi.max_speed_hz = 1_000_000
        self.spi.mode = 0

    def close(self) -> None:
        self.spi.close()

    def write(self, register: int, value: int) -> None:
        self.spi.xfer2([((register << 1) & 0x7E), value & 0xFF])

    def read(self, register: int) -> int:
        return self.spi.xfer2([((register << 1) & 0x7E) | 0x80, 0])[1]

    def set_bits(self, register: int, mask: int) -> None:
        self.write(register, self.read(register) | mask)

    def clear_bits(self, register: int, mask: int) -> None:
        self.write(register, self.read(register) & (~mask & 0xFF))

    def initialize(self) -> None:
        self.write(COMMAND_REG, PCD_SOFT_RESET)
        time.sleep(0.05)
        self.write(T_MODE_REG, 0x8D)
        self.write(T_PRESCALER_REG, 0x3E)
        self.write(T_RELOAD_REG_L, 30)
        self.write(T_RELOAD_REG_H, 0)
        self.write(TX_ASK_REG, 0x40)
        self.write(0x11, 0x3D)  # ModeReg
        self.set_bits(TX_CONTROL_REG, 0x03)

    def request(self) -> bool:
        self.write(BIT_FRAMING_REG, 0x07)
        _, bits = self.transceive([PICC_REQA])
        return bits == 0x10

    def calculate_crc(self, payload: list[int]) -> list[int]:
        self.write(COMMAND_REG, PCD_IDLE)
        self.clear_bits(DIV_IRQ_REG, 0x04)
        self.set_bits(FIFO_LEVEL_REG, 0x80)
        for value in payload:
            self.write(FIFO_DATA_REG, value)
        self.write(COMMAND_REG, PCD_CALC_CRC)
        deadline = time.monotonic() + 0.05
        while time.monotonic() < deadline:
            if self.read(DIV_IRQ_REG) & 0x04:
                break
            time.sleep(0.001)
        return [self.read(CRC_RESULT_REG_L), self.read(CRC_RESULT_REG_H)]

    def uid(self) -> list[int] | None:
        self.write(BIT_FRAMING_REG, 0)
        response, _ = self.transceive([PICC_ANTICOLL, 0x20])
        if response is None or len(response) != 5:
            return None
        checksum = 0
        for value in response[:4]:
            checksum ^= value
        return response[:4] if checksum == response[4] else None

    def select(self, uid: list[int]) -> int | None:
        checksum = 0
        for value in uid:
            checksum ^= value
        frame = [PICC_SELECT, 0x70, *uid, checksum]
        response, bits = self.transceive(frame + self.calculate_crc(frame))
        if response is None or bits != 0x18 or not response:
            return None
        return response[0]

    def authenticate(self, block: int, uid: list[int]) -> bool:
        payload = [PICC_AUTH_KEY_A, block, *MIFARE_DEFAULT_KEY, *uid[-4:]]
        self.write(COM_I_EN_REG, 0x92)
        self.clear_bits(COM_IRQ_REG, 0x80)
        self.set_bits(FIFO_LEVEL_REG, 0x80)
        self.write(COMMAND_REG, PCD_IDLE)
        for value in payload:
            self.write(FIFO_DATA_REG, value)
        self.write(COMMAND_REG, PCD_AUTHENT)
        deadline = time.monotonic() + 0.05
        while time.monotonic() < deadline:
            if self.read(COM_IRQ_REG) & 0x11:
                break
            time.sleep(0.001)
        return not (self.read(ERROR_REG) & 0x13) and bool(self.read(STATUS2_REG) & 0x08)

    def stop_crypto(self) -> None:
        self.clear_bits(STATUS2_REG, 0x08)

    def read_block(self, block: int) -> list[int] | None:
        frame = [PICC_READ, block]
        response, bits = self.transceive(frame + self.calculate_crc(frame))
        if response is None or bits != 0x90 or len(response) < 16:
            return None
        return response[:16]

    def transceive(self, payload: list[int]) -> tuple[list[int] | None, int]:
        self.write(COM_I_EN_REG, 0xF7)
        self.clear_bits(COM_IRQ_REG, 0x80)
        self.set_bits(FIFO_LEVEL_REG, 0x80)
        self.write(COMMAND_REG, PCD_IDLE)
        for value in payload:
            self.write(FIFO_DATA_REG, value)
        self.write(COMMAND_REG, PCD_TRANSCEIVE)
        self.set_bits(BIT_FRAMING_REG, 0x80)
        deadline = time.monotonic() + 0.05
        while time.monotonic() < deadline:
            if self.read(COM_IRQ_REG) & 0x31:
                break
            time.sleep(0.001)
        self.clear_bits(BIT_FRAMING_REG, 0x80)
        if self.read(ERROR_REG) & 0x1B:
            return None, 0
        count = self.read(FIFO_LEVEL_REG)
        last_bits = self.read(CONTROL_REG) & 0x07
        bits = (count - 1) * 8 + last_bits if last_bits else count * 8
        return [self.read(FIFO_DATA_REG) for _ in range(count)], bits


class RC522TapeReader:
    """Reads a physical tag UID, plus an optional legacy MIFARE Classic payload."""

    def __init__(self) -> None:
        self.reader = RC522()
        self.reader.initialize()
        version = self.reader.read(VERSION_REG)
        if version in {0x00, 0xFF}:
            self.reader.close()
            raise RC522Unavailable("RC522 did not respond on SPI0 CE0")

    def close(self) -> None:
        self.reader.close()

    def read_tag(self) -> RC522Tag | None:
        if not self.reader.request():
            return None
        uid = self.reader.uid()
        if uid is None:
            return None
        uid_text = ":".join(f"{value:02X}" for value in uid)
        sak = self.reader.select(uid)
        if sak not in {0x08, 0x09, 0x18}:
            return RC522Tag(uid=uid_text)
        if not self.reader.authenticate(4, uid):
            return RC522Tag(uid=uid_text)
        try:
            block = self.reader.read_block(4)
        finally:
            self.reader.stop_crypto()
        if block is None:
            return RC522Tag(uid=uid_text)
        payload = bytes(block).rstrip(b"\0").decode("utf-8", errors="replace").strip()
        return RC522Tag(uid=uid_text, payload=payload or None)


def rc522_available() -> bool:
    return Path("/dev/spidev0.0").exists()
