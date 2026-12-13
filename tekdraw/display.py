"""TDS 420A FV:v1.0.2e normal-plane driver."""

import time
from collections.abc import Callable, Iterator

from PIL import Image, ImageChops

from .canvas import (LINE_HEIGHT, OFFSETS, SCREEN, SIZE, Box, Canvas, TekFont,
                     check_box, validate_text)
from .console import LINE_LIMIT, Console, ConsoleError, check_line, find_port, quote_byte

BASE = 0x00E40000
STRIDE = 256
ROW = SIZE[0] // 8
BLACK = bytes(ROW * SIZE[1])


def _row_writes(y: int, start: int, data: bytes) -> Iterator[str]:
    # Each run is either all zero, or entirely nonzero: VxWorks truncates
    # shell string literals at the first NUL, even with an explicit length.
    # horzLine is unreliable for an isolated group of eight pixels on 1.0.2e.
    if data.count(data[0]) == len(data):
        addr = BASE + STRIDE * y + 2 * start + 1
        yield f"bfillBytes {addr:#x},{2 * len(data) - 1},{data[0]}"
        return
    # Odd bytes hold groups of 8 pixels, MSB left. On this monochrome unit
    # the intervening even lane reads FF and ignores the separator bytes.
    pos = 0
    while pos < len(data):
        addr = BASE + STRIDE * y + 2 * (start + pos) + 1
        encoded = quote_byte(data[pos])
        count = 1
        while pos + count < len(data):
            longer = encoded + " " + quote_byte(data[pos + count])
            if len(f'bcopyBytes "{longer}",{addr:#x},{2 * count + 1}') > LINE_LIMIT:
                break
            encoded = longer
            count += 1
        yield f'bcopyBytes "{encoded}",{addr:#x},{2 * count - 1}'
        pos += count


def _writes(target: bytes, previous: bytes) -> Iterator[str]:
    if len(target) != len(BLACK) or len(previous) != len(BLACK):
        raise ValueError("Invalid framebuffer size")
    for y in range(SIZE[1]):
        offset = y * ROW
        x = 0
        while x < ROW:
            if target[offset + x] == previous[offset + x]:
                x += 1
                continue
            start = x
            lit = bool(target[offset + x])
            while (x < ROW and bool(target[offset + x]) == lit
                   and target[offset + x] != previous[offset + x]):
                x += 1
            yield from _row_writes(y, start, target[offset + start:offset + x])


def _message_lines(text: str, box: Box, inverse: bool) -> list[str]:
    check_box(box)
    validate_text(text)
    # GpibInput takes one NUL-terminated SCPI line. Quote for both parsers:
    # double the SCPI delimiter, then encode shell metacharacters as octal.
    payload = ("\x1b@" if inverse else "") + text.replace("'", "''")
    encoded = "".join(quote_byte(b) for b in payload.encode("ascii"))
    coords = ",".join(map(str, box))
    lines = [f'GpibInput "MESSAGE:BOX {coords}"',
             f'''GpibInput "MESSAGE:SHOW '{encoded}'"''',
             'GpibInput "MESSAGE:STATE ON"']
    for line in lines:
        check_line(line)
    return lines


class TDS420A:
    """Use as a context manager. Closing the port leaves the picture up."""

    def __init__(self, port: str | None = None):
        self.port = port or find_port()
        self._last: bytes | None = None
        self._console = Console(self.port)
        try:
            self._console.identify()
        except BaseException:
            self.close()
            raise

    def close(self):
        self._console.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def restore(self):
        """Dismiss the message window and let the instrument repaint its UI."""
        self._last = None
        self._console.run('GpibInput "MESSAGE:STATE OFF"')
        time.sleep(0.25)

    def message(self, text: str, box: Box = (32, 48, 608, 96), *, inverse=False):
        """Render text using the firmware's own message window and font."""
        lines = _message_lines(text, box, inverse)
        self.restore()
        for line in lines:
            self._console.run(line)
            time.sleep(0.12)  # command parser and UI are separate tasks
        time.sleep(0.25)

    def read(self, box: Box = SCREEN) -> Image.Image:
        """Read an arbitrary crop of the normal text plane (no waveform)."""
        check_box(box)
        left, top, right, bottom = box
        start = left // 64 * 8  # d displays 16-byte aligned lines
        count = (right + 7) // 8 - start
        rows = bytearray()
        for y in range(top, bottom):
            raw = self._console._words(BASE + y * STRIDE + 2 * start, count)
            if raw[::2] != b"\xff" * count:
                raise ConsoleError("Unexpected even byte lane; incompatible text plane")
            rows.extend(raw[1::2])
        image = Image.frombytes("1", (count * 8, bottom - top), bytes(rows))
        return image.crop((left - start * 8, 0, right - start * 8, bottom - top))

    def capture_font(self) -> TekFont:
        """Ask the scope to typeset all 95 printable ASCII characters, then read them back."""
        atlas = Image.new("1", (OFFSETS[-1], LINE_HEIGHT))
        try:
            for first, last in ((0, 48), (48, 95)):
                chars = "".join(chr(i + 32) for i in range(first, last))
                # Leading newline and space keep glyphs clear of the 1px frame.
                self.message("\n " + chars, (0, 64, 560, 109))
                width = OFFSETS[last] - OFFSETS[first]
                strip = self.read((5, 79, 5 + width, 79 + LINE_HEIGHT))
                atlas.paste(strip, (OFFSETS[first], 0))
        finally:
            if self._console.io.is_open:
                self.restore()
        for i in range(95):
            glyph = atlas.crop((OFFSETS[i], 0, OFFSETS[i + 1], LINE_HEIGHT))
            if bool(glyph.getbbox()) != (i != 0):
                raise ConsoleError(f"Font capture failed at ASCII {i+32}")
        return TekFont(atlas)

    def clear(self):
        """Open a blank full-screen overlay and remove its 1-pixel border."""
        self.message(" ", SCREEN)
        if self.read((0, 0, 8, 2)).tobytes() != b"\xff\x80":
            raise ConsoleError("Blank message window did not appear; use restore and check the front panel")
        for line in ("vertLine 0,0,480,0", "vertLine 639,0,480,0",
                     "horzLine 0,0,640,0", "horzLine 0,479,640,0"):
            self._console.run(line)
        self._last = BLACK

    def show(self, canvas: Canvas | Image.Image, *, incremental=False,
             progress: Callable[[int, int], None] | None = None) -> int:
        """Send a frame. Incremental mode assumes an undisturbed previous frame."""
        image = canvas.image if isinstance(canvas, Canvas) else canvas
        if image.mode != "1" or image.size != SIZE:
            raise ValueError("Expected a Canvas or 640x480 mode '1' image; use Canvas.picture() to convert")
        target = image.tobytes()
        if not incremental or self._last is None:
            self.clear()
        lines = list(_writes(target, self._last or BLACK))
        self._last = None
        for i, line in enumerate(lines, 1):
            self._console.run(line)
            if progress:
                progress(i, len(lines))
        self._last = target
        return len(lines)

    def verify(self, box: Box = SCREEN):
        """Compare a region against the last frame sent in this session."""
        if self._last is None:
            raise ValueError("Send a frame before verifying it")
        actual = self.read(box)
        expected = Image.frombytes("1", SIZE, self._last).crop(box)
        diff = ImageChops.logical_xor(actual, expected).getbbox()
        if diff:
            self._last = None
            raise ConsoleError(f"Display mismatch in crop {box}, relative bounds {diff}")
