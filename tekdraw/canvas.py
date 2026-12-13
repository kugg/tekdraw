"""Offline image conversion and composition for the TDS normal text plane."""

from itertools import accumulate
from os import PathLike, fstat

from PIL import Image, ImageDraw, ImageOps

SIZE = (640, 480)
SCREEN = (0, 0, *SIZE)
Box = tuple[int, int, int, int]
Path = str | PathLike[str]
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 64_000_000
RASTER_FORMATS = ("PNG", "JPEG", "BMP", "TIFF", "WEBP", "GIF", "PPM", "ICO", "AVIF", "TGA", "PCX", "XBM")


def _check_size(width: int, height: int) -> None:
    if min(width, height) <= 0 or width * height > MAX_PIXELS:
        raise ValueError(f"Expected a positive image size of at most {MAX_PIXELS:,} pixels")


def _load_image(path: Path, formats=RASTER_FORMATS) -> Image.Image:
    with open(path, "rb") as stream:
        if fstat(stream.fileno()).st_size > MAX_FILE_BYTES:
            raise ValueError("Image exceeds the 64 MiB input limit")
        try:
            with Image.open(stream, formats=formats) as image:
                _check_size(*image.size)
                return image.copy()
        except Image.DecompressionBombError as exc:
            raise ValueError("Image exceeds the pixel limit") from exc
        except (OSError, SyntaxError, EOFError, OverflowError) as exc:
            raise ValueError("Invalid, truncated or unsupported image") from exc


def check_box(box: Box) -> None:
    x, y, right, bottom = box
    if not (all(type(v) is int for v in box) and 0 <= x < right <= SIZE[0] and 0 <= y < bottom <= SIZE[1]):
        raise ValueError(f"Expected a non-empty (left, top, right, bottom) box inside {SIZE}, got {box!r}")


def monochrome(source: Image.Image, size=SIZE, *, fit="contain", threshold=128,
               dither=False, invert=False) -> Image.Image:
    """Convert one Pillow image to 1 bpp. White pixels light up the CRT."""
    _check_size(*source.size)
    _check_size(*size)
    if not 0 <= threshold <= 255:
        raise ValueError("Threshold must be 0..255")
    rgba = ImageOps.exif_transpose(source).convert("RGBA")
    # Keep transparent pixels dark on the display even for inverted artwork.
    gray = Image.new("L", rgba.size, 255 if invert else 0)
    gray.paste(rgba.convert("L"), mask=rgba.getchannel("A"))
    if invert:
        gray = ImageOps.invert(gray)
    resample = Image.Resampling.LANCZOS
    if fit == "contain":
        gray = ImageOps.pad(gray, size, method=resample, color=0)
    elif fit == "cover":
        gray = ImageOps.fit(gray, size, method=resample)
    elif fit == "stretch":
        gray = gray.resize(size, resample)
    else:
        raise ValueError("fit must be contain, cover or stretch")
    if dither:
        return gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    return gray.point([0] * threshold + [255] * (256 - threshold), mode="1")


# TDS Family Oscilloscope Programmer Manual, 070-8709-07, Table A-1.
# Pixel advances for printable ASCII, in order (0x20..0x7e).
WIDTHS = (
    5, 5, 7, 10, 10, 12, 12, 5, 6, 6, 8, 11, 6, 11, 6, 9,
    10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 6, 6, 11, 11, 11, 7,
    14, 12, 10, 10, 12, 9, 9, 11, 13, 6, 7, 10, 8, 15, 13, 13,
    10, 13, 10, 9, 10, 12, 11, 15, 10, 10, 10, 6, 9, 6, 11, 11,
    5, 8, 11, 8, 10, 9, 6, 10, 11, 5, 5, 10, 5, 15, 11, 10,
    11, 10, 7, 8, 7, 11, 10, 14, 9, 10, 8, 6, 6, 6, 11,
)
OFFSETS = tuple(accumulate(WIDTHS, initial=0))
LINE_HEIGHT = 15


def validate_text(text: str) -> None:
    if not all(c == "\n" or " " <= c <= "~" for c in text):
        raise ValueError("Use printable ASCII and linefeeds for Tek text")


class TekFont:
    """An atlas of the scope's own MESSAGE glyphs captured via UART."""

    def __init__(self, atlas: Image.Image):
        if atlas.size != (OFFSETS[-1], LINE_HEIGHT) or atlas.mode != "1":
            raise ValueError("Expected a 1-bit atlas from capture_font()")
        self.atlas = atlas

    @classmethod
    def load(cls, path: Path):
        return cls(_load_image(path, ("PNG",)))

    def save(self, path: Path):
        self.atlas.save(path, format="PNG")

    def render(self, text: str, scale: int = 1) -> Image.Image:
        validate_text(text)
        if type(scale) is not int or scale < 1:
            raise ValueError("Use a positive integer scale")
        lines = text.split("\n")
        width = max(sum(WIDTHS[ord(c) - 32] for c in line) for line in lines)
        _check_size(max(width, 1) * scale, len(lines) * LINE_HEIGHT * scale)
        result = Image.new("1", (max(width, 1), len(lines) * LINE_HEIGHT))
        for row, line in enumerate(lines):
            x = 0
            for c in line:
                idx = ord(c) - 32
                glyph = self.atlas.crop((OFFSETS[idx], 0, OFFSETS[idx + 1], LINE_HEIGHT))
                result.paste(glyph, (x, row * LINE_HEIGHT))
                x += glyph.width
        if scale != 1:
            result = result.resize((result.width * scale, result.height * scale), Image.Resampling.NEAREST)
        return result


class Canvas:
    """A 640x480 bitmap with a Pillow drawing context at .draw."""

    def __init__(self):
        self.image = Image.new("1", SIZE)
        self.draw = ImageDraw.Draw(self.image)

    def picture(self, source: Path | Image.Image, box: Box = SCREEN, **options):
        check_box(box)
        x, y, right, bottom = box
        size = (right - x, bottom - y)
        src = source if isinstance(source, Image.Image) else _load_image(source)
        image = monochrome(src, size, **options)
        self.image.paste(image, box)
        return self

    def text(self, xy: tuple[int, int], text: str, font: TekFont, *, scale=1, fill=255):
        mask = font.render(text, scale)
        self.image.paste(fill, xy, mask)
        return self

    def save(self, path: Path):
        self.image.save(path)
