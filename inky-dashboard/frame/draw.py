# draw.py - paint a dashboard page (see ../build.py for its shape).
# The server decided what goes where; this only paints rectangles and text.

TONE_PEN = {"good": "green", "warn": "yellow", "bad": "red", "info": "blue", "": "black"}
LABELS = ["Home Assistant", "Servers", "Backups", "Dev & spend", "Outlook"]
PAGE_BUTTON = {"ha": 0, "servers": 1, "backups": 2, "dev": 3, "outlook": 4}
ON_FILL_WHITE = ("green", "red", "blue")   # tones whose bar needs white text


def _clip(display, text, width, scale):
    if display.measure_text(text, scale) <= width:
        return text
    while text and display.measure_text(text + "..", scale) > width:
        text = text[:-1]
    return text + ".."


def _tile(display, pens, t, W):
    x, y, w, h = t["r"]
    tone = TONE_PEN.get(t.get("tone", ""), "black")
    display.set_pen(pens["black"])
    display.rectangle(x, y, w, h)
    display.set_pen(pens["white"])
    display.rectangle(x + 2, y + 2, w - 4, h - 4)

    top = y + 8
    if t.get("title"):
        display.set_pen(pens[tone])
        display.rectangle(x + 2, y + 2, w - 4, 30)
        display.set_pen(pens["white"] if tone in ON_FILL_WHITE else pens["black"])
        display.text(t["title"], x + 10, y + 9, scale=2)
        big = t.get("big")
        if big:
            bw = display.measure_text(big, 3)
            display.text(big, x + w - bw - 12, y + 7, scale=3)
        top = y + 40

    avail = w - 20
    ly = top
    # One size per tile: 2 if every line fits, else 1. Mixed sizes in a tile read as noise.
    scale = 2 if all(display.measure_text(l[0], 2) <= avail for l in t.get("lines", [])) else 1
    for ln in t.get("lines", []):
        if ly > y + h - 18:
            break
        text = _clip(display, ln[0], avail, scale)
        display.set_pen(pens[TONE_PEN.get(ln[1], "black")] if ln[1] in ("bad", "good") else pens["black"])
        if ln[1] == "warn":
            display.set_pen(pens["black"])
        display.text(text, x + 10, ly + (4 if scale == 1 else 0), scale=scale)
        if len(ln) > 2 and ln[2] is not None:
            display.set_pen(pens["black"])
            display.rectangle(x + 10, ly + 19, avail, 5)
            display.set_pen(pens["white"])
            display.rectangle(x + 11, ly + 20, avail - 2, 3)
            display.set_pen(pens[TONE_PEN.get(ln[1], "black")] if ln[1] else pens["black"])
            display.rectangle(x + 11, ly + 18, int((avail - 2) * ln[2]), 3)
            ly += 8
        ly += 21

    sp = t.get("spark")
    if sp:
        sw, sh = 150, 50
        sx, sy = x + w - sw - 12, y + h - sh - 10
        lo, hi = min(sp), max(sp)
        span = (hi - lo) or 1
        display.set_pen(pens["black"])
        prev = None
        for i, v in enumerate(sp):
            px = sx + int(i * (sw - 1) / (len(sp) - 1))
            py = sy + sh - 1 - int((v - lo) * (sh - 1) / span)
            if prev:
                display.line(prev[0], prev[1], px, py)
            prev = (px, py)


def draw_page(display, doc, pens, active, offline=False):
    W, H = display.get_bounds()
    display.set_pen(pens["white"])
    display.clear()
    display.set_font("bitmap8")

    display.set_pen(pens["black"])
    display.text(doc.get("title", ""), 6, 5, scale=3)
    right = "{}  {}".format(doc.get("date", ""), doc.get("asof", ""))
    display.text(right, W - display.measure_text(right, 2) - 6, 9, scale=2)

    for t in doc.get("tiles", []):
        _tile(display, pens, t, W)

    display.set_pen(pens["black"])
    display.line(0, H - 17, W, H - 17)
    slot = W // len(LABELS)
    for i, label in enumerate(LABELS):
        tw = display.measure_text(label, 1)
        x = i * slot + (slot - tw) // 2
        y = H - 10
        if i == active:
            display.set_pen(pens["black"])
            display.rectangle(x - 4, y - 3, tw + 8, 13)
            display.set_pen(pens["white"])
        else:
            display.set_pen(pens["black"])
        display.text(label, x, y, scale=1)

    if offline:
        display.set_pen(pens["red"])
        display.rectangle(W // 2 - 40, 2, 80, 22)
        display.set_pen(pens["white"])
        display.text("OFFLINE", W // 2 - 36, 6, scale=2)
    display.update()
