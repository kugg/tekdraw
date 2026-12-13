"""One command at a time on the TDS 420A local debug console."""

import os
import re
import time

import serial
from serial.tools import list_ports


class ConsoleError(RuntimeError):
    pass


def find_port() -> str:
    if port := os.getenv("TEKDRAW_PORT"):
        return port
    ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x10C4, 0xEA60)]
    if len(ports) != 1:
        raise ConsoleError(f"Found {len(ports)} CP210x adapters. Specify --port or TEKDRAW_PORT.")
    return ports[0]


PROMPT = b"-> "
LINE_LIMIT = 112  # leave headroom in the 128-byte VxWorks line editor
RESULT = re.compile(r"^value = -?\d+ = (0x[\da-fA-F]+)(?: = .*)?$", re.M)


def quote_byte(b: int) -> str:
    # This shell implements three-digit octal escapes, not \xHH.
    if 32 <= b < 127 and chr(b) not in "\"'\\;":
        return chr(b)
    return f"\\{b:03o}"


def check_line(line: str) -> bytes:
    if not (0 < len(line) <= LINE_LIMIT and line.isascii() and line.isprintable()):
        raise ValueError(f"Console line must be 1..{LINE_LIMIT} printable ASCII bytes; split long text")
    return line.encode("ascii")


class Console:
    def __init__(self, port: str):
        self.io = serial.Serial(None, 9600, timeout=0.1, write_timeout=2, exclusive=True)
        self.io.dtr = self.io.rts = False
        self.io.port = port
        self.io.open()
        try:
            # Kill a partially typed line before sending a return (also on reconnect).
            self.io.write(b"\x15\r")
            self._reply()
        except BaseException:
            self.close()
            raise

    def close(self):
        self.io.close()

    def _reply(self) -> str:
        deadline = time.monotonic() + 4
        raw = bytearray()
        while time.monotonic() < deadline and len(raw) < 4096:
            raw.extend(self.io.read(min(self.io.in_waiting or 1, 4096 - len(raw))))
            if raw.endswith(PROMPT) and (len(raw) == 3 or raw[-4] in b"\r\n"):
                text = raw[:-3].decode("ascii", "replace").replace("\r", "").strip()
                if re.search(r"bus error|exception|restarted|syntax error|undefined symbol|invalid number", text, re.I):
                    raise ConsoleError(f"Scope reported an error: {text[:180]!r}")
                return text
        raise ConsoleError(f"No VxWorks prompt at 9600 8N1; last bytes: {bytes(raw[-80:])!r}")

    def run(self, line: str) -> str:
        cmd = check_line(line)
        try:
            # Verify even the address and byte count before letting the shell execute.
            self.io.write(cmd)
            echo = bytearray()
            deadline = time.monotonic() + 2
            while len(echo) < len(cmd) and time.monotonic() < deadline:
                echo.extend(self.io.read(len(cmd) - len(echo)))
            if echo != cmd:
                self.io.write(b"\x15")
                raise ConsoleError("Unexpected UART echo; cancelled the line. Check for another terminal or scope logs.")
            self.io.write(b"\r")
            reply = self._reply()
            if not RESULT.search(reply):
                raise ConsoleError(f"Missing command result: {reply[:180]!r}")
            return reply
        except BaseException:
            # A late reply must never be treated as the next acknowledgement.
            self.close()
            raise

    def _words(self, address: int, count: int) -> bytes:
        """Decode the hex column only. VxWorks d takes a count of 16-bit words."""
        if address % 16 or not 1 <= count <= 80:
            raise ValueError("Invalid aligned display read")
        reply = self.run(f"d {address:#x},{count}")
        result = bytearray()
        for line in reply.splitlines():
            if line.startswith("value = "):
                continue
            left = line.partition("*")[0].strip()
            addr, _, data = left.partition(":")
            if addr.lower() != f"{address + len(result):08x}" or not re.fullmatch(r"(?:\s+[\da-fA-F]{4}){1,8}", data):
                raise ConsoleError(f"Unexpected memory response: {line[:100]!r}")
            result.extend(bytes.fromhex(data))
        if len(result) != count * 2:
            raise ConsoleError("Incomplete display read")
        return bytes(result)

    def identify(self):
        # Pin the functions *before* calling them. Closely related models have
        # similar symbol names but different memory maps and calling conventions.
        for name, addr in {
            "hwAccountantQuery": 0x01179C18,
            "flashRomVersionNumStringPtr": 0x011A936E,
            "DSYnormPlaneAddr": 0x02E10B48,
            "GpibInput": 0x0115CE52,
            "horzLine": 0x011B04C8,
            "vertLine": 0x011B0714,
            "bcopyBytes": 0x01204D1C,
            "bfillBytes": 0x01204EA6,
        }.items():
            reply = self.run(f'lkup "_{name}"')
            if not re.search(rf"^_{name}\s+0x{addr:08x}\b", reply, re.I | re.M):
                raise ConsoleError(f"Unsupported instrument/firmware: symbol {name} did not match")

        def pointer(cmd: str) -> int:
            match = RESULT.search(self.run(cmd))
            if not match:
                raise ConsoleError(f"Missing pointer for {cmd}")
            return int(match[1], 16)

        if (pointer("hwAccountantQuery 0x255") != 0x011A9341
                or self._words(0x011A9340, 5)[1:] != b"TDS 420A\0"):
            raise ConsoleError("The active instrument is not a TDS 420A")
        if (pointer("flashRomVersionNumStringPtr") != 0x01253F1C
                or self._words(0x01253F10, 12)[12:23] != b"FV:v1.0.2e\0"):
            raise ConsoleError("Expected TDS 420A firmware FV:v1.0.2e")
        if (self._words(0x02E10B40, 6) != bytes.fromhex("00e40000 00e5ffff 00e40001")
                or self._words(0x01192970, 6)[4:] != bytes.fromhex("0000 0000 0280 01e0")):
            raise ConsoleError("Text plane layout does not match the 640x480 profile")
