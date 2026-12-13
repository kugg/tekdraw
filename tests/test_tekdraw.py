"""Offline checks; no serial device required."""

import codecs
import random
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image

from tekdraw import Canvas, ConsoleError, TDS420A, TekFont, monochrome
from tekdraw.console import Console
from tekdraw.display import _writes


class DisplayTests(unittest.TestCase):
    def replay(self, previous, target):
        # Model only the visible byte lane. No write can extend into padding,
        # the next scanline, or outside the 480 visible rows.
        result = bytearray(previous)
        for line in _writes(target, previous):
            self.assertLessEqual(len(line), 112)
            self.assertTrue(line.isascii() and line.isprintable())
            if line.startswith("bcopyBytes"):
                match = re.fullmatch(r'bcopyBytes "([^";]*)",(0x[0-9a-f]+),(\d+)', line)
                if match is None:
                    self.fail(f"Unexpected command: {line}")
                payload, addr, length = match.groups()
                data = codecs.escape_decode(payload.encode("ascii"))[0]
                self.assertNotIn(0, data)
                self.assertEqual(len(data), int(length))
            else:
                self.assertTrue(line.startswith("bfillBytes "))
                addr, length, value = line.split()[1].split(",")
                data = bytes([int(value)]) * int(length)
            y, x = divmod(int(addr, 16) - 0xE40000, 256)
            self.assertIn(y, range(480))
            self.assertEqual(x % 2, 1)
            self.assertLessEqual(x + len(data), 160)
            offset = y * 80 + x // 2
            pixels = data[::2]
            result[offset:offset + len(pixels)] = pixels
        self.assertEqual(result, target)

    def test_roundtrip_dense_image_zeros_and_incremental_erase(self):
        random_bytes = random.Random(420).randbytes(80 * 480 - 256)
        target = bytes(range(256)) + random_bytes
        black = bytes(len(target))
        self.replay(black, target)
        self.replay(target, black)
        self.assertEqual(list(_writes(target, target)), [])

    def test_corners_and_eight_pixel_run(self):
        c = Canvas()
        c.draw.point([(0, 0), (639, 479)], fill=255)
        c.draw.line((16, 227, 23, 227), fill=255)
        data = c.image.tobytes()
        self.assertEqual((data[0], data[-1], data[80 * 227 + 2]), (128, 1, 255))
        self.replay(bytes(len(data)), data)

    @patch("tekdraw.display.Console")
    def test_read_crop_crosses_aligned_words(self, mock):
        mock.return_value._words.return_value = b"\xff\0" * 7 + b"\xff\x01\xff\x80"
        with TDS420A("fake") as scope:
            self.assertEqual(scope.read((62, 4, 66, 5)).tobytes(), b"\x60")
            mock.return_value._words.assert_called_once_with(0xE40400, 9)

    @patch("tekdraw.display.Console")
    def test_reject_invalid_parameters_before_display_commands(self, mock):
        with TDS420A("fake") as scope:
            for box in ((-1, 0, 640, 480), (640, 0, 641, 1), (0, 480, 1, 481), (0, 0, 2**64, 1)):
                with self.assertRaises(ValueError):
                    scope.read(box)
            for length in (38399, 38401):
                with self.assertRaises(ValueError):
                    list(_writes(bytes(length), bytes(38400)))
            with self.assertRaises(ValueError):
                scope.show(Image.new("L", (640, 480)))
            for text in ("invalid\r", "a\x00b", "x" * 113, "\x1b@", "π"):
                with self.assertRaises(ValueError):
                    scope.message(text)
            mock.return_value.run.assert_not_called()

    @patch("tekdraw.display.time.sleep")
    @patch("tekdraw.display.Console")
    def test_message_uses_one_quoted_scpi_string(self, mock, _sleep):
        with TDS420A("fake") as scope:
            scope.message("it's \"ok\"; \\ here\nnext")
        lines = [call.args[0] for call in mock.return_value.run.call_args_list]
        show, = [line for line in lines if "MESSAGE:SHOW" in line]
        self.assertEqual(show.count('"'), 2)
        self.assertTrue(show.isprintable())
        decoded = codecs.escape_decode(show.split('"')[1].encode())[0]
        self.assertEqual(decoded, b"MESSAGE:SHOW 'it''s \"ok\"; \\ here\nnext'")


class TransportTests(unittest.TestCase):
    @patch("tekdraw.console.serial.Serial")
    def test_corrupt_echo_never_submits_return(self, serial):
        link = serial.return_value
        link.in_waiting = 5
        link.read.side_effect = [b"\n\r-> ", b"12346"]
        console = Console("fake")
        with self.assertRaisesRegex(ConsoleError, "echo"):
            console.run("12345")
        self.assertNotIn(b"\r", b"".join(c.args[0] for c in link.write.call_args_list[1:]))
        link.close.assert_called_once()

    @patch("tekdraw.console.serial.Serial")
    def test_wrong_profile_stops_at_symbol_lookup(self, serial):
        link = serial.return_value
        link.in_waiting = 64
        link.read.side_effect = [b"\n\r-> ", b'lkup "_hwAccountantQuery"',
                                 b"\n\r_hwAccountantQuery 0x00000000 text\n\rvalue = 0 = 0x0\n\r-> "]
        with self.assertRaisesRegex(ConsoleError, "Unsupported instrument"):
            TDS420A("fake")
        link.close.assert_called_once()
        self.assertEqual(link.write.call_count, 3)

    def test_dump_parser_does_not_read_ascii_column_or_wrong_addresses(self):
        console = object.__new__(Console)
        console.run = Mock(return_value="00e40000:  ff80 ff01   *dead beef*\nvalue = 21 = 0x15")
        self.assertEqual(console._words(0xE40000, 2), bytes.fromhex("ff80ff01"))
        with self.assertRaises(ConsoleError):
            console._words(0xE40010, 2)
        with self.assertRaises(ConsoleError):
            console._words(0xE40000, 3)


class ConversionTests(unittest.TestCase):
    def test_file_limits_and_content_detection(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "photo.jpg"
            for invalid in (b"not an image", b"<svg/>", b"\x89PNG\r\n\x1a\n"):
                path.write_bytes(invalid)
                with self.assertRaisesRegex(ValueError, "unsupported image"):
                    Canvas().picture(path)
            exif = Image.Exif()
            exif[274] = 6  # rotate 90 degrees
            exif[270] = "Ignored description"
            Image.new("RGB", (6, 3), "white").save(path, exif=exif)
            self.assertEqual(Canvas().picture(path).image.getbbox(), (200, 0, 440, 480))
            with patch("tekdraw.canvas.MAX_PIXELS", 17), self.assertRaisesRegex(ValueError, "pixels"):
                Canvas().picture(path)
            with patch("tekdraw.canvas.MAX_FILE_BYTES", 4), self.assertRaisesRegex(ValueError, "MiB"):
                Canvas().picture(path)

    def test_threshold_inversion_and_transparent_pixels(self):
        image = Image.new("RGBA", (4, 1))
        image.putdata([(127, 127, 127, 255), (128, 128, 128, 255), (0, 0, 0, 0), (255, 255, 255, 0)])
        self.assertEqual(monochrome(image, image.size).tobytes(), b"\x40")
        self.assertEqual(monochrome(image, image.size, invert=True).tobytes(), b"\x80")

    def test_contain_centers_and_cover_fills(self):
        image = Image.new("RGB", (6, 3), "white")
        self.assertEqual(monochrome(image).getbbox(), (0, 80, 640, 400))
        self.assertEqual(monochrome(image, fit="cover", dither=True).getbbox(), (0, 0, 640, 480))

    def test_proportional_text_metrics_and_mask(self):
        font = TekFont(Image.new("1", (889, 15), 255))
        self.assertEqual(font.render("TDS 420A\n!", 2).size, (156, 30 * 2))
        self.assertGreater(font.render("W").width, font.render("i").width)
        self.assertEqual(Canvas().text((10, 20), "i", font).image.getbbox(), (10, 20, 15, 35))
