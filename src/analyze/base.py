#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/analyze/base.py
Gemeinsame Google Sheets Verbindung, Hilfsfunktionen und OCR-Basis.
"""

import base64
import io
import json
import os
import re
from functools import lru_cache
import time
import unicodedata
from datetime import datetime
from difflib import SequenceMatcher

import anthropic
import gspread
from google.oauth2 import service_account
from gspread.http_client import HTTPClient
from PIL import Image

# ============================================================
# PFADE
# ============================================================
BASE_DIR    = os.path.expanduser("~/lastwar")
RESULT_DIR  = os.path.join(BASE_DIR, "results")
CAPTURE_DIR = os.path.join(BASE_DIR, "captures")
LOG_FILE    = os.path.join(BASE_DIR, "analyze.log")
CONFIG_DIR  = os.path.join(BASE_DIR, "config")

GOOGLE_SERVICE_ACCOUNT = os.path.join(CONFIG_DIR, "google_service_account.json")
API_KEY_FILE           = os.path.join(CONFIG_DIR, "api_key.txt")
NAME_CORRECTIONS_FILE  = os.path.join(CONFIG_DIR, "name_corrections.json")

SHEET_NAME = "dawn_tracker"
# Per ID öffnen (zuverlässig): open() per Name listet freigegebene Sheets nicht
# immer über die Drive-Suche des Service-Accounts.
SHEET_ID = "1ZxFqpFo6xKiYXrH2McmjHmGSF1w2zUesdleq5zh7nsU"

# Member-Tab "DawN - Base": Spalte A=Role, B=Name, C=Active, danach weitere
# manuell gepflegte Spalten (NICHT überschreiben!).
MEMBERS_TAB       = "DawN - Base"
MEMBER_ROLE_COL   = 0   # Spalte A
MEMBER_NAME_COL   = 1   # Spalte B
MEMBER_ACTIVE_COL = 2   # Spalte C
# Referenz auf die Namensspalte für Formeln in anderen Tabs (Tabname mit Leerzeichen -> Quotes)
MEMBER_NAME_REF   = "'DawN - Base'!B"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

SCR_W      = 1200
SCR_H      = 1920
BATCH_SIZE = 2

os.makedirs(RESULT_DIR, exist_ok=True)

# ============================================================
# LOGGING
# ============================================================
def log(msg: str) -> None:
    ts  = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out = f"[{ts}] {msg}"
    print(out)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(out + "\n")

# ============================================================
# GOOGLE SHEETS
# ============================================================
_CLIENT      = None
_SPREADSHEET = None

# Read-Quota ist pro Minute — Wartezeiten summieren sich auf >2 min.
SHEETS_RETRY_WAITS = (5, 15, 30, 65, 65)
_RETRY_STATUS = {408, 429, 500, 502, 503, 504}


class RetryHTTPClient(HTTPClient):
    """gspread-HTTP-Client mit begrenztem Backoff bei 429/5xx."""

    def request(self, *args, **kwargs):
        for attempt, wait in enumerate((*SHEETS_RETRY_WAITS, None), start=1):
            try:
                return super().request(*args, **kwargs)
            except gspread.exceptions.APIError as exc:
                code = getattr(exc, "code", None)
                if wait is None or code not in _RETRY_STATUS:
                    raise
                log(f"Sheets API {code} – Retry {attempt}/{len(SHEETS_RETRY_WAITS)} in {wait}s")
                time.sleep(wait)


def get_spreadsheet():
    global _CLIENT, _SPREADSHEET
    if _SPREADSHEET is None:
        creds        = service_account.Credentials.from_service_account_file(
            GOOGLE_SERVICE_ACCOUNT, scopes=SCOPES
        )
        _CLIENT      = gspread.authorize(creds, http_client=RetryHTTPClient)
        _SPREADSHEET = _CLIENT.open_by_key(SHEET_ID)
        log(f"Spreadsheet verbunden: {_SPREADSHEET.title} ✓")
    return _SPREADSHEET

def get_or_create_worksheet(tab_name: str, rows: int = 200, cols: int = 50):
    sp = get_spreadsheet()
    try:
        return sp.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        log(f"Tab '{tab_name}' erstellen...")
        ws = sp.add_worksheet(title=tab_name, rows=rows, cols=cols)
        time.sleep(1)
        return ws

# ============================================================
# HILFSFUNKTIONEN
# ============================================================

# Homoglyphs for *matching* only (display names stay untouched):
# Cyrillic lookalikes (А/A, М/M, …), Arabic-Indic digits → ASCII.
_HOMOGLYPH_MAP: dict[int, str] = {
    # Cyrillic → Latin confusables
    0x0410: "A", 0x0430: "a",  # А а
    0x0412: "B",               # В
    0x0415: "E", 0x0435: "e",  # Е е
    0x0418: "I", 0x0438: "i",  # И и
    0x041A: "K", 0x043A: "k",  # К к
    0x041C: "M", 0x043C: "m",  # М м
    0x041D: "H", 0x043D: "h",  # Н н
    0x041E: "O", 0x043E: "o",  # О о
    0x0420: "P", 0x0440: "p",  # Р р
    0x0421: "C", 0x0441: "c",  # С с
    0x0422: "T", 0x0442: "t",  # Т т
    0x0423: "Y", 0x0443: "y",  # У у
    0x0425: "X", 0x0445: "x",  # Х х
    # Stroke-O often OCR'd as O / used in tags like MAJØR
    0x00D8: "O", 0x00F8: "o",  # Ø ø
    # Arabic-Indic digits
    0x0660: "0", 0x0661: "1", 0x0662: "2", 0x0663: "3", 0x0664: "4",
    0x0665: "5", 0x0666: "6", 0x0667: "7", 0x0668: "8", 0x0669: "9",
    # Extended Arabic-Indic (Persian/Urdu)
    0x06F0: "0", 0x06F1: "1", 0x06F2: "2", 0x06F3: "3", 0x06F4: "4",
    0x06F5: "5", 0x06F6: "6", 0x06F7: "7", 0x06F8: "8", 0x06F9: "9",
}
# Back-compat alias used by older call sites / comments.
_CYRILLIC_LATIN_CONFUSABLES = _HOMOGLYPH_MAP


def _is_name_key_char(c: str) -> bool:
    """Letter or number in any script (Latin/Cyrillic/Arabic/CJK/…)."""
    cat = unicodedata.category(c)
    return cat.startswith("L") or cat.startswith("N")


def _strip_edge_ocr_junk(raw: str) -> str:
    """Drop leading/trailing punctuation/symbols; keep all-script letters/digits."""
    if not raw:
        return raw
    start, end = 0, len(raw)
    while start < end and not _is_name_key_char(raw[start]):
        start += 1
    while end > start and not _is_name_key_char(raw[end - 1]):
        end -= 1
    return raw[start:end]


def name_key(name: str) -> str:
    """Match key for OCR ↔ Base / Corrections (not a display name).

    - Keeps letters/digits from all scripts (Latin, Cyrillic, Arabic, CJK, …).
    - Maps common homoglyphs (Cyrillic А→a, Arabic digits → ASCII) so lookalike
      OCR collides with Latin Base names without changing stored display text.
    - Strips punctuation/symbols (❤, ``>``, …); OCR garbage suffixes like
      ``UO>`` / ``UG)>`` belong in *Name Corrections*, not identity.
    """
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = "".join(_HOMOGLYPH_MAP.get(ord(c), c) for c in s)
    s = s.casefold().strip()
    return "".join(c for c in s if _is_name_key_char(c))


def latin_homoglyph_name_key(name: str) -> str:
    """Alias: ``name_key`` already applies Cyrillic/digit homoglyphs."""
    return name_key(name)


def sheet_name_key(name: str) -> str:
    """Match-Key wie Google-Sheets REGEXREPLACE(..., [^a-zA-Z0-9], '')."""
    return re.sub(r"[^a-zA-Z0-9]", "", str(name).lower())


def sheet_name_match_key_expr(cell: str) -> str:
    """Sheets-Ausdruck: Akzente entfernen, dann nur a-z0-9 (entspricht name_key)."""
    expr = cell
    for chars, repl in (
        ("ÀÁÂÃÄÅ", "A"),
        ("àáâãäå", "a"),
        ("ÈÉÊË", "E"),
        ("èéêë", "e"),
        ("ÌÍÎÏ", "I"),
        ("ìíîï", "i"),
        ("ÒÓÔÕÖ", "O"),
        ("òóôõö", "o"),
        ("ÙÚÛÜ", "U"),
        ("ùúûü", "u"),
        ("Ñ", "N"),
        ("ñ", "n"),
        ("Ç", "C"),
        ("ç", "c"),
        ("Ÿ", "Y"),
        ("ÿ", "y"),
    ):
        for ch in chars:
            expr = f'SUBSTITUTE({expr};"{ch}";"{repl}")'
    return f'LOWER(REGEXREPLACE({expr};"[^a-zA-Z0-9]";""))'

SIM_THRESHOLD_DEFAULT = 0.75
# Maximaler "Müll-Rest" beim Containment-Fallback. Tesseract macht aus den
# CJK-Zeichen ein kurzes Präfix/Suffix (z. B. 優奈 -> "278" / "7r").
CONTAINMENT_MAX_LEFTOVER = 4
CONTAINMENT_MIN_KEY_LEN  = 4


def match_ocr_to_member(ocr_key: str, member_keys, threshold: float = SIM_THRESHOLD_DEFAULT) -> str | None:
    """Ordnet einen OCR-``name_key`` dem besten Member-``name_key`` zu (oder None).

    Reihenfolge:
      1. Exakter Match.
      2. ``SequenceMatcher``-Ähnlichkeit >= ``threshold`` (höchste gewinnt).
      3. CJK-/Müll-Präfix-Fallback: nur wenn der OCR-Key auf den Member-Key
         *endet* (Müll-Präfix), z. B. ``278yuna`` → ``yuna``. Kein startswith
         und kein Similarity bei kurzen Prefix-Paaren (``lolop13``/``lolop132``).
    """
    if not ocr_key:
        return None
    keys = member_keys if isinstance(member_keys, (set, dict)) else set(member_keys)
    if ocr_key in keys:
        return ocr_key

    best_k, best_s = None, 0.0
    for mk in keys:
        s = SequenceMatcher(None, ocr_key, mk).ratio()
        if s > best_s:
            best_s, best_k = s, mk
    if best_s >= threshold and best_k is not None:
        # Prefix-/Suffix-Paare (lolop13 vs lolop132) nicht per Similarity
        # zusammenwerfen — nur exakter Key oder Korrektur-Tabelle.
        a, b = ocr_key, best_k
        prefixish = a != b and (
            a.startswith(b) or b.startswith(a) or a.endswith(b) or b.endswith(a)
        )
        if not (prefixish and abs(len(a) - len(b)) <= CONTAINMENT_MAX_LEFTOVER):
            return best_k

    # Nur OCR länger als Member, Müll *vor* dem Namen (endswith):
    # ``278yuna`` → ``yuna``. Kein startswith: sonst wird ``l0l0p132`` fälschlich
    # auf ``l0l0p13`` gematcht (Trailing-Digit = anderer Account).
    cand = None
    for mk in keys:
        if len(mk) < CONTAINMENT_MIN_KEY_LEN:
            continue
        if len(ocr_key) <= len(mk):
            continue
        if not ocr_key.endswith(mk):
            continue
        leftover = len(ocr_key) - len(mk)
        if leftover <= CONTAINMENT_MAX_LEFTOVER and (cand is None or len(mk) > len(cand)):
            cand = mk
    return cand


def read_members_base() -> tuple[list[str], dict[str, int], dict[str, str]]:
    """
    Liest den Member-Tab 'DawN - Base'.
    Gibt zurück:
      - names:    Liste der Namen (Spalte B), Reihenfolge wie im Sheet
      - row_of:   name_key -> echte Sheet-Zeilennummer (1-basiert)
      - role_of:  name_key -> Role (Spalte A)
    """
    ws     = get_or_create_worksheet(MEMBERS_TAB)
    values = ws.get_all_values()
    names:   list[str]      = []
    row_of:  dict[str, int] = {}
    role_of: dict[str, str] = {}
    for idx, row in enumerate(values[1:], start=2):     # echte Sheet-Zeile (Header = 1)
        if len(row) <= MEMBER_NAME_COL:
            continue
        name = row[MEMBER_NAME_COL].strip()
        if not name:
            continue
        key = name_key(name)
        if not key:
            continue
        names.append(name)
        row_of[key]  = idx
        role_of[key] = row[MEMBER_ROLE_COL].strip() if len(row) > MEMBER_ROLE_COL else ""
    return names, row_of, role_of


def read_active_member_keys() -> set[str]:
    """name_keys aller Mitglieder mit Active=1 in DawN - Base."""
    ws     = get_or_create_worksheet(MEMBERS_TAB)
    values = ws.get_all_values()
    keys: set[str] = set()
    for row in values[1:]:
        if len(row) <= MEMBER_ACTIVE_COL:
            continue
        if row[MEMBER_ACTIVE_COL].strip() != "1":
            continue
        name = row[MEMBER_NAME_COL].strip() if len(row) > MEMBER_NAME_COL else ""
        key  = name_key(name)
        if key:
            keys.add(key)
    return keys


def col_letter(n: int) -> str:
    result = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result

def load_name_corrections() -> dict[str, str]:
    """
    Lädt Name Corrections.
    JSON-Datei als Basis, Sheet 'Name Corrections' überschreibt bei Konflikt
    (Sheet = operative Wahrheit, JSON = Repo-/Fallback-Einträge).
    """
    corrections: dict[str, str] = {}
    if os.path.exists(NAME_CORRECTIONS_FILE):
        try:
            with open(NAME_CORRECTIONS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for ocr, correct in data.items():
                    o = str(ocr).strip()
                    c = str(correct).strip()
                    if o and c and o != c:
                        corrections[o] = c
        except (OSError, json.JSONDecodeError):
            pass
    try:
        sp = get_spreadsheet()
        ws = sp.worksheet("Name Corrections")
        values = ws.get_all_values()
        if values and len(values) > 1:
            for row in values[1:]:
                if len(row) >= 2 and row[0].strip() and row[1].strip():
                    ocr     = row[0].strip()
                    correct = row[1].strip()
                    if ocr != correct:
                        corrections[ocr] = correct
    except Exception:
        pass
    return corrections


CORRECTION_FUZZY_THRESHOLD = 0.90


def _resolve_correction_chain(name: str, corrections: dict[str, str], max_depth: int = 10) -> str:
    """Folgt einer Correction-Kette bis zum kanonischen Zielnamen."""
    current = name.strip()
    if not current:
        return current
    for _ in range(max_depth):
        nxt = None
        if current in corrections:
            nxt = corrections[current].strip()
        else:
            cur_low = current.lower()
            for ocr, correct in corrections.items():
                if ocr.lower() == cur_low:
                    nxt = correct.strip()
                    break
        if not nxt or nxt == current:
            return current
        current = nxt
    return current


def resolve_ocr_name(raw: str, corrections: dict[str, str]) -> str:
    """OCR name → corrected player name (cached: spellings recur thousands of times)."""
    return _resolve_ocr_name_cached(raw, tuple(corrections.items()))


@lru_cache(maxsize=20000)
def _resolve_ocr_name_cached(raw: str, items: tuple[tuple[str, str], ...]) -> str:
    return _resolve_ocr_name(raw, dict(items))


def _resolve_ocr_name(raw: str, corrections: dict[str, str]) -> str:
    """OCR-Rohname → korrigierter Spielername.

    Reihenfolge: exakter Treffer (case-insensitiv) → Rand-OCR-Müll
    ({, «, ``>``, …; keine Buchstaben anderer Schriften!) → name_key-Index
    → Fuzzy-Match gegen bekannte Correction-Keys
    (z. B. ``tsmyfault`` ≈ ``Itsmyfault`` → Icey786).
    """
    raw = raw.strip()
    if not raw:
        return raw

    direct = _resolve_correction_chain(raw, corrections)
    if direct != raw:
        return direct

    stripped = _strip_edge_ocr_junk(raw)
    if stripped and stripped != raw:
        resolved = resolve_ocr_name(stripped, corrections)
        if resolved != stripped:
            return resolved
        raw = stripped

    key = name_key(raw)
    if key:
        by_key = {
            name_key(ocr): _resolve_correction_chain(correct, corrections)
            for ocr, correct in corrections.items()
            if name_key(ocr)
        }
        if key in by_key:
            return by_key[key].strip()

        best_correct, best_s, best_ocr_k = None, 0.0, None
        for ocr, correct in corrections.items():
            ocr_k = name_key(ocr)
            if not ocr_k:
                continue
            s = SequenceMatcher(None, key, ocr_k).ratio()
            if s > best_s:
                best_s, best_correct, best_ocr_k = (
                    s,
                    _resolve_correction_chain(correct, corrections),
                    ocr_k,
                )
        if best_s >= CORRECTION_FUZZY_THRESHOLD and best_correct and best_ocr_k:
            # Keine Prefix-Paare (l0l0p13 ≈ l0l0p132) über Fuzzy-Korrektur
            a, b = key, best_ocr_k
            prefixish = a != b and (
                a.startswith(b) or b.startswith(a) or a.endswith(b) or b.endswith(a)
            )
            if not (prefixish and abs(len(a) - len(b)) <= CONTAINMENT_MAX_LEFTOVER):
                return best_correct.strip()

    return raw


def format_header(ws, col_count: int) -> None:
    """Header-Zeile grau und fett formatieren."""
    try:
        sheet_id = ws._properties["sheetId"]
        get_spreadsheet().batch_update({"requests": [{
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,
                    "startColumnIndex": 0, "endColumnIndex": col_count,
                },
                "cell": {"userEnteredFormat": {
                    "backgroundColor": {"red": 0.85, "green": 0.85, "blue": 0.85},
                    "textFormat": {"bold": True},
                }},
                "fields": "userEnteredFormat.backgroundColor,userEnteredFormat.textFormat.bold",
            }
        }]})
    except Exception as e:
        log(f"Header-Formatierung fehlgeschlagen: {e}")

def set_column_widths(ws, col_widths: list[int]) -> None:
    """Spaltenbreiten in Pixel setzen."""
    try:
        sheet_id = ws._properties["sheetId"]
        requests = []
        for idx, width in enumerate(col_widths):
            requests.append({
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id, "dimension": "COLUMNS",
                        "startIndex": idx, "endIndex": idx + 1,
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize",
                }
            })
        if requests:
            get_spreadsheet().batch_update({"requests": requests})
    except Exception as e:
        log(f"Spaltenbreite fehlgeschlagen: {e}")


def cell_int(val) -> int:
    """Zellwert (int/str/leer) als Ganzzahl; ungültig → 0."""
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    s = str(val).strip()
    return int(s) if s.isdigit() else 0


def apply_number_format(ws, start_col: int, end_col: int, n_rows: int,
                        pattern: str = "#,##0") -> None:
    """Formatiert Datenzeilen (ab Zeile 2) in ``start_col``..``end_col``-1 als Zahl."""
    if n_rows < 2 or start_col >= end_col:
        return
    try:
        sheet_id = ws._properties["sheetId"]
        get_spreadsheet().batch_update({"requests": [{
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 1, "endRowIndex": n_rows,
                    "startColumnIndex": start_col, "endColumnIndex": end_col,
                },
                "cell": {"userEnteredFormat": {
                    "numberFormat": {"type": "NUMBER", "pattern": pattern},
                }},
                "fields": "userEnteredFormat.numberFormat",
            }
        }]})
    except Exception as e:
        log(f"Zahlenformat fehlgeschlagen: {e}")

# ============================================================
# OCR
# ============================================================
_ANTHROPIC_CLIENT = None

def get_anthropic_client():
    global _ANTHROPIC_CLIENT
    if _ANTHROPIC_CLIENT is None:
        with open(API_KEY_FILE, "r", encoding="utf-8") as f:
            api_key = f.read().strip()
        _ANTHROPIC_CLIENT = anthropic.Anthropic(api_key=api_key)
    return _ANTHROPIC_CLIENT

VISION_CROP = (0.03, 0.05, 0.97, 0.92)

def image_to_b64(path: str) -> str:
    x1 = int(SCR_W * VISION_CROP[0])
    y1 = int(SCR_H * VISION_CROP[1])
    x2 = int(SCR_W * VISION_CROP[2])
    y2 = int(SCR_H * VISION_CROP[3])
    with Image.open(path) as img:
        img = img.convert("RGB").crop((x1, y1, x2, y2))
        if img.width > 1100:
            ratio = 1100 / img.width
            img = img.resize((int(img.width * ratio), int(img.height * ratio)))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=55, optimize=True)
        return base64.standard_b64encode(buf.getvalue()).decode()

def parse_json(raw: str):
    raw = raw.strip()
    if "```" in raw:
        parts = raw.split("```")
        if len(parts) >= 2:
            raw = parts[1]
            if raw.startswith("json"):
                raw = raw[4:]
    raw = raw.strip()
    first = raw.find("{")
    last  = raw.rfind("}")
    if first != -1 and last != -1:
        raw = raw[first:last + 1]
    return json.loads(raw.strip())

def ask_claude(image_paths: list, prompt: str) -> str:
    content = []
    for path in image_paths:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": image_to_b64(path)},
        })
    content.append({"type": "text", "text": prompt})
    msg = get_anthropic_client().messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1400,
        messages=[{"role": "user", "content": content}],
    )
    return msg.content[0].text.strip()

# ============================================================
# MANIFEST / RESULT I/O
# ============================================================
def list_manifest_files() -> list[str]:
    manifests = []
    if not os.path.isdir(CAPTURE_DIR):
        return manifests
    for root, _, files in os.walk(CAPTURE_DIR):
        for name in sorted(files):
            if name.endswith(".json"):
                manifests.append(os.path.join(root, name))
    return sorted(manifests)

def load_manifest(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_manifest(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def pending_manifests(workflow: str = None) -> list[tuple[str, dict]]:
    items = []
    for path in list_manifest_files():
        data = load_manifest(path)
        if data.get("ocr_done"):
            continue
        if workflow and data.get("workflow") != workflow:
            continue
        items.append((path, data))
    return items

def result_path_for(manifest_path: str) -> str:
    """Result file for a manifest, unique per capture day.

    Manifest names only carry the time (staerke_kills_023639); without the day
    folder a later capture at the same second overwrote the earlier result.
    """
    base = os.path.splitext(os.path.basename(manifest_path))[0]
    day = os.path.basename(os.path.dirname(os.path.abspath(manifest_path)))
    suffix = f"_{day}" if re.fullmatch(r"\d{8}", day) else ""
    return os.path.join(RESULT_DIR, f"{base}{suffix}.result.json")

def save_result(manifest_path: str, result: dict) -> str:
    path = result_path_for(manifest_path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    log(f"Result gespeichert: {path}")
    return path

def list_result_files(prefix: str) -> list[str]:
    out = []
    if not os.path.isdir(RESULT_DIR):
        return out
    for name in sorted(os.listdir(RESULT_DIR)):
        if name.startswith(prefix) and name.endswith(".result.json"):
            out.append(os.path.join(RESULT_DIR, name))
    return out

def load_result(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
