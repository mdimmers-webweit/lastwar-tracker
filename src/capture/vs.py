#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/capture/vs.py — VS-Ranking erfassen (Mo–Sa, pro Tag ein Scan)."""

import glob
import json
import os
import time
from datetime import datetime, timedelta

from PIL import Image

from src.capture.base import (
    CAPTURE_DIR,
    REF_DIR,
    dhash,
    hamming,
    foreground_package,
    PACKAGE,
    spiel_vorbereiten,
    reset_list_to_top,
    capture_screenshots,
    save_manifest,
    tap,
    press_back,
    screenshot_temp,
    log,
    game_now,
    game_reset_hour,
    parse_berlin_time,
    vs_capture_valid,
)

MAX_CAPTURE_ATTEMPTS = 4

COORDS_VS               = (553, 185)
COORDS_RANKING          = (440, 970)
COORDS_ALLIANCE_FILTER  = (546, 964)

VS_TAB_COORDS = {
    "Mon.":  (67,  172),
    "Tues.": (162, 173),
    "Wed.":  (257, 178),
    "Thur.": (337, 175),
    "Fri.":  (433, 181),
    "Sat.":  (513, 173),
}

VS_DAYS = [
    {"ui": "Mon.",  "file": "Mon"},
    {"ui": "Tues.", "file": "Tue"},
    {"ui": "Wed.",  "file": "Wed"},
    {"ui": "Thur.", "file": "Thu"},
    {"ui": "Fri.",  "file": "Fri"},
    {"ui": "Sat.",  "file": "Sat"},
]

# Event-Stapel oben rechts – Season-Timer kann VS nach unten schieben.
VS_SEARCH_X_START     = 450
VS_SEARCH_Y_START     = 100
VS_SEARCH_Y_END       = 430
VS_CLUSTER_CELL       = 28
VS_MIN_CLUSTER_PIXELS = 12
VS_MIN_CENTROID_X     = 470
VS_DEDUPE_RADIUS      = 45
VS_MAX_CANDIDATES     = 6
VS_HEADER_FRAC        = 0.24
# Tue-Referenz + Ticker/aktiver Tag-Tab verschieben den Header-Hash (Wed/Thu ~36–38).
VS_HEADER_MAX_DIST    = 22
VS_HEADER_REJECT_DIST = 100  # darunter: OCR/Struktur; Chat/City liegen bei ~110+
VS_ORANGE_DAILY_MIN   = 4000
VS_DAYTAB_SEL_BRIGHT  = 3500
VS_DAYTAB_SEL_AVG     = 210.0

_REF_VS_HEADER_HASH: int | None = None


def _vs_already_done(file_label: str, tag_datum: str) -> bool:
    """True wenn für ``tag_datum`` ein gültiges Capture existiert (Nacht oder Catch-up)."""
    for path in glob.glob(
        os.path.join(CAPTURE_DIR, "**", f"vs_rang_{file_label}_*.json"), recursive=True,
    ):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("date") != tag_datum or data.get("file_label") != file_label:
            continue
        captured_at = parse_berlin_time(data.get("captured_at", ""))
        if captured_at and vs_capture_valid(captured_at, tag_datum):
            return True
    return False


def vs_fehlende_tage() -> list:
    now = game_now()
    reset_h = game_reset_hour()
    # Vor dem Reset zählt noch der Vortag als „heutiger“ Spieltag.
    if now.hour < reset_h:
        heute = (now - timedelta(days=1)).date()
    else:
        heute = now.date()

    heute_idx = heute.weekday()
    if heute_idx > 5:
        log("Sonntag (Spieltag) – kein VS-Scan")
        return []

    montag = heute - timedelta(days=heute_idx)

    # Sonntag früh (Spieltag noch Samstag): Wochenabschluss vor Wochenreset.
    if now.weekday() == 6 and now.hour < reset_h:
        log("VS-Wochenabschluss (Samstag) – vor Wochenreset")

    fehlende = []
    max_idx = heute_idx
    if now.hour >= reset_h:
        # Nach dem Reset ist der aktuelle Spieltag noch nicht abgeschlossen.
        max_idx = heute_idx - 1
    if max_idx < 0:
        return []

    for i in range(max_idx + 1):
        day        = VS_DAYS[i]
        ui_label   = day["ui"]
        file_label = day["file"]
        tag_datum  = (montag + timedelta(days=i)).strftime("%Y-%m-%d")

        if _vs_already_done(file_label, tag_datum):
            log(f"  VS {ui_label} ({tag_datum}) bereits erledigt ✓")
            continue

        fehlende.append((ui_label, file_label, tag_datum))
        log(f"  VS {ui_label} ({tag_datum}) fehlt noch")

    return fehlende


# ============================================================
# VS-BUTTON SUCHE (lokal, kein Vision-API)
# Blauer Innenkreis des VS-Buttons ist das Unterscheidungsmerkmal.
# Season-Timer/Event-Stapel kann den Button vertikal verschieben → Cluster-Suche.
# ============================================================
def _is_vs_blue_pixel(r: int, g: int, b: int) -> bool:
    return r < 50 and 60 < g < 120 and b > 130


def _cluster_blue_pixels(pixels: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """Gruppiert blaue Pixel zu Clustern; Rückgabe [(cx, cy, count), ...]."""
    if not pixels:
        return []

    grid: dict[tuple[int, int], list[tuple[int, int]]] = {}
    cell = VS_CLUSTER_CELL
    for x, y in pixels:
        grid.setdefault((x // cell, y // cell), []).append((x, y))

    visited: set[tuple[int, int]] = set()
    clusters: list[tuple[int, int, int]] = []
    for key in grid:
        if key in visited:
            continue
        stack = [key]
        pts: list[tuple[int, int]] = []
        while stack:
            gx, gy = stack.pop()
            if (gx, gy) in visited:
                continue
            visited.add((gx, gy))
            pts.extend(grid.get((gx, gy), []))
            for dx, dy in (
                (-1, 0), (1, 0), (0, -1), (0, 1),
                (-1, -1), (-1, 1), (1, -1), (1, 1),
            ):
                nk = (gx + dx, gy + dy)
                if nk in grid and nk not in visited:
                    stack.append(nk)
        if len(pts) < VS_MIN_CLUSTER_PIXELS:
            continue
        cx = sum(p[0] for p in pts) // len(pts)
        cy = sum(p[1] for p in pts) // len(pts)
        if cx < VS_MIN_CENTROID_X:
            continue
        clusters.append((cx, cy, len(pts)))

    clusters.sort(key=lambda c: (-c[2], c[1]))
    return clusters


def _dedupe_candidates(candidates: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    merged: list[tuple[int, int, int]] = []
    for cx, cy, count in sorted(candidates, key=lambda c: (-c[2], c[1])):
        if any(abs(cx - mx) < VS_DEDUPE_RADIUS and abs(cy - my) < VS_DEDUPE_RADIUS
               for mx, my, _ in merged):
            continue
        merged.append((cx, cy, count))
    return merged


def find_vs_button_candidates(image_path: str | None = None) -> list[tuple[int, int, int]]:
    """
    Sucht VS-Button-Kandidaten im Event-Stapel oben rechts.
    Toleriert vertikale Verschiebung (z. B. Season-Timer über VS).
    """
    from src.capture.base import debug_log

    shot_path = image_path or screenshot_temp("vs_search")
    blue_pixels: list[tuple[int, int]] = []
    with Image.open(shot_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        y_end = min(VS_SEARCH_Y_END, h)
        for y in range(VS_SEARCH_Y_START, y_end):
            for x in range(VS_SEARCH_X_START, w):
                r, g, b = img.getpixel((x, y))
                if _is_vs_blue_pixel(r, g, b):
                    blue_pixels.append((x, y))

    if not blue_pixels:
        debug_log("VS-Button: keine blauen Pixel im Suchbereich")
        return []

    return _dedupe_candidates(_cluster_blue_pixels(blue_pixels))[:VS_MAX_CANDIDATES]


def find_vs_button() -> tuple[int, int] | None:
    candidates = find_vs_button_candidates()
    if not candidates:
        return None
    cx, cy, count = candidates[0]
    log(f"VS-Button gefunden @ ({cx},{cy}) via {count} blaue Pixel")
    return cx, cy


def _vs_header_hash(image_path: str) -> int:
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        if h <= 280:
            region = img
        else:
            region = img.crop((0, 0, w, int(h * VS_HEADER_FRAC)))
        return dhash(region)


def _vs_ref_header_hash() -> int | None:
    global _REF_VS_HEADER_HASH
    if _REF_VS_HEADER_HASH is not None:
        return _REF_VS_HEADER_HASH

    ref_path = os.path.join(REF_DIR, "ref_vs_ranking_top.png")
    fallbacks = [
        ref_path,
        os.path.join(CAPTURE_DIR, "20260708", "vs_rang_Tue_00.png"),
    ]
    for path in fallbacks:
        if os.path.exists(path):
            _REF_VS_HEADER_HASH = _vs_header_hash(path)
            return _REF_VS_HEADER_HASH
    return None


def _ocr_crop(crop: Image.Image) -> str:
    try:
        import pytesseract
        gray = crop.convert("L")
        if gray.width < 120:
            scale = max(2, 120 // max(gray.width, 1))
            gray = gray.resize((gray.width * scale, gray.height * scale))
        return pytesseract.image_to_string(
            gray, config="--psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ."
        ).strip()
    except Exception:
        return ""


def _is_orange_daily_pixel(r: int, g: int, b: int) -> bool:
    """Orange der aktiven „Daily Rank“-Lasche."""
    return r > 180 and 60 < g < 160 and b < 80


def _vs_title_text(img: Image.Image) -> str:
    """OCR nur auf dem RANKING-Titel (ohne Ticker darunter)."""
    try:
        import pytesseract
    except Exception:
        return ""

    w, h = img.size
    title = img.crop((int(w * 0.02), 0, int(w * 0.50), int(h * 0.055)))
    bw = title.convert("L").point(lambda x: 255 if x > 160 else 0)
    bw = bw.resize((bw.width * 3, bw.height * 3))
    whitelist = "-c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    texts: list[str] = []
    for psm in (7, 8, 6):
        try:
            t = pytesseract.image_to_string(bw, config=f"--psm {psm} {whitelist}").strip()
        except Exception:
            continue
        if t:
            texts.append(t.upper().replace(" ", "").replace("\n", ""))
    # Bevorzuge exaktes RANKING, sonst längsten Treffer
    for t in texts:
        if t == "RANKING":
            return t
    return max(texts, key=len) if texts else ""


def _vs_orange_daily_count(img: Image.Image) -> int:
    w, h = img.size
    daily = img.crop((0, int(h * 0.08), w, int(h * 0.16)))
    return sum(1 for p in daily.getdata() if _is_orange_daily_pixel(*p))


def _vs_selected_day_tab_count(img: Image.Image) -> int:
    """Anzahl der hell hervorgehobenen Mo–Sa-Tabs (VS: genau einer aktiv)."""
    w, h = img.size
    tabs = img.crop((int(w * 0.04), int(h * 0.145), int(w * 0.96), int(h * 0.205)))
    tw, th = tabs.size
    if tw < 6 or th < 1:
        return 0
    slot_w = tw // 6
    selected = 0
    for i in range(6):
        slot = tabs.crop((i * slot_w, 0, (i + 1) * slot_w, th)).convert("L")
        data = list(slot.getdata())
        if not data:
            continue
        avg = sum(data) / len(data)
        bright = sum(1 for px in data if px > 220)
        if bright >= VS_DAYTAB_SEL_BRIGHT and avg >= VS_DAYTAB_SEL_AVG:
            selected += 1
    return selected


def _vs_has_alliance_filter(img: Image.Image) -> bool:
    """Footer „Your Alliance“ – VS-spezifisch, fehlt bei Chat/City/Spende."""
    w, h = img.size
    ally = img.crop((int(w * 0.50), int(h * 0.88), int(w * 0.95), int(h * 0.99)))
    text = _ocr_crop(ally).upper().replace(" ", "").replace("\n", "")
    return "YOURALLIANCE" in text


def is_vs_ranking_screen(image_path: str) -> bool:
    """True wenn der Screenshot die VS-Ranking-Ansicht (Daily Rank + Wochentage) zeigt.

    Nicht allein auf den Tue-Header-dHash verlassen: Ticker und aktiver Tag-Tab
    treiben die Distanz auf ~36–40. OCR auf dem Titel + Orange-Daily-Tab +
    genau ein selektierter Mo–Sa-Tab sind tag-stabil und lehnen Chat ab.
    """
    ref = _vs_ref_header_hash()
    if ref is not None:
        dist = hamming(_vs_header_hash(image_path), ref)
        if dist <= VS_HEADER_MAX_DIST:
            return True
        if dist >= VS_HEADER_REJECT_DIST:
            return False

    with Image.open(image_path) as img:
        img = img.convert("RGB")

        title = _vs_title_text(img)
        if any(tok in title for tok in (
            "CHAT", "STRENGTH", "ALLIANCEDUEL", "ALLUANCEDUEL", "MOMENTS", "PRIVATE",
        )):
            return False
        # Reines RANKING (nicht STRENGTHRANKING) ist der VS-/Daily-Rank-Titel.
        if title == "RANKING" or (title.startswith("RANKING") and "STRENGTH" not in title):
            return True

        orange = _vs_orange_daily_count(img)
        day_sel = _vs_selected_day_tab_count(img)
        # Struktur ohne OCR: orange Daily Rank + genau ein Wochentag-Tab.
        # Spende hat mehrere helle Tabs; Chat/City haben kein Orange bzw. ≠1 Slot.
        if orange >= VS_ORANGE_DAILY_MIN and day_sel == 1:
            return True

        # Letzter Fallback: Orange + Alliance-Filter-Footer
        if orange >= VS_ORANGE_DAILY_MIN and _vs_has_alliance_filter(img):
            return True

    return False


def _return_to_city(max_back: int = 4) -> None:
    for _ in range(max_back):
        if foreground_package() != PACKAGE:
            break
        press_back()
        time.sleep(1.0)


def _try_open_ranking_from(vx: int, vy: int, count: int, label: str) -> bool:
    log(f"→ {label} @ ({vx},{vy}) [{count} px]")
    tap(vx, vy)
    time.sleep(2.5)
    if foreground_package() != PACKAGE:
        log("Spiel-Crash nach VS-Tap")
        return False

    log("→ Ranking")
    tap(*COORDS_RANKING)
    time.sleep(3.0)
    if foreground_package() != PACKAGE:
        log("Spiel-Crash nach Ranking-Tap")
        return False

    log("→ Alliance Filter")
    tap(*COORDS_ALLIANCE_FILTER)
    time.sleep(1.2)
    if foreground_package() != PACKAGE:
        log("Spiel-Crash nach Alliance-Filter")
        return False

    check = screenshot_temp("vs_ranking_check")
    if is_vs_ranking_screen(check):
        log("VS-Ranking-Bildschirm bestätigt ✓")
        return True

    log("Falscher Bildschirm nach VS-Navigation (kein Ranking)")
    _return_to_city()
    return False


def navigate_to_vs_ranking() -> bool:
    """
    Öffnet die VS-Ranking-Ansicht. Probiert mehrere Button-Kandidaten und bricht ab,
    wenn kein Ranking bestätigt werden kann (kein blindes Weiterscrollen).
    """
    candidates = find_vs_button_candidates()
    for idx, (vx, vy, count) in enumerate(candidates, start=1):
        if _try_open_ranking_from(vx, vy, count, f"VS-Kandidat {idx}/{len(candidates)}"):
            return True

    if not candidates:
        log("VS-Button nicht gefunden – Season/Event-Stapel evtl. ohne aktives VS")

    log("VS-Kandidaten erschöpft – teste feste Koordinate mit Validierung")
    if _try_open_ranking_from(*COORDS_VS, 0, "VS (fest)"):
        return True

    log("FEHLER: VS-Ranking konnte nicht geöffnet werden")
    return False


def capture_vs(restart: bool = True) -> list[str]:
    """Erfasst die fehlenden VS-Tage. Wie bei Kills/Donations kann das Spiel
    auf schwachen Geräten beim Öffnen der Rangliste nativ abstürzen – sonst
    landet ein Folge-Tap auf einer Launcher-App und wir capturen den Ladescreen.
    Deshalb pro Versuch Prozess prüfen, nach jedem Tap Foreground prüfen und bei
    Crash neu starten. Bereits erfasste Tage werden per Manifest übersprungen."""
    if not vs_fehlende_tage():
        log("Alle VS-Tage bereits erledigt ✓")
        return []

    manifests: list[str] = []
    for attempt in range(1, MAX_CAPTURE_ATTEMPTS + 1):
        fehlende = vs_fehlende_tage()
        if not fehlende:
            return manifests

        force = restart or attempt > 1
        if not spiel_vorbereiten(force_restart=force):
            raise RuntimeError("Spiel konnte nicht vorbereitet werden")

        log(f"VS-Capture Versuch {attempt}/{MAX_CAPTURE_ATTEMPTS}")

        if not navigate_to_vs_ranking():
            log("VS-Navigation fehlgeschlagen – neuer Versuch")
            continue

        crashed = False
        for ui_label, file_label, tag_datum in fehlende:
            x, y = VS_TAB_COORDS[ui_label]
            log(f"→ VS Tab {ui_label} @ ({x},{y})")
            tap(x, y)
            time.sleep(1.8)
            if foreground_package() != PACKAGE:
                log(f"Spiel-Crash bei Tab '{ui_label}' – neuer Versuch")
                crashed = True
                break

            tab_check = screenshot_temp(f"vs_tab_{file_label}_check")
            if not is_vs_ranking_screen(tab_check):
                log(f"Tab {ui_label}: kein Ranking-Bildschirm – Capture verworfen")
                crashed = True
                break

            reset_list_to_top(f"VS {ui_label}")
            # ~3 Spieler pro Screen → bei ~95 Mitgliedern mindestens 38 Screens,
            # sonst endet dhash fälschlich zu früh (z. B. Scroll hängt kurz fest).
            shots = capture_screenshots(
                f"vs_rang_{file_label}", max_shots=60, direction="down_vs", min_shots=38,
            )

            if not shots or not is_vs_ranking_screen(shots[0]):
                log(f"Tab {ui_label}: erster Capture-Screen ist kein Ranking – verworfen")
                crashed = True
                break

            if foreground_package() != PACKAGE:
                log(f"Spiel-Crash während Capture '{ui_label}' – neuer Versuch")
                crashed = True
                break

            manifests.append(save_manifest({
                "type":        "vs_ranking",
                "workflow":    "vs_rang",
                "name":        f"VS – {ui_label}",
                "date":        tag_datum,
                "weekday":     ui_label,
                "file_label":  file_label,
                "captured_at": datetime.now().isoformat(),
                "screens":     shots,
                "ocr_done":    False,
            }, f"vs_rang_{file_label}"))

        if crashed:
            continue
        return manifests

    raise RuntimeError(
        f"VS-Capture nach {MAX_CAPTURE_ATTEMPTS} Versuchen fehlgeschlagen "
        "(VS-Navigation/Ranking-Erkennung oder Spiel-Crash)")
