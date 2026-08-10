#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/capture/base.py
Gemeinsame ADB-Verbindung, Game-Navigation und Screenshot-Logik.
"""

import concurrent.futures
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from PIL import Image

# ============================================================
# PFADE
# ============================================================
BASE_DIR    = os.path.expanduser("~/lastwar")
CAPTURE_DIR = os.path.join(BASE_DIR, "captures")
SHOT_DIR    = os.path.join(BASE_DIR, "screenshots")
LOG_FILE    = os.path.join(BASE_DIR, "capture.log")
LOCK_FILE   = os.path.join(BASE_DIR, "capture.lock")
REF_DIR     = os.path.join(BASE_DIR, "refs")
REF_QUIT    = os.path.join(REF_DIR, "ref_quit.png")

# ============================================================
# KONFIGURATION
# ============================================================
ADB       = "adb"
PACKAGE   = "com.fun.lastwar.gp"
TABLET_IP = os.environ.get("LASTWAR_TABLET_IP", "192.168.178.98")

SCR_W = 600
SCR_H = 1024

GAME_START_WAIT_SECONDS  = 120
POST_CITY_SETTLE_SECONDS = 20
POST_TAP_WAIT_SECONDS    = 0.35
POST_BACK_WAIT_SECONDS   = 1.5
POST_CANCEL_WAIT_SECONDS = 2.0
RESET_SCROLL_COUNT       = 12
RESET_SCROLL_PAUSE       = 1.3
QUIT_MAX_DHASH_DISTANCE  = 8
QUIT_CANCEL_X            = 217
QUIT_CANCEL_Y            = 567

# Story-/Charakter-Dialog (z.B. Monica): weiße Textbox unten.
# City ohne Dialog ~3% Weißanteil, mit Dialog ~27–32%.
CHAR_DIALOG_WHITE_RATIO  = 0.15
CHAR_DIALOG_TAP_X_RATIO  = 0.50
CHAR_DIALOG_TAP_Y_RATIO  = 0.88
POST_CHAR_DIALOG_WAIT_SECONDS = 1.0

# Login-/Connection-Error (TIPS, E124): gelb „Contact Us“ + blau „Reconnect“.
# BACK hilft nicht – Reconnect tippen und neu laden lassen.
CONN_ERR_YELLOW_MIN = 200
CONN_ERR_BLUE_MIN   = 200
RECONNECT_X         = 395
RECONNECT_Y         = 566
POST_RECONNECT_WAIT_SECONDS = 20.0

# Event-Popup (z.B. „Blood Night Descends“): City-Cyan bleibt sichtbar →
# match_city_state True, aber Ranking-Navigation landet auf dem Overlay.
EVENT_POPUP_RED_MIN  = 1500
EVENT_POPUP_BLUE_MIN = 1500
EVENT_POPUP_CLOSE_X  = 528
EVENT_POPUP_CLOSE_Y  = 158
POST_EVENT_POPUP_WAIT_SECONDS = 2.0

# TIPS-Dialog mit rotem Confirm (z.B. „account active on different device“).
TIPS_CONFIRM_RED_MIN = 800
TIPS_CONFIRM_X       = 299
TIPS_CONFIRM_Y       = 584
POST_TIPS_CONFIRM_WAIT_SECONDS = 3.0

DEBUG   = False
DRY_RUN = False

os.makedirs(BASE_DIR,    exist_ok=True)
os.makedirs(CAPTURE_DIR, exist_ok=True)
os.makedirs(SHOT_DIR,    exist_ok=True)

BERLIN_TZ = ZoneInfo("Europe/Berlin")

# ============================================================
# SPIELTAG (Reset 03:00 MEZ / 04:00 MESZ → vor Reset = Vortag)
# ============================================================
def game_now() -> datetime:
    """Aktuelle Zeit in Europe/Berlin (für Cron + Spieltag)."""
    return datetime.now(BERLIN_TZ)


def game_reset_hour() -> int:
    """Stunde des Tages-/Wochenresets in Europe/Berlin (3 Winter, 4 Sommer)."""
    return 4 if game_now().dst() else 3


def reset_hour_at(when: datetime) -> int:
    """Reset-Stunde (3/4) für einen Zeitpunkt in Europe/Berlin."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=BERLIN_TZ)
    else:
        when = when.astimezone(BERLIN_TZ)
    return 4 if when.dst() else 3


def game_date_at(when: datetime) -> date:
    """Spieltag (date) zum Zeitpunkt ``when`` in Europe/Berlin."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=BERLIN_TZ)
    else:
        when = when.astimezone(BERLIN_TZ)
    if when.hour < reset_hour_at(when):
        return (when - timedelta(days=1)).date()
    return when.date()


def game_date() -> str:
    return game_date_at(game_now()).strftime("%Y-%m-%d")


def minutes_before_reset(minutes: int = 10) -> tuple[int, int]:
    """Cron-(Stunde, Minute) ``minutes`` vor dem nächsten Reset (für Doku/Planung)."""
    h = game_reset_hour()
    total = h * 60 - minutes
    if total < 0:
        total += 24 * 60
    return total // 60, total % 60


def parse_berlin_time(iso: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(iso)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=BERLIN_TZ)
    return dt.astimezone(BERLIN_TZ)


def vs_capture_valid(captured_at: datetime, tag_datum: str) -> bool:
    """True wenn VS für ``tag_datum`` final/vollständig erfassbar war.

    - Abgeschlossene Spieltage (``tag_datum`` vor dem Spieltag zum Capture):
      Catch-up jederzeit gültig (auch tagsüber nach verpasstem Nacht-Cron).
    - Laufender Spieltag: nur im Nachtfenster vor Reset (Cron ~02:55).
    Tagsüber am noch laufenden ``tag_datum`` zählt nicht (Werte unvollständig).
    """
    if captured_at.tzinfo is None:
        captured_at = captured_at.replace(tzinfo=BERLIN_TZ)
    else:
        captured_at = captured_at.astimezone(BERLIN_TZ)

    try:
        tag_date = datetime.strptime(tag_datum, "%Y-%m-%d").date()
    except ValueError:
        return False

    gdate = game_date_at(captured_at)

    # Past completed game days: final standings, catch-up OK any time of day.
    if gdate > tag_date:
        return True

    # Current game day: only the pre-reset night window has final values.
    if gdate == tag_date and captured_at.hour < reset_hour_at(captured_at):
        return True

    return False


# ============================================================
# LOGGING
# ============================================================
def log(msg: str) -> None:
    ts  = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out = f"[{ts}] {msg}"
    print(out)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(out + "\n")

def debug_log(msg: str) -> None:
    if DEBUG:
        log(f"[DEBUG] {msg}")

# ============================================================
# LOCK
# ============================================================
@contextmanager
def file_lock(lock_path: str):
    import fcntl
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode("utf-8"))
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:
            pass
        os.close(fd)

# ============================================================
# ADB
# ============================================================
_ADB_NO_SERIAL = {
    "connect", "disconnect", "devices", "start-server", "kill-server",
    "wait-for-device", "pair", "mdns", "version", "help", "tcpip",
}


def _adb_raw(*args) -> subprocess.CompletedProcess:
    return subprocess.run([ADB] + list(args), capture_output=True, text=True)


def adb(*args) -> subprocess.CompletedProcess:
    """ADB-Aufruf. Wählt automatisch USB/:5555 wenn mehrere Geräte hängen."""
    cmd = list(args)
    if cmd and cmd[0] not in _ADB_NO_SERIAL and cmd[0] != "-s":
        serial = adb_target_serial()
        if serial:
            cmd = ["-s", serial, *cmd]
    return _adb_raw(*cmd)


def adb_target_serial() -> str | None:
    """Bevorzugtes Gerät: USB, sonst :5555 (kein offline/wireless-Müll)."""
    for ln in _adb_device_lines():
        parts = ln.split()
        if len(parts) >= 2 and parts[1] == "offline" and ":" in parts[0]:
            _adb_raw("disconnect", parts[0])
    usb = usb_adb_serial()
    if usb:
        return usb
    target = f"{TABLET_IP}:5555"
    if _adb_serial_ready(target):
        return target
    return None



def ping_tablet() -> bool:
    result = subprocess.run(
        ["ping", "-c", "1", "-W", "2", TABLET_IP],
        capture_output=True, text=True
    )
    return result.returncode == 0

def _adb_device_lines() -> list[str]:
    out = _adb_raw("devices", "-l").stdout or ""
    return [ln for ln in out.splitlines()[1:] if ln.strip()]


def _adb_serial_ready(serial: str) -> bool:
    """True wenn Gerät als 'device' (nicht unauthorized/offline) gelistet ist."""
    for ln in _adb_device_lines():
        if not ln.startswith(serial):
            continue
        parts = ln.split()
        return len(parts) >= 2 and parts[1] == "device"
    return False


def usb_adb_serial() -> str | None:
    """USB-verbundenes ADB-Gerät (kein host:port)."""
    for ln in _adb_device_lines():
        parts = ln.split()
        if len(parts) < 2 or parts[1] != "device":
            continue
        serial = parts[0]
        if ":" in serial:  # tcp/ip Ziel
            continue
        return serial
    return None


def _enable_tcpip_5555(serial: str | None = None) -> bool:
    """Schaltet Netzwerk-ADB auf 5555 (überlebt bis Reboot)."""
    args = ["-s", serial, "tcpip", "5555"] if serial else ["tcpip", "5555"]
    r = adb(*args)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    log(f"adb tcpip 5555 ({serial or 'default'}): {out or 'ok'}")
    target = f"{TABLET_IP}:5555"
    # adbd startet neu – USB fällt kurz weg; mehrfach :5555 + USB prüfen
    for i in range(12):
        time.sleep(1)
        adb("connect", target)
        if _adb_serial_ready(target):
            log("ADB Netzwerk :5555 aktiv ✓")
            return True
        if serial and _adb_serial_ready(serial):
            # USB schon wieder da, tcpip evtl. noch nicht listen
            continue
    log("ADB Netzwerk :5555 nicht erreichbar (noch)")
    return False


def find_adb_wireless_port() -> int:
    """Findet den Wireless-Debugging-Connect-Port und prüft, dass ADB antwortet."""
    def check(port):
        try:
            with socket.create_connection((TABLET_IP, port), timeout=0.5):
                return port
        except OSError:
            return 0

    log("Scanne ADB Wireless Port...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=500) as ex:
        results = list(ex.map(check, range(30000, 50000)))
    candidates = sorted({p for p in results if p > 0})
    if not candidates:
        log("Kein ADB Wireless Port gefunden")
        return 0

    log(f"Offene Ports: {candidates} – prüfe ADB-Connect...")
    # WICHTIG: kein globales adb disconnect – das reißt USB-Verbindungen ab.
    for port in candidates:
        target = f"{TABLET_IP}:{port}"
        result = adb("connect", target)
        out = ((result.stdout or "") + (result.stderr or "")).strip().lower()
        if "connected to" in out or "already connected to" in out:
            if _adb_serial_ready(target):
                log(f"ADB Wireless Port gefunden: {port} ✓")
                return port
            log(f"Port {port}: verbunden, aber nicht bereit")
            adb("disconnect", target)
        else:
            log(f"Port {port}: kein ADB ({out or 'keine Antwort'})")
            adb("disconnect", target)
    log("Kein nutzbarer ADB Wireless Port (offen, aber Connect fehlgeschlagen)")
    return 0


def adb_verbinden() -> bool:
    """Stellt ADB her – USB zuerst (zuverlässig), dann :5555, dann Wireless-Scan.

    Zuverlässige Betriebsart: USB-Kabel Pi↔Tablet dauerhaft stecken.
    Nach USB-Connect wird zusätzlich tcpip 5555 aktiviert (Fallback bis Reboot).
    """
    adb("start-server")
    time.sleep(0.5)

    usb = usb_adb_serial()
    if usb:
        log(f"ADB per USB verbunden: {usb} ✓")
        # tcpip nur wenn :5555 noch nicht live – sonst adbd unnötig neu starten
        if not _adb_serial_ready(f"{TABLET_IP}:5555"):
            _enable_tcpip_5555(usb)
        for _ in range(10):
            if usb_adb_serial() or _adb_serial_ready(f"{TABLET_IP}:5555"):
                return True
            time.sleep(1)
            adb("connect", f"{TABLET_IP}:5555")
        if usb_adb_serial():
            return True
        log("WARNUNG: USB war da, nach tcpip keine Session mehr")
        return False

    if ping_tablet():
        log(f"Tablet {TABLET_IP} erreichbar ✓")
        target = f"{TABLET_IP}:5555"
        result = adb("connect", target)
        out = ((result.stdout or "") + (result.stderr or "")).strip()
        if (("connected to" in out.lower() or "already connected to" in out.lower())
                and _adb_serial_ready(target)):
            log(f"ADB verbunden: {target} ✓")
            return True
    else:
        log(f"Tablet {TABLET_IP} nicht erreichbar (Ping)")

    port = find_adb_wireless_port()
    if port:
        target = f"{TABLET_IP}:{port}"
        log(f"ADB verbunden: {target} ✓")
        _enable_tcpip_5555(target)
        return True

    log("FEHLER: ADB Verbindung fehlgeschlagen "
        "(kein USB, kein :5555, kein Wireless-Port)")
    return False


def harden_tablet_network() -> None:
    """Tablet dauerhaft wach + WLAN an (Fire droppt sonst Idle-WLAN).

    Fire ignoriert ``svc power stayon true`` ohne Ladeanschluss (mStayOn=false).
    Deshalb: Batterie-Service auf USB/AC „plugged“ setzen (bis Reboot/reset),
    dann stay-on + Doze aus. Dediziertes Capture-Tablet – kein Alltagshandset.
    """
    if DRY_RUN:
        return
    # Fake „eingesteckt“, sonst bleibt mStayOn=false und WLAN stirbt im Idle.
    adb("shell", "dumpsys", "battery", "set", "usb", "1")
    adb("shell", "dumpsys", "battery", "set", "ac", "1")
    # 7 = AC|USB|Wireless → Display an solange „plugged“
    adb("shell", "settings", "put", "global", "stay_on_while_plugged_in", "7")
    adb("shell", "svc", "power", "stayon", "true")
    # 2 = WIFI_SLEEP_POLICY_NEVER
    adb("shell", "settings", "put", "global", "wifi_sleep_policy", "2")
    adb("shell", "settings", "put", "global", "wifi_wakeup_enabled", "1")
    adb("shell", "settings", "put", "system", "screen_off_timeout", "2147483647")
    adb("shell", "settings", "put", "system", "screen_brightness", "5")
    adb("shell", "dumpsys", "deviceidle", "disable")
    adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
    adb("shell", "echo", "lw-keepalive")
    debug_log("Tablet wachgehalten (fake-plug + stayon + doze off)")


def keep_tablet_awake() -> bool:
    """Verbinden und Wachhalte-Settings setzen. True wenn ADB OK."""
    if not adb_verbinden():
        return False
    harden_tablet_network()
    return True


def adb_healthcheck() -> dict:
    """Prüft ADB und liefert Status für Cron/Notify."""
    status = {
        "ok": False,
        "via": "",
        "detail": "",
        "usb": False,
        "tcp5555": False,
    }
    ok = adb_verbinden()
    usb = bool(usb_adb_serial())
    tcp = _adb_serial_ready(f"{TABLET_IP}:5555")
    # Nach tcpip kurz nachziehen
    if ok and not usb and not tcp:
        time.sleep(2)
        adb("connect", f"{TABLET_IP}:5555")
        usb = bool(usb_adb_serial())
        tcp = _adb_serial_ready(f"{TABLET_IP}:5555")

    status["usb"] = usb
    status["tcp5555"] = tcp
    if usb or tcp:
        status["ok"] = True
        if usb and tcp:
            status["via"] = "usb+tcp5555"
            status["detail"] = f"USB + {TABLET_IP}:5555"
        elif usb:
            status["via"] = "usb"
            status["detail"] = "USB"
        else:
            status["via"] = "tcp5555"
            status["detail"] = f"{TABLET_IP}:5555"
        try:
            harden_tablet_network()
        except Exception as exc:  # noqa: BLE001 – Healthcheck darf nicht crashen
            log(f"WARNUNG: harden_tablet_network: {exc}")
        return status

    if ok:
        status["ok"] = True
        status["via"] = "wireless"
        status["detail"] = "wireless port"
        try:
            harden_tablet_network()
        except Exception as exc:  # noqa: BLE001
            log(f"WARNUNG: harden_tablet_network: {exc}")
        return status

    status["detail"] = "keine Verbindung"
    return status



def game_alive() -> bool:
    """True, wenn der Spielprozess läuft (erkennt native Crashes)."""
    r = adb("shell", "pidof", PACKAGE)
    return bool((r.stdout or "").strip())

def foreground_package() -> str:
    try:
        # Hinweis: Auf Fire OS liefert "dumpsys window windows" keine Focus-Zeilen,
        # nur "dumpsys window" enthält mCurrentFocus/mFocusedApp.
        res = adb("shell", "dumpsys", "window")
        for line in ((res.stdout or "") + (res.stderr or "")).splitlines():
            if "mCurrentFocus" in line or "mFocusedApp" in line:
                for part in reversed(line.split()):
                    if "/" in part and "." in part:
                        return part.split("/")[0]
    except Exception:
        pass
    return ""

# ============================================================
# INPUT
# ============================================================
def ensure_screen_on() -> None:
    adb("shell", "input", "keyevent", "224")
    time.sleep(0.5)

def press_back() -> None:
    adb("shell", "input", "keyevent", "4")
    time.sleep(0.8)

def tap(x: int, y: int) -> None:
    if DRY_RUN:
        return
    adb("shell", "input", "tap", str(int(x)), str(int(y)))
    time.sleep(POST_TAP_WAIT_SECONDS)

def swipe(x1: int, y1: int, x2: int, y2: int, duration: int = 450) -> None:
    adb("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration))
    time.sleep(1.0)

# ============================================================
# SCREENSHOTS
# ============================================================
def screenshot_to_path(path: str) -> None:
    remote = "/sdcard/lw_shot.png"
    adb("shell", "screencap", "-p", remote)
    adb("pull", remote, path)

def screenshot_temp(label: str) -> str:
    path = os.path.join(SHOT_DIR, f"{label}_{datetime.now().strftime('%H%M%S_%f')}.png")
    screenshot_to_path(path)
    return path

# ============================================================
# CITY-ERKENNUNG
# ============================================================
def match_city_state(image_path: str) -> tuple[bool, int, int]:
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        y_start = int(h * 0.88)
        cyan_left = cyan_right = 0
        for y in range(y_start, h):
            for x in range(0, w):
                r, g, b = img.getpixel((x, y))
                if r < 40 and g > 150 and b > 180:
                    if x < w * 0.25:
                        cyan_left += 1
                    elif x > w * 0.75:
                        cyan_right += 1
    ok = cyan_left > 50 and cyan_right > 50
    debug_log(f"City: cyan_links={cyan_left}, cyan_rechts={cyan_right}, ok={ok}")
    return ok, cyan_left, cyan_right


def match_character_dialog(image_path: str) -> bool:
    """Erkennt Story-/Charakter-Dialog (weiße Textbox unten, z.B. Monica).

    Blockiert die cyanen City-Buttons; BACK hilft nicht – Tap auf die Box.
    """
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        white = total = 0
        y0, y1 = int(h * 0.72), int(h * 0.95)
        x0, x1 = int(w * 0.05), int(w * 0.98)
        for y in range(y0, y1, 2):
            for x in range(x0, x1, 2):
                r, g, b = img.getpixel((x, y))
                total += 1
                if r > 220 and g > 220 and b > 215:
                    white += 1
    ratio = (white / total) if total else 0.0
    ok = ratio >= CHAR_DIALOG_WHITE_RATIO
    debug_log(f"Char-Dialog: white_ratio={ratio:.3f}, ok={ok}")
    return ok


def dismiss_character_dialog(image_path: str | None = None) -> None:
    """Tippt in die Dialog-Textbox (Weiter/Schließen)."""
    w, h = SCR_W, SCR_H
    if image_path:
        try:
            with Image.open(image_path) as img:
                w, h = img.size
        except OSError:
            pass
    x = int(w * CHAR_DIALOG_TAP_X_RATIO)
    y = int(h * CHAR_DIALOG_TAP_Y_RATIO)
    log(f"Charakter-Dialog – tippe ({x},{y})")
    tap(x, y)
    time.sleep(POST_CHAR_DIALOG_WAIT_SECONDS)


def match_connection_error(image_path: str) -> bool:
    """Erkennt Connection-Error-Dialog (TIPS / E124) anhand Contact-Us + Reconnect."""
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        yellow = blue = 0
        y0, y1 = int(h * 0.50), int(h * 0.60)
        x_yl0, x_yl1 = int(w * 0.20), int(w * 0.48)
        x_bl0, x_bl1 = int(w * 0.52), int(w * 0.80)
        for y in range(y0, y1, 2):
            for x in range(x_yl0, x_yl1, 2):
                r, g, b = img.getpixel((x, y))
                if r > 180 and g > 140 and b < 100:
                    yellow += 1
            for x in range(x_bl0, x_bl1, 2):
                r, g, b = img.getpixel((x, y))
                if b > 160 and b > r + 40 and b > g and g > 100 and r < 180:
                    blue += 1
    ok = yellow >= CONN_ERR_YELLOW_MIN and blue >= CONN_ERR_BLUE_MIN
    debug_log(f"Conn-Error: yellow={yellow}, blue={blue}, ok={ok}")
    return ok


def dismiss_connection_error() -> None:
    """Tippt Reconnect im E124-/Connection-Error-Dialog."""
    log(f"Connection-Error (E124) – tippe Reconnect ({RECONNECT_X},{RECONNECT_Y})")
    tap(RECONNECT_X, RECONNECT_Y)
    time.sleep(POST_RECONNECT_WAIT_SECONDS)


def match_event_popup(image_path: str) -> bool:
    """Erkennt zentriertes Event-Popup (roter Titel + blauer Details-Button)."""
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        red = blue = 0
        for y in range(int(h * 0.22), int(h * 0.36), 2):
            for x in range(int(w * 0.15), int(w * 0.85), 2):
                r, g, b = img.getpixel((x, y))
                if r > 150 and g < 90 and b < 90:
                    red += 1
        for y in range(int(h * 0.68), int(h * 0.78), 2):
            for x in range(int(w * 0.25), int(w * 0.75), 2):
                r, g, b = img.getpixel((x, y))
                if b > 150 and b > r + 30 and g > 80 and r < 140:
                    blue += 1
    ok = red >= EVENT_POPUP_RED_MIN and blue >= EVENT_POPUP_BLUE_MIN
    debug_log(f"Event-Popup: red={red}, blue={blue}, ok={ok}")
    return ok


def dismiss_event_popup() -> None:
    """Schließt Event-Popup über das X oben rechts."""
    log(f"Event-Popup – tippe X ({EVENT_POPUP_CLOSE_X},{EVENT_POPUP_CLOSE_Y})")
    tap(EVENT_POPUP_CLOSE_X, EVENT_POPUP_CLOSE_Y)
    time.sleep(POST_EVENT_POPUP_WAIT_SECONDS)


def match_tips_confirm(image_path: str) -> bool:
    """Erkennt TIPS-Dialog mit einzelnem rotem Confirm-Button (kein Contact/Reconnect)."""
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        red = yellow = blue = 0
        y0, y1 = int(h * 0.52), int(h * 0.62)
        for y in range(y0, y1, 2):
            for x in range(int(w * 0.22), int(w * 0.78), 2):
                r, g, b = img.getpixel((x, y))
                if r > 160 and g < 100 and b < 100:
                    red += 1
                if r > 180 and g > 140 and b < 100:
                    yellow += 1
                if b > 160 and b > r + 40 and b > g and g > 100 and r < 180:
                    blue += 1
    # E124 hat gelb+blau; Confirm-only hat großes Rot ohne die beiden Buttons.
    ok = red >= TIPS_CONFIRM_RED_MIN and yellow < CONN_ERR_YELLOW_MIN and blue < CONN_ERR_BLUE_MIN
    debug_log(f"Tips-Confirm: red={red}, yellow={yellow}, blue={blue}, ok={ok}")
    return ok


def dismiss_tips_confirm() -> None:
    """Tippt Confirm im TIPS-Dialog."""
    log(f"TIPS-Confirm – tippe Confirm ({TIPS_CONFIRM_X},{TIPS_CONFIRM_Y})")
    tap(TIPS_CONFIRM_X, TIPS_CONFIRM_Y)
    time.sleep(POST_TIPS_CONFIRM_WAIT_SECONDS)

# ============================================================
# DHASH / QUIT
# ============================================================
def dhash(img: Image.Image, size: int = 16) -> int:
    img    = img.convert("L").resize((size + 1, size))
    pixels = list(img.getdata())
    value  = 0
    for row in range(size):
        rs = row * (size + 1)
        for col in range(size):
            value = (value << 1) | (1 if pixels[rs + col] > pixels[rs + col + 1] else 0)
    return value

def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()

REF_HASH_QUIT = None

def init_refs() -> None:
    global REF_HASH_QUIT
    if os.path.exists(REF_QUIT):
        with Image.open(REF_QUIT) as img:
            img  = img.convert("RGB")
            w, h = img.size
            crop = img.crop((int(w*0.15), int(h*0.18), int(w*0.85), int(h*0.82)))
            REF_HASH_QUIT = dhash(crop)
        log("ref_quit.png geladen ✓")
    else:
        log("WARNUNG: ref_quit.png fehlt")

def match_quit(image_path: str) -> bool:
    if REF_HASH_QUIT is None:
        return False
    with Image.open(image_path) as img:
        img  = img.convert("RGB")
        w, h = img.size
        crop = img.crop((int(w*0.15), int(h*0.18), int(w*0.85), int(h*0.82)))
        cur  = dhash(crop)
    return hamming(cur, REF_HASH_QUIT) <= QUIT_MAX_DHASH_DISTANCE

# ============================================================
# STATE MACHINE
# ============================================================
def hard_restart_game() -> bool:
    log("Beende Spiel hart...")
    adb("shell", "am", "force-stop", PACKAGE)
    time.sleep(3)
    log("Starte Spiel neu...")
    adb("shell", "monkey", "-p", PACKAGE, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(5)
    log(f"Warte {GAME_START_WAIT_SECONDS}s auf Ladescreen...")
    rest = GAME_START_WAIT_SECONDS
    while rest > 0:
        log(f"  noch {rest}s...")
        chunk = min(10, rest)
        time.sleep(chunk)
        rest -= chunk
    return True


def stop_game() -> None:
    """Beendet Last War nach abgeschlossenem Capture (force-stop + Home)."""
    if DRY_RUN:
        log("[DRY-RUN] Spiel würde beendet werden")
        return
    if not game_alive():
        log("Last War läuft nicht – nichts zu beenden")
        return
    log("Beende Last War...")
    adb("shell", "am", "force-stop", PACKAGE)
    time.sleep(1)
    adb("shell", "input", "keyevent", "3")  # KEYCODE_HOME
    log("Last War beendet ✓")

def ensure_city_view(max_cycles: int = 24) -> bool:
    for cycle in range(1, max_cycles + 1):
        pkg = foreground_package()
        if pkg != PACKAGE:
            log(f"Last War nicht im Vordergrund ({pkg or 'unbekannt'}) – starte")
            adb("shell", "monkey", "-p", PACKAGE, "-c", "android.intent.category.LAUNCHER", "1")
            time.sleep(12)
            continue

        shot = screenshot_temp(f"city_guard_{cycle}")
        city_ok, cl, cr = match_city_state(shot)
        # Event-Popup liegt über der City; Cyan-Buttons bleiben sichtbar.
        # Vor „City ok“ erst schließen, sonst landen Captures auf dem Overlay.
        if match_event_popup(shot):
            log(f"Event-Popup erkannt (cyan_links={cl}, cyan_rechts={cr}) – schließe")
            dismiss_event_popup()
            continue
        if match_tips_confirm(shot):
            log(f"TIPS-Confirm erkannt (cyan_links={cl}, cyan_rechts={cr})")
            dismiss_tips_confirm()
            continue
        if city_ok:
            log(f"City erkannt ✓ (cyan_links={cl}, cyan_rechts={cr})")
            return True
        if match_quit(shot):
            log("Quit-Dialog – Cancel")
            tap(QUIT_CANCEL_X, QUIT_CANCEL_Y)
            time.sleep(POST_CANCEL_WAIT_SECONDS)
            continue
        # Login Connection-Error (E124): BACK schließt den Dialog nicht –
        # Reconnect tippen und Ladevorgang abwarten.
        if match_connection_error(shot):
            log(f"Keine City (cyan_links={cl}, cyan_rechts={cr}) – Connection-Error")
            dismiss_connection_error()
            continue
        # Story-Charakter (Monica etc.): weiße Textbox verdeckt City-Cyan.
        # Sofort tippen – BACK und reines Warten bringen nichts.
        if match_character_dialog(shot):
            log(f"Keine City (cyan_links={cl}, cyan_rechts={cr}) – Charakter-Dialog")
            dismiss_character_dialog(shot)
            continue

        # Spiel ist im Vordergrund, aber noch keine City → Ladescreen/Popup.
        # Erst ein paar Zyklen geduldig warten (Spiel lädt), dann BACK versuchen.
        if cycle <= 6:
            log(f"Keine City (cyan_links={cl}, cyan_rechts={cr}) – warte (lädt)")
            time.sleep(8)
        else:
            log(f"Keine City (cyan_links={cl}, cyan_rechts={cr}) – BACK")
            press_back()
            time.sleep(POST_BACK_WAIT_SECONDS)

    log("FEHLER: City konnte nicht hergestellt werden")
    return False

def spiel_vorbereiten(force_restart: bool = True) -> bool:
    if not adb_verbinden():
        return False
    ensure_screen_on()
    if force_restart:
        hard_restart_game()
    if not ensure_city_view():
        return False
    # Nach City-Erkennung kurz warten: Spiel lädt nach dem Splash noch Assets
    # nach. Direktes Antippen der Ranking-Liste löst sonst den nativen Crash aus.
    log(f"Settle {POST_CITY_SETTLE_SECONDS}s nach City...")
    time.sleep(POST_CITY_SETTLE_SECONDS)
    harden_tablet_network()
    adb("shell", "settings", "put", "system", "screen_brightness", "10")
    log("Spiel vorbereitet ✓")
    return True

# ============================================================
# SCROLLS
# ============================================================
def scan_scroll_down() -> None:
    swipe(SCR_W // 2, int(SCR_H * 0.62), SCR_W // 2, int(SCR_H * 0.48), 450)


def scan_scroll_down_vs() -> None:
    # Konservativ: ~2 Zeilen pro Scroll, kein Überspringen
    swipe(SCR_W // 2, int(SCR_H * 0.62), SCR_W // 2, int(SCR_H * 0.45), 450)

def reset_scroll_up() -> None:
    swipe(SCR_W // 2, int(SCR_H * 0.28), SCR_W // 2, int(SCR_H * 0.82), 500)

def scan_scroll_up() -> None:
    swipe(SCR_W // 2, int(SCR_H * 0.38), SCR_W // 2, int(SCR_H * 0.62), 450)


def reset_list_to_top(label: str) -> None:
    log(f"Reset {label} ({RESET_SCROLL_COUNT}x nach oben)")
    for i in range(RESET_SCROLL_COUNT):
        reset_scroll_up()
        time.sleep(RESET_SCROLL_PAUSE)
    log(f"{label} Reset ✓")

# ============================================================
# CAPTURE SCREENSHOTS (automatisches Listenende)
# ============================================================
def _list_hash(image_path: str) -> int:
    with Image.open(image_path) as img:
        img  = img.convert("RGB")
        w, h = img.size
        crop = img.crop((int(w*0.10), int(h*0.18), int(w*0.90), int(h*0.83)))
        return dhash(crop)


def capture_screenshots(prefix: str, max_shots: int = 60, direction: str = "down",
                        force_full_run: bool = False, progress_threshold: int = 8,
                        min_shots: int = 0) -> list[str]:
    """
    Scrollt bis Listenende oder max_shots.
    Listenende: dhash-Distanz < progress_threshold nach mehreren aufeinanderfolgenden
    Scrolls ohne sichtbare Änderung (bei ``down_vs`` strenger: 5 statt 3).
    ``min_shots``: frühes Listenende erst nach dieser Anzahl Screens erlauben
    (VS braucht ~35+ Shots für ~95 Allianz-Mitglieder).
    direction: "down" (Standard) oder "down_vs" (kleinere Schritte für VS-Liste)
    """
    day_dir = os.path.join(CAPTURE_DIR, datetime.now().strftime("%Y%m%d"))
    os.makedirs(day_dir, exist_ok=True)
    shots       = []
    prev_hash   = None
    no_progress = 0
    stall_limit = 5 if direction == "down_vs" else 3

    for i in range(max_shots):
        shot_path = os.path.join(day_dir, f"{prefix}_{i:02d}.png")
        screenshot_to_path(shot_path)
        shots.append(shot_path)
        log(f"{prefix}: Screenshot {i+1}")

        curr_hash = _list_hash(shot_path)

        if prev_hash is not None and not force_full_run and i + 1 >= min_shots:
            dist = hamming(prev_hash, curr_hash)
            debug_log(f"{prefix}: dhash-Distanz={dist}")
            if dist < progress_threshold:
                no_progress += 1
                if no_progress >= stall_limit:
                    log(f"{prefix}: Listenende erkannt – Capture beendet")
                    break
            else:
                no_progress = 0

        prev_hash = curr_hash

        if i < max_shots - 1:
            if direction == "down_vs":
                scan_scroll_down_vs()
            elif direction == "up":
                scan_scroll_up()
            else:
                scan_scroll_down()
            time.sleep(1.4)

    return shots

# ============================================================
# MANIFEST
# ============================================================
def save_manifest(data: dict, prefix: str) -> str:
    day_dir = os.path.join(CAPTURE_DIR, datetime.now().strftime("%Y%m%d"))
    os.makedirs(day_dir, exist_ok=True)
    path = os.path.join(day_dir, f"{prefix}_{datetime.now().strftime('%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    log(f"Manifest gespeichert: {path}")
    return path
