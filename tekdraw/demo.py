"""Example: a ringed planet, using Pillow drawing primitives and the scope font."""

from math import cos, pi, sin

from .canvas import Canvas, TekFont


def planet(font: TekFont) -> Canvas:
    canvas = Canvas()
    draw = canvas.draw
    cx, cy = 320, 185

    # Rotate the orbit and cloud bands together.
    def point(u, v):
        return round(cx + 0.94 * u + 0.342 * v), round(cy - 0.342 * u + 0.94 * v)

    def orbit(start, end, size, width, color):
        arc = [point(size * cos(i * pi / 180), size * 0.18 * sin(i * pi / 180))
               for i in range(start, end + 1)]
        draw.line(arc, fill=color, width=width)

    for r in (144, 151, 164):
        orbit(180, 360, r, 2, 255)
    draw.ellipse((230, 95, 410, 275), fill=0, outline=255, width=3)
    for v in range(-84, 85, 5):
        span = int((86**2 - v**2) ** 0.5)
        draw.line([point(u, v + 5 * (1 - (u / span)**2)) for u in range(-span, span + 1)],
                  fill=255, width=1 if v > 30 else 3)
    orbit(0, 180, 151, 14, 0)
    for r, width in ((144, 1), (151, 4), (164, 2)):
        orbit(0, 180, r, width, 255)
    for x, y, radius in [(122, 161, 5), (185, 98, 9), (471, 245, 6), (515, 181, 3),
                         (400, 74, 3), (165, 285, 2), (258, 81, 2), (113, 231, 2)]:
        draw.line((x - radius, y, x + radius, y), fill=255)
        draw.line((x, y - radius, x, y + radius), fill=255)
        draw.ellipse((x - radius // 3, y - radius // 3, x + radius // 3, y + radius // 3), fill=255)

    for y, scale, label in [(310, 3, "TDS 420A"), (375, 1, "640 x 480   /   UART   /   9600 baud")]:
        x = (640 - font.render(label, scale).width) // 2
        canvas.text((x, y), label, font, scale=scale)
    draw.line((125, 328, 181, 328), fill=255, width=2)
    draw.line((458, 328, 514, 328), fill=255, width=2)
    return canvas
