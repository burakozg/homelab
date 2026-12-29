# main.py - Homelab dashboard, Inky Frame 7.3" (Pico 2 W)
#
# Battery-first, same scheme as the family calendar: the board is powered OFF
# between wakes. Two things wake it:
#   - the RTC alarm at 05:00 local (after the 04:30 nightly build): show Home,
#   - a front button, latched in the shift register at power-on.
# It never cycles on its own: every extra wake is a WiFi connect plus a full
# e-ink refresh, which is the whole power budget.
#
#   A = Home Assistant (worked out now)     D = Code and spend (prepared)
#   B = Servers and network (now)           E = Outlook (prepared)
#   C = Backups (re-checked now)
# Pressing the button of the page that is open goes back to Home.
# On USB power VSYS cannot be cut, so execution falls through to a polling loop.

import time
import inky_frame
from picographics import PicoGraphics, DISPLAY_INKY_FRAME_7

import draw
import net
import localtime_helper

display = PicoGraphics(DISPLAY_INKY_FRAME_7)
STATE_FILE = "state.txt"
WAKE_HOUR = 5     # local time, minute 00
PENS = {"black": 0, "white": 1, "yellow": 2, "red": 3, "blue": 5, "green": 6}
BUTTON_PAGE = {"a": "ha", "b": "servers", "c": "backups", "d": "dev", "e": "outlook"}
LIVE = ("ha", "servers", "backups")


def load_state():
    try:
        with open(STATE_FILE) as f:
            return f.read().strip() or "home"
    except Exception:
        return "home"


def save_state(page):
    try:
        with open(STATE_FILE, "w") as f:
            f.write(page)
    except Exception:
        pass


def clock_valid():
    return time.localtime()[0] >= 2025


def arm_wake_alarm():
    rtc = inky_frame.rtc
    try:
        rtc.clear_timer_flag()
        rtc.unset_timer()
        rtc.clear_alarm_flag()
        if not clock_valid():
            rtc.set_timer(60, ttp=rtc.TIMER_TICK_1_OVER_60HZ)   # retry in an hour
            rtc.enable_timer_interrupt(True)
            return
        utc_hour = (WAKE_HOUR - localtime_helper.tz_offset_hours()) % 24
        rtc.set_alarm(0, 0, utc_hour)
        rtc.enable_alarm_interrupt(True)
    except Exception as e:
        print("Alarm arm failed:", e)


def wake_button():
    for name, btn in (("a", inky_frame.button_a), ("b", inky_frame.button_b),
                      ("c", inky_frame.button_c), ("d", inky_frame.button_d),
                      ("e", inky_frame.button_e)):
        try:
            if btn.read():
                return name
        except Exception:
            pass
    return None


def led(button):
    """The LED of the button that caused this wake (None: RTC alarm, no LED)."""
    return {"a": inky_frame.button_a, "b": inky_frame.button_b, "c": inky_frame.button_c,
            "d": inky_frame.button_d, "e": inky_frame.button_e}.get(button)


def show(page, button=None):
    lamp = led(button)
    if lamp:
        lamp.led_on()
    ok = net.connect_wifi()
    doc, offline = (net.fetch_page(page, page in LIVE) if ok else (None, True))
    if lamp:
        lamp.led_off()
    if clock_valid():
        try:
            inky_frame.pico_rtc_to_pcf()
        except Exception as e:
            print("PCF sync failed:", e)
    if doc is None:
        display.set_pen(1)
        display.clear()
        display.set_pen(3)
        display.text("No data available", 20, 180, scale=3)
        display.set_pen(0)
        display.text("WiFi or the dashboard server is down.", 20, 230, scale=2)
        display.update()
        return
    draw.draw_page(display, doc, PENS, draw.PAGE_BUTTON.get(page, -1), offline)


def pick(button, current):
    """Which page this wake shows."""
    if button is None:
        return "home"                       # RTC alarm, cold boot, USB reset
    target = BUTTON_PAGE[button]
    return "home" if target == current else target


def usb_loop(current):
    while True:
        btn = None
        deadline = time.time() + 3600
        while time.time() < deadline and btn is None:
            for name, b in (("a", inky_frame.button_a), ("b", inky_frame.button_b),
                            ("c", inky_frame.button_c), ("d", inky_frame.button_d),
                            ("e", inky_frame.button_e)):
                if b.is_pressed:
                    btn = name
                    break
            time.sleep(0.1)
        current = pick(btn, current)
        show(current, btn)
        save_state(current)
        net.disconnect_wifi()
        time.sleep(0.5)


def run():
    try:
        if inky_frame.rtc.datetime()[0] >= 2025:
            inky_frame.pcf_to_pico_rtc()
    except Exception:
        pass
    btn = wake_button()
    current = pick(btn, load_state())
    show(current, btn)
    save_state(current)
    net.disconnect_wifi()
    arm_wake_alarm()
    time.sleep(0.1)
    inky_frame.turn_off()
    usb_loop(current)     # still running: we are on USB power


run()
