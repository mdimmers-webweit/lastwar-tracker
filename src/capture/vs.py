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
    debug_log,
    hamming,
    foreground_package,
    PACKAGE,
    spiel_vorbereiten,
    capture_screenshots,
    save_manifest,
    tap,
    unity_tap,
    press_back,
    screenshot_temp,
    log,
    game_now,
    game_reset_hour,
    parse_berlin_time,
    vs_capture_valid,
    match_tips_confirm,
    dismiss_tips_confirm,
    match_todo_list,
    dismiss_todo_list,
)

MAX_CAPTURE_ATTEMPTS = 12

# ~3 Spieler/Screen → ~99 Mitglieder brauchen ~33 Ranking-Frames.
# Kürzere Captures (Crash/früher dhash-Stop) zählen nicht als final fertig.
MIN_VS_COMPLETE_SCREENS = 32

# City-Event-Stapel / floating VS (Update 1.0.334: Alliance Duel).
COORDS_VS               = (1110, 478)
# Alliance-Duel-Footer (HD10 1200×1920, skaliert von Fire 7).
# TODO: Ranking-Footer/Nav-Y manuell kalibrieren (Fire7 hatte y≤974 wegen System-Nav).
COORDS_RANKING          = (862, 1815)
RANKING_TAP_Y_MAX       = 1826
COORDS_ALLIANCE_FILTER  = (1092, 1791)
COORDS_VS_FALLBACKS     = (
    (1120, 465),
    (1110, 478),
    (1110, 506),
    (1100, 482),
    (1106, 347),  # oft Warzone – wird verworfen
)

VS_TAB_COORDS = {
    "Mon.":  (134, 322),
    "Tues.": (324, 324),
    "Wed.":  (514, 334),
    "Thur.": (674, 328),
    "Fri.":  (866, 339),
    "Sat.":  (1026, 324),
}

VS_DAYS = [
    {"ui": "Mon.",  "file": "Mon"},
    {"ui": "Tues.", "file": "Tue"},
    {"ui": "Wed.",  "file": "Wed"},
    {"ui": "Thur.", "file": "Thu"},
    {"ui": "Fri.",  "file": "Fri"},
    {"ui": "Sat.",  "file": "Sat"},
]

# Event-Stapel oben rechts – Season-Timer / Floating-Duel kann VS nach unten schieben.
VS_SEARCH_X_START     = 900
VS_SEARCH_Y_START     = 187
VS_SEARCH_Y_END       = 750
VS_CLUSTER_CELL       = 56
VS_MIN_CLUSTER_PIXELS = 80
VS_MIN_CENTROID_X     = 940
VS_DEDUPE_RADIUS      = 90
VS_MAX_CANDIDATES     = 6
VS_HEADER_FRAC        = 0.24
# Tue-Referenz + Ticker/aktiver Tag-Tab verschieben den Header-Hash (Di Scroll ~24–27, Wed/Thu ~36–38).
VS_HEADER_MAX_DIST    = 30
VS_HEADER_REJECT_DIST = 100  # darunter: OCR/Struktur; Chat/City liegen bei ~110+
VS_ORANGE_DAILY_MIN   = 4000
VS_DAYTAB_SEL_BRIGHT  = 3500
VS_DAYTAB_SEL_AVG     = 210.0

_REF_VS_HEADER_HASH: int | None = None


def _vs_already_done(file_label: str, tag_datum: str, prefix: str = "vs_rang") -> bool:
    """True wenn für ``tag_datum`` ein Capture existiert, das nicht nochmal geholt werden soll.

    Abgeschlossene Tage: nur gültige Nacht-/Catch-up-Captures zählen.
    Laufender Spieltag (tagsüber): jeder vorhandene Snapshot zählt — sonst würde
    bei Gegner-Retry die Own-Liste endlos neu gescrollt. Der Nacht-Cron holt den
    Finalwert trotzdem, weil Tagsüber-Captures nicht ``vs_capture_valid`` sind.
    """
    now = game_now()
    try:
        tag_date = datetime.strptime(tag_datum, "%Y-%m-%d").date()
    except ValueError:
        return False
    if now.hour < game_reset_hour():
        current_game = (now - timedelta(days=1)).date()
    else:
        current_game = now.date()
    incomplete_today = tag_date == current_game and now.hour >= game_reset_hour()

    found_any = False
    for path in glob.glob(
        os.path.join(CAPTURE_DIR, "**", f"{prefix}_{file_label}_*.json"), recursive=True,
    ):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("date") != tag_datum or data.get("file_label") != file_label:
            continue
        if data.get("discarded"):
            continue
        if not data.get("screens"):
            continue
        screens = [s for s in data.get("screens", []) if isinstance(s, str) and os.path.isfile(s)]
        if not screens:
            continue
        # Stichprobe: TIPS/Homescreen-Captures nicht als erledigt zählen.
        n = len(screens)
        sample = [screens[0], screens[n // 2], screens[-1]]
        bad = sum(
            1 for s in sample
            if match_tips_confirm(s) or not is_vs_ranking_screen(s)
        )
        if bad >= 2:
            continue
        # partial=Crash mit Teilliste: tagsüber als Zwischenstand OK, Nacht holt Final.
        if data.get("partial"):
            if incomplete_today:
                found_any = True
            continue
        # Abgeschlossene Tage: zu kurze Listen (z.B. 20/50) nicht als Final werten.
        if not incomplete_today:
            good = sum(
                1 for s in screens
                if not match_tips_confirm(s) and is_vs_ranking_screen(s)
            )
            if good < MIN_VS_COMPLETE_SCREENS:
                continue
        found_any = True
        captured_at = parse_berlin_time(data.get("captured_at", ""))
        if captured_at and vs_capture_valid(captured_at, tag_datum):
            return True
    if incomplete_today and found_any:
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
        # Trotzdem erfassen (Gegner-Vergleich / Zwischenstand). Tagsüber-Captures
        # gelten nicht als „fertig“ (vs_capture_valid) → Nacht-Cron holt den Finalwert.
        max_idx = heute_idx
    if max_idx < 0:
        return []

    for i in range(max_idx + 1):
        day        = VS_DAYS[i]
        ui_label   = day["ui"]
        file_label = day["file"]
        tag_datum  = (montag + timedelta(days=i)).strftime("%Y-%m-%d")

        need_own = not _vs_already_done(file_label, tag_datum, "vs_rang")
        need_opp = not _vs_already_done(file_label, tag_datum, "vs_opp")
        if not need_own and not need_opp:
            log(f"  VS {ui_label} ({tag_datum}) bereits erledigt ✓")
            continue

        only = os.environ.get("LASTWAR_VS_ONLY_DATE", "").strip()
        if only and tag_datum != only:
            continue

        fehlende.append((ui_label, file_label, tag_datum, need_own, need_opp))
        parts = []
        if need_own:
            parts.append("own")
        if need_opp:
            parts.append("opp")
        log(f"  VS {ui_label} ({tag_datum}) fehlt noch ({', '.join(parts)})")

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

    # Unten zuerst: Daily-VS-Badge liegt unter Warzone Duel (größerer Blau-Cluster).
    clusters.sort(key=lambda c: (-c[1], -c[2]))
    return clusters


def _dedupe_candidates(candidates: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    # Reihenfolge der Cluster beibehalten (unten zuerst), nur Duplikate streichen.
    merged: list[tuple[int, int, int]] = []
    for cx, cy, count in candidates:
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

    # Warzone + Daily-VS teilen oft einen Blau-Cluster (Centroid oben = Warzone).
    # Zusätzlicher Tap ~75px darunter trifft typischerweise Alliance Duel / Daily VS.
    expanded: list[tuple[int, int, int]] = []
    for cx, cy, count in _dedupe_candidates(_cluster_blue_pixels(blue_pixels)):
        if cy < 220 and count >= 200:
            expanded.append((cx, min(cy + 75, VS_SEARCH_Y_END - 1), count))
        expanded.append((cx, cy, count))
    return _dedupe_candidates(expanded)[:VS_MAX_CANDIDATES]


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
    return (
        "YOURALLIANCE" in text
        or "DEINEALLIANZ" in text
        or ("ALLIANZ" in text and "DEINE" in text)
    )


def _alliance_filter_is_on(image_path: str | None = None) -> bool:
    """True wenn die grüne Checkbox bei „Your Alliance“ gesetzt ist."""
    path = image_path or screenshot_temp("vs_filter_check")
    with Image.open(path) as img:
        img = img.convert("RGB")
        w, h = img.size
        box = img.crop((int(w * 0.88), int(h * 0.90), int(w * 0.98), int(h * 0.99)))
    green = 0
    for r, g, b in box.getdata():
        if g > 140 and g > r + 15 and g > b + 15:
            green += 1
    return green >= 20


def _ensure_alliance_filter(*, on: bool) -> None:
    """Your Alliance Checkbox: an = nur DawN, aus = beide Allianzen (Gegner sichtbar)."""
    currently_on = _alliance_filter_is_on()
    if currently_on == on:
        return
    log(f"→ Alliance Filter {'an' if on else 'aus'}")
    tap(*COORDS_ALLIANCE_FILTER)
    time.sleep(1.2)


def _dismiss_vs_tips(label: str) -> bool:
    """TIPS-Confirm wegklicken falls sichtbar. False wenn Spiel danach weg ist."""
    check = screenshot_temp(f"vs_tips_{label}")
    if not match_tips_confirm(check):
        return True
    log(f"TIPS vor {label} – Confirm")
    dismiss_tips_confirm()
    if foreground_package() != PACKAGE:
        log(f"Spiel weg nach TIPS ({label})")
        return False
    check2 = screenshot_temp(f"vs_tips_{label}_after")
    if match_tips_confirm(check2):
        log(f"TIPS bleibt nach Confirm ({label})")
        return False
    return True


def _vs_capture_usable(shots: list[str], *, min_good: int = 8) -> bool:
    """True wenn genug Ranking-Frames ohne TIPS-Dialog vorliegen.

    8: Fire crasht oft bei ~10; Teilliste behalten (Analyze warnt bei Lücken).
    Früher 18 — zu streng, verwarf brauchbare Opp-Partials vor Keep-on-crash.
    """
    if not shots:
        return False
    good = 0
    for path in shots:
        if match_tips_confirm(path):
            continue
        if is_vs_ranking_screen(path):
            good += 1
    return good >= min_good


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
            "WARZONEREWARDS", "REWARDS", "MATCHINFO", "GROUPING",
        )):
            return False
        orange = _vs_orange_daily_count(img)
        # Reines RANKING (nicht STRENGTHRANKING) ist der VS-/Daily-Rank-Titel.
        if title == "RANKING" or (title.startswith("RANKING") and "STRENGTH" not in title):
            return True
        # Deutsche UI: „Rang“ — OCR liefert oft nur „R“/„RA“/„RAN“ bei Scroll/Ticker.
        if title == "RANG" or title.startswith("RANG"):
            return True
        if title in ("R", "RA", "RAN") and orange >= VS_ORANGE_DAILY_MIN:
            return True

        day_sel = _vs_selected_day_tab_count(img)
        # Struktur: orange Daily Rank + 1–2 helle Tag-Tabs (Di+Nachbar kann mitzählen).
        # Spende hat mehrere helle Tabs; Chat/City haben kein Orange bzw. 0 Slots.
        if orange >= VS_ORANGE_DAILY_MIN and 1 <= day_sel <= 2:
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


def _find_ranking_tap(image_path: str) -> tuple[int, int] | None:
    """Ranking-Icon auf Alliance-Duel: OCR auf Label, Tap auf Icon darüber."""
    try:
        import pytesseract
    except Exception:
        return None
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            w, h = img.size
            y0 = int(h * 0.82)
            bot = img.crop((0, y0, w, h))
            data = pytesseract.image_to_data(bot, output_type=pytesseract.Output.DICT)
    except Exception:
        return None
    best = None
    for i, text in enumerate(data.get("text", [])):
        if "rank" not in text.strip().lower():
            continue
        try:
            conf = float(data["conf"][i])
        except (KeyError, ValueError, TypeError):
            conf = -1
        if conf < 40:
            continue
        cx = data["left"][i] + data["width"][i] // 2
        # Label sitzt unter dem Icon; Icon-Mitte ~25–35 px höher, unter Nav.
        cy = y0 + data["top"][i] - 28
        cy = max(int(h * 0.88), min(cy, RANKING_TAP_Y_MAX))
        if best is None or conf > best[0]:
            best = (conf, cx, cy)
    if best is None:
        return None
    return best[1], best[2]


def _ranking_tap_candidates(hub_path: str) -> list[tuple[int, int]]:
    # Feste Koordinaten zuerst – OCR-Y driftete auf 957 und crashte häufiger.
    coords: list[tuple[int, int]] = []
    for rx, ry in (
        COORDS_RANKING,
        (862, 1819),
        (860, 1809),
        (900, 1815),
        (820, 1815),
    ):
        if ry > RANKING_TAP_Y_MAX:
            continue
        if (rx, ry) not in coords:
            coords.append((rx, ry))
    found = _find_ranking_tap(hub_path)
    if found and found not in coords and found[1] <= RANKING_TAP_Y_MAX:
        coords.append(found)
    return coords


def _tap_ranking_and_confirm(hub_path: str) -> bool:
    """Tippt Ranking auf dem Duel-Hub und prüft die Ranking-Ansicht."""
    # Kein Memory-Free hier: force-stop/Atmung-Warten unter Swap-Druck → LMK.
    # Feste Ranking-Koordinate zuerst (OCR fand 431,957 und crashte öfter).
    for rx, ry in _ranking_tap_candidates(hub_path):
        if foreground_package() != PACKAGE:
            log("Spiel weg vor Ranking-Tap – Abbruch")
            return False
        log(f"→ Ranking @ ({rx},{ry})")
        unity_tap(rx, ry)
        # Settle ohne Screencap: Texture-Load.
        time.sleep(4.0)
        if foreground_package() != PACKAGE:
            log("Spiel-Crash nach Ranking-Tap (LMK/OOM)")
            return False
        check = screenshot_temp("vs_ranking_check")
        if is_vs_ranking_screen(check):
            log("→ Alliance Filter")
            tap(*COORDS_ALLIANCE_FILTER)
            time.sleep(1.5)
            if foreground_package() != PACKAGE:
                log("Spiel-Crash nach Alliance-Filter")
                return False
            check2 = screenshot_temp("vs_ranking_filter_check")
            if is_vs_ranking_screen(check2) or is_vs_ranking_screen(check):
                log("VS-Ranking-Bildschirm bestätigt ✓")
                return True
        title = ""
        try:
            with Image.open(check) as img:
                title = _vs_title_text(img.convert("RGB"))
        except OSError:
            pass
        if "REWARD" in title or ("WARZONE" in title and "RANKING" not in title):
            press_back()
            time.sleep(1.0)
    return False


def _try_open_ranking_from(vx: int, vy: int, count: int, label: str) -> bool:
    if foreground_package() != PACKAGE:
        log("Spiel weg vor VS-Tap – Abbruch")
        return False
    log(f"→ {label} @ ({vx},{vy}) [{count} px]")
    tap(vx, vy)
    time.sleep(2.5)
    if foreground_package() != PACKAGE:
        log("Spiel-Crash nach VS-Tap (LMK/OOM)")
        return False

    hub = screenshot_temp("vs_hub_check")
    # Warzone-Turnier (Match Info / Grouping/Rewards) ist nicht der Daily-Rank-Pfad.
    # Alliance Duel (Today's Theme) hat Ranking/Reward-Icons im Footer.
    if match_tips_confirm(hub):
        if not _dismiss_vs_tips("vs_hub"):
            return False
        hub = screenshot_temp("vs_hub_after_tips")

    # Falscher Tap (z.B. alter Fallback 520,525) öffnet To-do statt Alliance Duel.
    # Ranking-Tap darunter trifft Chat und crashed/verwirrte die Navigation.
    if match_todo_list(hub):
        log("To-do List statt Alliance Duel – schließe, anderer Einstieg")
        dismiss_todo_list()
        return False

    try:
        with Image.open(hub) as img:
            hub_title = _vs_title_text(img.convert("RGB"))
    except OSError:
        hub_title = ""
    if "WARZONE" in hub_title and "RANKING" not in hub_title:
        log(f"Warzone-Hub statt Alliance Duel ({hub_title}) – anderer Einstieg")
        _return_to_city()
        return False
    if any(tok in hub_title for tok in ("CHAT", "MOMENTS", "PRIVATE")):
        log(f"Chat statt Alliance Duel ({hub_title}) – BACK")
        press_back()
        time.sleep(1.0)
        return False

    if _tap_ranking_and_confirm(hub):
        return True

    log("Falscher Bildschirm nach VS-Navigation (kein Ranking)")
    _return_to_city()
    return False


def _open_alliance_duel_via_menu() -> bool:
    """Alliance → Alliance Events öffnet Alliance Duel (UI 1.0.334)."""
    log("→ Alliance (für Alliance Duel)")
    tap(1116, 1358)
    time.sleep(3.5)
    if foreground_package() != PACKAGE:
        return False
    log("→ Alliance Events @ (320,1538)")
    tap(320, 1538)
    time.sleep(3.5)
    if foreground_package() != PACKAGE:
        return False
    hub = screenshot_temp("vs_alliance_events_hub")
    if match_tips_confirm(hub):
        if not _dismiss_vs_tips("alliance_events"):
            return False
        hub = screenshot_temp("vs_alliance_events_hub2")
    try:
        with Image.open(hub) as img:
            title = _vs_title_text(img.convert("RGB"))
    except OSError:
        title = ""
    if "WARZONE" in title and "ALLIANCE" not in title:
        log(f"Alliance Events öffnete Warzone ({title})")
        _return_to_city()
        return False
    if _tap_ranking_and_confirm(hub):
        return True
    _return_to_city()
    return False


def navigate_to_vs_ranking() -> bool:
    """
    Öffnet die VS-Ranking-Ansicht. Probiert mehrere Button-Kandidaten und bricht ab,
    wenn kein Ranking bestätigt werden kann (kein blindes Weiterscrollen).
    """
    if foreground_package() != PACKAGE:
        log("Spiel weg vor VS-Nav – Abbruch für Memory-Restart")
        return False
    # Primär: blaue Pixel-Kandidaten (Daily VS unter Warzone), dann feste Fallbacks.
    # Alliance→Events tippt in 1.0.334 oft daneben (bleibt im Alliance-Menü).
    candidates = find_vs_button_candidates()
    for idx, (vx, vy, count) in enumerate(candidates, start=1):
        if foreground_package() != PACKAGE:
            log("Spiel weg während VS-Navigation – Abbruch (kein Tap-Spam)")
            return False
        if _try_open_ranking_from(vx, vy, count, f"VS-Kandidat {idx}/{len(candidates)}"):
            return True
        if foreground_package() != PACKAGE:
            log("Spiel-Crash in VS-Navigation – Abbruch für Memory-Restart")
            return False

    for idx, (vx, vy) in enumerate(COORDS_VS_FALLBACKS, start=1):
        if foreground_package() != PACKAGE:
            log("Spiel weg vor VS-Fallback – Abbruch")
            return False
        if _try_open_ranking_from(vx, vy, 0, f"VS-Fallback {idx}/{len(COORDS_VS_FALLBACKS)}"):
            return True
        if foreground_package() != PACKAGE:
            log("Spiel-Crash nach VS-Fallback – Abbruch")
            return False

    if foreground_package() == PACKAGE and _open_alliance_duel_via_menu():
        return True

    if not candidates:
        log("VS-Button nicht gefunden – Season/Event-Stapel evtl. ohne aktives VS")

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
        log(f"VS-Capture Versuch {attempt}/{MAX_CAPTURE_ATTEMPTS}")

        # Schon auf Ranking (z.B. manueller/vorheriger Einstieg): nicht neu starten.
        already = screenshot_temp("vs_already_check")
        if is_vs_ranking_screen(already):
            log("Bereits auf VS-Ranking – Navigation übersprungen")
        else:
            if not spiel_vorbereiten(force_restart=force):
                log("Spiel-Vorbereitung fehlgeschlagen – neuer Versuch")
                continue
            if not navigate_to_vs_ranking():
                log("VS-Navigation fehlgeschlagen – neuer Versuch")
                continue

        crashed = False
        for ui_label, file_label, tag_datum, need_own, need_opp in fehlende:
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

            if need_own:
                if not _dismiss_vs_tips(f"own_{file_label}"):
                    crashed = True
                    break
                _ensure_alliance_filter(on=True)
                # Kein Reset nach frischem Ranking-Einstieg: Up-Scrolls crashen das
                # Spiel auf dem Fire-Tablet; Tab-Wechsel startet die Liste oben.
                time.sleep(2.5)
                if foreground_package() != PACKAGE:
                    log(f"Spiel-Crash vor Own-Capture '{ui_label}' – neuer Versuch")
                    crashed = True
                    break
                # Timestamp im Prefix: Retries überschreiben keine guten PNGs.
                run_id = datetime.now().strftime("%H%M%S")
                shot_prefix = f"vs_rang_{file_label}_{run_id}"
                # ~3 Spieler/Screen → ~99 Mitglieder: min_shots nahe MIN_VS_COMPLETE.
                # Soft down_vs + Keep-on-crash; zu kurze Partials zählen nicht als fertig.
                shots = capture_screenshots(
                    shot_prefix, max_shots=55, direction="down_vs",
                    min_shots=MIN_VS_COMPLETE_SCREENS,
                )
                if not _vs_capture_usable(shots):
                    log(f"Tab {ui_label}: Own-Capture unbrauchbar "
                        f"(TIPS/zu wenig Ranking) – verworfen")
                    crashed = True
                    break
                game_gone = foreground_package() != PACKAGE
                if game_gone:
                    # Nach genug Ranking-Frames: Manifest trotzdem sichern,
                    # sonst gehen brauchbare Captures durch den Crash verloren.
                    log(f"Spiel weg nach Own-Capture '{ui_label}' – "
                        f"behalte {len(shots)} Screens")
                good_n = sum(
                    1 for s in shots
                    if not match_tips_confirm(s) and is_vs_ranking_screen(s)
                )
                incomplete = game_gone or good_n < MIN_VS_COMPLETE_SCREENS
                if incomplete and not game_gone:
                    log(f"Own '{ui_label}' zu kurz ({good_n}<{MIN_VS_COMPLETE_SCREENS}) "
                        f"– als partial, Retry")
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
                    "partial":     incomplete,
                }, f"vs_rang_{file_label}"))
                if incomplete:
                    crashed = True
                    break

            if need_opp:
                if foreground_package() != PACKAGE:
                    log(f"Spiel-Crash vor Gegner-Capture '{ui_label}' – neuer Versuch")
                    crashed = True
                    break
                if not _dismiss_vs_tips(f"opp_{file_label}"):
                    crashed = True
                    break
                # Own-Scroll endet unten. Kein Up-Scroll (Fire/Unity-Crash) —
                # Tab erneut tippen startet die Liste oben (wie Own-Pfad).
                log(f"→ VS Tab {ui_label} erneut (Opp-Top ohne Up-Scroll)")
                tap(x, y)
                time.sleep(1.8)
                if foreground_package() != PACKAGE:
                    log(f"Spiel-Crash nach Opp-Tab '{ui_label}' – neuer Versuch")
                    crashed = True
                    break
                top_check = screenshot_temp(f"vs_opp_{file_label}_top")
                if match_tips_confirm(top_check):
                    if not _dismiss_vs_tips(f"opp_top_{file_label}"):
                        crashed = True
                        break
                    top_check = screenshot_temp(f"vs_opp_{file_label}_top2")
                if not is_vs_ranking_screen(top_check):
                    log(f"Tab {ui_label}: vor Gegner-Filter kein Ranking – verworfen")
                    crashed = True
                    break
                _ensure_alliance_filter(on=False)
                filt_check = screenshot_temp(f"vs_opp_{file_label}_filter")
                if match_tips_confirm(filt_check):
                    if not _dismiss_vs_tips(f"opp_filt_{file_label}"):
                        crashed = True
                        break
                    filt_check = screenshot_temp(f"vs_opp_{file_label}_filter_r")
                if not is_vs_ranking_screen(filt_check):
                    log(f"Tab {ui_label}: nach Filter-aus kein Ranking – verworfen")
                    crashed = True
                    break
                if _alliance_filter_is_on(filt_check):
                    log(f"Tab {ui_label}: Alliance-Filter noch an – erneuter Tap")
                    tap(*COORDS_ALLIANCE_FILTER)
                    time.sleep(1.2)
                    filt_check = screenshot_temp(f"vs_opp_{file_label}_filter2")
                    if _alliance_filter_is_on(filt_check) or not is_vs_ranking_screen(filt_check):
                        log(f"Tab {ui_label}: Filter-aus fehlgeschlagen – verworfen")
                        crashed = True
                        break
                # Filter-Toggle kann Scroll-Position verrutschen → Tab erneut.
                log(f"→ VS Tab {ui_label} erneut (Opp nach Filter)")
                tap(x, y)
                time.sleep(1.8)
                if foreground_package() != PACKAGE:
                    log(f"Spiel-Crash nach Opp-Filter-Tab '{ui_label}' – neuer Versuch")
                    crashed = True
                    break
                top_check = screenshot_temp(f"vs_opp_{file_label}_ready")
                if not is_vs_ranking_screen(top_check):
                    log(f"Tab {ui_label}: nach Tab-Retap kein Ranking (Gegner) – verworfen")
                    crashed = True
                    break
                # Wie Own: Tips, soft down_vs, brauchbare Teilliste behalten.
                if not _dismiss_vs_tips(f"opp_ready_{file_label}"):
                    crashed = True
                    break
                time.sleep(2.5)
                run_id = datetime.now().strftime("%H%M%S")
                opp_prefix = f"vs_opp_{file_label}_{run_id}"
                opp_shots = capture_screenshots(
                    opp_prefix, max_shots=55, direction="down_vs",
                    min_shots=MIN_VS_COMPLETE_SCREENS,
                )
                if not _vs_capture_usable(opp_shots):
                    log(f"Tab {ui_label}: Gegner-Capture unbrauchbar "
                        f"(TIPS/zu wenig Ranking) – verworfen")
                    crashed = True
                    break
                game_gone = foreground_package() != PACKAGE
                if game_gone:
                    log(f"Spiel weg nach Gegner-Capture '{ui_label}' – "
                        f"behalte {len(opp_shots)} Screens")
                good_n = sum(
                    1 for s in opp_shots
                    if not match_tips_confirm(s) and is_vs_ranking_screen(s)
                )
                incomplete = game_gone or good_n < MIN_VS_COMPLETE_SCREENS
                if incomplete and not game_gone:
                    log(f"Opp '{ui_label}' zu kurz ({good_n}<{MIN_VS_COMPLETE_SCREENS}) "
                        f"– als partial, Retry")
                manifests.append(save_manifest({
                    "type":        "vs_opponent",
                    "workflow":    "vs_opp",
                    "name":        f"VS Opponent – {ui_label}",
                    "date":        tag_datum,
                    "weekday":     ui_label,
                    "file_label":  file_label,
                    "captured_at": datetime.now().isoformat(),
                    "screens":     opp_shots,
                    "ocr_done":    False,
                    "partial":     incomplete,
                }, f"vs_opp_{file_label}"))
                if incomplete:
                    crashed = True
                    break
                _ensure_alliance_filter(on=True)

        if crashed:
            continue
        return manifests

    raise RuntimeError(
        f"VS-Capture nach {MAX_CAPTURE_ATTEMPTS} Versuchen fehlgeschlagen "
        "(VS-Navigation/Ranking-Erkennung oder Spiel-Crash)")
