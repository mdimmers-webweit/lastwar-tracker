#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/capture/presence.py — Last-Online (Mitglieder) + Allianzgeschenk."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime

from PIL import Image

from src.capture.base import (
    CAPTURE_DIR,
    PACKAGE,
    _list_hash,
    capture_screenshots,
    foreground_package,
    game_date,
    hamming,
    log,
    press_back,
    reset_list_to_top,
    save_manifest,
    scan_scroll_down,
    scan_scroll_down_fast,
    screenshot_temp,
    screenshot_to_path,
    spiel_vorbereiten,
    swipe,
    tap,
    SCR_H,
    SCR_W,
)
from src.notify import alert_gifts_skipped

COORDS_ALLIANCE = (1116, 1358)

# Member list rows are ~168px; only ~4.5 rows are visible. The fast feed
# scroll (576px @380ms) flings past the visible area and skipped 1-2 members
# per step (only ~66 of 99 captured). Slow, short drag = no fling, overlap.
MEMBER_SCROLL_FROM = 0.74
MEMBER_SCROLL_TO = 0.50     # 0.24 * 1920 ≈ 460px ≈ 2.7 rows
MEMBER_SCROLL_MS = 1100


# Set by _capture_members_online_screens: True only if the list end was
# reached. The game hides the longest-offline members, so analysis may treat
# missing R3 members as "offline longer than the last row" only in that case.
_LAST_LIST_COMPLETE = False


def _scroll_member_list() -> None:
    swipe(SCR_W // 2, int(SCR_H * MEMBER_SCROLL_FROM),
          SCR_W // 2, int(SCR_H * MEMBER_SCROLL_TO), MEMBER_SCROLL_MS)

# Alliance-Menü 2×5 (Stärke-Rangliste ~976,1421 = rechts Zeile 4).
_FALLBACK_MITGLIEDER = ((900, 1140), (920, 1160), (880, 1120), (900, 1200))
_FALLBACK_GESCHENK = ((340, 1140), (320, 1160), (360, 1120), (340, 1200))

MAX_CAPTURE_ATTEMPTS = 3


def _find_label_tap(image_path: str, needles: tuple[str, ...]) -> tuple[int, int] | None:
    try:
        import pytesseract
    except Exception:
        return None
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            w, h = img.size
            # Button-Grid unter Banner/Beschreibung
            region = img.crop((0, int(h * 0.42), w, int(h * 0.92)))
            data = pytesseract.image_to_data(region, lang="deu+eng", output_type=pytesseract.Output.DICT)
    except Exception:
        return None
    y0 = int(h * 0.42)
    best = None
    for i, text in enumerate(data.get("text", [])):
        t = text.strip().lower().replace(" ", "")
        if not t:
            continue
        if not any(n in t for n in needles):
            continue
        try:
            conf = float(data["conf"][i])
        except (KeyError, ValueError, TypeError):
            conf = -1
        if conf < 35:
            continue
        cx = data["left"][i] + data["width"][i] // 2
        cy = y0 + data["top"][i] + data["height"][i] // 2
        if best is None or conf > best[0]:
            best = (conf, cx, cy)
    if best is None:
        return None
    return best[1], best[2]


def _open_alliance_menu() -> bool:
    log("→ Alliance")
    tap(*COORDS_ALLIANCE)
    time.sleep(3.5)
    return foreground_package() == PACKAGE


def _tap_alliance_button(label: str, needles: tuple[str, ...], fallbacks: tuple[tuple[int, int], ...]) -> bool:
    check = screenshot_temp(f"alliance_menu_{label}")
    found = _find_label_tap(check, needles)
    candidates = ([found] if found else []) + list(fallbacks)
    for i, pair in enumerate(candidates):
        if not pair:
            continue
        x, y = pair
        log(f"→ {label} @ ({x},{y})" + (" [ocr]" if i == 0 and found else f" [fb{i}]"))
        tap(x, y)
        time.sleep(3.0)
        if foreground_package() != PACKAGE:
            return False
        return True
    return False


# Akkordeon: R4 nur erkennen (nie tippen). Priorität: R3 → R2 → R1.
_ACCORDION_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("R4", ("leadership",)),  # nicht "r4" allein — zu viele False Positives
    ("R3", ("active",)),  # "Active Players"; "[R3|" oft Müll
    ("R2", ("new",)),  # "New Players"
    ("R1", ("warning",)),  # "Warning!"
)
# Nur diese Gruppen aufklappen (Last-Online der Masse).
_EXPAND_LABELS = frozenset({"R3", "R2", "R1"})

# Akkordeon-/UI-Chrome — nie als Spielername zählen
_UI_STOPWORDS = frozenset(
    {
        "leadership",
        "active",
        "players",
        "player",
        "new",
        "warning",
        "warning!",
        "mitglieder",
        "mitglied",
        "suchen",
        "verwalten",
        "kampfkraft",
        "online",
        "vor",
        "std",
        "std.",
        "min",
        "min.",
        "r1",
        "r2",
        "r3",
        "r4",
        "r5",
        "lv",
        "lv.",
        "anes",  # OCR-Müll neben Active
    }
)


def _ocr_tokens(image_path: str) -> list[dict]:
    """Flache OCR-Tokens mit Mittelpunkt (leer bei Fehler)."""
    try:
        import pytesseract
    except Exception:
        return []
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            w, h = img.size
            data = pytesseract.image_to_data(
                img, lang="deu+eng", output_type=pytesseract.Output.DICT
            )
    except Exception:
        return []
    out: list[dict] = []
    n = len(data.get("text") or [])
    for i in range(n):
        text = str(data["text"][i] or "").strip()
        if not text:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if conf < 0:
            continue
        left = int(data["left"][i])
        top = int(data["top"][i])
        width = int(data["width"][i])
        height = int(data["height"][i])
        out.append(
            {
                "text": text,
                "lower": text.lower(),
                "conf": conf,
                "cx": left + width // 2,
                "cy": top + height // 2,
                "w": w,
                "h": h,
            }
        )
    return out


def _match_accordion_label(label: str, low: str) -> bool:
    if label == "R3" and low == "active":
        return True
    if label == "R2" and low == "new":
        return True
    if label == "R1" and low.startswith("warning"):
        return True
    if label == "R4" and "leadership" in low:
        return True
    return False


def _find_accordion_headers(tokens: list[dict]) -> list[dict]:
    """Gruppen-Header R4…R1, sortiert nach Y (eine Zeile pro Label)."""
    found: list[dict] = []
    used_y: list[int] = []
    for label, _needles in _ACCORDION_SPECS:
        best = None
        for tok in tokens:
            # New/Warning oft schwache Conf am unteren Rand
            min_conf = 25 if label in ("R2", "R1") else 40
            if tok["conf"] < min_conf:
                continue
            if tok["cy"] < 700:
                continue
            low = tok["lower"].strip("[]|()!")
            if not _match_accordion_label(label, low):
                continue
            if best is None or tok["conf"] > best["conf"]:
                best = {**tok, "label": label}
        if best is None:
            continue
        if any(abs(best["cy"] - y) < 35 for y in used_y):
            continue
        used_y.append(best["cy"])
        found.append(best)
    found.sort(key=lambda t: t["cy"])
    return found


def _ocr_bottom_accordion(image_path: str, y_frac: float = 0.72) -> list[dict]:
    """Extra-OCR (Autokontrast) ab ``y_frac`` — graue Header (Active/New/Warning)."""
    try:
        import pytesseract
    except Exception:
        return []
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            w, h = img.size
            y0 = int(h * y_frac)
            region = img.crop((0, y0, w, h))
            # Kontrast für graue Header-Zeilen
            from PIL import ImageOps

            region = ImageOps.autocontrast(region)
            data = pytesseract.image_to_data(
                region, lang="deu+eng", output_type=pytesseract.Output.DICT
            )
    except Exception:
        return []
    out: list[dict] = []
    for i, text in enumerate(data.get("text") or []):
        text = str(text or "").strip()
        if not text:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        left = int(data["left"][i])
        top = int(data["top"][i])
        width = int(data["width"][i])
        height = int(data["height"][i])
        out.append(
            {
                "text": text,
                "lower": text.lower(),
                "conf": conf,
                "cx": left + width // 2,
                "cy": y0 + top + height // 2,
                "w": w,
                "h": h,
            }
        )
    return out


def _find_accordion_headers_robust(image_path: str) -> list[dict]:
    """Vollbild-OCR + untere Zone für R2/R1."""
    tokens = _ocr_tokens(image_path) + _ocr_bottom_accordion(image_path)
    return _find_accordion_headers(tokens)


# Listenbereich unter Suchfeld/R4-Header (~y 880 von 1920).
_LIST_ZONE_FRAC = 0.42


def _ocr_member_tokens(image_path: str) -> list[dict]:
    """Vollbild-OCR + Autokontrast-Listenzone, dedupliziert.

    Vollbild-Tesseract liest graue Akkordeon-Header ("Active Players") je nach
    Frame gar nicht (04.11. 01:00: 3×28 Scrolls ohne R3); die Kontrastzone
    liest sie zuverlässig.
    """
    base = _ocr_tokens(image_path)
    if not base:
        return []
    merged = list(base)
    for tok in _ocr_bottom_accordion(image_path, y_frac=_LIST_ZONE_FRAC):
        if tok["conf"] < 0:
            continue
        if any(
            t["lower"] == tok["lower"]
            and abs(t["cy"] - tok["cy"]) < 15
            and abs(t["cx"] - tok["cx"]) < 25
            for t in base
        ):
            continue
        merged.append(tok)
    return merged


def _looks_like_member_name(tok: dict) -> bool:
    """Spielername — kein Akkordeon-Chrome, kein Zeit-/UI-Fragment."""
    if tok["conf"] < 50:
        return False
    raw = tok["text"].strip()
    low = raw.lower().strip("[]|()")
    if low.endswith("!"):
        low = low[:-1]
    if len(low) < 4 and not any(c.isdigit() for c in low):
        return False
    if len(low) < 3:
        return False
    if low in _UI_STOPWORDS:
        return False
    if raw.startswith("[") or raw.endswith("!"):
        return False
    if any(
        s in low
        for s in (
            "kampf",
            "verwalt",
            "mitglied",
            "leader",
            "active",
            "player",
            "warning",
            "suchen",
        )
    ):
        return False
    letters = sum(1 for c in raw if c.isalpha())
    if letters < 3:
        return False
    return True


def _section_looks_expanded(tokens: list[dict], header_y: int, next_y: int | None) -> bool:
    """True wenn unter dem Header echte Mitgliederzeilen stehen."""
    y_hi = next_y if next_y is not None else 10_000
    markers = 0
    names = 0
    for tok in tokens:
        if tok["cy"] <= header_y + 35:
            continue
        if tok["cy"] >= y_hi - 15:
            continue
        # Nächster Akkordeon-Header in der Zone → Abschnitt leer/zu
        low = tok["lower"].strip("[]|()!")
        if low in ("active", "new", "leadership") or low.startswith("warning"):
            if tok["cy"] > header_y + 50:
                break
        if (
            "online" in tok["lower"]
            or tok["lower"].startswith("vor")
            or "kampfkraft" in tok["lower"]
            or "verwalt" in tok["lower"]
        ):
            markers += 1
        if _looks_like_member_name(tok):
            names += 1
    # Ein klarer Name unter dem Header reicht (R3 oft nur 1 Zeile am Viewport-Rand)
    return names >= 1 or markers >= 2


# Chevron rechts im Header: ▲ = zugeklappt, ▼ = offen (eindeutiger als
# "Namen darunter", das am Viewport-Rand/bei Sticky-Header falsch liegt).
# Box-Innenraum (1200px-Screens): Box ~x1038–1084; weißer Panelrand ab ~x1095
# und "Verwalten"-Buttons darunter liegen außerhalb.
_CHEVRON_X = (1040, 1084)
_CHEVRON_DY = 45


def _chevron_row(img: Image.Image, y: int) -> tuple[int, int]:
    blue = white = 0
    for x in range(*_CHEVRON_X):
        r, g, b = img.getpixel((x, y))
        if r > 215 and g > 215 and b > 215:
            white += 1
        elif b > r + 25:
            blue += 1
    return blue, white


def _chevron_state(img: Image.Image, header_y: int) -> str | None:
    """'open' (▼) / 'collapsed' (▲) / None (kein Chevron an header_y)."""
    w, h = img.size
    if _CHEVRON_X[1] > w:
        return None
    lo = max(0, header_y - _CHEVRON_DY)
    hi = min(h - 1, header_y + _CHEVRON_DY)
    rows = {y: _chevron_row(img, y) for y in range(lo, hi + 1)}

    def in_box(y: int) -> bool:
        # Box-Seitenränder sind blau — auch in den dunklen Umrisszeilen um das Dreieck
        return rows[y][0] >= 8

    # zusammenhängende Box-Zeilen, die header_y enthalten (±6 px Toleranz)
    seed = next((y for d in range(0, 7) for y in (header_y - d, header_y + d)
                 if lo <= y <= hi and in_box(y)), None)
    if seed is None:
        return None
    top = bot = seed
    while top - 1 >= lo and in_box(top - 1):
        top -= 1
    while bot + 1 <= hi and in_box(bot + 1):
        bot += 1
    widths = [rows[y][1] for y in range(top, bot + 1) if rows[y][1] >= 2]
    if len(widths) < 4:
        return None
    first, last = widths[0], widths[-1]
    if last >= first + 4:
        return "collapsed"
    if first >= last + 4:
        return "open"
    return None


def _headers_with_state(image_path: str, tokens: list[dict]) -> list[dict]:
    """Akkordeon-Header + ``state`` (open/collapsed/unknown) + ``empty`` (x/0)."""
    headers = _find_accordion_headers(tokens)
    if not headers:
        return []
    try:
        with Image.open(image_path) as im:
            img = im.convert("RGB")
    except Exception:
        img = None
    out: list[dict] = []
    for idx, hdr in enumerate(headers):
        state = _chevron_state(img, int(hdr["cy"])) if img is not None else None
        if state is None:
            next_y = headers[idx + 1]["cy"] if idx + 1 < len(headers) else None
            state = "open" if _section_looks_expanded(tokens, hdr["cy"], next_y) else "unknown"
        counts = _header_member_count(tokens, hdr["cy"])
        out.append({**hdr, "state": state, "empty": counts is not None and counts[1] == 0})
    return out


def _priority_groups_expanded(image_path: str) -> tuple[bool, str]:
    """True wenn mind. eine Prioritätsgruppe (R3/R2/R1) sichtbar offen ist."""
    tokens = _ocr_member_tokens(image_path)
    if not tokens:
        return False, "kein OCR"
    pri = [h for h in _headers_with_state(image_path, tokens) if h["label"] in _EXPAND_LABELS]
    open_labels = [h["label"] for h in pri if h["state"] == "open"]
    if open_labels:
        return True, f"ok open={open_labels}"
    if not pri:
        return False, "kein R3/R2/R1-Header sichtbar"
    return False, "zu: " + ",".join(f"{h['label']}={h['state']}" for h in pri)


def _members_list_expanded(image_path: str) -> tuple[bool, str]:
    """Alias: Capture-Verify prüft Prioritätsgruppen (R3/R2/R1)."""
    return _priority_groups_expanded(image_path)


def _tap_collapsed_headers(
    image_path: str,
    tokens: list[dict],
    *,
    only_labels: set[str] | None = None,
) -> set[str]:
    """Tippt genau einen Header mit Chevron ▲ (den obersten; nie R4, nie offene/unklare).

    Nur ein Tap pro Screenshot: Aufklappen verschiebt die Zeilen darunter, ein
    zweiter Tap auf alte Koordinaten könnte eine Mitgliederzeile treffen.
    """
    want = only_labels if only_labels is not None else set(_EXPAND_LABELS)
    for hdr in _headers_with_state(image_path, tokens):
        label = hdr["label"]
        if label not in want or label not in _EXPAND_LABELS:
            continue
        if hdr["state"] != "collapsed" or hdr["empty"]:
            continue
        w = int(hdr["w"])
        x = min(w - 60, max(80, w - 120))
        y = int(hdr["cy"])
        log(f"Mitglieder-Expand: {label} öffnen @ ({x},{y}) [▲]")
        tap(x, y)
        time.sleep(1.2)
        return {label}
    return set()


def _header_member_count(tokens: list[dict], header_y: int) -> tuple[int, int] | None:
    """Liest online/gesamt neben dem Header (z. B. 9/87, 0/2, 0/0). None wenn unleserlich."""
    best = None
    for tok in tokens:
        if abs(tok["cy"] - header_y) > 45:
            continue
        m = re.search(r"(\d+)\s*/\s*(\d+)", tok["text"].replace("O", "0").replace("o", "0"))
        if not m:
            continue
        n, mx = int(m.group(1)), int(m.group(2))
        if best is None or tok["conf"] > best[0]:
            best = (tok["conf"], n, mx)
    if best is None:
        return None
    return best[1], best[2]


def _visible_collapsed_priority(image_path: str, tokens: list[dict]) -> list[str]:
    """R3/R2/R1 mit Chevron ▲ und Mitgliedern (gesamt > 0)."""
    return [
        h["label"]
        for h in _headers_with_state(image_path, tokens)
        if h["label"] in _EXPAND_LABELS and h["state"] == "collapsed" and not h["empty"]
    ]


def _try_open_collapsed_priority(
    image_path: str,
    confirmed_open: set[str],
    *,
    only_labels: set[str] | None = None,
) -> set[str]:
    """Tippt sichtbare ▲-Header; gibt per ▼ (oder x/0 leer) bestätigte Labels zurück."""
    tokens = _ocr_member_tokens(image_path)
    if not tokens:
        return set()
    want = set(only_labels if only_labels is not None else _EXPAND_LABELS) - confirmed_open
    headers = [h for h in _headers_with_state(image_path, tokens) if h["label"] in want]
    done = {h["label"] for h in headers if h["empty"] or h["state"] == "open"}
    tapped = _tap_collapsed_headers(image_path, tokens, only_labels=want - done)
    if not tapped:
        return done
    time.sleep(0.7)
    check = screenshot_temp("members_priority_check")
    check_toks = _ocr_member_tokens(check)
    for h in _headers_with_state(check, check_toks):
        if h["label"] in tapped and (h["state"] == "open" or h["empty"]):
            done.add(h["label"])
    return done


def _expand_member_groups() -> bool:
    """R3/R2/R1 aufklappen; R4 nie antippen.

    Getippt wird nur ein Header mit Chevron ▲ — ein offener (▼) oder unklarer
    Header wird nie angefasst, damit nichts wieder zuklappt. Erfolg = R3 per
    Chevron ▼ bestätigt (auch als Sticky-Header oben).
    """
    confirmed: set[str] = set()
    taps: dict[str, int] = {}
    last_reason = "nicht geprüft"
    stall = 0

    def _step(shot: str) -> tuple[str, list[str]]:
        tokens = _ocr_member_tokens(shot)
        if not tokens:
            return shot, []
        for h in _headers_with_state(shot, tokens):
            if h["label"] in _EXPAND_LABELS and (h["state"] == "open" or h["empty"]):
                confirmed.add(h["label"])
        want = {l for l in _EXPAND_LABELS - confirmed if taps.get(l, 0) < 3}
        tapped = _tap_collapsed_headers(shot, tokens, only_labels=want)
        if not tapped:
            return shot, []
        for lab in tapped:
            taps[lab] = taps.get(lab, 0) + 1
        time.sleep(0.6)
        after = screenshot_temp("members_groups_tapped")
        after_toks = _ocr_member_tokens(after)
        for h in _headers_with_state(after, after_toks):
            if h["label"] in tapped and (h["state"] == "open" or h["empty"]):
                confirmed.add(h["label"])
        return after, sorted(tapped)

    shot, _ = _step(screenshot_temp("members_groups"))
    _ok, last_reason = _priority_groups_expanded(shot)

    # Scroll-Hunt: erst R3, dann R2/R1 unter der R3-Liste
    for i in range(28):
        if _EXPAND_LABELS <= confirmed:
            break
        scan_scroll_down_fast()
        time.sleep(0.55)
        mid, tapped = _step(screenshot_temp("members_groups_mid"))
        _ok, last_reason = _priority_groups_expanded(mid)
        log(
            f"Mitglieder-Expand scroll {i+1}/28: {last_reason} "
            f"tapped={tapped} confirmed={sorted(confirmed)}"
        )
        if tapped:
            stall = 0
            continue
        stall += 1
        if stall >= 5 and "R3" in confirmed:
            # R3 offen; R2/R1 klappt die Capture-Phase beim Durchscrollen nach
            log("Mitglieder-Expand: keine weiteren ▲-Header")
            break

    reset_list_to_top("members_groups", count=6)
    time.sleep(0.4)
    r3 = "R3" in confirmed
    log(
        f"Mitglieder-Expand Verify: {'OK ' if r3 else ''}{last_reason} "
        f"(confirmed={sorted(confirmed)} taps={taps} r3={r3})"
    )
    return r3


def _capture_members_online_screens(
    max_shots: int = 55,
    min_shots: int = 5,
) -> list[str]:
    """Scroll-Capture; klappt sichtbare R2/R1 (und R3) nach wenn noch zu."""
    global _LAST_LIST_COMPLETE
    _LAST_LIST_COMPLETE = False
    day_dir = os.path.join(CAPTURE_DIR, datetime.now().strftime("%Y%m%d"))
    os.makedirs(day_dir, exist_ok=True)
    shots: list[str] = []
    prev_hash = None
    no_progress = 0
    # R3 kommt aus Expand schon offen — während Capture nur R2/R1 nachklappen
    # (R3 erneut tippen würde die Liste wieder zuklappen).
    confirmed_open: set[str] = {"R3"}
    capture_labels = {"R2", "R1"}
    tap_fails: dict[str, int] = {"R2": 0, "R1": 0}
    force_scrolls = 0

    for i in range(max_shots):
        if foreground_package() != PACKAGE:
            log(f"members_online: Spiel weg vor Screenshot {i+1}")
            return shots

        shot_path = os.path.join(day_dir, f"members_online_{i:02d}.png")
        screenshot_to_path(shot_path)

        want = {l for l in capture_labels if l not in confirmed_open and tap_fails.get(l, 0) < 3}
        newly = set()
        if want:
            before_coll = set(
                l
                for l in _visible_collapsed_priority(shot_path, _ocr_member_tokens(shot_path))
                if l in want
            )
            newly = _try_open_collapsed_priority(
                shot_path, confirmed_open, only_labels=want
            )
            if newly:
                confirmed_open |= newly
                log(f"members_online: nachgeklappt {sorted(newly)} @ shot {i+1}")
                screenshot_to_path(shot_path)
                no_progress = 0
                prev_hash = None
            else:
                # Tip/Leer fehlgeschlagen — leere R1 am unteren Rand aufgeben
                for lab in before_coll:
                    tap_fails[lab] = tap_fails.get(lab, 0) + 1
                    if tap_fails[lab] >= 3:
                        confirmed_open.add(lab)
                        log(
                            f"members_online: {lab} nach {tap_fails[lab]} "
                            f"Versuchen als erledigt (leer/OCR)"
                        )

        shots.append(shot_path)
        log(f"members_online: Screenshot {i+1}")

        curr_hash = _list_hash(shot_path)
        if prev_hash is not None and i + 1 >= min_shots:
            dist = hamming(prev_hash, curr_hash)
            if dist < 8:
                no_progress += 1
                if no_progress >= 2 and want:
                    extra = _try_open_collapsed_priority(
                        shot_path, confirmed_open, only_labels=want
                    )
                    if extra:
                        confirmed_open |= extra
                        log(f"members_online: Stall-Expand {sorted(extra)}")
                        no_progress = 0
                        prev_hash = None
                        _scroll_member_list()
                        time.sleep(0.9)
                        continue
                if no_progress >= 3:
                    # R2 sitzt oft knapp unter dem letzten R3 — dhash stallt
                    # bevor New sichtbar ist. Sanft weiterscrollen (nicht
                    # 4× fast, sonst springt der Scroll über die Header).
                    if "R2" not in confirmed_open and force_scrolls < 8:
                        force_scrolls += 1
                        log(
                            f"members_online: Stall ohne R2 – Soft-Scroll "
                            f"{force_scrolls}/8"
                        )
                        # Kein Blind-Tap auf feste Koordinaten (klappte offene
                        # Gruppen wieder zu) — nur ▲-Header antippen, dann als
                        # behandelt markieren, sonst Endlos-Stall.
                        if force_scrolls >= 2 and "R2" not in confirmed_open:
                            extra = _try_open_collapsed_priority(
                                shot_path, confirmed_open, only_labels={"R2", "R1"}
                            )
                            log(f"members_online: Stall-Check R2/R1 (▲-gated) → {sorted(extra)}")
                            confirmed_open.add("R2")
                            confirmed_open.add("R1")
                            screenshot_to_path(shot_path)
                            no_progress = 0
                            prev_hash = None
                            continue
                        scan_scroll_down()
                        time.sleep(0.9)
                        no_progress = 0
                        prev_hash = None
                        continue
                    log("members_online: Listenende erkannt – Capture beendet")
                    _LAST_LIST_COMPLETE = True
                    break
            else:
                no_progress = 0
        prev_hash = curr_hash

        if i < max_shots - 1:
            _scroll_member_list()
            time.sleep(0.7)

    log(f"members_online: Capture done confirmed={sorted(confirmed_open)}")
    return shots


def _prepare_or_retry(label: str, attempt: int, force: bool) -> bool:
    """spiel_vorbereiten; bei Fehlschlag (E124/keine City) nächster Versuch mit Force-Restart."""
    if spiel_vorbereiten(force_restart=force):
        return True
    if attempt >= MAX_CAPTURE_ATTEMPTS:
        raise RuntimeError(
            f"{label}: Spiel konnte nach {attempt} Versuchen nicht vorbereitet werden "
            "(City/E124)"
        )
    log(f"{label}: Spiel nicht bereit (City/E124) – Versuch {attempt + 1} mit Neustart")
    return False


def capture_members_online(restart: bool = True) -> str:
    """Mitgliederliste mit Last-Online-Timestamps erfassen."""
    for attempt in range(1, MAX_CAPTURE_ATTEMPTS + 1):
        force = restart or attempt > 1
        if not _prepare_or_retry("Mitglieder-Online", attempt, force):
            continue
        log(f"Mitglieder-Online Versuch {attempt}/{MAX_CAPTURE_ATTEMPTS}")
        if not _open_alliance_menu():
            continue
        if not _tap_alliance_button(
            "Mitglieder",
            ("mitglied", "member", "members"),
            _FALLBACK_MITGLIEDER,
        ):
            continue
        if not _expand_member_groups():
            log("Mitglieder-Online: Liste nicht aufgeklappt – Retry")
            press_back()
            time.sleep(1.0)
            continue
        time.sleep(0.5)
        shots = _capture_members_online_screens(max_shots=55, min_shots=5)
        if foreground_package() != PACKAGE:
            continue
        if len(shots) < 2:
            log("Mitglieder-Online: zu wenige Screens – Retry")
            press_back()
            time.sleep(1.0)
            continue
        # Nach Expand zeigt Screen 0 oft nur R4 — in den ersten Shots
        # müssen echte Mitgliederzeilen (Namen / Online / Vor) vorkommen.
        usable = False
        reason = "keine Mitgliederzeilen"
        for s in shots[:8]:
            toks = _ocr_tokens(s)
            names = sum(1 for t in toks if t["cy"] >= 850 and _looks_like_member_name(t))
            status = sum(
                1
                for t in toks
                if t["cy"] >= 850
                and ("online" in t["lower"] or t["lower"].startswith("vor"))
            )
            if names >= 2 or status >= 2:
                usable = True
                reason = f"ok names={names} status={status} in {s.split('/')[-1]}"
                break
            # R3/R2/R1 irgendwo in den ersten Screens offen?
            ok_p, reason_p = _priority_groups_expanded(s)
            if ok_p:
                usable = True
                reason = reason_p
                break
        if not usable:
            log(f"Mitglieder-Online: Capture unbrauchbar ({reason}) – Retry")
            press_back()
            time.sleep(1.0)
            continue
        log(f"Mitglieder-Online: Capture brauchbar ({reason})")
        return save_manifest(
            {
                "type": "members_online",
                "workflow": "members_online",
                "name": "Mitglieder Last-Online",
                "date": game_date(),
                "captured_at": datetime.now().isoformat(),
                "screens": shots,
                "list_complete": _LAST_LIST_COMPLETE,
                "ocr_done": False,
            },
            "members_online",
        )
    raise RuntimeError(
        f"Mitglieder-Online nach {MAX_CAPTURE_ATTEMPTS} Versuchen fehlgeschlagen"
    )


def capture_alliance_gifts(restart: bool = True) -> str:
    """Allianzgeschenk-Feed erfassen (ohne Abholen) — schneller Scroll."""
    for attempt in range(1, MAX_CAPTURE_ATTEMPTS + 1):
        force = restart or attempt > 1
        if not _prepare_or_retry("Allianzgeschenk", attempt, force):
            continue
        log(f"Allianzgeschenk Versuch {attempt}/{MAX_CAPTURE_ATTEMPTS}")
        if not _open_alliance_menu():
            continue
        if not _tap_alliance_button(
            "Allianzgeschenk",
            ("geschenk", "gift", "chest"),
            _FALLBACK_GESCHENK,
        ):
            continue
        # Nicht „Alles abholen“ tippen — Feed bleibt lesbar.
        shots = capture_screenshots(
            "alliance_gifts",
            max_shots=80,
            direction="down_fast",
            min_shots=5,
            progress_threshold=6,
        )
        if foreground_package() != PACKAGE:
            continue
        if len(shots) < 2:
            log("Allianzgeschenk: zu wenige Screens – Retry")
            press_back()
            time.sleep(1.0)
            continue
        return save_manifest(
            {
                "type": "alliance_gifts",
                "workflow": "alliance_gifts",
                "name": "Allianzgeschenk",
                "date": game_date(),
                "captured_at": datetime.now().isoformat(),
                "screens": shots,
                "ocr_done": False,
            },
            "alliance_gifts",
        )
    raise RuntimeError(
        f"Allianzgeschenk nach {MAX_CAPTURE_ATTEMPTS} Versuchen fehlgeschlagen"
    )


def capture_presence(restart: bool = True) -> None:
    """Mitglieder Last-Online + Allianzgeschenk in einer Session.

    Last-Online ist Pflicht (Fehler → Exception/Alert). Geschenke sind soft:
    scheitern sie (z. B. E124 nach dem Mitglieder-Scroll), bleibt das
    members_online-Manifest gültig und es geht genau ein eigener Alert raus.
    """
    capture_members_online(restart=restart)
    # Zurück zur City, dann Geschenke (kein zweiter Force-Restart nötig)
    for _ in range(4):
        if foreground_package() != PACKAGE:
            break
        press_back()
        time.sleep(1.0)
    try:
        capture_alliance_gifts(restart=False)
    except Exception as exc:
        log(f"Presence: Allianzgeschenk übersprungen ({exc}) – Last-Online bleibt gespeichert")
        alert_gifts_skipped(str(exc))
