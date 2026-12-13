import argparse
import sys
import time

from .canvas import SCREEN, Canvas, TekFont, check_box
from .console import ConsoleError
from .demo import planet
from .display import TDS420A


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="tekdraw", description="Draw on a TDS 420A via its 9600 baud debug UART")
    cli.add_argument("--port", help="serial port (default: TEKDRAW_PORT or the only CP210x)")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("probe", help="identify the scope and check the display profile")
    sub.add_parser("restore", help="dismiss the overlay and repaint the scope UI")
    sub.add_parser("clear", help="show a blank full-screen overlay")
    text = sub.add_parser("text", help="type into the built-in message window")
    text.add_argument("message")
    text.add_argument("--inverse", action="store_true", help="use native inverse video")
    read = sub.add_parser("read", help="capture the normal text plane or a crop (slow)")
    read.add_argument("output", help="destination PNG file")
    font = sub.add_parser("font", help="capture the scope's printable ASCII font to PNG")
    font.add_argument("output", nargs="?", default="tds420a-font.png")
    image = sub.add_parser("image", help="convert and display an image")
    image.add_argument("source")
    image.add_argument("--fit", choices=["contain", "cover", "stretch"], default="contain")
    image.add_argument("--invert", action="store_true")
    bw = image.add_mutually_exclusive_group()
    bw.add_argument("--threshold", type=int, default=128, help="light pixels at or above this level (0..255)")
    bw.add_argument("--dither", action="store_true", help="Floyd-Steinberg dithering for photographs")
    demo = sub.add_parser("demo", help="draw a planet and labels using the captured font")
    demo.add_argument("--font", default="tds420a-font.png", help="atlas from tekdraw font")
    coords = ("LEFT", "TOP", "RIGHT", "BOTTOM")
    for cmd in (text, image, read):
        cmd.add_argument("--box", nargs=4, type=int, metavar=coords,
                         default=(32, 48, 608, 96) if cmd is text else SCREEN)
    for cmd in (image, demo):
        output = cmd.add_mutually_exclusive_group()
        output.add_argument("--preview", metavar="FILE", help="save the converted frame locally without using UART")
        output.add_argument("--verify", nargs=4, type=int, metavar=coords, help="compare this region by UART after drawing")
    return cli


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if getattr(args, "verify", None):
            check_box(tuple(args.verify))
        frame = None
        if args.action == "image":
            frame = Canvas().picture(args.source, tuple(args.box), fit=args.fit, threshold=args.threshold,
                                     dither=args.dither, invert=args.invert)
        elif args.action == "demo":
            frame = planet(TekFont.load(args.font))
        if frame is not None and args.preview:
            frame.save(args.preview)
            print(f"Saved 640x480 preview to {args.preview}")
            return 0

        with TDS420A(args.port) as scope:
            print(f"TDS 420A  FV:v1.0.2e  |  {scope.port}  9600 8N1  |  640x480", flush=True)
            if frame is not None:
                start = time.monotonic()

                def progress(sent: int, total: int):
                    if sent == 1 or sent % 50 == 0 or sent == total:
                        print(f"\r{sent}/{total} commands  {time.monotonic() - start:.1f} s", end="", flush=True)

                scope.show(frame, progress=progress)
                print()
                if args.verify:
                    scope.verify(tuple(args.verify))
                    print("Verified crop by UART readback")
            elif args.action == "text":
                scope.message(args.message, tuple(args.box), inverse=args.inverse)
            elif args.action == "read":
                scope.read(tuple(args.box)).save(args.output, format="PNG")
            elif args.action == "font":
                scope.capture_font().save(args.output)
            elif args.action == "restore":
                scope.restore()
            elif args.action == "clear":
                scope.clear()
    except (ConsoleError, OSError, ValueError) as exc:
        print(f"tekdraw: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. Use 'tekdraw restore' to dismiss an overlay.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
