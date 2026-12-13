# tekdraw — draw on a Tektronix TDS 420A over UART

`tekdraw` uses the scope's **VxWorks debug console** at **9600 baud, 8N1**, with no flow control. It renders a 640×480 monochrome image, typesets short messages with the scope's own font, and reads pixels back. This project targets the TDS 420A **FV:v1.0.2e** (Tektronix cpu2k, VxWorks 5.0.2, May 9, 1996). The driver checks the model, build-specific symbols, screen size and plane addresses before drawing.

![Demo frame sent to the scope](demo.png)

## Try it

Use Python 3.10+ and a recent Git with SHA-256 repository support. The runtime dependencies are Pillow and pySerial.

```sh
git clone https://github.com/kugg/tekdraw.git
cd tekdraw
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .

# Test the converter locally, without a scope.
tekdraw image demo.png --preview preview.png
```

For live drawing, connect the debug console and close any other terminal using the UART. Once the scope has booted, Return should produce a `-> ` prompt. The rear-panel hardcopy port has a different purpose.

```sh
tekdraw probe
tekdraw text 'Hello, Tektronix!' --box 160 100 480 140
tekdraw image demo.png
tekdraw restore
```

**`restore` dismisses the overlay.** Closing the port leaves the picture visible. The drawing occupies the instrument's one message window and replaces any earlier message and box. `restore` lets the scope repaint its usual UI; it doesn't reconstruct an earlier message. The front panel can also repaint the display. If a transfer is interrupted, reconnect with `tekdraw restore`.

Port selection: `--port` before the command (e.g. `tekdraw --port /dev/ttyUSB0 probe`), then `TEKDRAW_PORT`, then automatic detection of a single CP210x adapter. `python -m serial.tools.list_ports -v` lists ports. `python -m tekdraw` also works from the source directory.

## Display images

```sh
# Preview locally without opening the UART, then send the exact converted pixels.
tekdraw image photo.jpg --dither --preview preview.png
tekdraw image preview.png

# Dark ink on white paper: invert so the lines light up, then threshold.
tekdraw image logo.png --invert --threshold 140 --box 120 90 520 390

# Compare one region after sending, or read a crop back to a file.
tekdraw image demo.png --verify 192 306 448 350
tekdraw read title.png --box 192 306 448 350
tekdraw restore
```

- Use PNG, JPEG, BMP, TIFF, WebP, GIF, PPM, ICO, AVIF, TGA, PCX or XBM with a Pillow build that supports the format. Inputs are limited to 64 MiB and 64 million pixels. The converter uses the first frame, applies EXIF orientation, and keeps transparent areas dark. White pixels light up the CRT.
- `--fit contain` centers and pads (default); `cover` crops to fill; `stretch` scales independently. Use `--threshold 128` for line art or `--dither` for grayscale photographs.
- Coordinates start at the upper left. Boxes are `left top right bottom`, with the last two edges **exclusive**. An image box positions the artwork on a fresh black canvas. `read` captures the normal text/graphics plane; the acquisition waveform is a separate layer.
- At 9600 baud, the example took **124 seconds** for 1,103 drawing commands. Dense photos and full screen reads can take several minutes. Prefer a small verification crop. `tekdraw clear` opens a blank canvas; `tekdraw restore` returns to the scope UI.

## Native type and Python drawing

`tekdraw text 'Hello' --inverse` calls the firmware's message renderer directly. The font is proportional with a 15-pixel line height. Printable ASCII and linefeeds are accepted. Long lines clip at the box edge. The console has a limited input buffer; the driver rejects encoded commands over 112 bytes. For multiple labels, scaling or longer text, use `Canvas.text` with the captured font.

Before using the Python example below, capture the 95 printable ASCII glyphs from your scope. `tekdraw font` displays two samples, reads back their pixels, saves `tds420a-font.png` locally, then dismisses the message window. The demo reads the file from the current directory; use `tekdraw demo --font PATH` to select another capture.

```sh
tekdraw font
tekdraw demo --preview planet.png
```

```python
from tekdraw import Canvas, TDS420A, TekFont

font = TekFont.load("tds420a-font.png")
frame = Canvas()
frame.draw.rounded_rectangle((88, 130, 551, 349), radius=16, outline=255, width=2)
frame.draw.ellipse((140, 180, 260, 300), outline=255, width=3)
frame.draw.line([(151, 240), (184, 273), (248, 209)], fill=255, width=4)
frame.text((304, 210), "READY", font, scale=3)
frame.text((304, 268), "TDS 420A", font)
frame.save("ready.png")

with TDS420A() as scope:
    scope.show(frame)
    scope.verify((304, 210, 480, 255))
    frame.draw.rectangle((305, 298, 425, 301), fill=255)
    scope.show(frame, incremental=True)  # only changed bytes this time
```

`frame.draw` is a Pillow `ImageDraw` context. `frame.picture(path_or_pillow_image, box=(0, 0, 320, 240), dither=True)` adds an image. `scope.show` also accepts a 640×480 Pillow image in mode `1`. Use incremental updates within the same connection only while the previous frame is undisturbed. For fast text alone use `scope.message("Line one\nLine two")`. See [the demo source](tekdraw/demo.py) for another example.

## What worked on this unit

`GpibInput` on the console forwards the `MESSAGE:BOX`, `MESSAGE:SHOW` and `MESSAGE:STATE` commands to the scope's command parser. The scope draws a one-pixel frame. For bitmap output the driver opens a blank full-screen message and erases the frame using `vertLine` and `horzLine`.

The normal plane has a 256-byte row stride. Each odd byte at `0x00e40001 + 256*y + 2*(x//8)` holds eight pixels, most significant bit first. Intervening even bytes read back as `FF` on this unit. The driver sends short `bcopyBytes` runs with octal escaping, and `bfillBytes` for constant runs including zero. The shell truncates strings containing NUL. The driver checks each echo before submitting the line, then waits for the prompt. It stops on a mismatched echo, console fault or timeout.

During discovery, calling `textPlaneDisplayQuery` and `textPlaneIncrementQuery` without output pointers caused two bus errors and the console shell restarted. The driver avoids those calls. It checks the firmware's display data directly. An isolated eight-pixel `horzLine` also rendered incorrectly; byte fills passed the same test.

Hardware checks included all 256 byte values, the four corners, an incremental erase, native and inverse glyphs, and two crops of the demo (title and rings). The sample at the top left returned to its original pixels after dismissing the overlay. Run the offline suite with `python -m unittest discover -s tests -v`.

## References

- [tomverbeure/tek420a](https://github.com/tomverbeure/tek420a): TDS 420A console notes, symbol listings, and the active instrument name query.
- [iliasam/tektronix_experiments](https://github.com/iliasam/tektronix_experiments/blob/main/Interesting_OS_functions.txt): related TDS540D graphics and `GpibInput` experiments. Its addresses and some routines, including `pokeDiag`, differ on the 420A.
- [DavidBuchanan314/TDS684A](https://github.com/DavidBuchanan314/TDS684A): related family notes and links to the other projects.
- [TDS Family Oscilloscope Programmer Manual, 070-8709-07](https://w140.com/tekwiki/images/c/cd/070-8709-07.pdf): pages 2–196 through 2–199 for the message window; Table A–1 for the character widths.
