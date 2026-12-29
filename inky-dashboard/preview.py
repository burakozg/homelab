"""Render a page JSON to a PNG with the frame's own draw.py, on a fake display.

    python3 preview.py page.json out.png

Layout check only: the real panel uses the Pico's 8-px bitmap font, approximated
here by Pillow's default font at the same advance (8 px per glyph per scale).
"""
import json, sys
sys.path.insert(0, "frame")
from PIL import Image, ImageDraw, ImageFont
import draw

COLORS = {0: (0, 0, 0), 1: (255, 255, 255), 2: (235, 200, 0), 3: (200, 30, 30), 5: (30, 60, 200), 6: (20, 140, 60)}


class Fake:
    def __init__(self):
        self.img = Image.new("RGB", (800, 480), "white"); self.d = ImageDraw.Draw(self.img); self.pen = 0
    def get_bounds(self): return 800, 480
    def set_font(self, f): pass
    def set_pen(self, p): self.pen = p
    def clear(self): self.d.rectangle((0, 0, 800, 480), fill=COLORS[self.pen])
    def rectangle(self, x, y, w, h): self.d.rectangle((x, y, x + w - 1, y + h - 1), fill=COLORS[self.pen])
    def line(self, x1, y1, x2, y2): self.d.line((x1, y1, x2, y2), fill=COLORS[self.pen])
    def measure_text(self, t, scale=1): return 8 * scale * len(t)
    def text(self, t, x, y, scale=1):
        small = Image.new("RGB", (8 * len(t) or 1, 8), "white"); ImageDraw.Draw(small).text((0, -1), t, fill=(0, 0, 0), font=ImageFont.load_default(8))
        mask = small.convert("L").point(lambda v: 255 - v)
        big = mask.resize((small.width * scale, 8 * scale), Image.NEAREST)
        self.img.paste(Image.new("RGB", big.size, COLORS[self.pen]), (x, y), big)
    def update(self): pass


doc = json.load(open(sys.argv[1]))
f = Fake()
draw.draw_page(f, doc, {"black": 0, "white": 1, "yellow": 2, "red": 3, "blue": 5, "green": 6},
               draw.PAGE_BUTTON.get(doc["page"], -1))
f.img.save(sys.argv[2])
