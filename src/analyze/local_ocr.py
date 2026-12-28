#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/analyze/local_ocr.py — Lokale OCR (Tesseract) für Ranglisten-Screenshots.

Strategie: Vision (Claude) wird nur noch als Fallback benutzt. Zuerst wird
jeder Screenshot lokal per Tesseract gelesen. Layout der Listen ist fix:

    [Rang] [Avatar] [Rang-Badge] [Name] ............ [Wert]

Pro Screenshot werden unvollständig gelesene Zeilen verworfen; der Screenshot
gilt als "klar", wenn genügend vollständige Zeilen übrig bleiben und deren Werte
absteigend sind (Listen sind nach Wert sortiert). Andernfalls geht der Screenshot
an die Vision-OCR. Der große konturierte Rang wird lokal nicht gelesen
(unzuverlässig und stromabwärts unnötig).

Ist Tesseract nicht verfügbar, wird transparent komplett auf Vision
zurückgefallen.
"""

import os
import re

from PIL import Image

from src.analyze.base import log

DEBUG = bool(os.environ.get("LOCAL_OCR_DEBUG"))

try:
    import pytesseract
    pytesseract.get_tesseract_version()
    LOCAL_OCR_AVAILABLE = True
except Exception:
    LOCAL_OCR_AVAILABLE = False


# ============================================================
# LAYOUT (Anteile der Bildbreite/-höhe)
# ============================================================
BADGE_X = (0.315, 0.385)
NAME_X  = (0.385, 0.72)
VALUE_X = (0.72, 0.99)

# VS-Ranglisten sind anders aufgebaut: pro Karte zwei Textzeilen
# (Spielername oben, "[Tag] Allianzname" darunter) und KEIN R-Rollen-Badge,
# d. h. der Name beginnt weiter links. Daher eigener Namensbereich und nur die
# obere Hälfte des Bandes lesen, sonst landet der Allianzname im Ergebnis.
NAME_X_VS        = (0.345, 0.72)
VS_NAME_TOP_FRAC = 0.52

# Saisonbeiträge: kein R-Badge, Name inkl. [Allianz]-Tag, Punkte vor den Rewards.
NAME_X_SEASON  = (0.325, 0.645)         # starts at the tag, ends where the points begin
VALUE_X_SEASON = (0.645, 0.805)         # no overlap with the name; 0.78 cut the last digit from 10.000.000 on

SCAN_Y      = (0.185, 0.90)           # vertikaler Scanbereich (ohne Kopf/Tabs/Buttons)
                                      # 0.185 startet knapp unter dem Spaltenkopf (~0.16),
                                      # damit die Platz-1-Zeile (gold, ~0.20) nicht abgeschnitten wird
BG_SAMPLE_X = (0.58, 0.62, 0.66)      # ruhiger Karten-Hintergrund (zwischen Name und Wert)
MIN_ROW_FRAC = 0.025                  # Mindesthöhe einer Zeile relativ zur Bildhöhe
UPSCALE = 4


# ============================================================
# HILFSFUNKTIONEN
# ============================================================
def _digits(s: str) -> str:
    return "".join(c for c in s if c.isdigit())


def _clean_name(s: str) -> str:
    s = s.replace("\n", " ").strip()
    return re.sub(r"\s+", " ", s)


def _otsu(gray: Image.Image) -> int:
    """Optimaler Schwellwert nach Otsu aus dem Histogramm."""
    hist  = gray.histogram()[:256]
    total = sum(hist)
    if total == 0:
        return 127
    sum_all = sum(i * hist[i] for i in range(256))
    sum_b = w_b = 0
    best = 0
    thr  = 127
    for i in range(256):
        w_b += hist[i]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += i * hist[i]
        m_b = sum_b / w_b
        m_f = (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between >= best:
            best, thr = between, i
    return thr


def _prep(crop: Image.Image) -> Image.Image:
    g = crop.convert("L")
    g = g.resize((g.width * UPSCALE, g.height * UPSCALE))
    t = _otsu(g)
    return g.point(lambda p: 0 if p < t else 255)


def _ocr(crop: Image.Image, whitelist: str | None = None, psm: int = 7) -> str:
    config = f"--psm {psm}"
    if whitelist:
        config += f" -c tessedit_char_whitelist={whitelist}"
    return pytesseract.image_to_string(_prep(crop), config=config).strip()


def _ocr_digits(crop: Image.Image) -> str:
    """
    Zahlen-OCR mit mehreren Bild-Varianten und PSM-Fallback.

    Wie bei den Namen lässt das aggressive 4×-Upscale (``_prep``) Tesseract bei
    einzelnen Zeilen leer ausgehen. Es wird daher zuerst in Originalgröße bzw.
    leicht skaliert gelesen; ``_prep`` dient nur als letzter Fallback. Das erste
    nichtleere Ziffern-Ergebnis gewinnt.
    """
    g = crop.convert("L")
    t = _otsu(g)
    variants = [
        g,                                                   # Originalgröße (am zuverlässigsten)
        g.resize((g.width * 2, g.height * 2)),               # leichtes Upscale
        g.point(lambda p: 0 if p < t else 255),              # binarisiert
        _prep(crop),                                         # 4× binarisiert (Fallback)
    ]
    for img in variants:
        for psm in (7, 6):
            config = f"--psm {psm} -c tessedit_char_whitelist=0123456789"
            digits = _digits(pytesseract.image_to_string(img, config=config))
            if digits:
                return digits
    return ""


_GROUPED_POINTS = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{3})+$|(?<![\d.])\d{1,3}$")


def parse_grouped_points(text: str) -> str:
    """Digits of a dot-grouped number ("627.610"), "" if the grouping is broken.

    The season list prints thousands separators, so a lost last digit
    ("35.374.96") is detectable, and digits of the player name in front of the
    value ("3 825.111", "123456 627.610") can be told apart from the points.
    """
    m = _GROUPED_POINTS.search(text.strip())
    return _digits(m.group(0)) if m else ""


def _ocr_points_season(crop: Image.Image) -> str:
    """Season points: first variant with intact thousands grouping wins."""
    g = crop.convert("L")
    t = _otsu(g)
    for img in (g, g.resize((g.width * 2, g.height * 2)), g.point(lambda p: 0 if p < t else 255)):
        text = pytesseract.image_to_string(
            img, config="--psm 7 -c tessedit_char_whitelist=0123456789.")
        points = parse_grouped_points(text)
        if points:
            return points
    return ""


def _ocr_name(crop: Image.Image) -> str:
    """
    Namens-OCR mit mehreren Varianten und PSM-Fallback.

    Wichtig: das aggressive 4×-Upscale aus ``_prep`` (gut für die kleinen
    Zahlen) macht die Buchstaben zu groß und lässt Tesseract bei vielen Namen
    leer ausgehen. Namen werden daher in Originalgröße bzw. nur leicht (2×)
    skaliert gelesen; Binarisierung dient nur als letzter Fallback. Das erste
    plausible Ergebnis gewinnt.
    """
    g = crop.convert("L")
    variants = [
        g,                                                   # Originalgröße (am zuverlässigsten)
        g.resize((g.width * 2, g.height * 2)),               # leichtes Upscale
    ]
    t = _otsu(g)
    variants.append(g.point(lambda p: 0 if p < t else 255))  # binarisiert als Fallback

    for img in variants:
        for psm in (7, 6):
            txt = _clean_name(pytesseract.image_to_string(img, config=f"--psm {psm}").strip())
            if _plausible_name(txt):
                return txt
    return ""


def _ocr_badge(crop: Image.Image) -> str:
    """Liest das kleine R1–R5-Badge robust aus.

    Die Badge-Zeichen sind deutlich kleiner als Name/Wert und sitzen auf einem
    kontrastreichen Schild. Ein einziges 4x-binarisiertes OCR reicht hier nicht
    zuverlässig; stattdessen werden mehrere Graustufen-/Binarisierungsvarianten
    und PSMs probiert. Das erste exakte ``R[1-5]`` gewinnt.
    """
    g = crop.convert("L")
    t = _otsu(g)
    variants = [
        g,
        g.resize((g.width * 2, g.height * 2)),
        g.resize((g.width * 3, g.height * 3)),
        g.point(lambda p: 0 if p < t else 255),
        _prep(crop),
    ]
    for img in variants:
        for psm in (8, 7, 13, 6):
            txt = pytesseract.image_to_string(
                img,
                config=f"--psm {psm} -c tessedit_char_whitelist=Rr12345",
            ).upper().replace(" ", "")
            m = re.search(r"R[1-5]", txt)
            if m:
                return m.group(0)
    return ""


def _detect_rows(img: Image.Image) -> list[tuple[int, int]]:
    """
    Findet je Karte ein Textzeilen-Band. Karten enthalten dunklen Inhalt
    (Rang/Avatar/Name/Wert), die Lücken/Separatoren zwischen den Karten sind
    gleichmäßig hell. Eine Zeile ist also ein zusammenhängender y-Bereich mit
    genügend dunklen Pixeln. Robust gegen Scroll-Versatz und Kartenfarbe.

    Hinweis: Die grün hinterlegte Eigen-Zeile in der Liste wird mitgelesen –
    der eigene Account steht regulär im Ranking. Die abgesetzte Eigen-Rang-Box
    am unteren Bildrand wird NICHT mehr per Farbe ausgeschlossen, sondern später
    über die Reihenfolge gefiltert (``_drop_out_of_order``): ihr fixer Wert steht
    sonst unten und würde die Absteigend-Prüfung brechen.
    """
    w, h = img.size
    lum = img.convert("L").load()
    y_start, y_end = int(h * SCAN_Y[0]), int(h * SCAN_Y[1])
    xa, xb = int(w * 0.05), int(w * 0.95)
    step = 3
    n = len(range(xa, xb, step))
    min_dark = max(6, n // 30)

    active = [False] * h
    for y in range(y_start, y_end):
        dark = sum(1 for x in range(xa, xb, step) if lum[x, y] <= 115)
        active[y] = dark >= min_dark

    rows  = []
    min_h = int(h * MIN_ROW_FRAC)
    y = y_start
    while y < y_end:
        if not active[y]:
            y += 1
            continue
        start = last = y
        gap = 0
        while y < y_end and (active[y] or gap < 8):   # kleine Lücken überbrücken
            if active[y]:
                gap, last = 0, y
            else:
                gap += 1
            y += 1
        if last - start >= min_h:
            rows.append((start, last + 1))
    if DEBUG:
        log(f"[local_ocr] {len(rows)} Bänder: {rows}")
    return rows


# ============================================================
# EXTRAKTION
# ============================================================
def extract_rows(image_path: str, kind: str) -> list[dict]:
    """
    Liest einen Screenshot lokal aus.
    Gibt Zeilen mit {rang, name, value, alliance_rank} zurück.
    """
    with Image.open(image_path) as im:
        img  = im.convert("RGB")
        w, h = img.size
        out  = []
        for (y0, y1) in _detect_rows(img):
            bandh   = y1 - y0
            pad     = int(bandh * 0.20)               # Band ist die Textzeile -> leicht nach außen erweitern
            ya, yb  = max(0, y0 - pad), min(h, y1 + pad)

            def crop(xr, top=ya, bot=yb):
                return img.crop((int(w * xr[0]), top, int(w * xr[1]), bot))

            if kind == "season":
                value = _ocr_points_season(crop(VALUE_X_SEASON))
                name = _ocr_name(crop(NAME_X_SEASON))
                name = re.sub(r"^\s*\[[^\]]*\]\s*", "", name).strip()
            elif kind == "vs":
                value = _ocr_digits(crop(VALUE_X))
                # Nur obere Bandhälfte (Spielername), Allianzzeile darunter weglassen.
                name_bot = ya + int((yb - ya) * VS_NAME_TOP_FRAC)
                name = _ocr_name(crop(NAME_X_VS, bot=name_bot))
            else:
                value = _ocr_digits(crop(VALUE_X))
                name = _ocr_name(crop(NAME_X))

            # Rang wird nicht gelesen (große konturierte Ziffern unzuverlässig, downstream unnötig)
            row = {"rang": "", "name": name, "value": value, "alliance_rank": ""}
            if kind == "kills":
                row["alliance_rank"] = _ocr_badge(crop(BADGE_X))
            out.append(row)
        return out


# ============================================================
# KLARHEITS-HEURISTIK
# ============================================================
def _plausible_name(name: str) -> bool:
    if len(name) < 2:
        return False
    if not any(c.isalnum() for c in name):
        return False
    good = sum(1 for c in name if c.isalnum() or c.isspace())
    return good / len(name) >= 0.6


MIN_LOCAL_ROWS = 4


MAX_ORDER_OUTLIERS = 1   # erlaubte Ausreißer gg. Absteigend (v. a. die Eigen-Box)


def complete_rows(rows: list[dict]) -> list[dict]:
    """Nur Zeilen mit numerischem Wert UND plausiblem Namen (Geister-Zeilen aus
    der Segmentierung – Avatar-Fragmente o. Ä. – fliegen raus)."""
    return [r for r in rows if r["value"].isdigit() and _plausible_name(r["name"])]


def _drop_out_of_order(good: list[dict]) -> list[dict]:
    """
    Entfernt Zeilen, die die absteigende Reihenfolge verletzen. Die Listen sind
    nach Wert sortiert; ein höherer Wert nach einem niedrigeren ist also ein
    Ausreißer. Das betrifft v. a. die abgesetzte Eigen-Rang-Box, deren fixer Wert
    in jedem Screen unten auftaucht, aber auch einzelne verlesene Zahlen.
    """
    kept: list[dict] = []
    for r in good:
        v = int(r["value"])
        if not kept or v <= int(kept[-1]["value"]):
            kept.append(r)
    return kept


def is_clear(rows: list[dict]) -> bool:
    """
    Akzeptiert einen Screenshot lokal, wenn nach dem Filtern genügend
    vollständige, absteigend sortierte Zeilen übrig bleiben.

    Das Absteigend-Kriterium nutzt aus, dass die Listen nach Wert sortiert sind,
    und fängt verlesene/verschmolzene Zahlen ab. Wenige Ausreißer (v. a. die
    abgesetzte Eigen-Rang-Box) werden toleriert und verworfen; bleiben zu wenige
    saubere Zeilen oder zu viele Ausreißer, geht der ganze Screenshot an Vision.
    """
    good = complete_rows(rows)
    if len(good) < MIN_LOCAL_ROWS:
        return False
    kept = _drop_out_of_order(good)
    return len(kept) >= MIN_LOCAL_ROWS and (len(good) - len(kept)) <= MAX_ORDER_OUTLIERS


# ============================================================
# ORCHESTRIERUNG: lokal zuerst, Vision als Fallback
# ============================================================
def ocr_screens(screens: list[str], *, kind: str, value_field: str,
                vision_fn, want_alliance_rank: bool = False) -> list[dict]:
    """
    Liest alle Screens. Klare Screens lokal, unklare per ``vision_fn``.

    vision_fn(list[str]) -> list[dict]: bekommt die unklaren Screens und
    liefert fertige Eintrag-Dicts (gleiches Format wie bisher).
    """
    if not LOCAL_OCR_AVAILABLE:
        log("Tesseract nicht verfügbar – komplett Vision-OCR")
        return vision_fn(screens)

    collected  = []
    unclear    = []
    rank_retry = []
    local_rows = 0

    for shot in screens:
        try:
            rows = extract_rows(shot, kind)
        except Exception as e:
            log(f"Lokale OCR Fehler ({shot}): {e}")
            rows = []

        if rows and is_clear(rows):
            good = _drop_out_of_order(complete_rows(rows))
            needs_rank_retry = (
                kind == "kills"
                and want_alliance_rank
                and good
                and any(not r["alliance_rank"] for r in good)
            )
            if needs_rank_retry:
                rank_retry.append(shot)
                continue
            for r in good:
                entry = {"rang": "", "name": r["name"], value_field: r["value"]}
                if want_alliance_rank and r["alliance_rank"]:
                    entry["alliance_rank"] = r["alliance_rank"]
                collected.append(entry)
            local_rows += len(good)
        else:
            unclear.append(shot)

    log(f"Lokale OCR: {len(screens) - len(unclear) - len(rank_retry)}/{len(screens)} Screens lokal "
        f"({local_rows} Zeilen), {len(unclear)} unklar, {len(rank_retry)} Badge-Retry an Vision")

    if unclear:
        collected.extend(vision_fn(unclear))
    if rank_retry:
        collected.extend(vision_fn(rank_retry))

    return collected


# ============================================================
# CLI-TEST
# ============================================================
if __name__ == "__main__":
    import sys

    kind = sys.argv[1] if len(sys.argv) > 1 else "kills"
    for path in sys.argv[2:]:
        rows = extract_rows(path, kind)
        print(f"\n=== {path} (clear={is_clear(rows)}) ===")
        for r in rows:
            print(r)
