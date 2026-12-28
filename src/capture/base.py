#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/capture/base.py
Gemeinsame ADB-Verbindung, Game-Navigation und Screenshot-Logik.
"""

import concurrent.futures
import fcntl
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
# Fire HD 10 (KFTUWI, 1200×1920). Legacy Fire 7: LASTWAR_TABLET_IP=192.168.178.98
TABLET_MODEL = "KFTUWI"
# Fire OS randomises the WLAN MAC, so the DHCP lease (and IP) changes now and
# then. The last discovered IP is cached here; env var still wins.
TABLET_IP_FILE = os.path.join(BASE_DIR, "config", "tablet_ip.txt")
TABLET_IP_DEFAULT = "192.168.178.151"


def _initial_tablet_ip() -> str:
    env = os.environ.get("LASTWAR_TABLET_IP")
    if env:
        return env
    try:
        with open(TABLET_IP_FILE, encoding="utf-8") as f:
            cached = f.read().strip()
        if cached:
            return cached
    except OSError:
        pass
    return TABLET_IP_DEFAULT


TABLET_IP = _initial_tablet_ip()
# Wireless-Debug-Port wechselt nach Tablet-Reboot (Dev-Options neu pairen).
TABLET_TCP_PORT = int(os.environ.get("LASTWAR_TABLET_TCP_PORT", "5555"))
TABLET_WIRELESS_PORT = int(os.environ.get("LASTWAR_TABLET_PORT", "37485"))

SCR_W = 1200
SCR_H = 1920


def _tablet_serial(port: int) -> str:
    return f"{TABLET_IP}:{port}"


def _tablet_tcp_serial() -> str:
    return _tablet_serial(TABLET_TCP_PORT)


def _tablet_wireless_serial() -> str:
    return _tablet_serial(TABLET_WIRELESS_PORT)

GAME_START_WAIT_SECONDS  = 120
# Kurz halten: mit lastwar-fg thrash+LMK während langem Settle (Logcat 2026-10-13).
POST_CITY_SETTLE_SECONDS = 8
POST_TAP_WAIT_SECONDS    = 0.35
POST_BACK_WAIT_SECONDS   = 1.5
POST_CANCEL_WAIT_SECONDS = 2.0
RESET_SCROLL_COUNT       = 12
RESET_SCROLL_PAUSE       = 1.3
QUIT_MAX_DHASH_DISTANCE  = 8
QUIT_CANCEL_X            = 434
QUIT_CANCEL_Y            = 1063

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
RECONNECT_X         = 790
RECONNECT_Y         = 1061
POST_RECONNECT_WAIT_SECONDS = 20.0

# Event-Popup (z.B. „Blood Night Descends“): City-Cyan bleibt sichtbar →
# match_city_state True, aber Ranking-Navigation landet auf dem Overlay.
EVENT_POPUP_RED_MIN  = 1500
EVENT_POPUP_BLUE_MIN = 1500
EVENT_POPUP_CLOSE_X  = 1056
EVENT_POPUP_CLOSE_Y  = 296
POST_EVENT_POPUP_WAIT_SECONDS = 2.0

# To-do List Overlay (Zombie Siege / Alliance Exercise): City-Cyan bleibt
# sichtbar, aber Taps treffen das Overlay bzw. den Chat darunter.
# HD10-City-Hintergrund bläst blueish auf ~6500; echtes Overlay deutlich höher.
TODO_LIST_BLUE_MIN   = 6800
TODO_LIST_WHITE_X_MIN = 300
TODO_LIST_GO_BLUE_MIN = 400
TODO_LIST_CLOSE_X    = 1048
TODO_LIST_CLOSE_Y    = 262
POST_TODO_LIST_WAIT_SECONDS = 1.5

# TIPS-Dialog mit rotem Confirm (z.B. „account active on different device“).
TIPS_CONFIRM_RED_MIN = 800
TIPS_CONFIRM_X       = 598
TIPS_CONFIRM_Y       = 1095
POST_TIPS_CONFIRM_WAIT_SECONDS = 3.0

# Titel-/Start-Screen nach Game-Update: großer cyan „Start“-Button.
# City hat unten rechts ebenfalls Cyan (WORLD) – Start-Screen nicht.
START_BTN_CYAN_MIN   = 800
START_BTN_TAP_X_RATIO = 0.50
START_BTN_TAP_Y_RATIO = 0.73  # Fallback; bevorzugt dynamischer Blob-Mittelpunkt
POST_START_WAIT_SECONDS = 25.0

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


def in_prereset_window(now: datetime, minutes: int, tolerance: int) -> bool:
    """Is ``now`` within ``tolerance`` minutes of ``minutes`` before the reset?"""
    target = reset_hour_at(now) * 60 - minutes
    return abs(now.hour * 60 + now.minute - target) <= tolerance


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
def _lock_holder_pid(lock_path: str) -> int | None:
    try:
        with open(lock_path, encoding="utf-8") as f:
            raw = f.read().strip().splitlines()
        if not raw:
            return None
        return int(raw[0]) if raw[0].isdigit() else None
    except (OSError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@contextmanager
def file_lock(lock_path: str):
    """Exklusives Capture-Lock (fcntl). Freigabe immer im finally – kein stale Hold.

    Die Lock-Datei darf nach Prozess-Ende liegen bleiben; entscheidend ist flock.
    Bei Konflikt: Holder-PID loggen. PID-Inhalt wird beim Unlock geleert.
    """
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    acquired = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = _lock_holder_pid(lock_path)
            if holder is not None:
                state = "lebt" if _pid_alive(holder) else "tot (flock sollte frei sein – Retry)"
                log(f"Lock belegt durch PID {holder} ({state})")
            raise
        acquired = True
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f"{os.getpid()}\n".encode("utf-8"))
        yield
    finally:
        if acquired:
            try:
                os.ftruncate(fd, 0)  # kein stale PID nach Unlock
            except OSError:
                pass
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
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
    """Bevorzugtes Gerät: USB, sonst TCP, sonst konfigurierter Wireless-Port."""
    for ln in _adb_device_lines():
        parts = ln.split()
        if len(parts) >= 2 and parts[1] == "offline" and ":" in parts[0]:
            _adb_raw("disconnect", parts[0])
    usb = usb_adb_serial()
    if usb:
        return usb
    for target in (_tablet_tcp_serial(), _tablet_wireless_serial()):
        if _adb_serial_ready(target):
            return target
    return None



def ping_tablet() -> bool:
    result = subprocess.run(
        ["ping", "-c", "1", "-W", "2", TABLET_IP],
        capture_output=True, text=True
    )
    return result.returncode == 0

def parse_mdns_endpoints(output: str) -> list[str]:
    """'ip:port' of ADB endpoints from `adb mdns services` output."""
    endpoints = []
    for line in output.splitlines():
        if "_adb" not in line:
            continue
        for token in line.split():
            host, sep, port = token.rpartition(":")
            if sep and port.isdigit() and host.count(".") == 3:
                endpoints.append(token)
    return endpoints


def _local_prefix() -> str | None:
    """'192.168.178.' of the Pi's LAN address (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.178.1", 9))
            ip = s.getsockname()[0]
    except OSError as exc:
        log(f"Tablet-Suche: lokale IP unbekannt ({exc})")
        return None
    return ip.rsplit(".", 1)[0] + "."


def _hosts_with_port(prefix: str, port: int) -> list[str]:
    def check(host):
        try:
            with socket.create_connection((host, port), timeout=0.4):
                return host
        except OSError:
            return None
    hosts = [f"{prefix}{i}" for i in range(1, 255)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        return [h for h in ex.map(check, hosts) if h]


def _endpoint_model(endpoint: str) -> str:
    """adb connect + model query; read-only, does not touch the game."""
    out = _adb_raw("connect", endpoint)
    text = ((out.stdout or "") + (out.stderr or "")).lower()
    if "connected to" not in text:
        return ""
    model = (_adb_raw("-s", endpoint, "shell", "getprop", "ro.product.model").stdout or "").strip()
    if model != TABLET_MODEL:
        _adb_raw("disconnect", endpoint)
    return model


def find_tablet_endpoint(candidates, model_of) -> str | None:
    """First candidate endpoint whose model is the tablet."""
    for endpoint in candidates:
        if model_of(endpoint) == TABLET_MODEL:
            return endpoint
    return None


def _store_tablet_ip(ip: str) -> None:
    global TABLET_IP
    if ip != TABLET_IP:
        log(f"Tablet-IP geändert: {TABLET_IP} → {ip}")
    TABLET_IP = ip
    try:
        with open(TABLET_IP_FILE, "w", encoding="utf-8") as f:
            f.write(ip + "\n")
    except OSError as exc:
        log(f"WARNUNG: {TABLET_IP_FILE} nicht schreibbar: {exc}")


def discover_tablet() -> str | None:
    """Locate the tablet on the LAN via mDNS, then a :5555 sweep; returns endpoint."""
    log("Tablet-Suche im Netz (mDNS, dann :5555-Scan)...")
    mdns = parse_mdns_endpoints(_adb_raw("mdns", "services").stdout or "")
    candidates = list(mdns)
    prefix = _local_prefix()
    if prefix:
        candidates += [f"{h}:{TABLET_TCP_PORT}" for h in _hosts_with_port(prefix, TABLET_TCP_PORT)]
    endpoint = find_tablet_endpoint(candidates, _endpoint_model)
    if endpoint:
        log(f"Tablet gefunden: {endpoint} ({TABLET_MODEL}) ✓")
        _store_tablet_ip(endpoint.rsplit(":", 1)[0])
    else:
        log(f"Tablet-Suche erfolglos ({len(candidates)} Kandidaten)")
    return endpoint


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


def _adb_connect_ready(serial: str) -> bool:
    result = adb("connect", serial)
    out = ((result.stdout or "") + (result.stderr or "")).strip().lower()
    return (
        ("connected to" in out or "already connected to" in out)
        and _adb_serial_ready(serial)
    )


def _enable_tcpip_5555(serial: str | None = None) -> bool:
    """Schaltet Netzwerk-ADB auf TABLET_TCP_PORT (überlebt bis Reboot)."""
    port_s = str(TABLET_TCP_PORT)
    args = (["-s", serial, "tcpip", port_s] if serial else ["tcpip", port_s])
    r = adb(*args)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    log(f"adb tcpip 5555 ({serial or 'default'}): {out or 'ok'}")
    target = _tablet_tcp_serial()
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
        if not _adb_serial_ready(_tablet_tcp_serial()):
            _enable_tcpip_5555(usb)
        for _ in range(10):
            if usb_adb_serial() or _adb_serial_ready(_tablet_tcp_serial()):
                return True
            time.sleep(1)
            adb("connect", _tablet_tcp_serial())
        if usb_adb_serial():
            return True
        log("WARNUNG: USB war da, nach tcpip keine Session mehr")
        return False

    if ping_tablet():
        log(f"Tablet {TABLET_IP} erreichbar ✓")
        target = _tablet_tcp_serial()
        result = adb("connect", target)
        out = ((result.stdout or "") + (result.stderr or "")).strip()
        if (("connected to" in out.lower() or "already connected to" in out.lower())
                and _adb_serial_ready(target)):
            log(f"ADB verbunden: {target} ✓")
            return True
    else:
        log(f"Tablet {TABLET_IP} nicht erreichbar (Ping)")

    found = discover_tablet()
    if found and _adb_serial_ready(found):
        log(f"ADB verbunden: {found} ✓")
        return True

    wtarget = _tablet_wireless_serial()
    if _adb_serial_ready(wtarget) or _adb_connect_ready(wtarget):
        log(f"ADB verbunden: {wtarget} ✓")
        return True

    port = find_adb_wireless_port()
    if port:
        target = f"{TABLET_IP}:{port}"
        log(f"ADB verbunden: {target} ✓")
        _enable_tcpip_5555(target)
        return True

    log("FEHLER: ADB Verbindung fehlgeschlagen "
        f"(kein USB, kein :{TABLET_TCP_PORT}, kein Wireless-Port)")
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


# Amazon-Bloat auf dem Fire: frisst RAM/Swap; LMK killt dann lastwar trotz oom_adj=0.
# Nur force-stop-fähige Apps (Fire schützt u.a. client.metrics / kindle.kso).
# Kindle/AVOD allein ~500 MB RSS – ohne sie bleibt Swap nach City ≈0 und LMK
# killt lastwar trotz „Atmung“ (Beweis 2026-10-13 15:16).
_TABLET_MEMORY_HOGS = (
    "com.amazon.kindle",
    "com.amazon.avod",
    "com.amazon.venezia",
    "com.amazon.redstone",
    "com.amazon.device.metrics",
    "com.amazon.client.metrics",
    "com.amazon.kindle.starsight",
    "com.amazon.hedwig",
    "com.amazon.photos",
    "com.amazon.mp3",
    "com.amazon.weather",
    "com.amazon.firespotlight",
    "com.amazon.imdb.tv.mobile.app",
    "com.amazon.sync.service",
    "com.amazon.logan",
    "com.amazon.webview.chromium",
    "com.amazon.tablet.generative.wallpaper",
    "com.android.proxyhandler",
    "com.amazon.diode",
    "com.amazon.providers.contentsupport",
    "com.amazon.device.messaging",
    "com.amazon.device.software.ota",
    "com.amazon.identity.auth.device.authorization",
    "com.amazon.kindle.unifiedSearch",
    "com.android.providers.downloads",
    "com.amazon.platform",
    "com.amazon.adep",
    "com.amazon.alta.h2clientservice",
)

# Fire ~1.8 GiB RAM / ~0.9 GiB Swap. Unter diesen Free-Schwellen thrash+LMK.
_SWAP_FREE_MIN_KB = 200_000
_MEM_AVAILABLE_MIN_KB = 400_000
# Mit lastwar im FG sind 350 MB MemAvail oft unerreichbar – nur Swap zählt dann.
# LMK-Log: kill bei SwapFree < ~45 MB; Ranking erst ab ~150 MB SwapFree öffnen.
_SWAP_FREE_MIN_FG_KB = 150_000
_SWAP_FREE_SCROLL_MIN_KB = 60_000


def _meminfo_kb() -> dict[str, int]:
    """Liest /proc/meminfo-Schlüssel (kB) vom Tablet."""
    r = adb("shell", "cat", "/proc/meminfo")
    out: dict[str, int] = {}
    for ln in (r.stdout or "").splitlines():
        parts = ln.replace(":", " ").split()
        if len(parts) >= 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


def free_tablet_memory(
    *,
    label: str = "",
    wait_s: float = 8.0,
    aggressive: bool = True,
) -> None:
    """Killt Amazon-Bloat und wartet auf Swap/RAM – gegen LMK-Tode beim Ranking.

    Logcat-Beweis 2026-10-13: ``lowmemorykiller: Kill 'com.fun.lastwar.gp'
    ... reason: device is low on swap ... and thrashing``. Soft-Scroll war irrelevant.

    Hog-force-stops sind mit lastwar-FG erlaubt (Kindle/AVOD sonst füllen Swap
    wieder → LMK @oom_adj=0). ``am kill-all`` / drop_caches: HARD nur ohne
    lastwar im Vordergrund (kill-all+Thrashing killte @Shot 5 / pre-ranking).
    """
    if DRY_RUN:
        return
    tag = f" ({label})" if label else ""
    game_fg = foreground_package() == PACKAGE

    def _force_stop_hogs() -> None:
        for pkg in _TABLET_MEMORY_HOGS:
            if pkg == PACKAGE:
                continue
            adb("shell", "am", "force-stop", pkg)

    def _kill_all_safe() -> None:
        # HARD rule: never kill-all while lastwar is foreground.
        if foreground_package() == PACKAGE:
            return
        adb("shell", "am", "kill-all")

    _force_stop_hogs()
    if aggressive and not game_fg:
        _kill_all_safe()
        adb("shell", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true")
    # Race-to-ranking: mit lastwar-FG erholt sich Swap nie auf Schwelle –
    # langes Warten → LMK. Hog-Kills + kurze Atmung, dann sofort Ranking.
    if game_fg and not aggressive:
        time.sleep(min(max(wait_s, 1.0), 3.0))
        last = _meminfo_kb()
        pkg_now = foreground_package()
        log(
            f"Tablet-Memory Atmung{tag}: "
            f"SwapFree={last.get('SwapFree', '?')}kB "
            f"MemAvail={last.get('MemAvailable', '?')}kB "
            f"fg={pkg_now or '-'}"
        )
        return
    swap_need = _SWAP_FREE_MIN_FG_KB if (game_fg or not aggressive) else _SWAP_FREE_MIN_KB
    mem_need = 0 if (game_fg or not aggressive) else _MEM_AVAILABLE_MIN_KB
    deadline = time.time() + max(2.0, wait_s)
    last: dict[str, int] = {}
    next_kill = time.time() + 8.0
    while time.time() < deadline:
        last = _meminfo_kb()
        swap_free = last.get("SwapFree", 0)
        mem_avail = last.get("MemAvailable", 0)
        if swap_free >= swap_need and mem_avail >= mem_need:
            break
        if time.time() >= next_kill:
            _force_stop_hogs()
            if aggressive:
                _kill_all_safe()
            next_kill = time.time() + 8.0
        time.sleep(1.0)
    pkg = foreground_package()
    swap_ok = last.get("SwapFree", 0) >= (
        _SWAP_FREE_MIN_FG_KB if pkg == PACKAGE else _SWAP_FREE_MIN_KB
    )
    lvl = "Tablet-Memory freigemacht" if swap_ok else "WARNUNG: Memory unter Schwelle"
    log(
        f"{lvl}{tag}: "
        f"SwapFree={last.get('SwapFree', '?')}kB "
        f"MemAvail={last.get('MemAvailable', '?')}kB "
        f"fg={pkg or '-'}"
    )


def wait_swap_headroom(
    *,
    label: str,
    min_kb: int | None = None,
    wait_s: float = 90.0,
) -> bool:
    """Wartet mit soft free bis SwapFree >= min_kb (lastwar bleibt fg).

    Verhindert Ranking-Einstieg bei Swap≈0 (sonst LMK @oom_adj=0).
    False wenn Spiel weg oder Timeout ohne Erholung.
    """
    need = _SWAP_FREE_MIN_FG_KB if min_kb is None else min_kb
    deadline = time.time() + max(5.0, wait_s)
    while time.time() < deadline:
        if foreground_package() != PACKAGE:
            log(f"Spiel weg während Swap-Wait ({label})")
            return False
        swap = _meminfo_kb().get("SwapFree", 0)
        if swap >= need:
            log(f"Swap OK ({label}): SwapFree={swap}kB (need>={need}kB)")
            return True
        free_tablet_memory(label=f"{label}-breathe", wait_s=5.0, aggressive=False)
        time.sleep(4.0)
    swap = _meminfo_kb().get("SwapFree", 0)
    log(f"WARNUNG: Swap-Wait Timeout ({label}): SwapFree={swap}kB need>={need}kB")
    return swap >= need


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
    tcp = _adb_serial_ready(_tablet_tcp_serial())
    # Nach tcpip kurz nachziehen
    if ok and not usb and not tcp:
        time.sleep(2)
        adb("connect", _tablet_tcp_serial())
        usb = bool(usb_adb_serial())
        tcp = _adb_serial_ready(_tablet_tcp_serial())

    status["usb"] = usb
    status["tcp5555"] = tcp
    if usb or tcp:
        status["ok"] = True
        if usb and tcp:
            status["via"] = "usb+tcp5555"
            status["detail"] = f"USB + {_tablet_tcp_serial()}"
        elif usb:
            status["via"] = "usb"
            status["detail"] = "USB"
        else:
            status["via"] = "tcp5555"
            status["detail"] = _tablet_tcp_serial()
        try:
            harden_tablet_network()
        except Exception as exc:  # noqa: BLE001 – Healthcheck darf nicht crashen
            log(f"WARNUNG: harden_tablet_network: {exc}")
        return status

    if ok:
        status["ok"] = True
        status["via"] = "wireless"
        wserial = _tablet_wireless_serial()
        status["detail"] = (
            wserial if _adb_serial_ready(wserial) else "wireless port"
        )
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
def dismiss_keyguard_if_needed() -> None:
    """Entsperrt Fire-Lockscreen, wenn Screencap kein Game-HUD zeigt."""
    if DRY_RUN:
        return
    shot = screenshot_temp("keyguard_probe")
    ok, cl, cr = match_city_state(shot)
    if ok or cl > 50 or cr > 50:
        return
    log("Keyguard ohne Game-HUD – Swipe zum Entsperren")
    swipe(int(SCR_W * 0.5), int(SCR_H * 0.85), int(SCR_W * 0.5), int(SCR_H * 0.35), 400)
    time.sleep(1.0)


def ensure_screen_on() -> None:
    adb("shell", "input", "keyevent", "224")
    time.sleep(0.5)
    dismiss_keyguard_if_needed()

def press_back() -> None:
    adb("shell", "input", "keyevent", "4")
    time.sleep(0.8)

def tap(x: int, y: int) -> None:
    if DRY_RUN:
        return
    adb("shell", "input", "tap", str(int(x)), str(int(y)))
    time.sleep(POST_TAP_WAIT_SECONDS)


def unity_tap(x: int, y: int) -> None:
    """Tap für Unity-UI, die ``input tap`` / reines DOWN/UP ignoriert.

    Kurze MOVE-Sequenz zwischen DOWN und UP (verifiziert Titel-Screen 1.0.334).
    """
    if DRY_RUN:
        return
    x, y = int(x), int(y)
    adb("shell", "input", "motionevent", "DOWN", str(x), str(y))
    adb("shell", "input", "motionevent", "MOVE", str(x), str(y))
    adb("shell", "input", "motionevent", "MOVE", str(x + 1), str(y))
    adb("shell", "input", "motionevent", "MOVE", str(x), str(y))
    time.sleep(0.05)
    adb("shell", "input", "motionevent", "UP", str(x), str(y))
    time.sleep(POST_TAP_WAIT_SECONDS)

def swipe(x1: int, y1: int, x2: int, y2: int, duration: int = 450) -> None:
    adb("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration))
    time.sleep(1.0)

# ============================================================
# SCREENSHOTS
# ============================================================
def screenshot_to_path(path: str) -> None:
    """Screencap per exec-out (kein /sdcard-Puffer) + Retry bei Truncated-PNGs.

    Fire hat ~1.8 GiB RAM: screencap→/sdcard→pull verdoppelt kurz den Framebuffer-
    Druck und triggert LMK/Thrashing während VS-Ranking.
    """
    last_err: Exception | None = None
    serial = adb_target_serial()
    base_cmd = [ADB]
    if serial:
        base_cmd.extend(["-s", serial])
    base_cmd.extend(["exec-out", "screencap", "-p"])
    for attempt in range(1, 4):
        try:
            with open(path, "wb") as f:
                proc = subprocess.run(
                    base_cmd, stdout=f, stderr=subprocess.PIPE, timeout=45,
                )
            if proc.returncode != 0:
                err = (proc.stderr or b"").decode("utf-8", errors="replace")[:200]
                raise OSError(f"screencap exit {proc.returncode}: {err}")
            # Validate PNG before callers open it.
            with Image.open(path) as img:
                img.load()
            return
        except Exception as exc:  # noqa: BLE001 – Retry bei Truncated/Pull-Race
            last_err = exc
            time.sleep(0.35 * attempt)
    raise OSError(f"screenshot_to_path failed after retries: {last_err}")

def screenshot_temp(label: str) -> str:
    path = os.path.join(SHOT_DIR, f"{label}_{datetime.now().strftime('%H%M%S_%f')}.png")
    screenshot_to_path(path)
    return path

# ============================================================
# CITY-ERKENNUNG
# ============================================================
def match_city_state(image_path: str) -> tuple[bool, int, int]:
    """City-HUD: cyan HEROES links + WORLD rechts.

    Warzone Duel hat Back+Rewards (ebenfalls cyan) und grüne Grouping/Record-
    Buttons – das darf nicht als City gelten.
    """
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        y_start = int(h * 0.88)
        cyan_left = cyan_right = green_mid = 0
        for y in range(y_start, h):
            for x in range(0, w):
                r, g, b = img.getpixel((x, y))
                if r < 40 and g > 150 and b > 180:
                    if x < w * 0.25:
                        cyan_left += 1
                    elif x > w * 0.75:
                        cyan_right += 1
                if (
                    y >= int(h * 0.90)
                    and int(w * 0.18) <= x < int(w * 0.78)
                    and g > 120
                    and g > r + 20
                    and g > b + 10
                ):
                    green_mid += 1
    # WORLD rechts: Fire-7 ~1800; HD10-City ~6400; Warzone-Rewards ~7700+.
    ok = cyan_left > 50 and 50 < cyan_right < 7000 and green_mid < 400
    debug_log(
        f"City: cyan_links={cyan_left}, cyan_rechts={cyan_right}, "
        f"green_mid={green_mid}, ok={ok}"
    )
    return ok, cyan_left, cyan_right


def match_start_screen(image_path: str) -> bool:
    """Erkennt Titel-Screen mit großem cyan „Start“-Button (nach Game-Update).

    City hat unten rechts den WORLD-Button (Cyan) – der Start-Screen nicht.
    """
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        start_cyan = 0
        for y in range(int(h * 0.62), int(h * 0.78)):
            for x in range(int(w * 0.25), int(w * 0.75)):
                r, g, b = img.getpixel((x, y))
                if r < 80 and g > 140 and b > 180:
                    start_cyan += 1
        # City-Marker unten rechts (WORLD)
        cyan_right = 0
        for y in range(int(h * 0.88), h):
            for x in range(int(w * 0.75), w):
                r, g, b = img.getpixel((x, y))
                if r < 40 and g > 150 and b > 180:
                    cyan_right += 1
    ok = start_cyan >= START_BTN_CYAN_MIN and cyan_right < 50
    debug_log(f"Start-Screen: start_cyan={start_cyan}, cyan_rechts={cyan_right}, ok={ok}")
    return ok


def _start_button_center(image_path: str | None) -> tuple[int, int]:
    """Mittelpunkt des cyanen Start-Buttons (dynamisch aus Screenshot).

    Nach UI-Updates wandert der Button; feste Ratios allein reichen nicht.
    Fallback: ``START_BTN_TAP_*_RATIO``.
    """
    w, h = SCR_W, SCR_H
    if image_path:
        try:
            with Image.open(image_path) as img:
                img = img.convert("RGB")
                w, h = img.size
                xs: list[int] = []
                ys: list[int] = []
                # Untere Bildhälfte, Mitte – ToS-Links und Notice-Icons ausklammern.
                for y in range(int(h * 0.58), int(h * 0.88)):
                    for x in range(int(w * 0.18), int(w * 0.82)):
                        r, g, b = img.getpixel((x, y))
                        if r < 70 and g > 170 and b > 210:
                            xs.append(x)
                            ys.append(y)
                if len(xs) >= 200:
                    return sum(xs) // len(xs), sum(ys) // len(ys)
        except OSError:
            pass
    return int(w * START_BTN_TAP_X_RATIO), int(h * START_BTN_TAP_Y_RATIO)


def dismiss_start_screen(image_path: str | None = None) -> None:
    """Tippt den Start-Button und wartet auf den Ladevorgang.

    Unity auf dem Titel-Screen (Update 1.0.334+) ignoriert ``input tap`` und
    reines DOWN/UP – daher ``unity_tap`` (MOVE-Sequenz).
    """
    x, y = _start_button_center(image_path)
    log(f"Start-Screen – tippe Start via unity_tap ({x},{y})")
    unity_tap(x, y)
    time.sleep(POST_START_WAIT_SECONDS)


def match_character_dialog(image_path: str) -> bool:
    """Erkennt Story-/Charakter-Dialog (weiße Textbox unten, z.B. Monica).

    Blockiert die cyanen City-Buttons; BACK hilft nicht – Tap auf die Box.
    Alliance-/Ranking-Panels haben ebenfalls viel Weiß – die werden über den
    cyanen Zurück-Button links unten ausgeschlossen (Untermenü → BACK).
    """
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        # Untermenü mit Zurück-Button (Alliance/Ranking): kein Char-Dialog.
        back_cyan = 0
        for y in range(int(h * 0.88), h):
            for x in range(0, int(w * 0.25)):
                r, g, b = img.getpixel((x, y))
                if r < 40 and g > 150 and b > 180:
                    back_cyan += 1
        if back_cyan > 50:
            debug_log(f"Char-Dialog: skip (back_cyan={back_cyan})")
            return False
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
    log(f"Charakter-Dialog – tippe via unity_tap ({x},{y})")
    unity_tap(x, y)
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


def match_todo_list(image_path: str) -> bool:
    """Erkennt zentriertes To-do-List-Overlay (blauer Rahmen + X + Go-Buttons)."""
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        blueish = white_x = go_blue = 0
        for y in range(int(h * 0.18), int(h * 0.72), 2):
            for x in range(int(w * 0.12), int(w * 0.88), 2):
                r, g, b = img.getpixel((x, y))
                if 80 < r < 160 and 130 < g < 210 and b > 180 and b > r + 40:
                    blueish += 1
        for y in range(int(h * 0.12), int(h * 0.18), 1):
            for x in range(int(w * 0.82), int(w * 0.95), 1):
                r, g, b = img.getpixel((x, y))
                if r > 220 and g > 220 and b > 220:
                    white_x += 1
        for y in range(int(h * 0.45), int(h * 0.65), 2):
            for x in range(int(w * 0.70), int(w * 0.88), 2):
                r, g, b = img.getpixel((x, y))
                if b > 150 and 80 < g < 180 and r < 120:
                    go_blue += 1
    ok = (
        blueish >= TODO_LIST_BLUE_MIN
        and white_x >= TODO_LIST_WHITE_X_MIN
        and go_blue >= TODO_LIST_GO_BLUE_MIN
    )
    debug_log(
        f"To-do List: blueish={blueish}, white_x={white_x}, go_blue={go_blue}, ok={ok}"
    )
    return ok


def dismiss_todo_list() -> None:
    """Schließt To-do List über das X oben rechts am Overlay."""
    log(f"To-do List – tippe X ({TODO_LIST_CLOSE_X},{TODO_LIST_CLOSE_Y})")
    tap(TODO_LIST_CLOSE_X, TODO_LIST_CLOSE_Y)
    time.sleep(POST_TODO_LIST_WAIT_SECONDS)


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
    """Tippt Confirm im TIPS-Dialog (Unity: unity_tap, nicht input tap)."""
    log(f"TIPS-Confirm – tippe Confirm via unity_tap ({TIPS_CONFIRM_X},{TIPS_CONFIRM_Y})")
    unity_tap(TIPS_CONFIRM_X, TIPS_CONFIRM_Y)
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
def no_restart_requested() -> bool:
    """True wenn Tagsüber-/Play-Fenster: kein force-stop (Wettrüsten etc.).

    Env ``LASTWAR_NO_RESTART=1`` (auch true/yes). Für manuelle Captures während
    jemand spielt — Nacht-Cron setzt das Env nicht.
    """
    return os.environ.get("LASTWAR_NO_RESTART", "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def hard_restart_game() -> bool:
    if no_restart_requested():
        log("LASTWAR_NO_RESTART=1 – überspringe force-stop/hard_restart")
        if not game_alive():
            log("Spiel läuft nicht – starte ohne force-stop")
            adb("shell", "monkey", "-p", PACKAGE, "-c", "android.intent.category.LAUNCHER", "1")
            time.sleep(12)
        return True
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
    if no_restart_requested():
        log("LASTWAR_NO_RESTART=1 – Spiel bleibt laufen (kein force-stop)")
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
        # To-do List: City-Cyan bleibt sichtbar; VS-Fallback (520,525) öffnete sie.
        if match_todo_list(shot):
            log(f"To-do List erkannt (cyan_links={cl}, cyan_rechts={cr}) – schließe")
            dismiss_todo_list()
            continue
        if match_tips_confirm(shot):
            if cl == 0 and cr == 0:
                log("TIPS-Match bei leerem HUD – vermutlich Keyguard, entsperre")
                dismiss_keyguard_if_needed()
                continue
            log(f"TIPS-Confirm erkannt (cyan_links={cl}, cyan_rechts={cr})")
            dismiss_tips_confirm()
            continue
        if city_ok:
            log(f"City erkannt ✓ (cyan_links={cl}, cyan_rechts={cr})")
            return True
        # Kein pauschales „cl+cr → BACK“: match_city_state filtert Warzone bereits
        # (green Grouping/Record, cyan_rechts-Flood). Sonst wird echte City mit
        # etwas Grün im Footer fälschlich weggeklickt.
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
        # Titel-Screen nach Update: „Start“ tippen (ToS-Hinweis), sonst hängt der
        # Flow ewig bei cyan_rechts=0 (nur Start-Button-Cyan links).
        if match_start_screen(shot):
            log(f"Keine City (cyan_links={cl}, cyan_rechts={cr}) – Start-Screen")
            dismiss_start_screen(shot)
            continue
        # Untermenü (Alliance/Ranking/…): cyaner Zurück links, kein WORLD rechts.
        # Sonst landet Season/VS nach Kills auf dem Alliance-Panel und matcht
        # fälschlich den Charakter-Dialog (weiße Panels).
        # Warzone Duel: Back links + Rewards rechts → cyan_rechts sehr hoch.
        if cl > 50 and (cr < 50 or cr >= 4000):
            log(f"Keine City (cyan_links={cl}, cyan_rechts={cr}) – Untermenü BACK")
            press_back()
            time.sleep(POST_BACK_WAIT_SECONDS)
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
    # Tagsüber-Play: LASTWAR_NO_RESTART=1 verhindert force-stop (Wettrüsten).
    if no_restart_requested():
        force_restart = False
    # Vor Restart: Spiel stoppen, DANN Swap freimachen (sonst bleibt Swap ~0
    # und LMK killt lastwar beim Ranking-Load). kill-all nur ohne lastwar-fg.
    if force_restart:
        if game_alive():
            log("Pre-start: stoppe lastwar vor Memory-Free")
            adb("shell", "am", "force-stop", PACKAGE)
            time.sleep(2)
        free_tablet_memory(label="pre-start", wait_s=45.0, aggressive=True)
        hard_restart_game()
    else:
        # Ohne Restart: nur leichte Bloat-Kills, kein kill-all.
        free_tablet_memory(label="pre-start-soft", wait_s=8.0, aggressive=False)
    if not ensure_city_view():
        return False
    # Nach City-Erkennung kurz warten: Spiel lädt nach dem Splash noch Assets
    # nach. Direktes Antippen der Ranking-Liste löst sonst den nativen Crash aus.
    log(f"Settle {POST_CITY_SETTLE_SECONDS}s nach City...")
    time.sleep(POST_CITY_SETTLE_SECONDS)
    harden_tablet_network()
    # Bloat (Kindle/AVOD) force-stoppen – kein kill-all, kein langes Swap-Wait.
    # Langes Warten bei Swap≈0 → LMK killt lastwar (15:16). Hog-Kills + sofort weiter.
    free_tablet_memory(label="post-city", wait_s=2.0, aggressive=False)
    if foreground_package() != PACKAGE:
        log("FEHLER: Spiel weg nach City-Settle – kein Ranking-Start")
        return False
    adb("shell", "settings", "put", "system", "screen_brightness", "10")
    log(
        f"Spiel vorbereitet ✓ "
        f"(SwapFree={_meminfo_kb().get('SwapFree', '?')}kB)"
    )
    return True

# ============================================================
# SCROLLS
# ============================================================
def scan_scroll_down() -> None:
    swipe(SCR_W // 2, int(SCR_H * 0.62), SCR_W // 2, int(SCR_H * 0.48), 450)


def scan_scroll_down_fast() -> None:
    """Größerer Schritt für lange Feed-Listen (z. B. Allianzgeschenk)."""
    swipe(SCR_W // 2, int(SCR_H * 0.68), SCR_W // 2, int(SCR_H * 0.38), 380)


def scan_scroll_down_vs(*, strong: bool = False) -> None:
    # Last-known-good (9.10, vollständige VS-Captures): 0.62→0.45 @450ms.
    # Soft-Scroll-Experimente (0.56→0.50 @950) halfen nicht – Tod war LMK/OOM.
    cx = SCR_W // 2
    if strong:
        swipe(cx, int(SCR_H * 0.62), cx, int(SCR_H * 0.42), 500)
    else:
        swipe(cx, int(SCR_H * 0.62), cx, int(SCR_H * 0.45), 450)

def reset_scroll_up() -> None:
    # Sanfter Up-Scroll: weite Flings (0.28→0.82) crashen VS/Unity auf dem Fire.
    swipe(SCR_W // 2, int(SCR_H * 0.35), SCR_W // 2, int(SCR_H * 0.70), 700)

def scan_scroll_up() -> None:
    swipe(SCR_W // 2, int(SCR_H * 0.38), SCR_W // 2, int(SCR_H * 0.62), 450)


def reset_list_to_top(label: str, count: int | None = None) -> None:
    n = RESET_SCROLL_COUNT if count is None else count
    log(f"Reset {label} ({n}x nach oben)")
    for i in range(n):
        if foreground_package() != PACKAGE:
            log(f"{label} Reset abgebrochen – Spiel weg bei Scroll {i+1}")
            return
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


def is_stalled(dist_prev: int, dist_prev2: int | None, progress_threshold: int,
               bounce_threshold: int | None) -> bool:
    """No visible scroll progress?

    Some lists (season ranking) bounce at the end: screens alternate between
    two states, so neighbours always differ. With ``bounce_threshold`` set,
    a screen equal to the one two steps back also counts as no progress.
    """
    if dist_prev < progress_threshold:
        return True
    return (bounce_threshold is not None and dist_prev2 is not None
            and dist_prev2 < bounce_threshold)


def capture_screenshots(prefix: str, max_shots: int = 60, direction: str = "down",
                        force_full_run: bool = False, progress_threshold: int = 8,
                        min_shots: int = 0, bounce_threshold: int | None = None) -> list[str]:
    """
    Scrollt bis Listenende oder max_shots.
    Listenende: dhash-Distanz < progress_threshold nach mehreren aufeinanderfolgenden
    Scrolls ohne sichtbare Änderung (bei ``down_vs`` strenger: 5 statt 3).
    ``min_shots``: frühes Listenende erst nach dieser Anzahl Screens erlauben
    (VS: typisch 18 – Fire crasht oft früher; Analyze warnt bei Lücken).
    direction: "down" | "down_fast" | "down_vs" | "up"
    """
    day_dir = os.path.join(CAPTURE_DIR, datetime.now().strftime("%Y%m%d"))
    os.makedirs(day_dir, exist_ok=True)
    shots       = []
    prev_hash   = None
    prev2_hash  = None
    no_progress = 0
    stall_limit = 5 if direction == "down_vs" else 3

    for i in range(max_shots):
        if foreground_package() != PACKAGE:
            log(f"{prefix}: Spiel weg vor Screenshot {i+1} – Capture abgebrochen")
            return shots

        shot_path = os.path.join(day_dir, f"{prefix}_{i:02d}.png")
        screenshot_to_path(shot_path)

        # TIPS (z. B. „account active on different device“) blockiert Scroll/Filter;
        # Confirm tippen und denselben Slot neu aufnehmen, sonst erkennt dhash
        # fälschlich Listenende auf dem eingefrorenen Dialog.
        if match_tips_confirm(shot_path):
            log(f"{prefix}: TIPS-Dialog bei Screenshot {i+1} – Confirm")
            dismiss_tips_confirm()
            if foreground_package() != PACKAGE:
                log(f"{prefix}: Spiel weg nach TIPS-Confirm – Capture abgebrochen")
                return shots
            screenshot_to_path(shot_path)
            if match_tips_confirm(shot_path):
                log(f"{prefix}: TIPS bleibt nach Confirm – Capture abgebrochen")
                shots.append(shot_path)
                return shots
            no_progress = 0
            prev_hash = None
            prev2_hash = None

        shots.append(shot_path)
        log(f"{prefix}: Screenshot {i+1}")

        curr_hash = _list_hash(shot_path)

        if prev_hash is not None and not force_full_run and i + 1 >= min_shots:
            dist = hamming(prev_hash, curr_hash)
            dist2 = hamming(prev2_hash, curr_hash) if prev2_hash is not None else None
            debug_log(f"{prefix}: dhash-Distanz={dist} (i-2: {dist2})")
            if is_stalled(dist, dist2, progress_threshold, bounce_threshold):
                no_progress += 1
                if no_progress >= stall_limit:
                    log(f"{prefix}: Listenende erkannt – Capture beendet")
                    break
            else:
                no_progress = 0

        prev2_hash = prev_hash
        prev_hash = curr_hash

        if i < max_shots - 1:
            if direction == "down_vs":
                scan_scroll_down_vs(strong=no_progress >= 3)
                # Atmung ohne force-stop in der Liste (LMK bei Swap≈0).
                time.sleep(3.0)
                if (i + 1) % 5 == 0:
                    swap_now = _meminfo_kb().get("SwapFree", 0)
                    if swap_now < _SWAP_FREE_SCROLL_MIN_KB:
                        log(
                            f"{prefix}@{i+1}: Swap eng "
                            f"(SwapFree={swap_now}kB) – lange Atmung"
                        )
                        time.sleep(8.0)
                    else:
                        time.sleep(3.0)
                if foreground_package() != PACKAGE:
                    log(f"{prefix}: Spiel weg nach Scroll {i+1} – Capture abgebrochen")
                    return shots
            elif direction == "down_fast":
                scan_scroll_down_fast()
                time.sleep(0.7)
            elif direction == "up":
                scan_scroll_up()
                time.sleep(1.4)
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
