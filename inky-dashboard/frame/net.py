# net.py - WiFi + fetch one page, with the last good copy of each page as fallback.
import json
import time

import network
import urequests

import secrets

WIFI_TIMEOUT = 20
FETCH_RETRIES = 3
FETCH_DELAY = 5
# Prepared pages are a file download; live ones run probes on the server.
TIMEOUT = {"home": 15, "dev": 15, "outlook": 15, "backups": 45, "ha": 30, "servers": 60}
_wlan = network.WLAN(network.STA_IF)


def connect_wifi():
    _wlan.active(True)
    if _wlan.isconnected():
        return True
    _wlan.connect(secrets.WIFI_SSID, secrets.WIFI_PASSWORD)
    for _ in range(WIFI_TIMEOUT):
        if _wlan.isconnected():
            try:
                import ntptime
                ntptime.settime()
            except Exception as e:
                print("NTP failed:", e)
            return True
        time.sleep(1)
    return False


def _cache_name(page):
    return "cache_" + page + ".json"


def fetch_page(page, live):
    """(doc, offline). Falls back to this page's last good copy, else (None, True)."""
    url = "{}/page/{}?live={}".format(secrets.DASH_URL, page, 1 if live else 0)
    for attempt in range(1, FETCH_RETRIES + 1):
        try:
            r = urequests.get(url, headers={"X-Inky-Token": secrets.DASH_TOKEN},
                              timeout=TIMEOUT.get(page, 30))
            if r.status_code == 200:
                doc = r.json()
                r.close()
                try:
                    with open(_cache_name(page), "w") as f:
                        json.dump(doc, f)
                except Exception as e:
                    print("cache save failed:", e)
                return doc, False
            print("HTTP", r.status_code)
            r.close()
        except Exception as e:
            print("fetch error:", e)
        if attempt < FETCH_RETRIES:
            time.sleep(FETCH_DELAY)
    try:
        with open(_cache_name(page)) as f:
            return json.load(f), True
    except Exception:
        return None, True


def disconnect_wifi():
    """Radio fully off: idle connected WiFi costs ~20 mA."""
    try:
        _wlan.disconnect()
        _wlan.active(False)
        try:
            _wlan.deinit()
        except Exception:
            pass
    except Exception:
        pass
